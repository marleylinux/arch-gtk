"""System Appearance page (GTK/Icon/Cursor themes, dark/light, fonts) for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import appearance
from widgets import _build_section_header, append_de_notice_if_needed, prevent_scroll_hijack


class AppearancePageController:
    """Manages GTK/Icon/Cursor theme switching, color scheme, fonts, and text scaling."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._draft: dict = dict(appearance.DEFAULT_APPEARANCE)
        self._refreshing = False
        self._applying = False
        self._updating = False

        self._combo_cache: dict[Adw.ComboRow, list[str]] = {}
        self._scheme_buttons: dict[str, Gtk.ToggleButton] = {}

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("appearance")
        scrolled.get_title = lambda: "Appearance"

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
        self.status_pill = Gtk.Label(label="● Dark")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("preferences-desktop-appearance-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Themes & Fonts")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Desktop Style")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="GTK3 • GTK4 • Cursors")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(34)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Theme and appearance settings")

        # ── Color Scheme Section ───────────────────────────────────────────────
        main_box.append(_build_section_header("Color Scheme", "weather-clear-night-symbolic"))

        scheme_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scheme_card.add_css_class("audio-volume-card")

        scheme_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        scheme_row.set_homogeneous(True)
        first_btn = None
        for key, label, icon_name in (
            ("default", "System Default", "preferences-desktop-appearance-symbolic"),
            ("prefer-light", "Light", "weather-clear-symbolic"),
            ("prefer-dark", "Dark", "weather-clear-night-symbolic"),
        ):
            btn = Gtk.ToggleButton()
            btn.add_css_class("filter-pill")
            btn.add_css_class("scheme-choice-btn")
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            inner.set_halign(Gtk.Align.CENTER)
            inner.append(Gtk.Image.new_from_icon_name(icon_name))
            inner.append(Gtk.Label(label=label))
            btn.set_child(inner)
            if first_btn is None:
                first_btn = btn
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_scheme_toggled, key)
            scheme_row.append(btn)
            self._scheme_buttons[key] = btn

        scheme_card.append(scheme_row)
        scheme_hint = Gtk.Label(
            label="Sets freedesktop color-scheme (gsettings) and gtk-application-prefer-dark-theme for GTK3 & GTK4 apps."
        )
        scheme_hint.add_css_class("audio-device-subtitle")
        scheme_hint.set_halign(Gtk.Align.START)
        scheme_hint.set_wrap(True)
        scheme_card.append(scheme_hint)
        main_box.append(scheme_card)

        # ── Themes, Icons & Cursor Section ─────────────────────────────────────
        main_box.append(_build_section_header("Themes, Icons & Cursor", "applications-graphics-symbolic"))

        grp_themes = Adw.PreferencesGroup()

        self.row_gtk_theme = Adw.ComboRow()
        self.row_gtk_theme.set_use_markup(False)
        self.row_gtk_theme.set_title("GTK Theme")
        self.row_gtk_theme.set_subtitle("Widget theme for GTK3 / GTK4 applications")
        self.row_gtk_theme.set_icon_name("preferences-desktop-appearance-symbolic")
        self.row_gtk_theme.connect("notify::selected", self._on_combo_changed, "gtk_theme", "gtk_themes")
        grp_themes.add(self.row_gtk_theme)

        self.row_icon_theme = Adw.ComboRow()
        self.row_icon_theme.set_use_markup(False)
        self.row_icon_theme.set_title("Icon Theme")
        self.row_icon_theme.set_subtitle("Application and folder icon pack")
        self.row_icon_theme.set_icon_name("applications-graphics-symbolic")
        self.row_icon_theme.connect("notify::selected", self._on_combo_changed, "icon_theme", "icon_themes")
        grp_themes.add(self.row_icon_theme)

        self.row_cursor_theme = Adw.ComboRow()
        self.row_cursor_theme.set_use_markup(False)
        self.row_cursor_theme.set_title("Cursor Theme")
        self.row_cursor_theme.set_subtitle("Updates GTK, XCursor default, and live WM cursor")
        self.row_cursor_theme.set_icon_name("input-mouse-symbolic")
        self.row_cursor_theme.connect("notify::selected", self._on_combo_changed, "cursor_theme", "cursor_themes")
        grp_themes.add(self.row_cursor_theme)

        self.row_cursor_size = Adw.ComboRow()
        self.row_cursor_size.set_use_markup(False)
        self.row_cursor_size.set_title("Cursor Size")
        self.row_cursor_size.set_subtitle("Pointer size in pixels")
        self.row_cursor_size.set_icon_name("input-mouse-symbolic")
        self.row_cursor_size.set_model(Gtk.StringList.new([f"{s} px" for s in appearance.CURSOR_SIZES]))
        self.row_cursor_size.connect("notify::selected", self._on_cursor_size_changed)
        grp_themes.add(self.row_cursor_size)

        main_box.append(grp_themes)

        # ── Fonts & Text Scaling Section ───────────────────────────────────────
        main_box.append(_build_section_header("Fonts & Scaling", "preferences-desktop-font-symbolic"))

        grp_fonts = Adw.PreferencesGroup()

        self.row_font_ui = self._make_font_row("Interface Font", "font_name")
        grp_fonts.add(self.row_font_ui)

        self.row_font_doc = self._make_font_row("Document Font", "document_font_name")
        grp_fonts.add(self.row_font_doc)

        self.row_font_mono = self._make_font_row("Monospace Font", "monospace_font_name")
        grp_fonts.add(self.row_font_mono)

        main_box.append(grp_fonts)

        # Text scaling card
        scale_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scale_card.add_css_class("audio-volume-card")
        scale_card.set_margin_top(12)

        sc_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sc_lbl = Gtk.Label(label="Text Scaling Factor")
        sc_lbl.add_css_class("audio-device-title")
        sc_lbl.set_hexpand(True)
        sc_lbl.set_halign(Gtk.Align.START)
        sc_top.append(sc_lbl)

        self.scale_badge = Gtk.Label(label="1.00×")
        self.scale_badge.add_css_class("audio-vol-badge")
        sc_top.append(self.scale_badge)
        scale_card.append(sc_top)

        self.text_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.80, 1.50, 0.05)
        self.text_scale.set_draw_value(False)
        self.text_scale.add_mark(1.0, Gtk.PositionType.BOTTOM, "100%")
        self.text_scale.connect("value-changed", self._on_text_scale_changed)
        prevent_scroll_hijack(self.text_scale)
        scale_card.append(self.text_scale)
        main_box.append(scale_card)

        # Bottom Action Bar
        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_bar.set_halign(Gtk.Align.END)
        btn_bar.set_margin_top(18)

        btn_reset = Gtk.Button(label="Reset Defaults")
        btn_reset.add_css_class("net-action-btn")
        btn_reset.add_css_class("pill")
        btn_reset.connect("clicked", self._on_reset_clicked)
        btn_bar.append(btn_reset)

        self.btn_apply = Gtk.Button(label="Apply Appearance")
        self.btn_apply.add_css_class("apply-btn")
        self.btn_apply.connect("clicked", self._on_apply_clicked)
        btn_bar.append(self.btn_apply)
        main_box.append(btn_bar)

        return scrolled

    def _make_font_row(self, title: str, key: str) -> Adw.ActionRow:
        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(title)
        row.set_subtitle(self._draft.get(key, ""))
        row.set_icon_name("preferences-desktop-font-symbolic")

        btn = Gtk.Button(label="Choose")
        btn.add_css_class("net-action-btn")
        btn.add_css_class("pill")
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", self._on_choose_font_clicked, key, title)
        row.add_suffix(btn)
        return row

    def _set_combo_options(self, combo: Adw.ComboRow, labels: list[str], selected_idx: int) -> None:
        if self._combo_cache.get(combo) != labels:
            self._combo_cache[combo] = list(labels)
            combo.set_model(Gtk.StringList.new(labels))
        idx = max(0, min(selected_idx, len(labels) - 1)) if labels else 0
        if combo.get_selected() != idx:
            combo.set_selected(idx)

    # ── Async Loading ──────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            try:
                state = appearance.get_appearance_state()
            except Exception:
                state = {"settings": dict(appearance.DEFAULT_APPEARANCE)}
            GLib.idle_add(self._apply_state, state)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict) -> bool:
        self._refreshing = False
        self._state = state
        self._draft = dict(state.get("settings") or appearance.DEFAULT_APPEARANCE)
        self._sync_ui_from_draft()
        return False

    def _sync_ui_from_draft(self) -> None:
        self._updating = True
        try:
            d = self._draft
            scheme = d.get("color_scheme", "prefer-dark")
            for k, btn in self._scheme_buttons.items():
                btn.set_active(k == scheme)

            scheme_lbl = {"prefer-dark": "● Dark", "prefer-light": "● Light", "default": "● System"}.get(scheme, "● Dark")
            self.status_pill.set_label(scheme_lbl)

            for combo, list_key, val_key in (
                (self.row_gtk_theme, "gtk_themes", "gtk_theme"),
                (self.row_icon_theme, "icon_themes", "icon_theme"),
                (self.row_cursor_theme, "cursor_themes", "cursor_theme"),
            ):
                opts = list(self._state.get(list_key) or ["Adwaita"])
                cur = d.get(val_key, "Adwaita")
                if cur and cur not in opts:
                    opts.insert(0, cur)
                    self._state[list_key] = opts
                idx = opts.index(cur) if cur in opts else 0
                self._set_combo_options(combo, opts, idx)

            csize = int(d.get("cursor_size", 24))
            closest_idx = min(range(len(appearance.CURSOR_SIZES)), key=lambda i: abs(appearance.CURSOR_SIZES[i] - csize))
            if self.row_cursor_size.get_selected() != closest_idx:
                self.row_cursor_size.set_selected(closest_idx)

            self.row_font_ui.set_subtitle(d.get("font_name", "Adwaita Sans 11"))
            self.row_font_doc.set_subtitle(d.get("document_font_name", "Adwaita Sans 12"))
            self.row_font_mono.set_subtitle(d.get("monospace_font_name", "Adwaita Mono 11"))

            ts = float(d.get("text_scaling_factor", 1.0))
            self.text_scale.set_value(ts)
            self.scale_badge.set_label(f"{ts:.2f}×")

            self.hero_badge.set_label(f"{d.get('gtk_theme', 'Adwaita')} • {d.get('icon_theme', 'Adwaita')}")
        finally:
            self._updating = False

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_scheme_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if self._updating or not btn.get_active():
            return
        self._draft["color_scheme"] = key
        scheme_lbl = {"prefer-dark": "● Dark", "prefer-light": "● Light", "default": "● System"}.get(key, "● Dark")
        self.status_pill.set_label(scheme_lbl)

    def _on_combo_changed(self, combo: Adw.ComboRow, _spec, val_key: str, list_key: str) -> None:
        if self._updating:
            return
        opts = self._state.get(list_key) or []
        idx = combo.get_selected()
        if 0 <= idx < len(opts):
            self._draft[val_key] = opts[idx]
            self.hero_badge.set_label(f"{self._draft.get('gtk_theme', 'Adwaita')} • {self._draft.get('icon_theme', 'Adwaita')}")

    def _on_cursor_size_changed(self, combo: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = combo.get_selected()
        if 0 <= idx < len(appearance.CURSOR_SIZES):
            self._draft["cursor_size"] = appearance.CURSOR_SIZES[idx]

    def _on_text_scale_changed(self, scale: Gtk.Scale) -> None:
        val = round(scale.get_value(), 2)
        self.scale_badge.set_label(f"{val:.2f}×")
        if not self._updating:
            self._draft["text_scaling_factor"] = val

    def _on_choose_font_clicked(self, _btn, key: str, title: str) -> None:
        dialog = Gtk.FontDialog()
        dialog.set_title(f"Choose {title}")
        cur_desc = Pango.FontDescription.from_string(self._draft.get(key, "Adwaita Sans 11"))

        def on_finish(dlg, result):
            try:
                desc = dlg.choose_font_finish(result)
                if desc:
                    font_str = desc.to_string()
                    self._draft[key] = font_str
                    self._sync_ui_from_draft()
            except GLib.Error:
                pass

        dialog.choose_font(self.app.win, cur_desc, None, on_finish)

    def _on_reset_clicked(self, _btn) -> None:
        self._draft = dict(appearance.DEFAULT_APPEARANCE)
        self._sync_ui_from_draft()
        self.app._show_toast("Reset appearance draft to Adwaita defaults (click Apply to save)")

    def _on_apply_clicked(self, _btn) -> None:
        if self._applying:
            return
        self._applying = True
        self.btn_apply.set_sensitive(False)
        cfg = dict(self._draft)

        def worker():
            try:
                ok, msg = appearance.apply_appearance(cfg)
            except Exception as e:
                ok, msg = False, str(e)
            GLib.idle_add(self._on_apply_done, cfg, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_done(self, cfg: dict, ok: bool, msg: str) -> bool:
        self._applying = False
        self.btn_apply.set_sensitive(True)
        if ok:
            # Also reflect Light / Dark preference live in arch-gtk itself
            sm = Adw.StyleManager.get_default()
            scheme = cfg.get("color_scheme", "prefer-dark")
            if scheme == "prefer-light":
                sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            elif scheme == "prefer-dark":
                sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            else:
                sm.set_color_scheme(Adw.ColorScheme.DEFAULT)
        self.app._show_toast(msg)
        return False
