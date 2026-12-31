"""GNOME-simple Bluetooth settings page styled for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import bluetooth
import pkg_install
from widgets import _build_section_header, append_de_notice_if_needed


class BluetoothPageController:
    """Manages state, live BlueZ D-Bus sync, discovery, and pairing dialogs for the Bluetooth tab."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._updating = False
        self._refreshing = False
        self._pending_refresh = False
        self._is_visible_tab = False
        self._busy_paths: set[str] = set()
        self._show_unnamed = False
        self._active_pairing_dialog: Adw.AlertDialog | None = None

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("bluetooth")
        scrolled.get_title = lambda: "Bluetooth"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable / No hardware fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("bluetooth-disabled-symbolic")
        self.status_page.set_title("Bluetooth Unavailable")
        self.status_page.set_description("Enable bluetooth.service or connect a Bluetooth adapter.")

        bt_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bt_actions.set_halign(Gtk.Align.CENTER)

        self.btn_install_bt = pkg_install.make_install_button(
            self.app,
            "Install & Enable BlueZ",
            ["bluez"],
            enable_service="bluetooth",
            suggested=True,
        )
        bt_actions.append(self.btn_install_bt)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.add_css_class("net-action-btn")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async())
        bt_actions.append(btn_retry)

        self.status_page.set_child(bt_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Bluetooth Controls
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
        self.status_pill = Gtk.Label(label="● Bluetooth")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        self.hero_icon = Gtk.Image.new_from_icon_name("bluetooth-active-symbolic")
        self.hero_icon.set_pixel_size(48)
        self.hero_icon.add_css_class("hero-icon")
        hero_mid.append(self.hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Bluetooth")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Adapter")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Checking…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(32)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Bluetooth settings")

        # Adapter Power & Discoverable Switches
        grp_adapter = Adw.PreferencesGroup()

        self.row_power = Adw.SwitchRow()
        self.row_power.set_use_markup(False)
        self.row_power.set_title("Bluetooth")
        self.row_power.set_subtitle("Turn Bluetooth radio on or off")
        self.row_power.set_icon_name("bluetooth-symbolic")
        self.row_power.connect("notify::active", self._on_power_toggled)
        grp_adapter.add(self.row_power)

        self.row_discoverable = Adw.SwitchRow()
        self.row_discoverable.set_title("Visible to Nearby Devices")
        self.row_discoverable.set_subtitle("Allow other devices to find this computer")
        self.row_discoverable.set_icon_name("bluetooth-active-symbolic")
        self.row_discoverable.connect("notify::active", self._on_discoverable_toggled)
        grp_adapter.add(self.row_discoverable)

        main_box.append(grp_adapter)

        # Off-state banner
        self.off_page = Adw.StatusPage()
        self.off_page.set_icon_name("bluetooth-disabled-symbolic")
        self.off_page.set_title("Bluetooth is Turned Off")
        self.off_page.set_description("Switch Bluetooth on above to connect headphones, keyboards, or controllers.")
        self.off_page.set_margin_top(24)
        self.off_page.set_visible(False)
        main_box.append(self.off_page)

        # Active content container (shown when powered on)
        self.active_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main_box.append(self.active_container)

        # My Devices (Paired / Connected)
        my_hdr = _build_section_header("My Devices", "audio-headphones-symbolic")
        my_hdr.set_margin_top(20)
        self.active_container.append(my_hdr)
        grp_paired = Adw.PreferencesGroup()
        self.paired_listbox = Gtk.ListBox()
        self.paired_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.paired_listbox.add_css_class("boxed-list")
        grp_paired.add(self.paired_listbox)
        self.active_container.append(grp_paired)

        # Nearby Devices (Discovery)
        nearby_hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        nearby_hdr_box.set_margin_top(20)
        nearby_hdr_box.set_margin_bottom(10)
        nearby_hdr = _build_section_header("Nearby Devices", "system-search-symbolic")
        nearby_hdr.set_margin_top(0)
        nearby_hdr.set_margin_bottom(0)
        nearby_hdr.set_valign(Gtk.Align.CENTER)
        nearby_hdr.set_hexpand(True)
        nearby_hdr_box.append(nearby_hdr)

        scan_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        scan_actions.set_valign(Gtk.Align.CENTER)

        self.scan_spinner = Gtk.Spinner()
        self.scan_spinner.set_valign(Gtk.Align.CENTER)
        self.scan_spinner.set_visible(False)
        scan_actions.append(self.scan_spinner)

        self.btn_scan = Gtk.Button()
        self.btn_scan.add_css_class("flat")
        self.btn_scan.set_tooltip_text("Scan for nearby Bluetooth devices")
        self.scan_btn_icon = Gtk.Image.new_from_icon_name("system-search-symbolic")
        self.scan_btn_label = Gtk.Label(label="Scan")
        scan_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        scan_btn_box.append(self.scan_btn_icon)
        scan_btn_box.append(self.scan_btn_label)
        self.btn_scan.set_child(scan_btn_box)
        self.btn_scan.connect("clicked", self._on_scan_toggle_clicked)
        scan_actions.append(self.btn_scan)

        nearby_hdr_box.append(scan_actions)
        self.active_container.append(nearby_hdr_box)

        grp_nearby = Adw.PreferencesGroup()
        self.nearby_listbox = Gtk.ListBox()
        self.nearby_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.nearby_listbox.add_css_class("boxed-list")
        grp_nearby.add(self.nearby_listbox)
        self.active_container.append(grp_nearby)

        return scrolled

    # ── Tab Lifecycle (Auto Discovery like GNOME Settings) ─────────────────────

    def on_tab_entered(self) -> None:
        self._is_visible_tab = True
        self.refresh_async(auto_discover=True)

    def on_tab_left(self) -> None:
        self._is_visible_tab = False
        adapter = self._state.get("adapter")
        path = getattr(self, "_discovering_path", "") or (
            adapter["path"] if (adapter and adapter.get("discovering")) else ""
        )
        if path:
            self._discovering_path = ""
            threading.Thread(target=bluetooth.stop_discovery, args=(path,), daemon=True).start()

    def cleanup(self) -> None:
        self._is_visible_tab = False
        adapter = self._state.get("adapter")
        path = getattr(self, "_discovering_path", "") or (
            adapter["path"] if (adapter and adapter.get("discovering")) else ""
        )
        if path:
            self._discovering_path = ""
            try:
                bluetooth.stop_discovery(path)
            except Exception:
                pass

    # ── Async State Loading ────────────────────────────────────────────────────

    def refresh_async(self, auto_discover: bool = False) -> None:
        if self._refreshing:
            self._pending_refresh = True
            if auto_discover:
                self._pending_auto_discover = True
            return
        self._refreshing = True
        self._pending_refresh = False
        self._pending_auto_discover = False

        def worker():
            try:
                state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
                if auto_discover and self._is_visible_tab and state.get("available"):
                    adapter = state.get("adapter")
                    if adapter and adapter.get("powered") and not adapter.get("discovering"):
                        self._discovering_path = adapter["path"]
                        bluetooth.start_discovery(adapter["path"])
                        if not self._is_visible_tab:
                            self._discovering_path = ""
                            bluetooth.stop_discovery(adapter["path"])
                        state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            except Exception as e:
                state = {"available": False, "error": str(e)}
            GLib.idle_add(self._apply_state, state, True)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_pending_refresh(self) -> None:
        if self._pending_refresh:
            auto = getattr(self, "_pending_auto_discover", False)
            self._pending_auto_discover = False
            self.refresh_async(auto_discover=auto)

    def _apply_state(self, state: dict, from_refresh: bool = False) -> bool:
        if from_refresh:
            self._refreshing = False
        self._state = state

        if not state.get("available"):
            self.status_page.set_icon_name("bluetooth-disabled-symbolic")
            self.status_page.set_title("Bluetooth Service Unavailable")
            self.status_page.set_description(
                state.get("error") or "Enable bluetooth.service to use Bluetooth."
            )
            self.btn_install_bt.set_visible(True)
            self.stack.set_visible_child_name("unavailable")
            self._finish_pending_refresh()
            return False

        if getattr(self.app, "bluetooth_monitor", None):
            self.app.bluetooth_monitor.ensure_agent_registered()

        adapter = state.get("adapter")
        if not adapter:
            self.status_page.set_icon_name("bluetooth-disabled-symbolic")
            self.status_page.set_title("No Bluetooth Adapter Found")
            self.status_page.set_description("Plug in a Bluetooth dongle or check your hardware.")
            self.btn_install_bt.set_visible(False)
            self.stack.set_visible_child_name("unavailable")
            self._finish_pending_refresh()
            return False

        if not self._is_visible_tab and adapter.get("discovering"):
            self._discovering_path = ""
            threading.Thread(target=bluetooth.stop_discovery, args=(adapter["path"],), daemon=True).start()

        self.stack.set_visible_child_name("ready")
        powered = bool(adapter.get("powered", False))
        discoverable = bool(adapter.get("discoverable", False))
        discovering = bool(adapter.get("discovering", False))
        devices = state.get("devices", [])
        connected_count = sum(1 for d in devices if d["connected"])

        self._updating = True
        try:
            self.row_power.set_active(powered)
            addr = adapter.get("address", "")
            alias = adapter.get("alias", "Bluetooth")
            self.row_power.set_subtitle(f"{alias} ({addr})" if addr else alias)

            self.row_discoverable.set_active(discoverable)
            self.row_discoverable.set_visible(powered)

            self.status_pill.remove_css_class("off")
            if not powered:
                self.status_pill.set_text("● Off")
                self.status_pill.add_css_class("off")
                self.hero_icon.set_from_icon_name("bluetooth-disabled-symbolic")
                self.hero_badge.set_text("Bluetooth Disabled")
            else:
                self.status_pill.set_text("● Active")
                self.hero_icon.set_from_icon_name("bluetooth-active-symbolic")
                if connected_count > 0:
                    self.hero_badge.set_text(
                        f"{connected_count} Device Connected" if connected_count == 1 else f"{connected_count} Devices Connected"
                    )
                else:
                    self.hero_badge.set_text(alias)

            self.off_page.set_visible(not powered)
            self.active_container.set_visible(powered)

            if powered:
                if discovering:
                    self.scan_spinner.set_visible(True)
                    self.scan_spinner.start()
                    self.scan_btn_icon.set_from_icon_name("process-stop-symbolic")
                    self.scan_btn_label.set_text("Stop")
                else:
                    self.scan_spinner.stop()
                    self.scan_spinner.set_visible(False)
                    self.scan_btn_icon.set_from_icon_name("system-search-symbolic")
                    self.scan_btn_label.set_text("Scan")

                self._render_devices(devices)
        finally:
            self._updating = False

        self._finish_pending_refresh()
        return False

    def _render_devices(self, devices: list[dict]) -> None:
        paired = [d for d in devices if d["paired"] or d["connected"]]
        nearby = [d for d in devices if not d["paired"] and not d["connected"]]

        # Clear & render paired/connected devices
        while True:
            child = self.paired_listbox.get_first_child()
            if not child:
                break
            self.paired_listbox.remove(child)

        if not paired:
            empty = Adw.ActionRow()
            empty.set_title("No paired Bluetooth devices")
            empty.set_subtitle("Put a headset, mouse, or controller into pairing mode to see it below")
            empty.set_icon_name("bluetooth-disconnected-symbolic")
            empty.set_sensitive(False)
            self.paired_listbox.append(empty)
        else:
            for dev in paired:
                self.paired_listbox.append(self._build_device_row(dev, is_paired=True))

        # Clear & render nearby discoverable devices
        while True:
            child = self.nearby_listbox.get_first_child()
            if not child:
                break
            self.nearby_listbox.remove(child)

        if not nearby:
            empty = Adw.ActionRow()
            discovering = bool((self._state.get("adapter") or {}).get("discovering", False))
            empty.set_title("Searching for nearby devices…" if discovering else "No nearby devices found")
            empty.set_subtitle("Make sure your device is in pairing mode")
            empty.set_icon_name("bluetooth-acquiring-symbolic" if discovering else "bluetooth-symbolic")
            empty.set_sensitive(False)
            self.nearby_listbox.append(empty)
        else:
            for dev in nearby:
                self.nearby_listbox.append(self._build_device_row(dev, is_paired=False))

    def _build_device_row(self, dev: dict, is_paired: bool) -> Adw.ActionRow:
        path = dev["path"]
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(dev["name"])
        row.set_icon_name(dev["icon"])
        row.set_activatable(True)

        if is_paired:
            sub = "Connected" if dev["connected"] else "Disconnected"
            if dev["address"]:
                sub += f" • {dev['address']}"
        else:
            sub = f"Ready to pair • {dev['address']}" if dev["address"] else "Ready to pair"
        row.set_subtitle(sub)

        if dev["battery"] is not None:
            bat_badge = Gtk.Label(label=f"{dev['battery']}%")
            bat_badge.add_css_class("battery-pill")
            bat_badge.set_valign(Gtk.Align.CENTER)
            bat_badge.set_tooltip_text(f"Battery level: {dev['battery']}%")
            row.add_suffix(bat_badge)

        if path in self._busy_paths:
            sp = Gtk.Spinner()
            sp.start()
            sp.set_valign(Gtk.Align.CENTER)
            row.add_suffix(sp)
            row.set_activatable(False)
        elif is_paired:
            if dev["connected"]:
                badge = Gtk.Label(label="Connected")
                badge.add_css_class("connected-pill")
                badge.set_valign(Gtk.Align.CENTER)
                row.add_suffix(badge)

                btn = Gtk.Button(label="Disconnect")
                btn.add_css_class("pill")
                btn.add_css_class("net-action-btn")
                btn.set_valign(Gtk.Align.CENTER)
                btn.connect("clicked", lambda _b, d=dev: self._toggle_connect(d))
                row.add_suffix(btn)
            else:
                btn = Gtk.Button(label="Connect")
                btn.add_css_class("pill")
                btn.add_css_class("net-action-btn")
                btn.set_valign(Gtk.Align.CENTER)
                btn.connect("clicked", lambda _b, d=dev: self._toggle_connect(d))
                row.add_suffix(btn)

            btn_forget = Gtk.Button(icon_name="user-trash-symbolic")
            btn_forget.add_css_class("flat")
            btn_forget.add_css_class("destructive-action")
            btn_forget.set_valign(Gtk.Align.CENTER)
            btn_forget.set_tooltip_text(f"Forget {dev['name']}")
            btn_forget.connect("clicked", lambda _b, d=dev: self._confirm_forget(d))
            row.add_suffix(btn_forget)

            row.connect("activated", lambda _r, d=dev: self._toggle_connect(d))
        else:
            btn_pair = Gtk.Button(label="Pair")
            btn_pair.add_css_class("pill")
            btn_pair.add_css_class("suggested-action")
            btn_pair.set_valign(Gtk.Align.CENTER)
            btn_pair.connect("clicked", lambda _b, d=dev: self._pair_device(d))
            row.add_suffix(btn_pair)
            row.connect("activated", lambda _r, d=dev: self._pair_device(d))

        return row

    # ── User Actions ───────────────────────────────────────────────────────────

    def _on_power_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        adapter = self._state.get("adapter")
        if not adapter:
            return
        powered = switch_row.get_active()
        switch_row.set_sensitive(False)
        path = adapter["path"]

        def worker():
            ok, err = bluetooth.set_powered(path, powered)
            if ok and powered and self._is_visible_tab:
                self._discovering_path = path
                bluetooth.start_discovery(path)
                if not self._is_visible_tab:
                    self._discovering_path = ""
                    bluetooth.stop_discovery(path)
            state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            GLib.idle_add(self._on_power_done, ok, err, powered, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_power_done(self, ok: bool, err: str, powered: bool, state: dict) -> bool:
        self.row_power.set_sensitive(True)
        if not ok:
            self.app._show_toast(f"Bluetooth toggle failed: {err}")
        else:
            self.app._show_toast("Bluetooth enabled" if powered else "Bluetooth disabled")
        self._apply_state(state)
        return False

    def _on_discoverable_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        adapter = self._state.get("adapter")
        if not adapter:
            return
        discoverable = switch_row.get_active()
        path = adapter["path"]
        switch_row.set_sensitive(False)

        def worker():
            ok, err = bluetooth.set_discoverable(path, discoverable)
            state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            GLib.idle_add(self._on_discoverable_done, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_discoverable_done(self, ok: bool, err: str, state: dict) -> bool:
        self.row_discoverable.set_sensitive(True)
        if not ok:
            self.app._show_toast(f"Could not update visibility: {err}")
        self._apply_state(state)
        return False

    def _on_scan_toggle_clicked(self, _btn) -> None:
        adapter = self._state.get("adapter")
        if not adapter or not adapter.get("powered"):
            return
        path = adapter["path"]
        currently_scanning = bool(adapter.get("discovering", False))
        self.btn_scan.set_sensitive(False)

        def worker():
            if currently_scanning:
                self._discovering_path = ""
                ok, err = bluetooth.stop_discovery(path)
            else:
                self._discovering_path = path
                ok, err = bluetooth.start_discovery(path)
                if ok and not self._is_visible_tab:
                    self._discovering_path = ""
                    bluetooth.stop_discovery(path)
            state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            GLib.idle_add(self._on_scan_toggle_done, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_toggle_done(self, ok: bool, err: str, state: dict) -> bool:
        self.btn_scan.set_sensitive(True)
        if not ok and err:
            self.app._show_toast(f"Scan error: {err}")
        self._apply_state(state)
        return False

    def _toggle_connect(self, dev: dict) -> None:
        path = dev["path"]
        if path in self._busy_paths:
            return
        self._busy_paths.add(path)
        self._render_devices(self._state.get("devices", []))

        disconnecting = bool(dev["connected"])
        self.app._show_toast(
            f"Disconnecting {dev['name']}…" if disconnecting else f"Connecting to {dev['name']}…"
        )

        def worker():
            if disconnecting:
                ok, err = bluetooth.disconnect_device(path)
            else:
                ok, err = bluetooth.connect_device(path)
            state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            GLib.idle_add(self._on_device_op_done, path, dev["name"], disconnecting, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_device_op_done(
        self, path: str, name: str, was_disconnect: bool, ok: bool, err: str, state: dict
    ) -> bool:
        self._busy_paths.discard(path)
        if ok:
            self.app._show_toast(f"Disconnected {name}" if was_disconnect else f"Connected to {name}")
        else:
            self.app._show_toast(f"{name}: {err or 'Operation failed'}")
        self._apply_state(state)
        return False

    def _pair_device(self, dev: dict) -> None:
        path = dev["path"]
        if path in self._busy_paths:
            return
        self._busy_paths.add(path)
        self._render_devices(self._state.get("devices", []))
        self.app._show_toast(f"Pairing with {dev['name']}…")

        def worker():
            ok, err = bluetooth.pair_and_connect_device(path)
            state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
            GLib.idle_add(self._on_pair_done, path, dev["name"], ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_pair_done(self, path: str, name: str, ok: bool, err: str, state: dict) -> bool:
        self._busy_paths.discard(path)
        if ok and not err:
            self.app._show_toast(f"Paired and connected to {name}")
        elif ok and err:
            self.app._show_toast(f"{name}: {err}")
        else:
            self.app._show_toast(f"Pairing failed: {err or 'Could not pair'}")
        self._apply_state(state)
        return False

    def _confirm_forget(self, dev: dict) -> None:
        adapter = self._state.get("adapter")
        if not adapter:
            return
        adapter_path = adapter["path"]

        dialog = Adw.AlertDialog.new(
            f"Forget {dev['name']}?",
            "You will need to pair this Bluetooth device again to reconnect it.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("forget", "Forget")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("forget", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "forget":
                def worker():
                    ok, err = bluetooth.remove_device(adapter_path, dev["path"])
                    state = bluetooth.get_bluetooth_state(show_unnamed=self._show_unnamed)
                    GLib.idle_add(self._on_forget_done, dev["name"], ok, err, state)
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

    # ── BlueZ Agent Pairing Dialogs (called on GTK main thread) ────────────────

    def dismiss_pairing_dialog(self) -> bool:
        dlg = self._active_pairing_dialog
        self._active_pairing_dialog = None
        if dlg is not None:
            try:
                dlg.force_close()
            except Exception:
                try:
                    dlg.close()
                except Exception:
                    pass
        return False

    def prompt_confirm_passkey(self, dev_name: str, passkey: int, callback) -> bool:
        if not self.app.win:
            callback(False)
            return False
        self.dismiss_pairing_dialog()
        if passkey < 0:
            dialog = Adw.AlertDialog.new(
                f"Allow {dev_name}?",
                f"{dev_name} is requesting permission to pair or connect to this device.",
            )
            dialog.add_response("cancel", "Reject")
            dialog.add_response("confirm", "Allow")
        else:
            code = f"{passkey:06d}"
            pretty = f"{code[:3]} {code[3:]}"
            dialog = Adw.AlertDialog.new(
                f"Pair with {dev_name}?",
                f"Confirm that this passkey matches the one shown on {dev_name}:\n\n{pretty}",
            )
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("confirm", "Confirm")
        dialog.set_default_response("confirm")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("confirm", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if self._active_pairing_dialog is dialog:
                self._active_pairing_dialog = None
            callback(response == "confirm")

        dialog.connect("response", on_response)
        self._active_pairing_dialog = dialog
        dialog.present(self.app.win)
        return False

    def prompt_request_pin(self, dev_name: str, callback) -> bool:
        if not self.app.win:
            callback(None)
            return False
        self.dismiss_pairing_dialog()
        dialog = Adw.AlertDialog.new(
            f"PIN Required for {dev_name}",
            "Enter the PIN or passkey for this Bluetooth device.",
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("PIN / Passkey")
        dialog.set_extra_child(entry)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("pair", "Pair")
        dialog.set_default_response("pair")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("pair", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if self._active_pairing_dialog is dialog:
                self._active_pairing_dialog = None
            callback(entry.get_text().strip() if response == "pair" else None)

        dialog.connect("response", on_response)
        self._active_pairing_dialog = dialog
        dialog.present(self.app.win)
        return False

    def show_display_code(self, dev_name: str, code: str) -> bool:
        self.app._show_toast(f"Type {code} on {dev_name} and press Enter")
        return False
