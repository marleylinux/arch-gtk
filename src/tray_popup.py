"""GNOME-style floating Quick Settings popup triggered from the arch-gtk system tray."""
import threading

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import audio
import displays
import power
import wifi
from constants import APP_ID
from widgets import prevent_scroll_hijack


class QuickTrayPopup:
    """Compact Libadwaita quick-control panel for volume, Night Light, power profiles, batteries, and telemetry."""

    def __init__(self, app, tray_manager):
        self.app = app
        self.tray = tray_manager
        self._updating = False
        self._vol_timer: int | None = None
        self._sink_name: str = ""
        self._source_name: str = ""
        self._sink_muted: bool = False
        self._source_muted: bool = False
        self._vpn_uuid: str = ""
        self._vpn_active: bool = False

        self.win = self._build_ui()

    def _build_ui(self) -> Adw.Window:
        win = Adw.Window(application=self.app)
        win.set_title("arch-gtk Quick Panel")
        win.set_icon_name(APP_ID)
        win.set_default_size(410, -1)
        win.set_resizable(False)
        win.set_hide_on_close(True)
        win.add_css_class("arch-gtk-win")

        # Hide cleanly on Escape
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        win.add_controller(key_ctrl)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(14)
        root.set_margin_bottom(14)
        root.set_margin_start(14)
        root.set_margin_end(14)
        win.set_content(root)

        # ── Top Bar ────────────────────────────────────────────────────────────
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top_ic = Gtk.Image.new_from_icon_name(APP_ID)
        top_ic.set_pixel_size(20)
        top.append(top_ic)

        title = Gtk.Label(label="arch-gtk")
        title.add_css_class("heading")
        title.set_halign(Gtk.Align.START)
        title.set_hexpand(True)
        top.append(title)

        btn_open = Gtk.Button(label="Full Settings")
        btn_open.add_css_class("pill")
        btn_open.add_css_class("net-action-btn")
        btn_open.connect("clicked", lambda _b: self._open_full(None))
        top.append(btn_open)

        btn_quit = Gtk.Button(icon_name="application-exit-symbolic")
        btn_quit.add_css_class("flat")
        btn_quit.add_css_class("circular")
        btn_quit.set_tooltip_text("Quit arch-gtk")
        btn_quit.connect("clicked", lambda _b: self.tray.quit_app())
        top.append(btn_quit)
        root.append(top)

        # ── Alerts Strip (Reboot Required / Arch Updates) ──────────────────────
        self.alert_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.alert_box.add_css_class("display-notice-banner")
        self.alert_box.set_visible(False)
        self.alert_icon = Gtk.Image.new_from_icon_name("system-reboot-symbolic")
        self.alert_box.append(self.alert_icon)
        self.alert_lbl = Gtk.Label(label="")
        self.alert_lbl.set_halign(Gtk.Align.START)
        self.alert_lbl.set_hexpand(True)
        self.alert_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.alert_box.append(self.alert_lbl)
        root.append(self.alert_box)

        # ── Wireless Batteries Strip (2-col balanced grid, full width) ─────────
        self.bat_grid = Gtk.Grid()
        self.bat_grid.set_column_homogeneous(True)
        self.bat_grid.set_column_spacing(8)
        self.bat_grid.set_row_spacing(8)
        self.bat_grid.set_hexpand(True)
        self.bat_grid.set_visible(False)
        root.append(self.bat_grid)

        # ── Audio Volume & Mic Card ────────────────────────────────────────────
        self.audio_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.audio_card.add_css_class("audio-volume-card")

        vol_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_mute_out = Gtk.Button(icon_name="audio-volume-high-symbolic")
        self.btn_mute_out.add_css_class("audio-mute-btn")
        self.btn_mute_out.set_tooltip_text("Mute / Unmute Output")
        self.btn_mute_out.connect("clicked", self._on_mute_out_clicked)
        vol_row.append(self.btn_mute_out)

        self.vol_adj = Gtk.Adjustment(value=50, lower=0, upper=100, step_increment=2, page_increment=10)
        self.vol_scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.vol_adj)
        self.vol_scale.set_hexpand(True)
        self.vol_scale.set_draw_value(False)
        self.vol_scale.set_round_digits(0)
        prevent_scroll_hijack(self.vol_scale)
        self.vol_scale.connect("value-changed", self._on_vol_changed)
        vol_row.append(self.vol_scale)

        self.vol_lbl = Gtk.Label(label="50%")
        self.vol_lbl.add_css_class("audio-vol-badge")
        vol_row.append(self.vol_lbl)
        self.audio_card.append(vol_row)

        mic_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.out_name_lbl = Gtk.Label(label="Output")
        self.out_name_lbl.add_css_class("audio-device-subtitle")
        self.out_name_lbl.set_halign(Gtk.Align.START)
        self.out_name_lbl.set_hexpand(True)
        self.out_name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        mic_row.append(self.out_name_lbl)

        self.btn_mute_mic = Gtk.ToggleButton()
        self.btn_mute_mic.add_css_class("filter-pill")
        mic_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.mic_icon = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic")
        self.mic_icon.set_pixel_size(14)
        self.mic_lbl = Gtk.Label(label="Mic On")
        mic_inner.append(self.mic_icon)
        mic_inner.append(self.mic_lbl)
        self.btn_mute_mic.set_child(mic_inner)
        self.btn_mute_mic.connect("toggled", self._on_mute_mic_toggled)
        mic_row.append(self.btn_mute_mic)
        self.audio_card.append(mic_row)

        root.append(self.audio_card)

        # ── Quick Toggles Row (Night Light + VPN) ──────────────────────────────
        self.toggles_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.toggles_box.set_homogeneous(True)
        self.toggles_box.set_visible(False)

        self.btn_nl = Gtk.ToggleButton()
        self.btn_nl.add_css_class("filter-pill")
        self.btn_nl.set_visible(False)
        nl_in = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        nl_in.set_halign(Gtk.Align.CENTER)
        nl_in.append(Gtk.Image.new_from_icon_name("night-light-symbolic"))
        self.nl_lbl = Gtk.Label(label="Night Light")
        nl_in.append(self.nl_lbl)
        self.btn_nl.set_child(nl_in)
        self.btn_nl.connect("toggled", self._on_nl_toggled)
        self.toggles_box.append(self.btn_nl)

        self.btn_vpn = Gtk.ToggleButton()
        self.btn_vpn.add_css_class("filter-pill")
        self.btn_vpn.set_visible(False)
        vpn_in = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        vpn_in.set_halign(Gtk.Align.CENTER)
        vpn_in.append(Gtk.Image.new_from_icon_name("network-vpn-symbolic"))
        self.vpn_lbl = Gtk.Label(label="VPN")
        self.vpn_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        vpn_in.append(self.vpn_lbl)
        self.btn_vpn.set_child(vpn_in)
        self.btn_vpn.connect("toggled", self._on_vpn_toggled)
        self.toggles_box.append(self.btn_vpn)

        root.append(self.toggles_box)

        # ── Power Profile Selector ─────────────────────────────────────────────
        self.power_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.power_box.set_homogeneous(True)
        self.power_box.set_visible(False)
        self._power_btns: dict[str, Gtk.Button] = {}
        for prof, lbl in (("power-saver", "Power Saver"), ("balanced", "Balanced"), ("performance", "Performance")):
            b = Gtk.Button(label=lbl)
            b.add_css_class("filter-pill")
            b.connect("clicked", self._on_power_clicked, prof)
            self._power_btns[prof] = b
            self.power_box.append(b)
        root.append(self.power_box)

        # ── Live Telemetry Chips (2-col balanced grid, full width) ─────────────
        self.telem_grid = Gtk.Grid()
        self.telem_grid.set_column_homogeneous(True)
        self.telem_grid.set_column_spacing(8)
        self.telem_grid.set_row_spacing(8)
        self.telem_grid.set_hexpand(True)
        self.telem_grid.set_visible(False)
        root.append(self.telem_grid)

        # ── Empty State (shown when all Quick Panel items are off or solo) ─────
        self.empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.empty_box.set_margin_top(12)
        self.empty_box.set_margin_bottom(12)
        self.empty_box.set_halign(Gtk.Align.CENTER)
        self.empty_box.set_visible(False)

        empty_ic = Gtk.Image.new_from_icon_name("preferences-system-symbolic")
        empty_ic.set_pixel_size(24)
        empty_ic.add_css_class("dimmed")
        self.empty_box.append(empty_ic)

        empty_title = Gtk.Label(label="No Quick Panel items enabled")
        empty_title.add_css_class("heading")
        self.empty_box.append(empty_title)

        empty_sub = Gtk.Label(label="Add items to show here in Settings → System Tray.")
        empty_sub.add_css_class("dimmed")
        empty_sub.set_wrap(True)
        empty_sub.set_justify(Gtk.Justification.CENTER)
        self.empty_box.append(empty_sub)
        root.append(self.empty_box)

        return win

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.win.set_visible(False)
            return True
        return False

    def _open_full(self, tab: str | None) -> None:
        self.win.set_visible(False)
        self.tray._open_tab(tab)

    def toggle(self, data: dict) -> None:
        if self.win.get_visible():
            self.win.set_visible(False)
            return
        self.update_data(data)
        self.win.set_visible(True)
        self.win.present()
        self.tray._trigger_poll()

    def update_data(self, data: dict) -> None:
        self._updating = True
        try:
            def _in_panel(key: str) -> bool:
                return self.tray._get_item_mode(key) == "menu"

            # Alerts (Reboot / Arch Updates)
            reb = data.get("reboot") if _in_panel("reboot_updates") else None
            upd_n = data.get("arch_updates") if _in_panel("arch_updates") else None
            if reb and reb[0]:
                self.alert_icon.set_from_icon_name("system-reboot-symbolic")
                self.alert_lbl.set_text("Reboot Required (kernel upgraded)")
                self.alert_box.set_visible(True)
            elif isinstance(upd_n, int) and upd_n > 0:
                self.alert_icon.set_from_icon_name("software-update-available-symbolic")
                self.alert_lbl.set_text(f"{upd_n} Arch updates available")
                self.alert_box.set_visible(True)
            else:
                self.alert_box.set_visible(False)

            # Batteries (2-col balanced grid: lone last pill spans full width)
            while child := self.bat_grid.get_first_child():
                self.bat_grid.remove(child)
            bat_pills: list[Gtk.Widget] = []
            if _in_panel("headset_battery"):
                for hs in (data.get("headsets") or []):
                    p = self._make_bat_pill("audio-headset-symbolic", hs.get("device", "Headset"), hs.get("level"), hs.get("status") == "BATTERY_CHARGING")
                    if p is not None:
                        bat_pills.append(p)
            if _in_panel("kbm_battery"):
                for kb in (data.get("kbm") or []):
                    ic = "input-mouse-symbolic" if kb.get("kind") == "mouse" else "input-keyboard-symbolic"
                    p = self._make_bat_pill(ic, kb.get("device", "Device"), kb.get("level"), bool(kb.get("charging")))
                    if p is not None:
                        bat_pills.append(p)
            self._attach_balanced_grid(self.bat_grid, bat_pills)
            self.bat_grid.set_visible(bool(bat_pills))

            # Audio
            aud = (data.get("audio") or {}) if _in_panel("audio_mute") else {}
            if aud.get("available"):
                self.audio_card.set_visible(True)
                self._sink_name = aud.get("sink_name", "")
                self._source_name = aud.get("source_name", "")
                self._sink_muted = bool(aud.get("sink_muted", False))
                self._source_muted = bool(aud.get("source_muted", False))
                allow_overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
                max_vol = 150 if allow_overamp else 100
                self.vol_adj.set_upper(max_vol)
                vol = int(aud.get("sink_volume", 50))
                if self._vol_timer is None:
                    self.vol_scale.set_value(max(0, min(max_vol, vol)))
                    self._sync_vol_badge(vol, self._sink_muted)
                self._sync_mute_btn(self._sink_muted)
                self.out_name_lbl.set_text(aud.get("sink_desc") or "Output Device")

                self.btn_mute_mic.set_visible(bool(self._source_name))
                self.btn_mute_mic.set_active(self._source_muted)
                self.mic_icon.set_from_icon_name(
                    "microphone-sensitivity-muted-symbolic" if self._source_muted else "audio-input-microphone-symbolic"
                )
                self.mic_lbl.set_text("Mic Muted" if self._source_muted else "Mic On")
            else:
                self.audio_card.set_visible(False)

            # Night Light & VPN toggles
            nl = (data.get("night_light") or {}) if _in_panel("night_light") else {}
            nl_avail = bool(nl.get("available"))
            self.btn_nl.set_visible(nl_avail)
            if nl_avail:
                nl_on = bool(nl.get("active"))
                self.btn_nl.set_active(nl_on)
                self.nl_lbl.set_text(f"Night {nl.get('temperature', 4500)}K" if nl_on else "Night Light")

            vpns = (data.get("vpns") or []) if _in_panel("vpn_status") else []
            if vpns:
                active_vpn = next((v for v in vpns if v.get("active")), vpns[0])
                self._vpn_uuid = active_vpn.get("uuid", "")
                self._vpn_active = bool(active_vpn.get("active"))
                self.btn_vpn.set_active(self._vpn_active)
                self.vpn_lbl.set_text(active_vpn.get("name", "VPN"))
                self.btn_vpn.set_visible(True)
            else:
                self.btn_vpn.set_visible(False)
            self.toggles_box.set_visible(nl_avail or bool(vpns))

            # Power Profiles
            pp = (data.get("power_profiles") or {}) if _in_panel("power_profile") else {}
            avail_p = pp.get("available") or []
            act_p = pp.get("active") or ""
            if pp.get("supported") and avail_p:
                for pkey, btn in self._power_btns.items():
                    btn.set_visible(pkey in avail_p)
                    if pkey == act_p:
                        btn.add_css_class("suggested-action")
                    else:
                        btn.remove_css_class("suggested-action")
                self.power_box.set_visible(True)
            else:
                self.power_box.set_visible(False)

            # Telemetry chips (2-col balanced grid: lone last chip spans full width)
            while child := self.telem_grid.get_first_child():
                self.telem_grid.remove(child)
            chips: list[Gtk.Widget] = []
            if _in_panel("cpu_telemetry"):
                cpu_t = data.get("cpu_temp")
                cpu_p = data.get("cpu_pct")
                if cpu_t is not None and cpu_p is not None:
                    chips.append(self._make_telem_chip(f"CPU {cpu_p:.0f}% · {cpu_t:.0f}°C"))
                elif cpu_t is not None:
                    chips.append(self._make_telem_chip(f"CPU {cpu_t:.0f}°C"))
                elif cpu_p is not None:
                    chips.append(self._make_telem_chip(f"CPU {cpu_p:.0f}%"))
            gpu = data.get("gpu") if _in_panel("gpu_telemetry") else None
            if gpu:
                gt = gpu.get("temp_c")
                gp = gpu.get("usage_pct")
                if gt is not None and gp is not None:
                    chips.append(self._make_telem_chip(f"GPU {gp:.0f}% · {gt:.0f}°C"))
                elif gt is not None:
                    chips.append(self._make_telem_chip(f"GPU {gt:.0f}°C"))
                elif gp is not None:
                    chips.append(self._make_telem_chip(f"GPU {gp:.0f}%"))
            npu = data.get("npu") if _in_panel("npu_telemetry") else None
            if npu:
                chips.append(self._make_telem_chip(f"NPU {npu['usage_pct']:.0f}%"))
            ram = data.get("ram") if _in_panel("ram_telemetry") else None
            if ram and ram[1] > 0:
                chips.append(self._make_telem_chip(f"RAM {ram[2]:.0f}%"))
            disk = data.get("disk") if _in_panel("disk_usage") else None
            if disk and disk[1] > 0:
                chips.append(self._make_telem_chip(f"Disk {disk[2]:.0f}%"))

            self._attach_balanced_grid(self.telem_grid, chips)
            self.telem_grid.set_visible(bool(chips))

            has_any = (
                self.alert_box.get_visible()
                or self.bat_grid.get_visible()
                or self.audio_card.get_visible()
                or self.toggles_box.get_visible()
                or self.power_box.get_visible()
                or self.telem_grid.get_visible()
            )
            self.empty_box.set_visible(not has_any)
        finally:
            self._updating = False

    @staticmethod
    def _attach_balanced_grid(grid: Gtk.Grid, widgets: list[Gtk.Widget]) -> None:
        """Attach widgets in a 2-column full-width grid; an odd final item spans both columns."""
        total = len(widgets)
        for i, w in enumerate(widgets):
            col = i % 2
            row = i // 2
            span = 2 if (i == total - 1 and total % 2 == 1) else 1
            grid.attach(w, col, row, span, 1)

    def _make_telem_chip(self, txt: str) -> Gtk.Box:
        chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        chip.add_css_class("filter-pill")
        chip.set_hexpand(True)
        lbl = Gtk.Label(label=txt)
        lbl.set_halign(Gtk.Align.CENTER)
        lbl.set_hexpand(True)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        chip.append(lbl)
        return chip

    def _make_bat_pill(self, icon_name: str, dev: str, level: int | None, charging: bool) -> Gtk.Box | None:
        if level is None and not charging:
            return None
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pill.add_css_class("battery-pill")
        pill.set_hexpand(True)
        if level is not None and level <= 20 and not charging:
            pill.add_css_class("low")

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        inner.set_halign(Gtk.Align.CENTER)
        inner.set_hexpand(True)

        ic = Gtk.Image.new_from_icon_name(icon_name)
        ic.set_pixel_size(14)
        inner.append(ic)

        val = f"{level}%⚡" if (charging and level is not None) else ("⚡" if charging else f"{level}%")
        lbl = Gtk.Label(label=f"{dev} · {val}")
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        inner.append(lbl)

        pill.append(inner)
        pill.set_tooltip_text(f"{dev}: {level}%" + (" (Charging)" if charging else "") if level is not None else f"{dev}: Charging")
        return pill

    # ── Interactive Controls ───────────────────────────────────────────────────

    def _sync_vol_badge(self, vol: int, muted: bool) -> None:
        self.vol_lbl.set_text("Muted" if muted else f"{vol}%")
        self.vol_lbl.remove_css_class("muted")
        self.vol_lbl.remove_css_class("overamp")
        if muted:
            self.vol_lbl.add_css_class("muted")
        elif vol > 100:
            self.vol_lbl.add_css_class("overamp")

    def _sync_mute_btn(self, muted: bool) -> None:
        self.btn_mute_out.set_icon_name(
            "audio-volume-muted-symbolic" if muted else "audio-volume-high-symbolic"
        )
        if muted:
            self.btn_mute_out.add_css_class("muted")
        else:
            self.btn_mute_out.remove_css_class("muted")

    def _on_vol_changed(self, scale: Gtk.Scale) -> None:
        if self._updating or not self._sink_name:
            return
        val = int(round(scale.get_value()))
        self._sync_vol_badge(val, self._sink_muted)
        if self._vol_timer is not None:
            GLib.source_remove(self._vol_timer)
        self._vol_timer = GLib.timeout_add(60, self._flush_vol, val)

    def _flush_vol(self, val: int) -> bool:
        self._vol_timer = None
        sink = self._sink_name
        if sink:
            allow_overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
            threading.Thread(target=audio.set_sink_volume, args=(sink, val, allow_overamp), daemon=True).start()
        return False

    def _on_mute_out_clicked(self, _btn) -> None:
        if not self._sink_name:
            return
        new_m = not self._sink_muted
        self._sink_muted = new_m
        self._sync_mute_btn(new_m)
        self._sync_vol_badge(int(round(self.vol_scale.get_value())), new_m)
        threading.Thread(target=audio.set_sink_mute, args=(self._sink_name, new_m), daemon=True).start()

    def _on_mute_mic_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._updating or not self._source_name:
            return
        new_m = btn.get_active()
        self._source_muted = new_m
        self.mic_icon.set_from_icon_name(
            "microphone-sensitivity-muted-symbolic" if new_m else "audio-input-microphone-symbolic"
        )
        self.mic_lbl.set_text("Mic Muted" if new_m else "Mic On")
        threading.Thread(target=audio.set_source_mute, args=(self._source_name, new_m), daemon=True).start()

    def _on_nl_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._updating:
            return
        target = btn.get_active()
        temp = int(self.app.ui_settings.get("night_light_temp", 4500))
        self.nl_lbl.set_text(f"Night {temp}K" if target else "Night Light")
        self.tray._toggle_night_light(target)

    def _on_vpn_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._updating or not self._vpn_uuid:
            return
        target = btn.get_active()
        uuid = self._vpn_uuid

        def worker():
            wifi.set_vpn_active(uuid, target)
            GLib.idle_add(self.tray._trigger_poll)

        threading.Thread(target=worker, daemon=True).start()

    def _on_power_clicked(self, _btn, profile: str) -> None:
        def worker():
            power.set_power_profile(profile)
            GLib.idle_add(self.tray._trigger_poll)

        threading.Thread(target=worker, daemon=True).start()

    def destroy(self) -> None:
        if self._vol_timer is not None:
            GLib.source_remove(self._vol_timer)
            self._vol_timer = None
        if self.win is not None:
            self.win.set_hide_on_close(False)
            self.win.close()
            self.win = None
