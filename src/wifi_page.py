"""Unified GNOME-simple Internet settings page (Ethernet, DNS, VPN, Wi-Fi) for arch-gtk."""
import threading

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

import pkg_install
import wifi
from widgets import _build_section_header, append_de_notice_if_needed


class WifiPageController:
    """Manages state, live NetworkManager updates, and controls for the Internet tab."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._updating = False
        self._refreshing = False
        self._pending_refresh = False
        self._scanning = False
        self._busy_ssids: set[str] = set()
        self._busy_eth: set[str] = set()
        self._busy_vpns: set[str] = set()
        self._busy_autoconnect: set[str] = set()
        self._busy_dns = False
        self._revealed_chips: set[str] = set()
        self._saved_rows: list[Gtk.Widget] = []
        self._dns_combo_labels: list[str] = []
        self._dns_keys: list[str] = []

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("wifi")
        scrolled.get_title = lambda: "Internet"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("network-error-symbolic")
        self.status_page.set_title("Internet Unavailable")
        self.status_page.set_description("NetworkManager is not running or no network adapter was found.")

        status_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        status_actions.set_halign(Gtk.Align.CENTER)

        self.btn_install_nm = pkg_install.make_install_button(
            self.app,
            "Install NetworkManager",
            ["networkmanager"],
            enable_service="NetworkManager",
            suggested=True,
        )
        status_actions.append(self.btn_install_nm)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.add_css_class("net-action-btn")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async(rescan=False))
        status_actions.append(btn_retry)

        self.status_page.set_child(status_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Internet Controls
        clamp = Adw.Clamp()
        clamp.set_maximum_size(1000)
        clamp.set_margin_top(24)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        clamp.set_child(main_box)
        self.stack.add_named(clamp, "ready")
        self.stack.set_visible_child_name("ready")

        # Hero Banner
        hero_center = Gtk.CenterBox()
        hero_center.add_css_class("hero-box")

        hero_start = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hero_start.set_valign(Gtk.Align.CENTER)
        self.status_pill = Gtk.Label(label="● Internet")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        self.hero_icon = Gtk.Image.new_from_icon_name("preferences-system-network-symbolic")
        self.hero_icon.set_pixel_size(48)
        self.hero_icon.add_css_class("hero-icon")
        hero_mid.append(self.hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Internet")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Status")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Checking…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(36)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Network and internet settings")

        # ── Wired (Ethernet) Section ───────────────────────────────────────────
        self.eth_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.eth_section.set_visible(False)
        eth_hdr = _build_section_header("Wired (Ethernet)", "network-wired-symbolic")
        eth_hdr.set_margin_top(20)
        self.eth_section.append(eth_hdr)

        self.eth_cards_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.eth_section.append(self.eth_cards_box)

        self.eth_ports_list = Gtk.ListBox()
        self.eth_ports_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.eth_ports_list.add_css_class("boxed-list")
        self.eth_ports_list.set_visible(False)
        self.eth_section.append(self.eth_ports_list)
        main_box.append(self.eth_section)

        # ── DNS & VPN Section ──────────────────────────────────────────────────
        self.dns_vpn_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.dns_vpn_section.set_visible(False)
        dns_hdr = _build_section_header("DNS & VPN", "network-vpn-symbolic")
        dns_hdr.set_margin_top(20)
        self.dns_vpn_section.append(dns_hdr)

        grp_dns = Adw.PreferencesGroup()
        self.row_dns = Adw.ComboRow()
        self.row_dns.set_use_markup(False)
        self.row_dns.set_title("DNS Server")
        self.row_dns.set_subtitle("Applies to active connection")
        self.row_dns.set_icon_name("preferences-system-network-symbolic")
        self.row_dns.connect("notify::selected", self._on_dns_preset_selected)

        self.btn_custom_dns = Gtk.Button(label="Custom")
        self.btn_custom_dns.add_css_class("net-action-btn")
        self.btn_custom_dns.add_css_class("pill")
        self.btn_custom_dns.set_valign(Gtk.Align.CENTER)
        self.btn_custom_dns.set_tooltip_text("Enter custom IPv4 DNS servers")
        self.btn_custom_dns.connect("clicked", self._on_custom_dns_clicked)
        self.row_dns.add_suffix(self.btn_custom_dns)
        grp_dns.add(self.row_dns)
        self.dns_vpn_section.append(grp_dns)

        self.vpn_list = Gtk.ListBox()
        self.vpn_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.vpn_list.add_css_class("boxed-list")
        self.vpn_list.set_margin_top(12)
        self.vpn_list.set_visible(False)
        self.dns_vpn_section.append(self.vpn_list)
        main_box.append(self.dns_vpn_section)

        # ── Wi-Fi Section ──────────────────────────────────────────────────────
        self.wifi_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        wifi_hdr = _build_section_header("Wi-Fi", "network-wireless-symbolic")
        wifi_hdr.set_margin_top(20)
        self.wifi_section.append(wifi_hdr)

        grp_radio = Adw.PreferencesGroup()
        self.row_radio = Adw.SwitchRow()
        self.row_radio.set_title("Wi-Fi")
        self.row_radio.set_subtitle("Turn wireless networking on or off")
        self.row_radio.set_icon_name("network-wireless-symbolic")
        self.row_radio.connect("notify::active", self._on_radio_toggled)
        grp_radio.add(self.row_radio)
        self.wifi_section.append(grp_radio)

        # Off-state banner
        self.off_page = Adw.StatusPage()
        self.off_page.set_icon_name("network-wireless-offline-symbolic")
        self.off_page.set_title("Wi-Fi is Turned Off")
        self.off_page.set_description("Switch Wi-Fi on above to scan and connect to wireless networks.")
        self.off_page.set_margin_top(16)
        self.off_page.set_visible(False)
        self.wifi_section.append(self.off_page)

        # Active Wi-Fi content container (shown when Wi-Fi radio is enabled)
        self.active_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.wifi_section.append(self.active_container)
        main_box.append(self.wifi_section)

        # Active Connection Card
        self.active_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.active_card.add_css_class("audio-volume-card")
        self.active_card.set_margin_top(16)
        self.active_card.set_visible(False)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.set_valign(Gtk.Align.CENTER)

        icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        icon_box.add_css_class("audio-app-icon-box")
        icon_box.set_hexpand(False)
        icon_box.set_halign(Gtk.Align.START)
        icon_box.set_valign(Gtk.Align.CENTER)
        self.active_icon = Gtk.Image.new_from_icon_name("network-wireless-signal-excellent-symbolic")
        self.active_icon.set_pixel_size(20)
        self.active_icon.set_hexpand(True)
        self.active_icon.set_halign(Gtk.Align.CENTER)
        self.active_icon.set_valign(Gtk.Align.CENTER)
        icon_box.append(self.active_icon)
        top.append(icon_box)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info_col.set_hexpand(True)
        info_col.set_valign(Gtk.Align.CENTER)

        self.active_ssid_lbl = Gtk.Label(label="Connected")
        self.active_ssid_lbl.add_css_class("audio-device-title")
        self.active_ssid_lbl.set_halign(Gtk.Align.START)
        self.active_ssid_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_col.append(self.active_ssid_lbl)

        self.active_meta_lbl = Gtk.Label(label="")
        self.active_meta_lbl.add_css_class("audio-device-subtitle")
        self.active_meta_lbl.set_halign(Gtk.Align.START)
        self.active_meta_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_col.append(self.active_meta_lbl)
        top.append(info_col)

        self.btn_disconnect = Gtk.Button(label="Disconnect")
        self.btn_disconnect.add_css_class("pill")
        self.btn_disconnect.add_css_class("net-action-btn")
        self.btn_disconnect.set_valign(Gtk.Align.CENTER)
        self.btn_disconnect.connect("clicked", self._on_disconnect_clicked)
        top.append(self.btn_disconnect)

        self.active_card.append(top)

        self.active_details_flow = Gtk.FlowBox()
        self.active_details_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.active_details_flow.set_column_spacing(8)
        self.active_details_flow.set_row_spacing(6)
        self.active_details_flow.set_max_children_per_line(4)
        self.active_card.append(self.active_details_flow)

        self.active_container.append(self.active_card)

        # Visible Networks Header + Actions
        net_hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        net_hdr_box.set_margin_top(20)
        net_hdr_box.set_margin_bottom(10)
        net_hdr = _build_section_header("Visible Networks", "network-wireless-symbolic")
        net_hdr.set_margin_top(0)
        net_hdr.set_margin_bottom(0)
        net_hdr.set_valign(Gtk.Align.CENTER)
        net_hdr.set_hexpand(True)
        net_hdr_box.append(net_hdr)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions_box.set_valign(Gtk.Align.CENTER)

        self.scan_spinner = Gtk.Spinner()
        self.scan_spinner.set_valign(Gtk.Align.CENTER)
        self.scan_spinner.set_visible(False)
        actions_box.append(self.scan_spinner)

        self.btn_hidden = Gtk.Button()
        self.btn_hidden.add_css_class("flat")
        self.btn_hidden.set_tooltip_text("Connect to a hidden Wi-Fi network")
        hidden_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        hidden_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        hidden_box.append(Gtk.Label(label="Hidden"))
        self.btn_hidden.set_child(hidden_box)
        self.btn_hidden.connect("clicked", self._on_hidden_clicked)
        actions_box.append(self.btn_hidden)

        self.btn_scan = Gtk.Button()
        self.btn_scan.add_css_class("flat")
        self.btn_scan.set_tooltip_text("Scan for nearby Wi-Fi networks")
        scan_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        scan_box.append(Gtk.Image.new_from_icon_name("view-refresh-symbolic"))
        scan_box.append(Gtk.Label(label="Scan"))
        self.btn_scan.set_child(scan_box)
        self.btn_scan.connect("clicked", lambda _b: self.scan_async())
        actions_box.append(self.btn_scan)

        net_hdr_box.append(actions_box)
        self.active_container.append(net_hdr_box)

        grp_nets = Adw.PreferencesGroup()
        self.networks_listbox = Gtk.ListBox()
        self.networks_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.networks_listbox.add_css_class("boxed-list")
        grp_nets.add(self.networks_listbox)
        self.active_container.append(grp_nets)

        # Saved / Known Networks (Collapsed by default like GNOME)
        self.active_container.append(_build_section_header("Known Networks", "channel-secure-symbolic"))
        grp_saved = Adw.PreferencesGroup()
        self.saved_expander = Adw.ExpanderRow()
        self.saved_expander.set_title("Saved Wi-Fi Networks")
        self.saved_expander.set_subtitle("Manage auto-connect or forget previously joined networks")
        self.saved_expander.set_icon_name("channel-secure-symbolic")
        self.saved_expander.set_expanded(False)
        grp_saved.add(self.saved_expander)
        self.active_container.append(grp_saved)

        return scrolled

    # ── Async State Loading ────────────────────────────────────────────────────

    def refresh_async(self, rescan: bool = False) -> None:
        if self._refreshing:
            self._pending_refresh = True
            if rescan:
                self._pending_rescan = True
            return
        self._refreshing = True
        self._pending_refresh = False
        self._pending_rescan = False

        def worker():
            try:
                state = wifi.get_wifi_state(rescan=rescan)
            except Exception as e:
                state = {"available": False, "error": str(e)}
            GLib.idle_add(self._apply_state, state, True)

        threading.Thread(target=worker, daemon=True).start()

    def scan_async(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self.scan_spinner.set_visible(True)
        self.scan_spinner.start()
        self.btn_scan.set_sensitive(False)

        dev = self._state.get("device", "")

        def worker():
            wifi.rescan_wifi(dev)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_scan_done, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, state: dict) -> bool:
        self._scanning = False
        self.scan_spinner.stop()
        self.scan_spinner.set_visible(False)
        self.btn_scan.set_sensitive(True)
        self._apply_state(state)
        return False

    def _finish_pending_refresh(self) -> None:
        if self._pending_refresh:
            rescan = getattr(self, "_pending_rescan", False)
            self._pending_rescan = False
            self.refresh_async(rescan=rescan)

    def _apply_state(self, state: dict, from_refresh: bool = False) -> bool:
        if from_refresh:
            self._refreshing = False
        self._state = state

        if not state.get("available"):
            self.status_page.set_icon_name("network-error-symbolic")
            self.status_page.set_title("NetworkManager Unavailable")
            self.status_page.set_description(
                state.get("error") or "Start NetworkManager to manage Ethernet, Wi-Fi, DNS, and VPN."
            )
            self.btn_install_nm.set_visible(True)
            self.stack.set_visible_child_name("unavailable")
            self._finish_pending_refresh()
            return False

        if getattr(self.app, "wifi_monitor", None):
            self.app.wifi_monitor.start()

        eth_devices = state.get("ethernet_devices", [])
        has_wifi = bool(state.get("has_device"))
        if not has_wifi and not eth_devices:
            self.status_page.set_icon_name("network-error-symbolic")
            self.status_page.set_title("No Network Adapters Found")
            self.status_page.set_description("No Ethernet or Wi-Fi hardware was detected on this machine.")
            self.btn_install_nm.set_visible(False)
            self.stack.set_visible_child_name("unavailable")
            self._finish_pending_refresh()
            return False

        self.stack.set_visible_child_name("ready")
        radio_on = bool(state.get("radio_enabled", False))
        connected_ssid = state.get("connected_ssid", "")
        device = state.get("device", "")
        active_eth = next((e for e in eth_devices if e["connected"]), None)

        self._updating = True
        try:
            # Hero banner status
            self.status_pill.remove_css_class("off")
            if active_eth:
                self.status_pill.set_text("● Connected")
                self.hero_icon.set_from_icon_name("network-wired-symbolic")
                speed_txt = f" • {active_eth['speed']}" if active_eth.get("speed") else ""
                label = active_eth.get("connection") or active_eth["device"]
                self.hero_badge.set_text(f"{label}{speed_txt}")
            elif has_wifi and radio_on and connected_ssid:
                self.status_pill.set_text("● Connected")
                self.hero_icon.set_from_icon_name("network-wireless-symbolic")
                self.hero_badge.set_text(connected_ssid)
            elif has_wifi and not radio_on and not eth_devices:
                self.status_pill.set_text("● Off")
                self.status_pill.add_css_class("off")
                self.hero_icon.set_from_icon_name("network-wireless-offline-symbolic")
                self.hero_badge.set_text("Wi-Fi Disabled")
            else:
                self.status_pill.set_text("● Offline")
                self.status_pill.add_css_class("off")
                self.hero_icon.set_from_icon_name("preferences-system-network-symbolic")
                self.hero_badge.set_text("Not Connected")

            # Wired (Ethernet)
            self._render_ethernet(eth_devices)

            # DNS & VPN
            self._render_dns_and_vpn(state)

            # Wi-Fi section
            self.wifi_section.set_visible(has_wifi)
            if has_wifi:
                self.row_radio.set_active(radio_on)
                self.row_radio.set_subtitle(f"Interface: {device}" if device else "Wireless networking")
                self.off_page.set_visible(not radio_on)
                self.active_container.set_visible(radio_on)

                if radio_on:
                    self._render_active_card(state)
                    self._render_networks(state)
                    self._render_saved_profiles(state)
        finally:
            self._updating = False

        self._finish_pending_refresh()
        return False

    def _render_ethernet(self, eth_devices: list[dict]) -> None:
        while child := self.eth_cards_box.get_first_child():
            self.eth_cards_box.remove(child)
        while child := self.eth_ports_list.get_first_child():
            self.eth_ports_list.remove(child)

        if not eth_devices:
            self.eth_section.set_visible(False)
            return

        self.eth_section.set_visible(True)
        connected_list = [e for e in eth_devices if e["connected"]]
        other_list = [e for e in eth_devices if not e["connected"]]

        for eth in connected_list:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            card.add_css_class("audio-volume-card")

            top = Gtk.CenterBox()
            top.set_valign(Gtk.Align.CENTER)

            icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            icon_box.add_css_class("audio-app-icon-box")
            icon_box.set_hexpand(False)
            icon_box.set_halign(Gtk.Align.START)
            icon_box.set_valign(Gtk.Align.CENTER)
            ic = Gtk.Image.new_from_icon_name("network-wired-symbolic")
            ic.set_pixel_size(20)
            ic.set_hexpand(True)
            ic.set_halign(Gtk.Align.CENTER)
            ic.set_valign(Gtk.Align.CENTER)
            icon_box.append(ic)
            top.set_start_widget(icon_box)

            info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            info_col.set_halign(Gtk.Align.CENTER)
            info_col.set_valign(Gtk.Align.CENTER)

            title = Gtk.Label(label=eth["connection"] or eth["device"])
            title.add_css_class("audio-device-title")
            title.set_halign(Gtk.Align.CENTER)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            info_col.append(title)

            meta = f"Interface {eth['device']}"
            if eth.get("speed"):
                meta += f" • {eth['speed']}"
            sub = Gtk.Label(label=meta)
            sub.add_css_class("audio-device-subtitle")
            sub.set_halign(Gtk.Align.CENTER)
            info_col.append(sub)
            top.set_center_widget(info_col)

            end_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            end_box.set_valign(Gtk.Align.CENTER)

            badge = Gtk.Label(label="Connected")
            badge.add_css_class("connected-pill")
            badge.set_valign(Gtk.Align.CENTER)
            end_box.append(badge)

            dev = eth["device"]
            if dev in self._busy_eth:
                sp = Gtk.Spinner()
                sp.start()
                sp.set_valign(Gtk.Align.CENTER)
                end_box.append(sp)
            else:
                btn_disc = Gtk.Button(label="Disconnect")
                btn_disc.add_css_class("pill")
                btn_disc.add_css_class("net-action-btn")
                btn_disc.set_valign(Gtk.Align.CENTER)
                btn_disc.connect("clicked", lambda _b, d=dev: self._on_eth_disconnect(d))
                end_box.append(btn_disc)

            top.set_end_widget(end_box)
            card.append(top)

            details = eth.get("details", {})
            flow = Gtk.FlowBox()
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_column_spacing(8)
            flow.set_row_spacing(6)
            flow.set_max_children_per_line(4)
            for label, val in (
                ("IP", details.get("ip4")),
                ("Gateway", details.get("gateway")),
                ("DNS", details.get("dns")),
                ("MAC", details.get("mac")),
            ):
                if not val:
                    continue
                flow.append(self._make_secret_chip(f"eth:{dev}:{label}", label, val))
            card.append(flow)
            self.eth_cards_box.append(card)

        self.eth_ports_list.set_visible(bool(other_list))
        for eth in other_list:
            dev = eth["device"]
            st = eth["state"]
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(f"Ethernet ({dev})")
            row.set_icon_name("network-wired-symbolic")
            if st == "unavailable":
                row.set_subtitle("Cable unplugged")
                chip = Gtk.Label(label="Unplugged")
                chip.add_css_class("service-pill-inactive")
                chip.set_valign(Gtk.Align.CENTER)
                row.add_suffix(chip)
            else:
                row.set_subtitle(st.capitalize())
                if dev in self._busy_eth:
                    sp = Gtk.Spinner()
                    sp.start()
                    sp.set_valign(Gtk.Align.CENTER)
                    row.add_suffix(sp)
                else:
                    btn = Gtk.Button(label="Connect")
                    btn.add_css_class("pill")
                    btn.add_css_class("net-action-btn")
                    btn.set_valign(Gtk.Align.CENTER)
                    btn.connect("clicked", lambda _b, d=dev: self._on_eth_connect(d))
                    row.add_suffix(btn)
            self.eth_ports_list.append(row)

    def _render_dns_and_vpn(self, state: dict) -> None:
        primary = state.get("primary_connection") or {}
        dns_cfg = state.get("dns_config") or {}
        vpns = state.get("vpn_connections", [])
        ts = state.get("tailscale") or {}

        has_primary = bool(primary.get("uuid"))
        has_vpns = bool(vpns) or bool(ts.get("installed"))
        self.dns_vpn_section.set_visible(has_primary or has_vpns)

        self.row_dns.set_visible(has_primary)
        if has_primary:
            cname = primary.get("name", "")
            ctype = primary.get("type", "")
            servers = dns_cfg.get("servers", "")
            preset = dns_cfg.get("preset", "auto")

            if servers:
                self.row_dns.set_subtitle(f"{cname} ({ctype}) • {servers}")
            else:
                self.row_dns.set_subtitle(f"{cname} ({ctype}) • Using router / ISP DHCP DNS")

            keys = [k for k, _l, _ips in wifi.DNS_PRESETS]
            labels = [lbl for _k, lbl, _ips in wifi.DNS_PRESETS]
            if preset == "custom" and servers:
                keys.append("custom")
                labels.append(f"Custom ({servers})")

            prev_updating = self._updating
            self._updating = True
            try:
                if labels != self._dns_combo_labels:
                    self._dns_combo_labels = list(labels)
                    self._dns_keys = list(keys)
                    self.row_dns.set_model(Gtk.StringList.new(labels))
                else:
                    self._dns_keys = list(keys)

                idx = keys.index(preset) if preset in keys else 0
                if self.row_dns.get_selected() != idx:
                    self.row_dns.set_selected(idx)
            finally:
                self._updating = prev_updating

        while child := self.vpn_list.get_first_child():
            self.vpn_list.remove(child)

        self.vpn_list.set_visible(has_vpns)
        if ts.get("installed"):
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title("Tailscale")
            row.set_subtitle(f"Mesh VPN ({ts.get('state', 'Stopped')})")
            row.set_icon_name("network-vpn-symbolic")

            if ts.get("ip"):
                ts_chip = self._make_secret_chip("tailscale:IP", "IP", ts["ip"])
                ts_chip.set_valign(Gtk.Align.CENTER)
                row.add_suffix(ts_chip)

            if "tailscale" in self._busy_vpns:
                sp = Gtk.Spinner()
                sp.start()
                sp.set_valign(Gtk.Align.CENTER)
                row.add_suffix(sp)
            else:
                sw = Gtk.Switch()
                sw.set_active(bool(ts.get("running")))
                sw.set_valign(Gtk.Align.CENTER)
                sw.connect("state-set", self._on_tailscale_toggled)
                row.add_suffix(sw)
            self.vpn_list.append(row)

        for vpn in vpns:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(vpn["name"])
            row.set_subtitle(f"{vpn['type']} • {'Connected' if vpn['active'] else 'Disconnected'}")
            row.set_icon_name("network-vpn-symbolic")

            uuid = vpn["uuid"]
            if uuid in self._busy_vpns:
                sp = Gtk.Spinner()
                sp.start()
                sp.set_valign(Gtk.Align.CENTER)
                row.add_suffix(sp)
            else:
                sw = Gtk.Switch()
                sw.set_active(bool(vpn["active"]))
                sw.set_valign(Gtk.Align.CENTER)
                sw.connect("state-set", self._on_vpn_toggled, vpn)
                row.add_suffix(sw)
            self.vpn_list.append(row)

    def _render_active_card(self, state: dict) -> None:
        ssid = state.get("connected_ssid", "")
        if not ssid:
            self.active_card.set_visible(False)
            return

        details = state.get("active_details", {})
        active_net = next((n for n in state.get("networks", []) if n["in_use"]), None)
        if active_net:
            self.active_icon.set_from_icon_name(active_net["icon"])
        else:
            self.active_icon.set_from_icon_name("network-wireless-symbolic")

        self.active_ssid_lbl.set_text(ssid)

        meta_parts = []
        if details.get("band"):
            meta_parts.append(details["band"])
        if details.get("security"):
            meta_parts.append(details["security"])
        if details.get("signal"):
            meta_parts.append(f"Signal {details['signal']}")
        self.active_meta_lbl.set_text(" • ".join(meta_parts) if meta_parts else "Connected")

        while True:
            child = self.active_details_flow.get_first_child()
            if not child:
                break
            self.active_details_flow.remove(child)

        chips = [
            ("IP", details.get("ip4")),
            ("Gateway", details.get("gateway")),
            ("DNS", details.get("dns")),
            ("MAC", details.get("mac")),
        ]
        for label, val in chips:
            if not val:
                continue
            self.active_details_flow.append(self._make_secret_chip(f"wifi:{label}", label, val))

        self.active_card.set_visible(True)

    def _make_secret_chip(self, chip_key: str, label: str, value: str) -> Gtk.Box:
        """Build a privacy-masked chip that reveals and lets the user copy sensitive network info on click."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        revealed = chip_key in self._revealed_chips

        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("info-chip-btn")
        if revealed:
            btn.add_css_class("revealed")

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon = Gtk.Image.new_from_icon_name(
            "view-conceal-symbolic" if revealed else "view-reveal-symbolic"
        )
        icon.set_pixel_size(14)
        lbl = Gtk.Label(label=f"{label}: {value}" if revealed else f"{label}: ••••••••")
        inner.append(icon)
        inner.append(lbl)
        btn.set_child(inner)
        btn.set_tooltip_text(f"Click to hide {label}" if revealed else f"Click to reveal {label}")
        box.append(btn)

        btn_copy = Gtk.Button(icon_name="edit-copy-symbolic")
        btn_copy.add_css_class("flat")
        btn_copy.add_css_class("info-chip-copy")
        btn_copy.set_tooltip_text(f"Copy {label}")
        btn_copy.set_visible(revealed)
        box.append(btn_copy)

        def on_toggle(_b):
            if chip_key in self._revealed_chips:
                self._revealed_chips.discard(chip_key)
                is_open = False
            else:
                self._revealed_chips.add(chip_key)
                is_open = True

            if is_open:
                btn.add_css_class("revealed")
                icon.set_from_icon_name("view-conceal-symbolic")
                lbl.set_label(f"{label}: {value}")
                btn.set_tooltip_text(f"Click to hide {label}")
            else:
                btn.remove_css_class("revealed")
                icon.set_from_icon_name("view-reveal-symbolic")
                lbl.set_label(f"{label}: ••••••••")
                btn.set_tooltip_text(f"Click to reveal {label}")
            btn_copy.set_visible(is_open)

        def on_copy(_b):
            display = Gdk.Display.get_default()
            if display:
                display.get_clipboard().set(GObject.Value(str, value))
                self.app._show_toast(f"Copied {label} to clipboard")

        btn.connect("clicked", on_toggle)
        btn_copy.connect("clicked", on_copy)
        return box

    def _render_networks(self, state: dict) -> None:
        while True:
            child = self.networks_listbox.get_first_child()
            if not child:
                break
            self.networks_listbox.remove(child)

        networks = state.get("networks", [])
        if not networks:
            empty = Adw.ActionRow()
            empty.set_title("No Wi-Fi networks found")
            empty.set_subtitle("Click Scan above to search for nearby networks")
            empty.set_icon_name("network-wireless-offline-symbolic")
            empty.set_sensitive(False)
            self.networks_listbox.append(empty)
            return

        for net in networks:
            ssid = net["ssid"]
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(ssid)
            row.set_icon_name(net["icon"])
            row.set_activatable(not net["in_use"])

            sub_parts = []
            if net["in_use"]:
                sub_parts.append("Connected")
            elif net["saved"]:
                sub_parts.append("Saved")
            if net["band"]:
                sub_parts.append(net["band"])
            sub_parts.append(net["security"] if net["secured"] else "Open")
            sub_parts.append(f"{net['signal']}%")
            row.set_subtitle(" • ".join(sub_parts))

            if net["secured"]:
                lock_icon = Gtk.Image.new_from_icon_name("channel-secure-symbolic")
                lock_icon.add_css_class("dimmed")
                lock_icon.set_valign(Gtk.Align.CENTER)
                lock_icon.set_tooltip_text(net["security"])
                row.add_suffix(lock_icon)

            if ssid in self._busy_ssids:
                sp = Gtk.Spinner()
                sp.start()
                sp.set_valign(Gtk.Align.CENTER)
                row.add_suffix(sp)
            elif net["in_use"]:
                badge = Gtk.Label(label="Connected")
                badge.add_css_class("connected-pill")
                badge.set_valign(Gtk.Align.CENTER)
                row.add_suffix(badge)
            else:
                btn_conn = Gtk.Button(label="Connect")
                btn_conn.add_css_class("pill")
                btn_conn.add_css_class("net-action-btn")
                btn_conn.set_valign(Gtk.Align.CENTER)
                btn_conn.connect("clicked", lambda _b, n=net: self._handle_network_click(n))
                row.add_suffix(btn_conn)
                row.connect("activated", lambda _r, n=net: self._handle_network_click(n))

            self.networks_listbox.append(row)

    def _render_saved_profiles(self, state: dict) -> None:
        for old_row in self._saved_rows:
            self.saved_expander.remove(old_row)
        self._saved_rows.clear()

        profiles = state.get("saved_profiles", [])
        if not profiles:
            empty = Adw.ActionRow()
            empty.set_title("No saved Wi-Fi networks")
            empty.set_sensitive(False)
            self.saved_expander.add_row(empty)
            self._saved_rows.append(empty)
            return

        for prof in profiles:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(prof["name"])
            if prof["active"]:
                sub = "Active • Auto-connect" if prof["autoconnect"] else "Active • Manual connect"
            else:
                sub = "Auto-connect enabled" if prof["autoconnect"] else "Manual connect"
            row.set_subtitle(sub)
            row.set_icon_name("network-wireless-symbolic")

            sw_auto = Gtk.Switch()
            sw_auto.set_active(prof["autoconnect"])
            sw_auto.set_valign(Gtk.Align.CENTER)
            sw_auto.set_sensitive(prof["uuid"] not in self._busy_autoconnect)
            sw_auto.set_tooltip_text("Connect automatically")
            sw_auto.connect("state-set", self._on_autoconnect_toggled, prof)
            row.add_suffix(sw_auto)

            btn_forget = Gtk.Button(icon_name="user-trash-symbolic")
            btn_forget.add_css_class("flat")
            btn_forget.add_css_class("destructive-action")
            btn_forget.set_valign(Gtk.Align.CENTER)
            btn_forget.set_tooltip_text(f"Forget '{prof['name']}'")
            btn_forget.connect("clicked", lambda _b, p=prof: self._confirm_forget(p))
            row.add_suffix(btn_forget)

            self.saved_expander.add_row(row)
            self._saved_rows.append(row)

    # ── User Actions ───────────────────────────────────────────────────────────

    def _on_radio_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        enabled = switch_row.get_active()
        switch_row.set_sensitive(False)

        def worker():
            ok, err = wifi.set_wifi_enabled(enabled)
            state = wifi.get_wifi_state(rescan=enabled)
            GLib.idle_add(self._on_radio_done, ok, err, enabled, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_radio_done(self, ok: bool, err: str, enabled: bool, state: dict) -> bool:
        self.row_radio.set_sensitive(True)
        if not ok:
            self.app._show_toast(f"Wi-Fi toggle failed: {err}")
        else:
            self.app._show_toast("Wi-Fi enabled" if enabled else "Wi-Fi disabled")
        self._apply_state(state)
        return False

    def _on_disconnect_clicked(self, _btn) -> None:
        device = self._state.get("device", "")
        if not device:
            return
        self.btn_disconnect.set_sensitive(False)

        def worker():
            ok, err = wifi.disconnect_wifi(device)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_disconnect_done, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_disconnect_done(self, ok: bool, err: str, state: dict) -> bool:
        self.btn_disconnect.set_sensitive(True)
        if not ok:
            self.app._show_toast(f"Disconnect failed: {err}")
        else:
            self.app._show_toast("Disconnected from Wi-Fi")
        self._apply_state(state)
        return False

    def _handle_network_click(self, net: dict) -> None:
        ssid = net["ssid"]
        if ssid in self._busy_ssids:
            return
        if net["saved"] or not net["secured"]:
            self._connect_async(
                ssid,
                password=None,
                saved_name=net["profile_name"],
                saved_uuid=net.get("profile_uuid", ""),
            )
        else:
            self._prompt_password(net)

    def _prompt_password(self, net: dict) -> None:
        ssid = net["ssid"]
        dialog = Adw.AlertDialog.new(
            f"Connect to {ssid}",
            f"Enter the password for this {net['security'] or 'secured'} network.",
        )

        pw_entry = Gtk.PasswordEntry()
        pw_entry.set_show_peek_icon(True)
        pw_entry.set_placeholder_text("Wi-Fi password")
        dialog.set_extra_child(pw_entry)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect")
        dialog.set_default_response("connect")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("connect", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def on_activate(_entry):
            pw = pw_entry.get_text()
            if pw and not submitted["done"]:
                submitted["done"] = True
                dialog.close()
                self._connect_async(ssid, password=pw)

        pw_entry.connect("activate", on_activate)

        def on_response(_d, response):
            if response == "connect" and not submitted["done"]:
                pw = pw_entry.get_text()
                if not pw:
                    self.app._show_toast("Password cannot be empty")
                    return
                submitted["done"] = True
                self._connect_async(ssid, password=pw)

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_hidden_clicked(self, _btn) -> None:
        dialog = Adw.AlertDialog.new(
            "Connect to Hidden Network",
            "Enter the exact network name (SSID) and password if secured.",
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        ssid_entry = Gtk.Entry()
        ssid_entry.set_placeholder_text("Network Name (SSID)")
        box.append(ssid_entry)

        pw_entry = Gtk.PasswordEntry()
        pw_entry.set_show_peek_icon(True)
        pw_entry.set_placeholder_text("Password (leave blank if open)")
        box.append(pw_entry)

        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect")
        dialog.set_default_response("connect")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("connect", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"]:
                return
            ssid = ssid_entry.get_text().strip()
            pw = pw_entry.get_text() or None
            if not ssid:
                self.app._show_toast("Please enter a network name")
                return
            submitted["done"] = True
            self._connect_async(ssid, password=pw, hidden=True)

        def on_enter(_e):
            if not submitted["done"]:
                submit()
                if submitted["done"]:
                    dialog.close()

        ssid_entry.connect("activate", on_enter)
        pw_entry.connect("activate", on_enter)

        def on_response(_d, response):
            if response == "connect":
                submit()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _connect_async(
        self,
        ssid: str,
        password: str | None = None,
        saved_name: str = "",
        saved_uuid: str = "",
        hidden: bool = False,
    ) -> None:
        self._busy_ssids.add(ssid)
        self._render_networks(self._state)
        self.app._show_toast(f"Connecting to {ssid}…")
        device = self._state.get("device", "")

        def worker():
            ok, err = wifi.connect_network(
                ssid=ssid,
                password=password,
                saved_name=saved_name,
                saved_uuid=saved_uuid,
                hidden=hidden,
                device=device,
            )
            state = wifi.get_wifi_state(rescan=False)
            used_saved = bool((saved_uuid or saved_name) and password is None and not hidden)
            GLib.idle_add(self._on_connect_done, ssid, ok, err, state, used_saved)

        threading.Thread(target=worker, daemon=True).start()

    def _on_connect_done(
        self, ssid: str, ok: bool, err: str, state: dict, used_saved: bool = False
    ) -> bool:
        self._busy_ssids.discard(ssid)
        if ok:
            self.app._show_toast(f"Connected to {ssid}")
            self._apply_state(state)
            return False

        self._apply_state(state)
        low_err = (err or "").lower()
        auth_failed = any(
            tok in low_err
            for tok in ("secrets", "password", "authentication", "psk", "802-11-wireless-security", "no secrets")
        )
        if used_saved and auth_failed:
            net = next((n for n in state.get("networks", []) if n.get("ssid") == ssid), None)
            if net and net.get("secured"):
                self.app._show_toast(f"Password rejected for {ssid}. Enter a new password.")
                self._prompt_password(net)
                return False

        short_err = err.splitlines()[-1] if err else "Authentication or connection failed"
        self.app._show_toast(f"Could not connect: {short_err}")
        return False

    def _on_autoconnect_toggled(self, switch: Gtk.Switch, enabled: bool, prof: dict) -> bool:
        if self._updating:
            return False
        uuid = prof["uuid"]
        if uuid in self._busy_autoconnect:
            return True
        self._busy_autoconnect.add(uuid)
        switch.set_sensitive(False)

        def worker():
            ok, err = wifi.set_autoconnect(uuid, enabled)
            GLib.idle_add(self._on_autoconnect_done, uuid, ok, err)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_autoconnect_done(self, uuid: str, ok: bool, err: str) -> bool:
        self._busy_autoconnect.discard(uuid)
        if not ok:
            self.app._show_toast(f"Failed to update auto-connect: {err}")
        self.refresh_async(rescan=False)
        return False

    def _confirm_forget(self, prof: dict) -> None:
        dialog = Adw.AlertDialog.new(
            f"Forget {prof['name']}?",
            "Saved password and auto-connect settings for this Wi-Fi network will be removed.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("forget", "Forget")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("forget", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "forget":
                def worker():
                    ok, err = wifi.forget_network(prof["uuid"])
                    state = wifi.get_wifi_state(rescan=False)
                    GLib.idle_add(self._on_forget_done, prof["name"], ok, err, state)
                threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_forget_done(self, name: str, ok: bool, err: str, state: dict) -> bool:
        if ok:
            self.app._show_toast(f"Forgot {name}")
        else:
            self.app._show_toast(f"Could not forget {name}: {err}")
        self._apply_state(state)
        return False

    # ── Ethernet, DNS & VPN Handlers ───────────────────────────────────────────

    def _on_eth_connect(self, device: str) -> None:
        if device in self._busy_eth:
            return
        self._busy_eth.add(device)
        self._render_ethernet(self._state.get("ethernet_devices", []))

        def worker():
            ok, err = wifi.connect_ethernet(device)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_eth_done, device, "Connected", ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_eth_disconnect(self, device: str) -> None:
        if device in self._busy_eth:
            return
        self._busy_eth.add(device)
        self._render_ethernet(self._state.get("ethernet_devices", []))

        def worker():
            ok, err = wifi.disconnect_device(device)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_eth_done, device, "Disconnected", ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_eth_done(self, device: str, verb: str, ok: bool, err: str, state: dict) -> bool:
        self._busy_eth.discard(device)
        self.app._show_toast(f"{verb} {device}" if ok else f"Ethernet error: {err}")
        self._apply_state(state)
        return False

    def _on_dns_preset_selected(self, combo_row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = combo_row.get_selected()
        if idx < 0 or idx >= len(self._dns_keys):
            return
        key = self._dns_keys[idx]
        if key == "custom":
            return
        servers = next((ips for k, _lbl, ips in wifi.DNS_PRESETS if k == key), "")
        primary = self._state.get("primary_connection") or {}
        uuid = primary.get("uuid", "")
        if not uuid:
            return
        # Defer network call cleanly past popover teardown
        GLib.idle_add(self._apply_dns_async, uuid, servers, key)

    def _on_custom_dns_clicked(self, _btn) -> None:
        primary = self._state.get("primary_connection") or {}
        uuid = primary.get("uuid", "")
        if not uuid:
            return
        current = (self._state.get("dns_config") or {}).get("servers", "")

        dialog = Adw.AlertDialog.new(
            "Custom DNS Servers",
            "Enter one or two IPv4 DNS addresses separated by spaces (leave blank to reset to Automatic DHCP).",
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("e.g. 1.1.1.1 9.9.9.9")
        entry.set_text(current)
        dialog.set_extra_child(entry)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("apply", "Apply DNS")
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"]:
                return
            raw = entry.get_text().strip()
            ok_v, err_or_clean = wifi.validate_dns_servers(raw)
            if not ok_v:
                self.app._show_toast(err_or_clean)
                return
            submitted["done"] = True
            self._apply_dns_async(uuid, err_or_clean, "custom" if err_or_clean else "auto")

        def on_enter(_e):
            if not submitted["done"]:
                submit()
                if submitted["done"]:
                    dialog.close()

        entry.connect("activate", on_enter)

        def on_response(_d, response):
            if response == "apply":
                submit()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _apply_dns_async(self, uuid: str, servers: str, label: str) -> bool:
        if self._busy_dns:
            return False
        self._busy_dns = True
        self.row_dns.set_sensitive(False)
        self.btn_custom_dns.set_sensitive(False)
        self.app._show_toast("Applying DNS settings…")

        def worker():
            ok, err = wifi.set_connection_dns(uuid, servers)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_dns_done, ok, err, label, state)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _on_dns_done(self, ok: bool, err: str, label: str, state: dict) -> bool:
        self._busy_dns = False
        self.row_dns.set_sensitive(True)
        self.btn_custom_dns.set_sensitive(True)
        if ok:
            self.app._show_toast("DNS reset to Automatic (DHCP)" if label == "auto" else "DNS updated")
        else:
            self.app._show_toast(f"DNS update failed: {err}")
        self._apply_state(state)
        return False

    def _render_dns_and_vpn_deferred(self) -> bool:
        self._render_dns_and_vpn(self._state)
        return False

    def _on_vpn_toggled(self, _switch: Gtk.Switch, active: bool, vpn: dict) -> bool:
        if self._updating:
            return False
        uuid = vpn["uuid"]
        if uuid in self._busy_vpns:
            return True
        self._busy_vpns.add(uuid)
        GLib.idle_add(self._render_dns_and_vpn_deferred)

        def worker():
            ok, err = wifi.set_vpn_active(uuid, active)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_vpn_done, uuid, vpn["name"], active, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_vpn_done(self, uuid: str, name: str, active: bool, ok: bool, err: str, state: dict) -> bool:
        self._busy_vpns.discard(uuid)
        if ok:
            self.app._show_toast(f"Connected {name}" if active else f"Disconnected {name}")
        else:
            self.app._show_toast(f"VPN error: {err}")
        self._apply_state(state)
        return False

    def _on_tailscale_toggled(self, _switch: Gtk.Switch, active: bool) -> bool:
        if self._updating:
            return False
        if "tailscale" in self._busy_vpns:
            return True
        self._busy_vpns.add("tailscale")
        GLib.idle_add(self._render_dns_and_vpn_deferred)

        def worker():
            ok, err = wifi.set_tailscale_active(active)
            state = wifi.get_wifi_state(rescan=False)
            GLib.idle_add(self._on_vpn_done, "tailscale", "Tailscale", active, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()
        return True
