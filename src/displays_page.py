"""GNOME-simple Displays settings page styled for arch-gtk."""
import os
import threading

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

import displays
import pkg_install
from widgets import _build_section_header, prevent_scroll_hijack


class DisplaysPageController:
    """Manages display detection, interactive layout preview, safe 15s revert apply, and laptop brightness."""

    def __init__(self, app):
        self.app = app
        self.backend = None
        self._original_monitors: list[dict] = []
        self._draft_monitors: list[dict] = []
        self._selected_name: str = ""
        self._updating = False
        self._refreshing = False
        self._applying = False
        self._dirty = False
        self._save_switch_initialized = False

        # Combo lookup caches for currently selected monitor
        self._res_options: list[tuple[int, int]] = []
        self._hz_options: list[float] = []
        self._scale_options: list[float] = []
        self._pos_options: list[str] = []

        # Backlight state (None on desktops / mini-PCs)
        self._backlight: dict | None = None
        self._brightness_timer: int | None = None

        # Night Light state
        self._night_light: dict = {}
        self._nl_timer: int | None = None

        # Active revert confirmation countdown timer & unconfirmed rollback snapshot
        self._revert_timer_id: int | None = None
        self._pending_revert_monitors: list[dict] | None = None
        self._sync_idle_id: int | None = None

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("displays")
        scrolled.get_title = lambda: "Displays"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Error / No monitors fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("preferences-desktop-display-symbolic")
        self.status_page.set_title("No Displays Detected")
        self.status_page.set_description("Could not query active displays.")

        self.btn_retry_displays = Gtk.Button(label="Retry")
        self.btn_retry_displays.add_css_class("suggested-action")
        self.btn_retry_displays.add_css_class("pill")
        self.btn_retry_displays.set_halign(Gtk.Align.CENTER)
        self.btn_retry_displays.connect("clicked", lambda _b: self.refresh_async())
        self.status_page.set_child(self.btn_retry_displays)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Displays Controls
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
        self.backend_pill = Gtk.Label(label="● Displays")
        self.backend_pill.add_css_class("live-status-pill")
        hero_start.append(self.backend_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("preferences-desktop-display-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Displays")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Active setup")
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

        # Read-only notice banner (only visible on GdkFallbackBackend)
        self.readonly_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.readonly_banner.add_css_class("display-notice-banner")
        self.readonly_banner.set_visible(False)
        warn_ic = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        warn_ic.set_valign(Gtk.Align.CENTER)
        self.readonly_banner.append(warn_ic)
        self.readonly_lbl = Gtk.Label(
            label="Read-only preview: install wlr-randr (wlroots) or run on Hyprland, Sway, Niri, or X11 to apply changes."
        )
        self.readonly_lbl.set_wrap(True)
        self.readonly_lbl.set_xalign(0.0)
        self.readonly_lbl.set_hexpand(True)
        self.readonly_banner.append(self.readonly_lbl)

        session_type = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
        is_wayland = session_type == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
        self.btn_install_randr = pkg_install.make_install_button(
            self.app,
            "Install wlr-randr" if is_wayland else "Install xorg-xrandr",
            ["wlr-randr"] if is_wayland else ["xorg-xrandr"],
            suggested=False,
        )
        self.readonly_banner.append(self.btn_install_randr)
        main_box.append(self.readonly_banner)

        # ── Arrangement Preview Card ───────────────────────────────────────────
        main_box.append(_build_section_header("Display Arrangement", "view-grid-symbolic"))

        preview_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        preview_card.add_css_class("audio-volume-card")

        self.stage_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.stage_wrap.set_halign(Gtk.Align.CENTER)
        self.stage_wrap.set_valign(Gtk.Align.CENTER)
        self.stage_wrap.set_margin_top(6)
        self.stage_wrap.set_margin_bottom(6)

        self.stage = Gtk.Fixed()
        self.stage.set_size_request(540, 170)
        self.stage_wrap.append(self.stage)
        preview_card.append(self.stage_wrap)

        self.preview_hint = Gtk.Label(label="Select a monitor above to configure its resolution, refresh rate, and scale")
        self.preview_hint.add_css_class("audio-device-subtitle")
        self.preview_hint.set_halign(Gtk.Align.CENTER)
        preview_card.append(self.preview_hint)

        main_box.append(preview_card)

        # ── Selected Monitor Controls ──────────────────────────────────────────
        self.selected_header_box = _build_section_header("Monitor Settings", "video-display-symbolic")
        main_box.append(self.selected_header_box)

        grp_cfg = Adw.PreferencesGroup()
        self.grp_cfg = grp_cfg

        self.row_enabled = Adw.SwitchRow()
        self.row_enabled.set_title("Enable Display")
        self.row_enabled.set_subtitle("Turn this monitor output on or off")
        self.row_enabled.set_icon_name("video-display-symbolic")
        self.row_enabled.connect("notify::active", self._on_enabled_toggled)
        grp_cfg.add(self.row_enabled)

        self.row_resolution = Adw.ComboRow()
        self.row_resolution.set_title("Resolution")
        self.row_resolution.set_subtitle("Display pixel dimensions")
        self.row_resolution.set_icon_name("zoom-fit-best-symbolic")
        self.row_resolution.connect("notify::selected", self._on_resolution_selected)
        grp_cfg.add(self.row_resolution)

        self.row_refresh = Adw.ComboRow()
        self.row_refresh.set_title("Refresh Rate")
        self.row_refresh.set_subtitle("Frames per second (Hz)")
        self.row_refresh.set_icon_name("view-refresh-symbolic")
        self.row_refresh.connect("notify::selected", self._on_refresh_selected)
        grp_cfg.add(self.row_refresh)

        self.row_scale = Adw.ComboRow()
        self.row_scale.set_title("Scale")
        self.row_scale.set_subtitle("Adjust UI size for HiDPI displays")
        self.row_scale.set_icon_name("preferences-desktop-display-symbolic")
        self.row_scale.connect("notify::selected", self._on_scale_selected)
        grp_cfg.add(self.row_scale)

        self.row_orientation = Adw.ComboRow()
        self.row_orientation.set_title("Orientation")
        self.row_orientation.set_subtitle("Rotate monitor landscape or portrait")
        self.row_orientation.set_icon_name("object-rotate-right-symbolic")
        self.row_orientation.set_model(Gtk.StringList.new([lbl for _, lbl in displays.ORIENTATION_LABELS]))
        self.row_orientation.connect("notify::selected", self._on_orientation_selected)
        grp_cfg.add(self.row_orientation)

        self.row_vrr = Adw.SwitchRow()
        self.row_vrr.set_title("Adaptive Sync (VRR)")
        self.row_vrr.set_subtitle("Match refresh rate to frame rate (FreeSync / G-Sync)")
        self.row_vrr.set_icon_name("media-playback-start-symbolic")
        self.row_vrr.set_visible(False)
        self.row_vrr.connect("notify::active", self._on_vrr_toggled)
        grp_cfg.add(self.row_vrr)

        self.row_position = Adw.ComboRow()
        self.row_position.set_title("Position")
        self.row_position.set_subtitle("Place this display relative to your primary monitor")
        self.row_position.set_icon_name("view-grid-symbolic")
        self.row_position.set_visible(False)
        self.row_position.connect("notify::selected", self._on_position_selected)
        grp_cfg.add(self.row_position)

        main_box.append(grp_cfg)

        # Save across reboots switch (matches Mouse & Keyboard and Wallpaper)
        self.grp_save = Adw.PreferencesGroup()
        self.grp_save.set_margin_top(12)
        self.grp_save.set_visible(False)
        self.row_save = Adw.SwitchRow()
        self.row_save.set_use_markup(False)
        self.row_save.set_title("Save Across Reboots")
        self.row_save.set_subtitle("Write display layout to your WM config (opt-in)")
        self.row_save.set_active(False)
        self.row_save.connect("notify::active", self._on_save_toggled)
        self.grp_save.add(self.row_save)
        main_box.append(self.grp_save)

        # ── Apply & Config Actions Bar ─────────────────────────────────────────
        self.actions_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.actions_bar.set_margin_top(16)
        self.actions_bar.set_margin_bottom(8)

        self.btn_copy_cfg = Gtk.Button()
        self.btn_copy_cfg.add_css_class("pill")
        self.btn_copy_cfg.add_css_class("net-action-btn")
        self.btn_copy_cfg.set_tooltip_text("Copy compositor monitor config line to clipboard")
        cp_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cp_box.append(Gtk.Image.new_from_icon_name("edit-copy-symbolic"))
        cp_box.append(Gtk.Label(label="Copy Config"))
        self.btn_copy_cfg.set_child(cp_box)
        self.btn_copy_cfg.set_visible(False)
        self.btn_copy_cfg.connect("clicked", self._on_copy_config_clicked)
        self.actions_bar.append(self.btn_copy_cfg)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        self.actions_bar.append(spacer)

        self.btn_reset = Gtk.Button(label="Reset")
        self.btn_reset.add_css_class("pill")
        self.btn_reset.add_css_class("net-action-btn")
        self.btn_reset.set_sensitive(False)
        self.btn_reset.connect("clicked", self._on_reset_clicked)
        self.actions_bar.append(self.btn_reset)

        self.btn_apply = Gtk.Button(label="Apply Changes")
        self.btn_apply.add_css_class("apply-btn")
        self.btn_apply.set_sensitive(False)
        self.btn_apply.connect("clicked", self._on_apply_clicked)
        self.actions_bar.append(self.btn_apply)

        main_box.append(self.actions_bar)

        # ── Laptop Brightness Section (Hidden automatically on desktops/mini-PCs) ─
        self.brightness_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.brightness_section.set_visible(False)
        self.brightness_section.append(_build_section_header("Built-in Display Brightness", "display-brightness-symbolic"))

        br_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        br_card.add_css_class("audio-volume-card")

        br_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        br_icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        br_icon_box.add_css_class("audio-app-icon-box")
        br_icon = Gtk.Image.new_from_icon_name("display-brightness-symbolic")
        br_icon.set_pixel_size(18)
        br_icon.set_hexpand(True)
        br_icon.set_halign(Gtk.Align.CENTER)
        br_icon_box.append(br_icon)
        br_top.append(br_icon_box)

        br_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        br_txt.set_hexpand(True)
        br_title = Gtk.Label(label="Screen Brightness")
        br_title.add_css_class("audio-device-title")
        br_title.set_halign(Gtk.Align.START)
        br_txt.append(br_title)

        self.br_sub = Gtk.Label(label="Backlight")
        self.br_sub.add_css_class("audio-device-subtitle")
        self.br_sub.set_halign(Gtk.Align.START)
        br_txt.append(self.br_sub)
        br_top.append(br_txt)

        self.br_badge = Gtk.Label(label="100%")
        self.br_badge.add_css_class("audio-vol-badge")
        self.br_badge.set_valign(Gtk.Align.CENTER)
        br_top.append(self.br_badge)
        br_card.append(br_top)

        br_adj = Gtk.Adjustment(value=80, lower=5, upper=100, step_increment=2, page_increment=10)
        self.br_scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=br_adj)
        self.br_scale.set_hexpand(True)
        self.br_scale.set_draw_value(False)
        self.br_scale.set_round_digits(0)
        prevent_scroll_hijack(self.br_scale)
        self.br_scale.connect("value-changed", self._on_brightness_changed)
        br_card.append(self.br_scale)

        self.brightness_section.append(br_card)
        main_box.append(self.brightness_section)

        # ── Night Light / Color Temperature Section ────────────────────────────
        self.nl_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.nl_section.append(_build_section_header("Night Light", "night-light-symbolic"))

        # Installed backend card
        self.nl_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.nl_card.add_css_class("audio-volume-card")
        self.nl_card.set_visible(False)

        nl_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        nl_icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        nl_icon_box.add_css_class("audio-app-icon-box")
        nl_icon = Gtk.Image.new_from_icon_name("night-light-symbolic")
        nl_icon.set_pixel_size(18)
        nl_icon.set_hexpand(True)
        nl_icon.set_halign(Gtk.Align.CENTER)
        nl_icon_box.append(nl_icon)
        nl_top.append(nl_icon_box)

        nl_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        nl_txt.set_hexpand(True)
        nl_title = Gtk.Label(label="Color Temperature")
        nl_title.add_css_class("audio-device-title")
        nl_title.set_halign(Gtk.Align.START)
        nl_txt.append(nl_title)

        self.nl_sub = Gtk.Label(label="Warm screen tint to reduce eye strain")
        self.nl_sub.add_css_class("audio-device-subtitle")
        self.nl_sub.set_halign(Gtk.Align.START)
        nl_txt.append(self.nl_sub)
        nl_top.append(nl_txt)

        self.nl_badge = Gtk.Label(label="4500K")
        self.nl_badge.add_css_class("audio-vol-badge")
        self.nl_badge.set_valign(Gtk.Align.CENTER)
        nl_top.append(self.nl_badge)

        self.nl_switch = Gtk.Switch()
        self.nl_switch.set_valign(Gtk.Align.CENTER)
        self.nl_switch.connect("notify::active", self._on_night_light_toggled)
        nl_top.append(self.nl_switch)
        self.nl_card.append(nl_top)

        nl_adj = Gtk.Adjustment(value=4500, lower=2500, upper=6500, step_increment=100, page_increment=500)
        self.nl_scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=nl_adj)
        self.nl_scale.set_hexpand(True)
        self.nl_scale.set_draw_value(False)
        self.nl_scale.set_round_digits(0)
        self.nl_scale.set_sensitive(False)
        prevent_scroll_hijack(self.nl_scale)
        self.nl_scale.connect("value-changed", self._on_night_light_temp_changed)
        self.nl_card.append(self.nl_scale)

        nl_marks = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        lbl_warm = Gtk.Label(label="Warmer (2500K)")
        lbl_warm.add_css_class("audio-device-subtitle")
        lbl_warm.set_halign(Gtk.Align.START)
        lbl_warm.set_hexpand(True)
        nl_marks.append(lbl_warm)
        lbl_cool = Gtk.Label(label="Daylight (6500K)")
        lbl_cool.add_css_class("audio-device-subtitle")
        lbl_cool.set_halign(Gtk.Align.END)
        nl_marks.append(lbl_cool)
        self.nl_card.append(nl_marks)

        self.nl_section.append(self.nl_card)

        # Missing tool notice banner
        self.nl_missing_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.nl_missing_banner.add_css_class("display-notice-banner")
        self.nl_missing_banner.set_visible(False)

        nl_warn_ic = Gtk.Image.new_from_icon_name("night-light-symbolic")
        nl_warn_ic.set_pixel_size(20)
        nl_warn_ic.set_valign(Gtk.Align.CENTER)
        self.nl_missing_banner.append(nl_warn_ic)

        self.nl_missing_lbl = Gtk.Label(label="Install a color temperature tool to enable Night Light.")
        self.nl_missing_lbl.set_wrap(True)
        self.nl_missing_lbl.set_xalign(0.0)
        self.nl_missing_lbl.set_hexpand(True)
        self.nl_missing_banner.append(self.nl_missing_lbl)

        self.nl_install_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.nl_install_box.set_valign(Gtk.Align.CENTER)
        self.nl_missing_banner.append(self.nl_install_box)

        self.nl_section.append(self.nl_missing_banner)
        main_box.append(self.nl_section)

        return scrolled

    # ── Async Loading ──────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._applying or self._pending_revert_monitors is not None:
            return
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self._pending_refresh = False

        backend = displays.detect_backend()
        if getattr(backend, "requires_main_thread", False):
            try:
                ok, mons, err = backend.get_monitors()
            except Exception as e:
                ok, mons, err = False, [], str(e)

            def bl_worker():
                try:
                    backlight = displays.get_backlight_info()
                except Exception:
                    backlight = None
                try:
                    nl_info = displays.get_night_light_info()
                except Exception:
                    nl_info = {}
                GLib.idle_add(self._on_loaded, backend, ok, mons, err, backlight, nl_info)

            threading.Thread(target=bl_worker, daemon=True).start()
            return

        def worker():
            try:
                ok, mons, err = backend.get_monitors()
                backlight = displays.get_backlight_info()
                nl_info = displays.get_night_light_info()
            except Exception as e:
                ok, mons, err, backlight, nl_info = False, [], str(e), None, {}
            GLib.idle_add(self._on_loaded, backend, ok, mons, err, backlight, nl_info)

        threading.Thread(target=worker, daemon=True).start()

    def _on_loaded(
        self,
        backend,
        ok: bool,
        mons: list[dict],
        err: str,
        backlight: dict | None,
        nl_info: dict | None = None,
    ) -> bool:
        self._refreshing = False
        self.backend = backend
        self._backlight = backlight
        self._night_light = nl_info or {}

        if not ok or not mons:
            is_managed_de = getattr(backend, "id", "") == "managed_de"
            if is_managed_de:
                self.status_page.set_title(f"Managed by {backend.label}")
            else:
                self.status_page.set_title("Displays Unavailable")
            self.status_page.set_description(err or "No connected displays were detected.")
            self.btn_retry_displays.set_visible(not is_managed_de)
            self.stack.set_visible_child_name("unavailable")
            if getattr(self, "_pending_refresh", False):
                self.refresh_async()
            return False

        self.stack.set_visible_child_name("ready")
        self._original_monitors = displays.clone_monitors(mons)
        self._draft_monitors = displays.clone_monitors(mons)
        self._dirty = False

        if not self._selected_name or not any(m["name"] == self._selected_name for m in self._draft_monitors):
            primary = next((m for m in self._draft_monitors if m.get("primary")), None)
            enabled = next((m for m in self._draft_monitors if m.get("enabled", True)), None)
            chosen = primary or enabled or self._draft_monitors[0]
            self._selected_name = chosen["name"]

        self.backend_pill.set_text(f"● {backend.label}")
        self.readonly_banner.set_visible(not backend.can_apply)

        has_snippet = bool(backend.format_config_snippet(self._draft_monitors))
        self.btn_copy_cfg.set_visible(has_snippet)
        can_save = bool(getattr(backend, "can_save_file", False))
        self.grp_save.set_visible(can_save)
        if can_save:
            self.row_save.set_subtitle(getattr(backend, "save_label", "Save to compositor config"))
            has_saved = bool(hasattr(backend, "has_saved_file") and backend.has_saved_file())
            if not self._save_switch_initialized:
                self._updating = True
                self.row_save.set_active(has_saved)
                self._updating = False
                self._save_switch_initialized = True
        self.btn_apply.set_visible(backend.can_apply)
        self.btn_reset.set_visible(backend.can_apply)

        self._sync_backlight_ui()
        self._sync_night_light_ui()
        self._sync_all_ui()
        if getattr(self, "_pending_refresh", False):
            self.refresh_async()
        return False

    def _sync_backlight_ui(self) -> None:
        if not self._backlight:
            self.brightness_section.set_visible(False)
            return
        self._updating = True
        try:
            pct = self._backlight["percent"]
            self.br_sub.set_text(f"Backlight device: {self._backlight['device']}")
            self.br_badge.set_text(f"{pct}%")
            self.br_scale.set_value(max(5, pct))
            self.brightness_section.set_visible(True)
        finally:
            self._updating = False

    def _sync_night_light_ui(self) -> None:
        info = self._night_light or {}
        avail = bool(info.get("available"))
        self._updating = True
        try:
            if avail:
                backend = info.get("backend", "")
                active = bool(info.get("active"))
                saved_temp = int(self.app.ui_settings.get("night_light_temp", 4500))
                temp = int(info.get("temperature", saved_temp)) if active else saved_temp
                temp = max(2500, min(6500, temp))

                self.nl_sub.set_text(f"Warm screen tint via {backend}")
                self.nl_switch.set_active(active)
                self.nl_scale.set_value(temp)
                self.nl_scale.set_sensitive(active)
                self.nl_badge.set_text(f"{temp}K" if active else "Off")
                self.nl_card.set_visible(True)
                self.nl_missing_banner.set_visible(False)
            else:
                rec_pkg = info.get("recommended_pkg") or "hyprsunset"
                rec_name = info.get("recommended_name") or rec_pkg
                self.nl_missing_lbl.set_text(
                    f"Install {rec_name} to control Night Light / color temperature on this compositor."
                )
                while child := self.nl_install_box.get_first_child():
                    self.nl_install_box.remove(child)
                btn = pkg_install.make_install_button(
                    self.app,
                    f"Install {rec_name}",
                    [rec_pkg],
                    suggested=False,
                )
                self.nl_install_box.append(btn)
                self.nl_card.set_visible(False)
                self.nl_missing_banner.set_visible(True)
        finally:
            self._updating = False

    def _on_night_light_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        if self._nl_timer is not None:
            GLib.source_remove(self._nl_timer)
            self._nl_timer = None
        active = switch.get_active()
        temp = int(round(self.nl_scale.get_value() / 100.0) * 100)
        self.nl_scale.set_sensitive(active)
        self.nl_badge.set_text(f"{temp}K" if active else "Off")
        self._apply_night_light_async(active, temp)

    def _on_night_light_temp_changed(self, scale: Gtk.Scale) -> None:
        if self._updating:
            return
        temp = max(2500, min(6500, int(round(scale.get_value() / 100.0) * 100)))
        self.nl_badge.set_text(f"{temp}K" if self.nl_switch.get_active() else "Off")
        self.app.ui_settings["night_light_temp"] = temp
        self.app._save_ui_settings()
        if not self.nl_switch.get_active():
            return
        if self._nl_timer is not None:
            GLib.source_remove(self._nl_timer)
        self._nl_timer = GLib.timeout_add(120, self._flush_night_light_temp, temp)

    def _flush_night_light_temp(self, temp: int) -> bool:
        self._nl_timer = None
        if self.nl_switch.get_active():
            self._apply_night_light_async(True, temp)
        return False

    def _apply_night_light_async(self, enabled: bool, temp: int) -> None:
        backend = (self._night_light or {}).get("backend")

        def worker():
            ok, err = displays.set_night_light(enabled, temp, backend=backend)
            if not ok and err:
                GLib.idle_add(self.app._show_toast, f"Night Light error: {err}")

        threading.Thread(target=worker, daemon=True).start()

    def _selected_monitor(self) -> dict | None:
        for m in self._draft_monitors:
            if m["name"] == self._selected_name:
                return m
        return self._draft_monitors[0] if self._draft_monitors else None

    def _sync_all_ui(self) -> None:
        self._updating = True
        try:
            self._update_hero_badge()
            self._render_arrangement_stage()
            self._render_selected_controls()
            self._update_action_buttons()
        finally:
            self._updating = False

    def _update_hero_badge(self) -> None:
        enabled = [m for m in self._draft_monitors if m.get("enabled", True)]
        if len(enabled) == 1:
            m = enabled[0]
            self.hero_badge.set_text(f"{m['name']} • {m['width']}×{m['height']} @ {m['refresh_hz']:.0f} Hz")
        elif len(enabled) > 1:
            self.hero_badge.set_text(f"{len(enabled)} Active Displays")
        else:
            self.hero_badge.set_text(f"{len(self._draft_monitors)} Displays")

    def _render_arrangement_stage(self) -> None:
        while True:
            child = self.stage.get_first_child()
            if not child:
                break
            self.stage.remove(child)

        if not self._draft_monitors:
            return

        # Compute bounding box across all monitors (placing disabled monitors cleanly to the right)
        rects: list[tuple[dict, int, int, int, int]] = []
        max_right = 0
        # Two passes: non-mirrored enabled monitors first, then mirrored monitors offset to the right
        for m in self._draft_monitors:
            if m.get("enabled", True) and not m.get("mirror_of"):
                lw, lh = displays.logical_size(m)
                mx, my = int(m["x"]), int(m["y"])
                max_right = max(max_right, mx + lw)
                rects.append((m, mx, my, lw, lh))

        for m in self._draft_monitors:
            if m.get("enabled", True) and m.get("mirror_of"):
                lw, lh = displays.logical_size(m)
                mx = max_right + 120
                my = int(m["y"])
                max_right = max(max_right, mx + lw)
                rects.append((m, mx, my, lw, lh))

        # Place disabled monitors to the right in the preview so users can click & re-enable them
        dis_x = max_right + 160
        for m in self._draft_monitors:
            if not m.get("enabled", True):
                lw, lh = displays.logical_size(m)
                rects.append((m, dis_x, 0, lw, lh))
                dis_x += lw + 160

        min_x = min(r[1] for r in rects)
        min_y = min(r[2] for r in rects)
        max_x = max(r[1] + r[3] for r in rects)
        max_y = max(r[2] + r[4] for r in rects)

        span_w = max(1, max_x - min_x)
        span_h = max(1, max_y - min_y)

        stage_w = 540
        stage_h = 170
        pad = 14
        scale = min((stage_w - pad * 2) / span_w, (stage_h - pad * 2) / span_h)
        total_px_w = span_w * scale
        total_px_h = span_h * scale
        off_x = (stage_w - total_px_w) / 2.0
        off_y = (stage_h - total_px_h) / 2.0

        placed: list[list] = []
        for idx, (mon, rx, ry, rw, rh) in enumerate(rects):
            bw = max(92, int(round(rw * scale)))
            bh = max(64, int(round(rh * scale)))
            px = int(round(off_x + (rx - min_x) * scale))
            py = int(round(off_y + (ry - min_y) * scale))
            placed.append([idx, mon, px, py, bw, bh])

        # Prevent minimum tile size clamping from overlapping adjacent monitor tiles
        gap = 8
        for i in range(len(placed)):
            for j in range(i + 1, len(placed)):
                a = placed[i]
                b = placed[j]
                ax1, ay1, ax2, ay2 = a[2], a[3], a[2] + a[4], a[3] + a[5]
                bx1, by1, bx2, by2 = b[2], b[3], b[2] + b[4], b[3] + b[5]
                ox = min(ax2, bx2) - max(ax1, bx1)
                oy = min(ay2, by2) - max(ay1, by1)
                if ox > -gap and oy > -gap:
                    if ox <= oy:
                        shift = ox + gap
                        if a[2] <= b[2]:
                            b[2] += shift
                        else:
                            a[2] += shift
                    else:
                        shift = oy + gap
                        if a[3] <= b[3]:
                            b[3] += shift
                        else:
                            a[3] += shift

        if placed:
            p_min_x = min(p[2] for p in placed)
            p_min_y = min(p[3] for p in placed)
            p_max_x = max(p[2] + p[4] for p in placed)
            p_max_y = max(p[3] + p[5] for p in placed)
            req_w = max(stage_w, (p_max_x - p_min_x) + pad * 2)
            req_h = max(stage_h, (p_max_y - p_min_y) + pad * 2)
            self.stage.set_size_request(req_w, req_h)
            dx = int(round((req_w - (p_max_x - p_min_x)) / 2.0)) - p_min_x
            dy = int(round((req_h - (p_max_y - p_min_y)) / 2.0)) - p_min_y
            for p in placed:
                p[2] += dx
                p[3] += dy

        for idx, mon, px, py, bw, bh in placed:
            btn = Gtk.Button()
            btn.add_css_class("display-tile")
            if mon["name"] == self._selected_name:
                btn.add_css_class("selected")
            if not mon.get("enabled", True):
                btn.add_css_class("disabled-display")
            btn.set_size_request(bw, bh)

            tile_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            tile_box.set_valign(Gtk.Align.CENTER)
            tile_box.set_halign(Gtk.Align.CENTER)

            num_lbl = Gtk.Label(label=f"{idx + 1} · {mon['name']}")
            num_lbl.add_css_class("display-tile-title")
            num_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            tile_box.append(num_lbl)

            if mon.get("enabled", True):
                res_txt = f"{mon['width']}×{mon['height']} · {mon['refresh_hz']:.0f}Hz"
                if mon.get("mirror_of"):
                    res_txt = f"Mirrors {mon['mirror_of']}"
            else:
                res_txt = "Disabled"
            sub_lbl = Gtk.Label(label=res_txt)
            sub_lbl.add_css_class("display-tile-sub")
            sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            tile_box.append(sub_lbl)

            btn.set_child(tile_box)
            btn.set_tooltip_text(f"{mon['description']} ({mon['name']})")
            btn.connect("clicked", lambda _b, name=mon["name"]: self._select_monitor(name))
            self.stage.put(btn, px, py)

    def _select_monitor(self, name: str) -> None:
        if self._selected_name == name:
            return
        self._selected_name = name
        self._sync_all_ui()

    @staticmethod
    def _set_combo_options(row: Adw.ComboRow, labels: list[str], selected_idx: int) -> None:
        if getattr(row, "_last_labels", None) != labels:
            row._last_labels = list(labels)
            row.set_model(Gtk.StringList.new(labels))
        if labels and 0 <= selected_idx < len(labels):
            if row.get_selected() != selected_idx:
                row.set_selected(selected_idx)

    def _schedule_sync(self) -> None:
        if self._sync_idle_id is not None:
            return

        def run() -> bool:
            self._sync_idle_id = None
            self._sync_all_ui()
            return False

        self._sync_idle_id = GLib.idle_add(run)

    def _render_selected_controls(self) -> None:
        mon = self._selected_monitor()
        if not mon:
            return

        can_edit = bool(self.backend and self.backend.can_apply)
        enabled_count = sum(1 for m in self._draft_monitors if m.get("enabled", True))
        is_enabled = bool(mon.get("enabled", True))

        # Update section header title to show selected display
        lbl = self.selected_header_box.get_last_child()
        if isinstance(lbl, Gtk.Label):
            lbl.set_text(f"{mon['description']} ({mon['name']})")

        # Enable switch — block disabling the very last active display
        self.row_enabled.set_active(is_enabled)
        if not can_edit:
            self.row_enabled.set_sensitive(False)
            self.row_enabled.set_subtitle("Read-only mode")
        elif is_enabled and enabled_count <= 1:
            self.row_enabled.set_sensitive(False)
            self.row_enabled.set_subtitle("At least one display must stay enabled")
        else:
            self.row_enabled.set_sensitive(True)
            self.row_enabled.set_subtitle("Turn this monitor output on or off")

        controls_active = can_edit and is_enabled

        # Resolution options (unique WxH pairs sorted descending)
        modes = mon.get("modes") or []
        seen_res: list[tuple[int, int]] = []
        for m in modes:
            pair = (m["width"], m["height"])
            if pair not in seen_res:
                seen_res.append(pair)
        cur_pair = (mon["width"], mon["height"])
        if cur_pair not in seen_res:
            seen_res.insert(0, cur_pair)
        self._res_options = seen_res

        res_labels = [f"{w} × {h}" for w, h in seen_res]
        self._set_combo_options(self.row_resolution, res_labels, seen_res.index(cur_pair))
        self.row_resolution.set_sensitive(controls_active)

        # Refresh rate options for currently selected resolution (keep exact float for Niri/Sway/wlr-randr)
        hz_by_rounded: dict[float, float] = {}
        for m in modes:
            if (m["width"], m["height"]) == cur_pair:
                raw_hz = float(m["refresh_hz"])
                rkey = round(raw_hz, 2)
                if rkey not in hz_by_rounded:
                    hz_by_rounded[rkey] = raw_hz
        hz_list = sorted(hz_by_rounded.values(), reverse=True)
        cur_hz = float(mon["refresh_hz"])
        if not hz_list:
            hz_list = [cur_hz]
        closest_hz = min(hz_list, key=lambda h: abs(h - cur_hz))
        if abs(closest_hz - cur_hz) > 0.25:
            hz_list.append(cur_hz)
            hz_list.sort(reverse=True)
            closest_hz = cur_hz
        self._hz_options = hz_list

        self._set_combo_options(self.row_refresh, [f"{hz:.2f} Hz" for hz in hz_list], hz_list.index(closest_hz))
        self.row_refresh.set_sensitive(controls_active and len(hz_list) > 0)

        # Scale options
        scales = list(displays.STANDARD_SCALES)
        cur_scale = round(float(mon.get("scale", 1.0)), 2)
        if cur_scale not in scales:
            scales.append(cur_scale)
            scales.sort()
        self._scale_options = scales

        self._set_combo_options(self.row_scale, [f"{round(s * 100)}%" for s in scales], scales.index(cur_scale))
        self.row_scale.set_sensitive(controls_active and self.backend.id != "xrandr")

        # Orientation
        transform = int(mon.get("transform", 0)) % 4
        if self.row_orientation.get_selected() != transform:
            self.row_orientation.set_selected(transform)
        self.row_orientation.set_sensitive(controls_active)

        # VRR
        supports_vrr = bool(mon.get("supports_vrr", False))
        self.row_vrr.set_visible(supports_vrr)
        self.row_vrr.set_active(bool(mon.get("vrr", False)))
        self.row_vrr.set_sensitive(controls_active)

        # Position relative to primary (only when 2+ monitors exist and this isn't the anchor)
        others = [m for m in self._draft_monitors if m["name"] != mon["name"] and m.get("enabled", True)]
        if len(self._draft_monitors) > 1 and others and is_enabled:
            anchor = next((m for m in others if m.get("primary")), others[0])
            aname = anchor["name"]
            pos_keys = ["right", "left", "above", "below"]
            pos_labels = [
                f"Right of {aname}",
                f"Left of {aname}",
                f"Above {aname}",
                f"Below {aname}",
            ]
            if self.backend and getattr(self.backend, "supports_mirror", False):
                pos_keys.append("mirror")
                pos_labels.append(f"Mirror {aname}")

            self._pos_options = pos_keys
            self._set_combo_options(self.row_position, pos_labels, self._infer_position_index(mon, anchor, pos_keys))
            self.row_position.set_visible(True)
            self.row_position.set_sensitive(controls_active)
        else:
            self._pos_options = []
            self.row_position.set_visible(False)

    def _infer_position_index(self, mon: dict, anchor: dict, pos_keys: list[str]) -> int:
        if mon.get("mirror_of") == anchor["name"] and "mirror" in pos_keys:
            return pos_keys.index("mirror")
        dx = mon["x"] - anchor["x"]
        dy = mon["y"] - anchor["y"]
        if abs(dx) >= abs(dy):
            return pos_keys.index("left") if dx < 0 else pos_keys.index("right")
        return pos_keys.index("above") if dy < 0 else pos_keys.index("below")

    def _update_action_buttons(self) -> None:
        can_edit = bool(self.backend and self.backend.can_apply) and not self._applying
        self.btn_apply.set_sensitive(can_edit and self._dirty)
        self.btn_reset.set_sensitive(can_edit and self._dirty)

    def _mark_dirty(self) -> None:
        self._dirty = True
        self._schedule_sync()

    # ── Control Handlers ───────────────────────────────────────────────────────

    def _on_enabled_toggled(self, row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        if not mon:
            return
        enabling = row.get_active()
        mon["enabled"] = enabling
        if enabling:
            mon["mirror_of"] = ""
            # Avoid overlapping an active display when re-enabling
            others = [m for m in self._draft_monitors if m["name"] != mon["name"] and m.get("enabled", True)]
            if others and any(m["x"] == mon["x"] and m["y"] == mon["y"] for m in others):
                right_edge = max(m["x"] + displays.logical_size(m)[0] for m in others)
                mon["x"] = right_edge
                mon["y"] = 0
        else:
            mon["mirror_of"] = ""
            for m in self._draft_monitors:
                if m.get("mirror_of") == mon["name"]:
                    m["mirror_of"] = ""
            self._normalize_origins()
        self._mark_dirty()

    def _on_resolution_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        idx = row.get_selected()
        if not mon or idx >= len(self._res_options):
            return
        w, h = self._res_options[idx]
        mon["width"] = w
        mon["height"] = h
        # Pick highest supported refresh rate for the new resolution
        hz_vals = [m["refresh_hz"] for m in (mon.get("modes") or []) if m["width"] == w and m["height"] == h]
        if hz_vals:
            mon["refresh_hz"] = max(hz_vals)
        displays.reflow_contiguous_positions(self._draft_monitors)
        self._mark_dirty()

    def _on_refresh_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        idx = row.get_selected()
        if not mon or idx >= len(self._hz_options):
            return
        mon["refresh_hz"] = self._hz_options[idx]
        self._mark_dirty()

    def _on_scale_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        idx = row.get_selected()
        if not mon or idx >= len(self._scale_options):
            return
        mon["scale"] = self._scale_options[idx]
        displays.reflow_contiguous_positions(self._draft_monitors)
        self._mark_dirty()

    def _on_orientation_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        idx = row.get_selected()
        if not mon or idx >= len(displays.ORIENTATION_LABELS):
            return
        mon["transform"] = displays.ORIENTATION_LABELS[idx][0]
        displays.reflow_contiguous_positions(self._draft_monitors)
        self._mark_dirty()

    def _on_vrr_toggled(self, row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        if not mon:
            return
        mon["vrr"] = row.get_active()
        self._mark_dirty()

    def _on_position_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        mon = self._selected_monitor()
        idx = row.get_selected()
        if not mon or idx >= len(self._pos_options):
            return
        others = [m for m in self._draft_monitors if m["name"] != mon["name"] and m.get("enabled", True)]
        if not others:
            return
        anchor = next((m for m in others if m.get("primary")), others[0])
        aw, ah = displays.logical_size(anchor)
        mw, mh = displays.logical_size(mon)
        pos_key = self._pos_options[idx]

        mon["mirror_of"] = ""
        if pos_key == "right":
            mon["x"] = anchor["x"] + aw
            mon["y"] = anchor["y"]
            self._resolve_position_collisions(mon, pos_key)
            self._normalize_origins()
        elif pos_key == "left":
            mon["x"] = anchor["x"] - mw
            mon["y"] = anchor["y"]
            self._resolve_position_collisions(mon, pos_key)
            self._normalize_origins()
        elif pos_key == "above":
            mon["x"] = anchor["x"]
            mon["y"] = anchor["y"] - mh
            self._resolve_position_collisions(mon, pos_key)
            self._normalize_origins()
        elif pos_key == "below":
            mon["x"] = anchor["x"]
            mon["y"] = anchor["y"] + ah
            self._resolve_position_collisions(mon, pos_key)
            self._normalize_origins()
        elif pos_key == "mirror":
            # Prevent circular mirroring if anchor was previously mirroring mon
            if anchor.get("mirror_of") == mon["name"]:
                anchor["mirror_of"] = ""
            mon["x"] = anchor["x"]
            mon["y"] = anchor["y"]
            mon["mirror_of"] = anchor["name"]

        self._mark_dirty()

    def _resolve_position_collisions(self, mon: dict, direction: str) -> None:
        """Push a repositioned monitor past any existing monitors so 3+ monitor setups do not overlap."""
        mw, mh = displays.logical_size(mon)
        peers = [
            m for m in self._draft_monitors
            if m["name"] != mon["name"] and m.get("enabled", True) and not m.get("mirror_of")
        ]
        for _ in range(len(peers) + 1):
            collided = False
            for o in peers:
                ow, oh = displays.logical_size(o)
                ox1, oy1, ox2, oy2 = o["x"], o["y"], o["x"] + ow, o["y"] + oh
                mx1, my1, mx2, my2 = mon["x"], mon["y"], mon["x"] + mw, mon["y"] + mh
                if mx1 < ox2 and mx2 > ox1 and my1 < oy2 and my2 > oy1:
                    collided = True
                    if direction == "right":
                        mon["x"] = ox2
                    elif direction == "left":
                        mon["x"] = ox1 - mw
                    elif direction == "below":
                        mon["y"] = oy2
                    elif direction == "above":
                        mon["y"] = oy1 - mh
                    break
            if not collided:
                break

    def _normalize_origins(self) -> None:
        enabled = [m for m in self._draft_monitors if m.get("enabled", True)]
        if not enabled:
            return
        min_x = min(m["x"] for m in enabled)
        min_y = min(m["y"] for m in enabled)
        if min_x != 0 or min_y != 0:
            for m in enabled:
                m["x"] -= min_x
                m["y"] -= min_y

    def _on_reset_clicked(self, _btn) -> None:
        self._draft_monitors = displays.clone_monitors(self._original_monitors)
        self._dirty = False
        self._sync_all_ui()
        self.app._show_toast("Reverted unsaved display changes")

    def _on_copy_config_clicked(self, _btn) -> None:
        if not self.backend:
            return
        snippet = self.backend.format_config_snippet(self._draft_monitors)
        if not snippet:
            return
        display = Gdk.Display.get_default()
        if display:
            display.get_clipboard().set(GObject.Value(str, snippet))
            self.app._show_toast("Display config copied to clipboard")

    def _on_save_toggled(self, _row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        self._dirty = True
        self._update_action_buttons()

    # ── Safe Apply + 15-Second Auto-Revert Dialog ──────────────────────────────

    def _on_apply_clicked(self, _btn) -> None:
        if not self.backend or not self.backend.can_apply or self._applying:
            return

        previous = displays.clone_monitors(self._original_monitors)
        proposed = displays.clone_monitors(self._draft_monitors)

        # If only the Save Across Reboots switch changed, skip live modeset and revert dialog
        if proposed == previous:
            should_save = bool(
                getattr(self.backend, "can_save_file", False) and self.row_save.get_active()
            )
            has_saved = bool(hasattr(self.backend, "has_saved_file") and self.backend.has_saved_file())
            if should_save and hasattr(self.backend, "save_config_file"):
                self._applying = True
                self._update_action_buttons()

                def save_worker():
                    try:
                        ok_s, msg_s = self.backend.save_config_file(proposed, link_main=True)
                    except Exception as e:
                        ok_s, msg_s = False, str(e)
                    GLib.idle_add(self._on_save_only_finished, ok_s, msg_s)

                threading.Thread(target=save_worker, daemon=True).start()
                return

            if not should_save and has_saved and hasattr(self.backend, "remove_saved_file"):
                self._applying = True
                self._update_action_buttons()

                def remove_worker():
                    try:
                        ok_r, removed, err_r = self.backend.remove_saved_file()
                        msg_r = "Removed saved display config" if (ok_r and removed) else (err_r or "No managed display config to remove")
                    except Exception as e:
                        ok_r, msg_r = False, str(e)
                    GLib.idle_add(self._on_save_only_finished, ok_r, msg_r)

                threading.Thread(target=remove_worker, daemon=True).start()
                return

            self._dirty = False
            self._update_action_buttons()
            self.app._show_toast("No display changes to apply")
            return

        self._applying = True
        self._update_action_buttons()

        def worker():
            try:
                ok, err = self.backend.apply(proposed, persistent=False)
            except Exception as e:
                ok, err = False, str(e)
            GLib.idle_add(self._on_apply_finished, ok, err, previous, proposed)

        threading.Thread(target=worker, daemon=True).start()

    def _on_save_only_finished(self, ok: bool, msg: str) -> bool:
        self._applying = False
        if ok:
            self._dirty = False
        self._update_action_buttons()
        self.app._show_toast(msg if ok else f"Save failed: {msg}")
        return False

    def _on_apply_finished(self, ok: bool, err: str, previous: list[dict], proposed: list[dict]) -> bool:
        self._applying = False
        if not ok:
            self._update_action_buttons()
            self.app._show_toast(f"Failed to apply display settings: {err}")
            return False

        self._show_keep_changes_dialog(previous, proposed)
        return False

    def _show_keep_changes_dialog(self, previous: list[dict], proposed: list[dict]) -> None:
        self._cancel_revert_timer()
        self._pending_revert_monitors = previous
        remaining = {"sec": 15}
        decided = {"done": False}

        dialog = Adw.AlertDialog.new(
            "Keep Display Settings?",
            "Reverting to your previous display settings in 15 seconds.",
        )
        dialog.add_response("revert", "Revert Settings")
        dialog.add_response("keep", "Keep Changes")
        dialog.set_default_response("revert")
        dialog.set_close_response("revert")
        dialog.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)

        def do_revert():
            if decided["done"]:
                return
            decided["done"] = True
            self._pending_revert_monitors = None
            self._cancel_revert_timer()
            self._applying = True
            self._update_action_buttons()
            self.app._show_toast("Reverting display settings…")

            def worker():
                try:
                    ok_r, err_r = self.backend.apply(previous, persistent=False)
                except Exception as e:
                    ok_r, err_r = False, str(e)
                GLib.idle_add(self._after_revert, ok_r, err_r)

            t = threading.Thread(target=worker, daemon=True)
            self._revert_thread = t
            t.start()

        def do_keep():
            if decided["done"]:
                return
            decided["done"] = True
            self._pending_revert_monitors = None
            self._cancel_revert_timer()
            self._applying = True
            self._update_action_buttons()
            should_save = bool(
                self.backend
                and getattr(self.backend, "can_save_file", False)
                and self.row_save.get_active()
            )

            def worker():
                save_msg = ""
                try:
                    if should_save and hasattr(self.backend, "save_config_file"):
                        ok_s, msg_s = self.backend.save_config_file(proposed, link_main=True)
                        save_msg = msg_s if ok_s else f"Applied live, but save failed: {msg_s}"
                    elif not should_save and hasattr(self.backend, "remove_saved_file"):
                        ok_r, removed, err_r = self.backend.remove_saved_file()
                        if ok_r and removed:
                            save_msg = "Applied live and removed old saved display config"
                        elif not ok_r and err_r:
                            save_msg = f"Applied live, but could not remove saved config: {err_r}"
                except Exception as e:
                    save_msg = f"Applied live, but save failed: {e}"
                GLib.idle_add(self._after_keep, save_msg)

            t = threading.Thread(target=worker, daemon=True)
            self._revert_thread = t
            t.start()

        def on_response(_d, response):
            if response == "keep":
                do_keep()
            else:
                do_revert()

        def on_tick() -> bool:
            if decided["done"]:
                self._revert_timer_id = None
                return False
            remaining["sec"] -= 1
            if remaining["sec"] <= 0:
                self._revert_timer_id = None
                dialog.close()
                do_revert()
                return False
            sec = remaining["sec"]
            unit = "second" if sec == 1 else "seconds"
            dialog.set_body(f"Reverting to your previous display settings in {sec} {unit}.")
            return True

        dialog.connect("response", on_response)
        self._revert_timer_id = GLib.timeout_add_seconds(1, on_tick)
        dialog.present(self.app.win)

    def _after_keep(self, save_msg: str = "") -> bool:
        self._applying = False
        self._update_action_buttons()
        self.app._show_toast(save_msg or "Display settings applied")
        self.refresh_async()
        return False

    def _after_revert(self, ok: bool = True, err: str = "") -> bool:
        self._applying = False
        self._update_action_buttons()
        if ok:
            self.app._show_toast("Reverted to previous display settings")
        else:
            self.app._show_toast(f"Could not revert display settings: {err}")
        self.refresh_async()
        return False

    def _cancel_revert_timer(self) -> None:
        if self._revert_timer_id is not None:
            GLib.source_remove(self._revert_timer_id)
            self._revert_timer_id = None

    # ── Laptop Brightness Handler ──────────────────────────────────────────────

    def _on_brightness_changed(self, scale: Gtk.Scale) -> None:
        if self._updating or not self._backlight:
            return
        pct = int(round(scale.get_value()))
        self.br_badge.set_text(f"{pct}%")

        if self._brightness_timer is not None:
            GLib.source_remove(self._brightness_timer)

        dev = self._backlight["device"]
        max_val = self._backlight["max"]

        def fire() -> bool:
            self._brightness_timer = None
            threading.Thread(
                target=displays.set_backlight_percent,
                args=(dev, max_val, pct),
                daemon=True,
            ).start()
            return False

        self._brightness_timer = GLib.timeout_add(45, fire)

    def cleanup(self) -> None:
        if self._nl_timer is not None:
            GLib.source_remove(self._nl_timer)
            self._nl_timer = None
        if self._brightness_timer is not None:
            GLib.source_remove(self._brightness_timer)
            self._brightness_timer = None
        self._cancel_revert_timer()
        # If a revert thread is already mid-flight (e.g. window closed during countdown), wait for it
        rev_t = getattr(self, "_revert_thread", None)
        if rev_t is not None and rev_t.is_alive():
            rev_t.join(timeout=5.0)
        # If the app closes while an unconfirmed display change is active, revert safely!
        if self._pending_revert_monitors is not None and self.backend and self.backend.can_apply:
            prev = self._pending_revert_monitors
            self._pending_revert_monitors = None
            try:
                self.backend.apply(prev, persistent=False)
            except Exception:
                pass
        if self._sync_idle_id is not None:
            GLib.source_remove(self._sync_idle_id)
            self._sync_idle_id = None
        if self._brightness_timer is not None:
            GLib.source_remove(self._brightness_timer)
            self._brightness_timer = None
