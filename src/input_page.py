"""Mouse, Touchpad, and Keyboard settings page for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import input_backend
import peripherals
import pkg_install
from widgets import _build_section_header, create_companion_section, populate_companion_section, prevent_scroll_hijack


class InputPageController:
    """Manages multi-compositor mouse, touchpad (auto-hidden on desktops), and keyboard settings."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._draft: dict = dict(input_backend.DEFAULT_INPUT)
        self._refreshing = False
        self._applying = False
        self._updating = False
        self._save_switch_initialized = False
        self._layout_codes: list[str] = []
        self._layout_labels: list[str] = []
        self._target_devices: list[str] = [""]
        self._target_labels: list[str] = []
        self._target_initialized = False

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("input")
        scrolled.get_title = lambda: "Input"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unsupported session / missing X11 tools fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("input-mouse-symbolic")
        self.status_page.set_title("Mouse & Keyboard Unavailable")
        self.status_page.set_description(
            "Live input configuration supports Hyprland, Sway, Niri, River, Wayfire, and X11."
        )
        self.unavail_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.unavail_actions.set_halign(Gtk.Align.CENTER)
        self.unavail_actions.set_visible(False)

        btn_install_x11 = pkg_install.make_install_button(
            self.app,
            "Install X11 Input Tools",
            ["xorg-xinput", "xorg-xset", "xorg-setxkbmap"],
            suggested=True,
        )
        self.unavail_actions.append(btn_install_x11)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.add_css_class("net-action-btn")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async())
        self.unavail_actions.append(btn_retry)

        self.status_page.set_child(self.unavail_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Input UI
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
        self.status_pill = Gtk.Label(label="● Input")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("input-mouse-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Mouse & Keyboard")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Session")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Detecting…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(34)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)

        # Wireless Mouse & Keyboard battery strip (auto-hidden when none detected)
        self.kbm_battery_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.kbm_battery_box.set_halign(Gtk.Align.CENTER)
        self.kbm_battery_box.set_margin_bottom(12)
        self.kbm_battery_box.set_visible(False)
        main_box.append(self.kbm_battery_box)

        # Notice banner (optional)
        self.notice_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.notice_banner.add_css_class("display-notice-banner")
        self.notice_banner.set_visible(False)
        self.notice_banner.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self.notice_lbl = Gtk.Label(label="")
        self.notice_lbl.set_wrap(True)
        self.notice_lbl.set_halign(Gtk.Align.START)
        self.notice_lbl.set_hexpand(True)
        self.notice_banner.append(self.notice_lbl)
        main_box.append(self.notice_banner)

        # ── Mouse Section ──────────────────────────────────────────────────────
        main_box.append(_build_section_header("Mouse", "input-mouse-symbolic"))

        # Sensitivity slider card
        sens_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sens_card.add_css_class("audio-volume-card")

        sens_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sens_title = Gtk.Label(label="Pointer Speed (Sensitivity)")
        sens_title.add_css_class("audio-device-title")
        sens_title.set_hexpand(True)
        sens_title.set_halign(Gtk.Align.START)
        sens_top.append(sens_title)

        self.sens_badge = Gtk.Label(label="0.00")
        self.sens_badge.add_css_class("audio-vol-badge")
        sens_top.append(self.sens_badge)
        sens_card.append(sens_top)

        self.sens_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -1.0, 1.0, 0.05)
        self.sens_scale.set_draw_value(False)
        self.sens_scale.add_mark(0.0, Gtk.PositionType.BOTTOM, "Default")
        self.sens_scale.connect("value-changed", self._on_sens_changed)
        prevent_scroll_hijack(self.sens_scale)
        sens_card.append(self.sens_scale)
        main_box.append(sens_card)

        grp_mouse = Adw.PreferencesGroup()

        self.row_mouse_target = Adw.ComboRow()
        self.row_mouse_target.set_use_markup(False)
        self.row_mouse_target.set_title("Mouse Target")
        self.row_mouse_target.set_subtitle("Apply to global input or a specific overridden mouse")
        self.row_mouse_target.set_visible(False)
        self.row_mouse_target.connect("notify::selected", self._on_mouse_target_changed)
        grp_mouse.add(self.row_mouse_target)

        self.row_accel = Adw.ComboRow()
        self.row_accel.set_use_markup(False)
        self.row_accel.set_title("Acceleration Profile")
        self.row_accel.set_subtitle("Flat disables mouse acceleration (great for gaming)")
        self.row_accel.set_model(Gtk.StringList.new(["Adaptive (Default)", "Flat (Raw Input)"]))
        self.row_accel.connect("notify::selected", self._on_accel_changed)
        grp_mouse.add(self.row_accel)

        self.row_nat_scroll = Adw.SwitchRow()
        self.row_nat_scroll.set_use_markup(False)
        self.row_nat_scroll.set_title("Natural Scrolling")
        self.row_nat_scroll.set_subtitle("Reverse mouse wheel scroll direction")
        self.row_nat_scroll.connect("notify::active", self._on_switch_changed, "natural_scroll")
        grp_mouse.add(self.row_nat_scroll)

        self.row_left_handed = Adw.SwitchRow()
        self.row_left_handed.set_use_markup(False)
        self.row_left_handed.set_title("Left-Handed Mode")
        self.row_left_handed.set_subtitle("Swap primary and secondary mouse buttons")
        self.row_left_handed.connect("notify::active", self._on_switch_changed, "left_handed")
        grp_mouse.add(self.row_left_handed)

        main_box.append(grp_mouse)

        # ── Touchpad Section (Auto-hidden on desktops / mini-PCs) ──────────────
        self.touchpad_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.touchpad_section.set_visible(False)
        self.touchpad_section.append(_build_section_header("Touchpad", "input-touchpad-symbolic"))

        grp_tp = Adw.PreferencesGroup()
        self.row_tp_tap = Adw.SwitchRow()
        self.row_tp_tap.set_use_markup(False)
        self.row_tp_tap.set_title("Tap to Click")
        self.row_tp_tap.set_subtitle("Tap the touchpad surface to left-click")
        self.row_tp_tap.connect("notify::active", self._on_switch_changed, "touchpad_tap")
        grp_tp.add(self.row_tp_tap)

        self.row_tp_nat = Adw.SwitchRow()
        self.row_tp_nat.set_use_markup(False)
        self.row_tp_nat.set_title("Touchpad Natural Scrolling")
        self.row_tp_nat.set_subtitle("Scroll content in the direction of your fingers")
        self.row_tp_nat.connect("notify::active", self._on_switch_changed, "touchpad_natural_scroll")
        grp_tp.add(self.row_tp_nat)

        self.row_tp_dwt = Adw.SwitchRow()
        self.row_tp_dwt.set_use_markup(False)
        self.row_tp_dwt.set_title("Disable While Typing")
        self.row_tp_dwt.set_subtitle("Prevent accidental palm touches while typing")
        self.row_tp_dwt.connect("notify::active", self._on_switch_changed, "touchpad_dwt")
        grp_tp.add(self.row_tp_dwt)

        self.touchpad_section.append(grp_tp)
        main_box.append(self.touchpad_section)

        # ── Keyboard Section ───────────────────────────────────────────────────
        main_box.append(_build_section_header("Keyboard", "input-keyboard-symbolic"))

        grp_kb = Adw.PreferencesGroup()
        self.row_kb_layout = Adw.ComboRow()
        self.row_kb_layout.set_use_markup(False)
        self.row_kb_layout.set_title("Keyboard Layout")
        self.row_kb_layout.set_subtitle("Active XKB keyboard map")
        self.row_kb_layout.set_icon_name("preferences-desktop-keyboard-symbolic")
        self.row_kb_layout.connect("notify::selected", self._on_layout_changed)
        grp_kb.add(self.row_kb_layout)
        main_box.append(grp_kb)

        kb_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        kb_card.add_css_class("audio-volume-card")
        kb_card.set_margin_top(12)

        # Repeat Rate
        rate_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rate_lbl = Gtk.Label(label="Key Repeat Rate")
        rate_lbl.add_css_class("audio-device-title")
        rate_lbl.set_hexpand(True)
        rate_lbl.set_halign(Gtk.Align.START)
        rate_top.append(rate_lbl)
        self.rate_badge = Gtk.Label(label="25 / sec")
        self.rate_badge.add_css_class("audio-vol-badge")
        rate_top.append(self.rate_badge)
        kb_card.append(rate_top)

        self.rate_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 10, 100, 1)
        self.rate_scale.set_draw_value(False)
        self.rate_scale.connect("value-changed", self._on_rate_changed)
        prevent_scroll_hijack(self.rate_scale)
        kb_card.append(self.rate_scale)

        # Repeat Delay
        delay_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        delay_lbl = Gtk.Label(label="Key Repeat Delay")
        delay_lbl.add_css_class("audio-device-title")
        delay_lbl.set_hexpand(True)
        delay_lbl.set_halign(Gtk.Align.START)
        delay_top.append(delay_lbl)
        self.delay_badge = Gtk.Label(label="600 ms")
        self.delay_badge.add_css_class("audio-vol-badge")
        delay_top.append(self.delay_badge)
        kb_card.append(delay_top)

        self.delay_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 150, 1000, 25)
        self.delay_scale.set_draw_value(False)
        self.delay_scale.connect("value-changed", self._on_delay_changed)
        prevent_scroll_hijack(self.delay_scale)
        kb_card.append(self.delay_scale)
        main_box.append(kb_card)

        # Save switch (shown on WMs with opt-in config saving) + Apply button bar
        self.grp_save = Adw.PreferencesGroup()
        self.grp_save.set_margin_top(12)
        self.grp_save.set_visible(False)
        self.row_save = Adw.SwitchRow()
        self.row_save.set_use_markup(False)
        self.row_save.set_title("Save Across Reboots")
        self.row_save.set_subtitle("Write settings to your WM config (opt-in)")
        self.row_save.set_active(False)
        self.grp_save.add(self.row_save)
        main_box.append(self.grp_save)

        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_bar.set_halign(Gtk.Align.END)
        btn_bar.set_margin_top(16)

        self.btn_reset = Gtk.Button(label="Reset Defaults")
        self.btn_reset.add_css_class("net-action-btn")
        self.btn_reset.add_css_class("pill")
        self.btn_reset.connect("clicked", self._on_reset_clicked)
        btn_bar.append(self.btn_reset)

        self.btn_apply = Gtk.Button(label="Apply Input Settings")
        self.btn_apply.add_css_class("apply-btn")
        self.btn_apply.connect("clicked", self._on_apply_clicked)
        btn_bar.append(self.btn_apply)
        main_box.append(btn_bar)

        self.companion_section = create_companion_section()
        main_box.append(self.companion_section)

        return scrolled

    # ── Async State Load ───────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            try:
                state = input_backend.get_input_state()
                recs = peripherals.get_recommendations_for_tab("input")
                batteries = peripherals.get_input_batteries()
            except Exception as e:
                state, recs, batteries = {"available": False, "backend": "unsupported", "note": str(e)}, [], []
            GLib.idle_add(self._apply_state, state, recs, batteries)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(
        self,
        state: dict,
        recs: list[dict] | None = None,
        batteries: list[dict] | None = None,
    ) -> bool:
        self._refreshing = False
        self._state = state

        if not state.get("available"):
            backend_id = state.get("backend")
            if backend_id == "managed_de":
                self.status_page.set_title(f"Managed by {state.get('backend_label', 'Your Desktop')}")
            elif backend_id == "missing_x11_tools":
                self.status_page.set_title("X11 Input Tools Not Installed")
            else:
                self.status_page.set_title("Mouse & Keyboard Unavailable")
            self.status_page.set_description(
                state.get("note") or "Input controls are not available on this session."
            )
            self.unavail_actions.set_visible(backend_id == "missing_x11_tools")
            self.stack.set_visible_child_name("unavailable")
            return False

        prev_target = self._draft.get("target_device", "") if self._target_initialized else None
        self.stack.set_visible_child_name("ready")
        self._draft = dict(state.get("settings") or input_backend.DEFAULT_INPUT)

        self.hero_badge.set_label(state.get("backend_label", "Input"))
        self._sync_kbm_batteries(batteries or [])
        note = state.get("note", "")
        if note:
            self.notice_lbl.set_label(note)
            self.notice_banner.set_visible(True)
        else:
            self.notice_banner.set_visible(False)

        self.touchpad_section.set_visible(bool(state.get("has_touchpad")))
        is_wayfire = state.get("backend") == "wayfire"
        self.row_tp_nat.set_visible(not is_wayfire)
        self.row_nat_scroll.set_subtitle(
            "Reverse scroll direction (shared across mouse and touchpad on Wayfire)"
            if is_wayfire
            else "Reverse scroll wheel direction"
        )

        overrides = state.get("device_overrides") or []
        if overrides:
            devs = [""] + [o["name"] for o in overrides]
            labels = ["All Mice (Global)"] + [f"{o['name']} (Config Override)" for o in overrides]
            self._updating = True
            try:
                if labels != self._target_labels:
                    self._target_labels = list(labels)
                    self._target_devices = list(devs)
                    self.row_mouse_target.set_model(Gtk.StringList.new(labels))
                else:
                    self._target_devices = list(devs)

                if prev_target is not None and prev_target in devs:
                    chosen_idx = devs.index(prev_target)
                else:
                    # Only auto select a connected override; otherwise default to Global (0)
                    connected_idx = next(
                        (i + 1 for i, o in enumerate(overrides) if o.get("connected")),
                        0,
                    )
                    chosen_idx = connected_idx
                self._target_initialized = True
                chosen_dev = devs[chosen_idx]
                self._draft["target_device"] = chosen_dev
                self._apply_override_to_draft(chosen_dev)
                self.row_mouse_target.set_selected(chosen_idx)
            finally:
                self._updating = False
            self.row_mouse_target.set_visible(True)
        else:
            self._draft["target_device"] = ""
            self._target_initialized = False
            self.row_mouse_target.set_visible(False)

        can_save = bool(state.get("can_save"))
        self.grp_save.set_visible(can_save)
        if can_save:
            self.row_save.set_subtitle(state.get("save_label", "Save to config"))
            if not self._save_switch_initialized:
                self._updating = True
                self.row_save.set_active(bool(state.get("save_exists", False)))
                self._updating = False
                self._save_switch_initialized = True

        self._sync_controls_from_draft()
        if recs is not None:
            populate_companion_section(self.companion_section, self.app, recs)
        return False

    def _sync_controls_from_draft(self) -> None:
        self._updating = True
        try:
            d = self._draft
            self.sens_scale.set_value(float(d.get("sensitivity", 0.0)))
            self.sens_badge.set_label(f"{float(d.get('sensitivity', 0.0)):+.2f}")

            self.row_accel.set_selected(1 if d.get("accel_profile") == "flat" else 0)
            self.row_nat_scroll.set_active(bool(d.get("natural_scroll")))
            self.row_left_handed.set_active(bool(d.get("left_handed")))

            self.row_tp_tap.set_active(bool(d.get("touchpad_tap", True)))
            self.row_tp_nat.set_active(bool(d.get("touchpad_natural_scroll", True)))
            self.row_tp_dwt.set_active(bool(d.get("touchpad_dwt", True)))

            rate = int(d.get("repeat_rate", 25))
            delay = int(d.get("repeat_delay", 600))
            self.rate_scale.set_value(rate)
            self.rate_badge.set_label(f"{rate} / sec")
            self.delay_scale.set_value(delay)
            self.delay_badge.set_label(f"{delay} ms")

            cur_layout = str(d.get("kb_layout") or "us").lower()
            codes = [c for c, _ in input_backend.KB_LAYOUTS]
            labels = [f"{name} ({code})" for code, name in input_backend.KB_LAYOUTS]
            if cur_layout not in codes:
                codes.insert(0, cur_layout)
                labels.insert(0, f"Custom ({cur_layout})")

            if labels != self._layout_labels:
                self._layout_labels = list(labels)
                self._layout_codes = list(codes)
                self.row_kb_layout.set_model(Gtk.StringList.new(labels))
            else:
                self._layout_codes = list(codes)

            idx = codes.index(cur_layout)
            if self.row_kb_layout.get_selected() != idx:
                self.row_kb_layout.set_selected(idx)
        finally:
            self._updating = False

    # ── Control Handlers ───────────────────────────────────────────────────────

    def _apply_override_to_draft(self, dev: str) -> None:
        """Load per device mouse fields into the draft, falling back to global settings."""
        global_cfg = self._state.get("settings") or input_backend.DEFAULT_INPUT
        ov = (
            next((o for o in (self._state.get("device_overrides") or []) if o["name"] == dev), None)
            if dev
            else None
        )
        for key in ("sensitivity", "accel_profile", "natural_scroll", "left_handed"):
            if ov is not None and ov.get(key) is not None:
                self._draft[key] = ov[key]
            else:
                self._draft[key] = global_cfg.get(key, input_backend.DEFAULT_INPUT[key])

    def _on_mouse_target_changed(self, combo: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = combo.get_selected()
        if 0 <= idx < len(self._target_devices):
            dev = self._target_devices[idx]
            self._draft["target_device"] = dev
            self._apply_override_to_draft(dev)
            self._sync_controls_from_draft()

    def _on_sens_changed(self, scale: Gtk.Scale) -> None:
        val = round(scale.get_value(), 2)
        self.sens_badge.set_label(f"{val:+.2f}")
        if not self._updating:
            self._draft["sensitivity"] = val

    def _on_accel_changed(self, combo: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        self._draft["accel_profile"] = "flat" if combo.get_selected() == 1 else "adaptive"

    def _on_switch_changed(self, switch_row: Adw.SwitchRow, _spec, key: str) -> None:
        if not self._updating:
            self._draft[key] = switch_row.get_active()

    def _on_layout_changed(self, combo: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = combo.get_selected()
        if 0 <= idx < len(self._layout_codes):
            self._draft["kb_layout"] = self._layout_codes[idx]

    def _on_rate_changed(self, scale: Gtk.Scale) -> None:
        val = int(round(scale.get_value()))
        self.rate_badge.set_label(f"{val} / sec")
        if not self._updating:
            self._draft["repeat_rate"] = val

    def _on_delay_changed(self, scale: Gtk.Scale) -> None:
        val = int(round(scale.get_value() / 25) * 25)
        self.delay_badge.set_label(f"{val} ms")
        if not self._updating:
            self._draft["repeat_delay"] = val

    def _on_reset_clicked(self, _btn) -> None:
        cur_layout = self._draft.get("kb_layout", "us")
        cur_target = self._draft.get("target_device", "")
        self._draft = dict(input_backend.DEFAULT_INPUT)
        self._draft["kb_layout"] = cur_layout
        if cur_target:
            self._draft["target_device"] = cur_target
        self._sync_controls_from_draft()
        self.app._show_toast("Reset mouse & repeat values to defaults (click Apply to save)")

    def _on_apply_clicked(self, _btn) -> None:
        if self._applying:
            return
        backend = self._state.get("backend")
        if not backend:
            return
        self._applying = True
        self.btn_apply.set_sensitive(False)
        cfg = dict(self._draft)
        save = bool(self._state.get("can_save") and self.row_save.get_active())

        def worker():
            try:
                ok, msg = input_backend.apply_input_settings(backend, cfg, save=save)
            except Exception as e:
                ok, msg = False, str(e)
            GLib.idle_add(self._on_apply_done, ok, msg, cfg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_done(self, ok: bool, msg: str, applied_cfg: dict | None = None) -> bool:
        self._applying = False
        self.btn_apply.set_sensitive(True)
        if ok and applied_cfg:
            target = applied_cfg.get("target_device", "")
            mouse_keys = {"sensitivity", "accel_profile", "natural_scroll", "left_handed", "target_device"}
            if target:
                for ov in (self._state.get("device_overrides") or []):
                    if ov.get("name") == target:
                        ov["sensitivity"] = float(applied_cfg.get("sensitivity", 0.0))
                        ov["accel_profile"] = applied_cfg.get("accel_profile", "adaptive")
                        ov["natural_scroll"] = bool(applied_cfg.get("natural_scroll", False))
                        ov["left_handed"] = bool(applied_cfg.get("left_handed", False))
                if isinstance(self._state.get("settings"), dict):
                    for k, v in applied_cfg.items():
                        if k not in mouse_keys:
                            self._state["settings"][k] = v
            elif isinstance(self._state.get("settings"), dict):
                self._state["settings"].update(applied_cfg)
        self.app._show_toast(msg if ok else f"Failed to apply: {msg}")
        return False

    def _sync_kbm_batteries(self, batteries: list[dict]) -> None:
        while child := self.kbm_battery_box.get_first_child():
            self.kbm_battery_box.remove(child)
        if not batteries:
            self.kbm_battery_box.set_visible(False)
            return

        for item in batteries:
            kind = item.get("kind", "mouse")
            dev = item.get("device") or ("Mouse" if kind == "mouse" else "Keyboard")
            level = item.get("level")
            charging = bool(item.get("charging"))

            pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            pill.add_css_class("battery-pill")
            if level is not None and level <= 20 and not charging:
                pill.add_css_class("low")

            dev_ic = Gtk.Image.new_from_icon_name(
                "input-mouse-symbolic" if kind == "mouse" else "input-keyboard-symbolic"
            )
            dev_ic.set_pixel_size(14)
            pill.append(dev_ic)

            if charging:
                bat_ic_name = "battery-full-charging-symbolic"
                lvl_txt = f"{level}% Charging" if level is not None else "Charging"
            elif level is not None:
                if level <= 20:
                    bat_ic_name = "battery-low-symbolic"
                elif level <= 50:
                    bat_ic_name = "battery-medium-symbolic"
                else:
                    bat_ic_name = "battery-good-symbolic"
                lvl_txt = f"{level}%"
            else:
                continue

            bat_ic = Gtk.Image.new_from_icon_name(bat_ic_name)
            bat_ic.set_pixel_size(14)
            pill.append(bat_ic)

            lbl = Gtk.Label(label=f"{dev} · {lvl_txt}")
            pill.append(lbl)
            pill.set_tooltip_text(f"{dev}: {lvl_txt}")
            self.kbm_battery_box.append(pill)

        self.kbm_battery_box.set_visible(self.kbm_battery_box.get_first_child() is not None)
