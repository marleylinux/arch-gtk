"""Clean Power settings page (profiles, laptop battery health, system actions) for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import peripherals
import pkg_install
import power
from widgets import _build_section_header, append_de_notice_if_needed, create_companion_section, populate_companion_section

PROFILE_META = {
    "power-saver": ("Power Saver", "power-profile-power-saver-symbolic", "btn-power-saving"),
    "balanced": ("Balanced", "power-profile-balanced-symbolic", "btn-balance"),
    "performance": ("Performance", "power-profile-performance-symbolic", "btn-max-performance"),
}


class PowerPageController:
    """Manages power profile switching, battery health display, and safe power actions."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._refreshing = False
        self._switching = False
        self._profile_buttons: dict[str, Gtk.Button] = {}

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("power")
        scrolled.get_title = lambda: "Power"

        clamp = Adw.Clamp()
        clamp.set_maximum_size(1000)
        clamp.set_margin_top(24)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        clamp.set_child(main_box)
        scrolled.set_child(clamp)

        # Hero Banner
        hero_center = Gtk.CenterBox()
        hero_center.add_css_class("hero-box")

        hero_start = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hero_start.set_valign(Gtk.Align.CENTER)
        self.status_pill = Gtk.Label(label="● AC Power")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        self.hero_icon = Gtk.Image.new_from_icon_name("power-profile-balanced-symbolic")
        self.hero_icon.set_pixel_size(48)
        self.hero_icon.add_css_class("hero-icon")
        hero_mid.append(self.hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Power")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Mode")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Loading…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(36)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Power settings")

        # ── Power Mode Section ─────────────────────────────────────────────────
        main_box.append(_build_section_header("Power Mode", "power-profile-balanced-symbolic"))

        self.profiles_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.profiles_card.add_css_class("audio-volume-card")

        self.profile_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.profile_btn_row.set_homogeneous(True)
        for key in ("power-saver", "balanced", "performance"):
            label, icon_name, style_cls = PROFILE_META[key]
            btn = Gtk.Button()
            btn.add_css_class("preset-btn")
            btn.add_css_class(style_cls)
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            inner.set_halign(Gtk.Align.CENTER)
            inner.append(Gtk.Image.new_from_icon_name(icon_name))
            inner.append(Gtk.Label(label=label))
            btn.set_child(inner)
            btn.connect("clicked", self._on_profile_clicked, key)
            self.profile_btn_row.append(btn)
            self._profile_buttons[key] = btn

        self.profiles_card.append(self.profile_btn_row)

        hint_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hint_row.set_valign(Gtk.Align.CENTER)

        self.profile_hint_lbl = Gtk.Label(label="")
        self.profile_hint_lbl.add_css_class("audio-device-subtitle")
        self.profile_hint_lbl.set_halign(Gtk.Align.START)
        self.profile_hint_lbl.set_hexpand(True)
        self.profile_hint_lbl.set_wrap(True)
        hint_row.append(self.profile_hint_lbl)

        self.install_btns_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.install_btns_box.set_valign(Gtk.Align.CENTER)
        self.install_btns_box.set_visible(False)

        self.btn_install_ppd = pkg_install.make_install_button(
            self.app,
            "Install power-profiles-daemon",
            ["power-profiles-daemon"],
            enable_service="power-profiles-daemon",
            suggested=True,
        )
        self.install_btns_box.append(self.btn_install_ppd)

        self.btn_install_tuned = pkg_install.make_install_button(
            self.app,
            "Install tuned",
            ["tuned"],
            enable_service="tuned",
            suggested=False,
        )
        self.install_btns_box.append(self.btn_install_tuned)

        hint_row.append(self.install_btns_box)

        self.profiles_card.append(hint_row)
        main_box.append(self.profiles_card)

        # CPU Governor info row (always visible)
        grp_cpu = Adw.PreferencesGroup()
        self.row_governor = Adw.ActionRow()
        self.row_governor.set_use_markup(False)
        self.row_governor.set_title("CPU Scaling Governor")
        self.row_governor.set_subtitle("Detecting…")
        self.row_governor.set_icon_name("emblem-system-symbolic")
        grp_cpu.add(self.row_governor)
        main_box.append(grp_cpu)

        # ── Battery Health Section (auto-hidden on desktops / mini-PCs) ────────
        self.battery_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.battery_section.set_visible(False)
        self.battery_section.append(_build_section_header("Battery", "battery-good-symbolic"))
        self.battery_cards_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.battery_section.append(self.battery_cards_box)
        main_box.append(self.battery_section)

        # ── System Power Actions ───────────────────────────────────────────────
        main_box.append(_build_section_header("System Power Actions", "system-shutdown-symbolic"))

        grp_actions = Adw.PreferencesGroup()

        self.row_suspend = self._make_action_row(
            "Suspend",
            "Put this computer to sleep immediately",
            "weather-clear-night-symbolic",
            "Suspend",
            "suspend",
            destructive=False,
        )
        grp_actions.add(self.row_suspend)

        self.row_reboot = self._make_action_row(
            "Restart",
            "Close apps and restart Arch Linux",
            "system-reboot-symbolic",
            "Restart",
            "reboot",
            destructive=False,
        )
        grp_actions.add(self.row_reboot)

        self.row_uefi = self._make_action_row(
            "Reboot to UEFI / BIOS",
            "Restart directly into motherboard firmware settings",
            "preferences-system-symbolic",
            "Reboot to BIOS",
            "reboot-uefi",
            destructive=False,
        )
        grp_actions.add(self.row_uefi)

        self.row_poweroff = self._make_action_row(
            "Shut Down",
            "Power off this computer safely",
            "system-shutdown-symbolic",
            "Shut Down",
            "poweroff",
            destructive=True,
        )
        grp_actions.add(self.row_poweroff)

        main_box.append(grp_actions)

        self.companion_section = create_companion_section()
        main_box.append(self.companion_section)

        return scrolled

    def _make_action_row(
        self,
        title: str,
        subtitle: str,
        icon_name: str,
        btn_label: str,
        action_key: str,
        *,
        destructive: bool,
    ) -> Adw.ActionRow:
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.set_icon_name(icon_name)

        btn = Gtk.Button(label=btn_label)
        btn.add_css_class("pill")
        btn.add_css_class("destructive-action" if destructive else "net-action-btn")
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", self._confirm_power_action, action_key, title)
        row.add_suffix(btn)
        return row

    # ── Async Data Refresh ─────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            state = power.get_power_state()
            recs = peripherals.get_recommendations_for_tab("power")
            GLib.idle_add(self._apply_state, state, True, recs)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict, from_refresh: bool = False, recs: list[dict] | None = None) -> bool:
        if from_refresh:
            self._refreshing = False
        self._state = state
        if recs is not None:
            populate_companion_section(self.companion_section, self.app, recs)

        profiles = state.get("profiles") or {}
        batteries = state.get("batteries") or []
        gov = state.get("cpu_governor", "Unknown")
        drv = state.get("cpu_driver", "Unknown")

        # Hero status pill
        if batteries:
            b0 = batteries[0]
            pct = f"{b0['capacity']}%" if b0["capacity"] is not None else ""
            b_status = (b0.get("status") or "").strip().lower()
            if b_status == "charging":
                self.status_pill.set_label(f"● Charging {pct}".strip())
            elif b_status in ("full", "not charging"):
                self.status_pill.set_label(f"● AC Power ({pct})" if pct else "● AC Power")
            else:
                self.status_pill.set_label(f"● Battery {pct}".strip())
        else:
            self.status_pill.set_label("● AC Power")

        # Power profiles
        if profiles.get("supported"):
            active = profiles.get("active", "balanced")
            avail = set(profiles.get("available") or [])
            backend = profiles.get("backend", "power-profiles-daemon")
            self.profile_btn_row.set_visible(True)
            self.hero_badge.set_label(PROFILE_META.get(active, (active.capitalize(), "", ""))[0])
            self.hero_icon.set_from_icon_name(
                PROFILE_META.get(active, ("", "power-profile-balanced-symbolic", ""))[1]
            )
            self.profile_hint_lbl.set_label(f"Managed by {backend}")
            self.install_btns_box.set_visible(False)

            for key, btn in self._profile_buttons.items():
                btn.set_visible(key in avail)
                btn.set_sensitive(not self._switching)
                if key == active:
                    btn.add_css_class("active-profile")
                else:
                    btn.remove_css_class("active-profile")
        else:
            self.profile_btn_row.set_visible(False)
            self.hero_badge.set_label(f"{gov.capitalize()} ({drv})")
            self.hero_icon.set_from_icon_name("power-profile-balanced-symbolic")
            self.profile_hint_lbl.set_label(
                "No power profile daemon active. Install either power-profiles-daemon or tuned to switch between Power Saver, Balanced, and Performance."
            )
            self.install_btns_box.set_visible(True)

        self.row_governor.set_subtitle(f"Governor: {gov}  •  Driver: {drv}")
        self.row_uefi.set_visible(bool(state.get("is_uefi")))

        # Batteries (auto-hidden when none)
        while child := self.battery_cards_box.get_first_child():
            self.battery_cards_box.remove(child)

        self.battery_section.set_visible(bool(batteries))
        for bat in batteries:
            self.battery_cards_box.append(self._make_battery_card(bat))

        return False

    def _make_battery_card(self, bat: dict) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("audio-volume-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        ic = Gtk.Image.new_from_icon_name("battery-good-symbolic")
        ic.set_pixel_size(24)
        ic.add_css_class("category-icon")
        top.append(ic)

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.set_hexpand(True)
        lbl = Gtk.Label(label=bat["label"])
        lbl.add_css_class("audio-device-title")
        lbl.set_halign(Gtk.Align.START)
        col.append(lbl)

        sub = Gtk.Label(label=bat["status"])
        sub.add_css_class("audio-device-subtitle")
        sub.set_halign(Gtk.Align.START)
        col.append(sub)
        top.append(col)

        if bat["capacity"] is not None:
            pct_pill = Gtk.Label(label=f"{bat['capacity']}%")
            pct_pill.add_css_class("battery-pill")
            pct_pill.set_valign(Gtk.Align.CENTER)
            top.append(pct_pill)
        card.append(top)

        if bat["capacity"] is not None:
            bar = Gtk.ProgressBar()
            bar.add_css_class("usage-bar")
            frac = max(0.0, min(1.0, bat["capacity"] / 100.0))
            bar.set_fraction(frac)
            bar.add_css_class("low" if frac >= 0.5 else ("medium" if frac >= 0.2 else "high"))
            card.append(bar)

        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_column_spacing(8)
        flow.set_row_spacing(6)
        chips = []
        if bat["health_pct"] is not None:
            chips.append(f"Health: {bat['health_pct']:.1f}%")
        if bat["cycles"] is not None:
            chips.append(f"Cycles: {bat['cycles']}")
        if bat["power_w"] is not None:
            chips.append(f"Draw: {bat['power_w']:.1f} W")
        if bat["charge_limit"] is not None:
            chips.append(f"Charge Limit: {bat['charge_limit']}%")

        for txt in chips:
            chip = Gtk.Label(label=txt)
            chip.add_css_class("info-chip")
            flow.append(chip)
        if chips:
            card.append(flow)

        return card

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_profile_clicked(self, _btn, profile: str) -> None:
        if self._switching:
            return
        self._switching = True
        for b in self._profile_buttons.values():
            b.set_sensitive(False)

        def worker():
            ok, err = power.set_power_profile(profile)
            state = power.get_power_state()
            GLib.idle_add(self._on_profile_done, profile, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_profile_done(self, profile: str, ok: bool, err: str, state: dict) -> bool:
        self._switching = False
        if ok:
            label = PROFILE_META.get(profile, (profile, "", ""))[0]
            self.app._show_toast(f"Power mode set to {label}")
        else:
            self.app._show_toast(err or "Failed to switch power mode")
        self._apply_state(state)
        return False

    def _confirm_power_action(self, _btn, action: str, title: str) -> None:
        desc_map = {
            "suspend": "Your session will pause and the computer will enter sleep mode.",
            "reboot": "Make sure all unsaved work is saved before restarting.",
            "reboot-uefi": "The computer will restart directly into your motherboard's UEFI / BIOS setup.",
            "poweroff": "Make sure all unsaved work is saved before shutting down.",
        }
        dialog = Adw.AlertDialog.new(f"{title} now?", desc_map.get(action, "Continue?"))
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("proceed", title)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        if action in ("poweroff", "reboot", "reboot-uefi"):
            dialog.set_response_appearance("proceed", Adw.ResponseAppearance.DESTRUCTIVE)
        else:
            dialog.set_response_appearance("proceed", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response == "proceed":
                def worker():
                    ok, err = power.run_power_action(action)
                    if not ok:
                        GLib.idle_add(self.app._show_toast, err)

                threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)
