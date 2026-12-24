"""Clean Wallpaper picker & gallery page for arch-gtk."""
import os
import threading

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

import pkg_install
import wallpaper


class WallpaperPageController:
    """Manages wallpaper preview, image/folder picking, thumbnail gallery, and multi-DE apply."""

    def __init__(self, app):
        self.app = app
        self._backend: dict = {}
        self._selected_path: str = ""
        self._folder: str = self.app.ui_settings.get("wallpaper_folder", "")
        self._fit_mode: str = "cover"
        self._refreshing = False
        self._applying = False
        self._save_switch_initialized = False
        self._thumb_gen = 0
        self._thumb_buttons: dict[str, Gtk.Button] = {}
        self._thumb_pics: dict[str, Gtk.Picture] = {}

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("wallpaper")
        scrolled.get_title = lambda: "Wallpaper"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: No wallpaper daemon installed (e.g. fresh WM install)
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("preferences-desktop-wallpaper-symbolic")
        self.status_page.set_title("No Wallpaper Daemon Found")
        self.status_page.set_description(
            "Install a lightweight wallpaper daemon to set desktop backgrounds on your window manager."
        )
        self.unavail_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.unavail_actions.set_halign(Gtk.Align.CENTER)
        self.status_page.set_child(self.unavail_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Wallpaper UI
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
        self.status_pill = Gtk.Label(label="● Wallpaper")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("preferences-desktop-wallpaper-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Wallpaper")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Backend")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Detecting…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(32)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)

        # ── Preview Card ───────────────────────────────────────────────────────
        preview_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        preview_card.add_css_class("audio-volume-card")

        self.preview_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.preview_frame.add_css_class("wallpaper-preview-box")
        self.preview_frame.set_overflow(Gtk.Overflow.HIDDEN)
        self.preview_frame.set_size_request(-1, 250)

        self.preview_picture = Gtk.Picture()
        self.preview_picture.set_content_fit(Gtk.ContentFit.COVER)
        self.preview_picture.set_can_shrink(True)
        self.preview_picture.set_vexpand(True)
        self.preview_picture.set_hexpand(True)
        self.preview_picture.set_visible(False)
        self.preview_frame.append(self.preview_picture)

        self.preview_placeholder = Gtk.Label(label="Select an image below or click Choose Image")
        self.preview_placeholder.add_css_class("audio-device-subtitle")
        self.preview_placeholder.set_vexpand(True)
        self.preview_placeholder.set_halign(Gtk.Align.CENTER)
        self.preview_placeholder.set_valign(Gtk.Align.CENTER)
        self.preview_frame.append(self.preview_placeholder)
        preview_card.append(self.preview_frame)

        # File info + Choose Image + Apply bar
        info_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        info_bar.set_valign(Gtk.Align.CENTER)

        name_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name_col.set_hexpand(True)
        self.selected_name_lbl = Gtk.Label(label="No image selected")
        self.selected_name_lbl.add_css_class("audio-device-title")
        self.selected_name_lbl.set_halign(Gtk.Align.START)
        self.selected_name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        name_col.append(self.selected_name_lbl)

        self.selected_meta_lbl = Gtk.Label(label="")
        self.selected_meta_lbl.add_css_class("audio-device-subtitle")
        self.selected_meta_lbl.set_halign(Gtk.Align.START)
        self.selected_meta_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name_col.append(self.selected_meta_lbl)
        info_bar.append(name_col)

        btn_choose = Gtk.Button(label="Choose Image…")
        btn_choose.add_css_class("net-action-btn")
        btn_choose.add_css_class("pill")
        btn_choose.set_valign(Gtk.Align.CENTER)
        btn_choose.connect("clicked", self._on_choose_image_clicked)
        info_bar.append(btn_choose)

        self.btn_apply = Gtk.Button(label="Apply Wallpaper")
        self.btn_apply.add_css_class("apply-btn")
        self.btn_apply.set_valign(Gtk.Align.CENTER)
        self.btn_apply.set_sensitive(False)
        self.btn_apply.connect("clicked", self._on_apply_clicked)
        info_bar.append(self.btn_apply)
        preview_card.append(info_bar)

        main_box.append(preview_card)

        # ── Fit Mode & Save Options ────────────────────────────────────────────
        grp_opts = Adw.PreferencesGroup()

        self.row_fit = Adw.ComboRow()
        self.row_fit.set_use_markup(False)
        self.row_fit.set_title("Fit Mode")
        self.row_fit.set_subtitle("How the image fills your display")
        self.row_fit.set_icon_name("view-fullscreen-symbolic")
        self.row_fit.set_model(Gtk.StringList.new([lbl for _, lbl in wallpaper.FIT_MODES]))
        self.row_fit.connect("notify::selected", self._on_fit_selected)
        grp_opts.add(self.row_fit)

        self.row_save = Adw.SwitchRow()
        self.row_save.set_use_markup(False)
        self.row_save.set_title("Save Across Reboots")
        self.row_save.set_subtitle("Write wallpaper config (opt-in)")
        self.row_save.set_active(False)
        self.row_save.set_visible(False)
        grp_opts.add(self.row_save)

        self.row_daemon_hint = Adw.ActionRow()
        self.row_daemon_hint.set_use_markup(False)
        self.row_daemon_hint.set_title("Automatic Restore")
        self.row_daemon_hint.set_subtitle("")
        self.row_daemon_hint.set_icon_name("dialog-information-symbolic")
        self.row_daemon_hint.set_visible(False)
        grp_opts.add(self.row_daemon_hint)

        main_box.append(grp_opts)

        # ── Gallery Section ────────────────────────────────────────────────────
        gal_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        gal_hdr.add_css_class("section-title-box")

        gal_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        gal_left.set_hexpand(True)
        gal_left.set_valign(Gtk.Align.CENTER)
        ic = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        ic.add_css_class("category-icon")
        gal_left.append(ic)
        self.gallery_title_lbl = Gtk.Label(label="Wallpapers")
        self.gallery_title_lbl.add_css_class("section-title-label")
        gal_left.append(self.gallery_title_lbl)
        gal_hdr.append(gal_left)

        btn_folder = Gtk.Button(label="Change Folder…")
        btn_folder.add_css_class("net-action-btn")
        btn_folder.add_css_class("pill")
        btn_folder.set_valign(Gtk.Align.CENTER)
        btn_folder.connect("clicked", self._on_choose_folder_clicked)
        gal_hdr.append(btn_folder)
        main_box.append(gal_hdr)

        self.gallery_flow = Gtk.FlowBox()
        self.gallery_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.gallery_flow.set_homogeneous(True)
        self.gallery_flow.set_column_spacing(12)
        self.gallery_flow.set_row_spacing(12)
        self.gallery_flow.set_min_children_per_line(3)
        self.gallery_flow.set_max_children_per_line(4)
        main_box.append(self.gallery_flow)

        self.gallery_empty = Gtk.Label(label="No images found in this folder — click Change Folder or Choose Image above.")
        self.gallery_empty.add_css_class("audio-device-subtitle")
        self.gallery_empty.set_margin_top(12)
        self.gallery_empty.set_visible(False)
        main_box.append(self.gallery_empty)

        return scrolled

    # ── Async Loading ──────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self._pending_refresh = False
        folder = self._folder

        def worker():
            try:
                backend = wallpaper.detect_wallpaper_backend()
                cur = wallpaper.get_current_wallpaper(backend["id"]) if backend["available"] else ""
                used_dir, images = wallpaper.scan_wallpapers(folder)
            except Exception as e:
                backend = {"available": False, "id": "none", "label": "Error", "can_save": False, "save_label": "", "save_managed": False}
                cur, used_dir, images = "", folder or os.path.expanduser("~"), []
            GLib.idle_add(self._apply_state, backend, cur, used_dir, images)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, backend: dict, current_path: str, used_dir: str, images: list[str]) -> bool:
        self._refreshing = False
        self._backend = backend

        if not backend.get("available"):
            while child := self.unavail_actions.get_first_child():
                self.unavail_actions.remove(child)

            if backend.get("id") == "managed_de":
                de_label = backend.get("label", "your desktop environment")
                self.status_page.set_title(f"Managed by {de_label}")
                self.status_page.set_description(
                    f"Desktop wallpaper is managed natively by {de_label}. "
                    "arch-gtk focuses on Wayland window managers (Hyprland, Sway, Niri, wlroots) — "
                    "all other tabs like Dashboard, System Info, Arch Updates, Services, Network, Audio, and Storage work normally."
                )
                self.stack.set_visible_child_name("unavailable")
                return False

            self.status_page.set_title("No Wallpaper Daemon Found")
            self.status_page.set_description(
                "Install any one wallpaper daemon below to set desktop backgrounds on your window manager."
            )

            if backend.get("is_hypr"):
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install hyprpaper", ["hyprpaper"], suggested=True)
                )
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install awww", ["awww"], suggested=False)
                )
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install swaybg", ["swaybg"], suggested=False)
                )
            elif backend.get("is_wayland"):
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install awww", ["awww"], suggested=True)
                )
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install swaybg", ["swaybg"], suggested=False)
                )
            else:
                self.unavail_actions.append(
                    pkg_install.make_install_button(self.app, "Install feh", ["feh"], suggested=True)
                )

            btn_retry = Gtk.Button(label="Retry")
            btn_retry.add_css_class("net-action-btn")
            btn_retry.add_css_class("pill")
            btn_retry.connect("clicked", lambda _b: self.refresh_async())
            self.unavail_actions.append(btn_retry)

            self.stack.set_visible_child_name("unavailable")
            return False

        self.stack.set_visible_child_name("ready")
        self.hero_badge.set_label(backend.get("label", "Wallpaper"))

        can_save = bool(backend.get("can_save"))
        self.row_save.set_visible(can_save)
        if can_save:
            self.row_save.set_subtitle(backend.get("save_label", "Save across reboots"))
            if not self._save_switch_initialized:
                self.row_save.set_active(bool(backend.get("save_managed")))
                self._save_switch_initialized = True

        bid = backend.get("id", "")
        if bid in ("awww", "swww"):
            self.row_daemon_hint.set_subtitle(
                f"{bid}-daemon caches your last wallpaper automatically (make sure {bid}-daemon starts with your WM)."
            )
            self.row_daemon_hint.set_visible(True)
        else:
            self.row_daemon_hint.set_visible(False)

        home = os.path.expanduser("~")
        short_dir = "~" + used_dir[len(home):] if (used_dir == home or used_dir.startswith(home + os.sep)) else used_dir
        self.gallery_title_lbl.set_label(f"Gallery ({short_dir})")

        if current_path and not self._selected_path:
            self._set_selected_image(current_path)
        elif not self._selected_path and images:
            self._set_selected_image(images[0])

        self._load_gallery_async(images)
        if getattr(self, "_pending_refresh", False):
            self.refresh_async()
        return False

    def _set_selected_image(self, path: str) -> None:
        self._selected_path = path
        self.btn_apply.set_sensitive(bool(path))

        target_real = os.path.realpath(path) if path else ""
        for p, btn in self._thumb_buttons.items():
            if target_real and os.path.realpath(p) == target_real:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

        if not path or not os.path.isfile(path):
            self.preview_picture.set_visible(False)
            self.preview_placeholder.set_visible(True)
            self.selected_name_lbl.set_label("No image selected")
            self.selected_meta_lbl.set_label("")
            return

        self.selected_name_lbl.set_label(os.path.basename(path))
        home = os.path.expanduser("~")
        short_path = "~" + path[len(home):] if (path == home or path.startswith(home + os.sep)) else path
        self.selected_meta_lbl.set_label(short_path)

        def load_preview():
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 960, 420, True)
                GLib.idle_add(self._apply_preview_pixbuf, path, pb)
            except Exception:
                GLib.idle_add(self._apply_preview_pixbuf, path, None)

        threading.Thread(target=load_preview, daemon=True).start()

    def _apply_preview_pixbuf(self, path: str, pb: GdkPixbuf.Pixbuf | None) -> bool:
        if path != self._selected_path:
            return False
        if pb is not None:
            tex = Gdk.Texture.new_for_pixbuf(pb)
            self.preview_picture.set_paintable(tex)
            self.preview_picture.set_visible(True)
            self.preview_placeholder.set_visible(False)
        else:
            self.preview_picture.set_visible(False)
            self.preview_placeholder.set_visible(True)
        return False

    def _load_gallery_async(self, images: list[str]) -> None:
        self._thumb_gen += 1
        gen = self._thumb_gen
        self._thumb_buttons.clear()
        self._thumb_pics.clear()

        while child := self.gallery_flow.get_first_child():
            self.gallery_flow.remove(child)

        self.gallery_empty.set_visible(not images)
        if not images:
            return

        # Build lightweight placeholder tiles first, then decode scaled thumbnails off the main thread
        target_paths: list[str] = []
        sel_real = os.path.realpath(self._selected_path) if self._selected_path else ""

        for img_path in images:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("wallpaper-thumb-btn")
            if sel_real and os.path.realpath(img_path) == sel_real:
                btn.add_css_class("selected")
            btn.set_tooltip_text(os.path.basename(img_path))

            pic = Gtk.Picture()
            pic.set_content_fit(Gtk.ContentFit.COVER)
            pic.set_can_shrink(True)
            pic.set_size_request(180, 108)
            btn.set_child(pic)
            btn.set_overflow(Gtk.Overflow.HIDDEN)
            btn.connect("clicked", lambda _b, p=img_path: self._set_selected_image(p))

            self.gallery_flow.append(btn)
            self._thumb_buttons[img_path] = btn
            self._thumb_pics[img_path] = pic
            target_paths.append(img_path)

        def worker():
            for img_path in target_paths:
                if gen != self._thumb_gen:
                    return
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(img_path, 240, 144, True)
                    if pb:
                        GLib.idle_add(self._set_thumb_pb, gen, img_path, pb)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _set_thumb_pb(self, gen: int, img_path: str, pb: GdkPixbuf.Pixbuf) -> bool:
        if gen == self._thumb_gen:
            pic = self._thumb_pics.get(img_path)
            if pic is not None:
                pic.set_paintable(Gdk.Texture.new_for_pixbuf(pb))
        return False

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_fit_selected(self, combo: Adw.ComboRow, _spec) -> None:
        idx = combo.get_selected()
        if 0 <= idx < len(wallpaper.FIT_MODES):
            self._fit_mode = wallpaper.FIT_MODES[idx][0]
            fit_map = {
                "cover": Gtk.ContentFit.COVER,
                "contain": Gtk.ContentFit.CONTAIN,
                "fill": Gtk.ContentFit.FILL,
                "tile": Gtk.ContentFit.COVER,
            }
            self.preview_picture.set_content_fit(fit_map.get(self._fit_mode, Gtk.ContentFit.COVER))

    def _on_choose_image_clicked(self, _btn) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose Wallpaper Image")

        flt = Gtk.FileFilter()
        flt.set_name("Images (PNG, JPG, WebP, BMP)")
        for mime in ("image/png", "image/jpeg", "image/webp", "image/bmp"):
            flt.add_mime_type(mime)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dialog.set_filters(filters)

        def on_done(dlg, result):
            try:
                gfile = dlg.open_finish(result)
                if gfile and gfile.get_path():
                    self._set_selected_image(gfile.get_path())
            except GLib.Error:
                pass

        dialog.open(self.app.win, None, on_done)

    def _on_choose_folder_clicked(self, _btn) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose Wallpapers Folder")

        def on_done(dlg, result):
            try:
                gfile = dlg.select_folder_finish(result)
                if gfile and gfile.get_path():
                    self._folder = gfile.get_path()
                    self.app.ui_settings["wallpaper_folder"] = self._folder
                    self.app._save_ui_settings()
                    self.refresh_async()
            except GLib.Error:
                pass

        dialog.select_folder(self.app.win, None, on_done)

    def _on_apply_clicked(self, _btn) -> None:
        if self._applying or not self._selected_path:
            return
        backend_id = self._backend.get("id", "none")
        path = self._selected_path
        fit_mode = self._fit_mode
        save = bool(self._backend.get("can_save") and self.row_save.get_active())

        self._applying = True
        self.btn_apply.set_sensitive(False)

        def worker():
            try:
                ok, msg = wallpaper.apply_wallpaper(backend_id, path, fit_mode=fit_mode, save=save)
            except Exception as e:
                ok, msg = False, str(e)
            GLib.idle_add(self._on_apply_done, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_done(self, ok: bool, msg: str) -> bool:
        self._applying = False
        self.btn_apply.set_sensitive(bool(self._selected_path))
        self.app._show_toast(msg)
        return False
