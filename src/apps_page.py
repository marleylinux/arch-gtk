"""Default Applications & Startup Applications page for arch-gtk."""
import os
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import apps_backend
from constants import detect_full_de_settings
from widgets import _build_section_header, append_de_notice_if_needed


class AppsPageController:
    """Manages XDG Default Applications and ~/.config/autostart Startup Applications."""

    def __init__(self, app):
        self.app = app
        self._defaults: list[dict] = []
        self._startups: list[dict] = []
        self._refreshing = False
        self._updating = False

        self._default_rows: dict[str, Adw.ComboRow] = {}
        self._default_combo_cache: dict[str, list[str]] = {}
        self._default_ids: dict[str, list[str]] = {}
        self._default_mimes: dict[str, list[str]] = {}

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("apps")
        scrolled.get_title = lambda: "Apps"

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
        self.status_pill = Gtk.Label(label="● XDG")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("application-x-executable-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Apps & Startup")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Session")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Loading…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(34)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Default and startup app settings")

        # ── Default Applications Section ───────────────────────────────────────
        main_box.append(_build_section_header("Default Applications", "web-browser-symbolic"))

        grp_defaults = Adw.PreferencesGroup()
        for key, title, icon, mimes in apps_backend.DEFAULT_APP_CATEGORIES:
            row = Adw.ComboRow()
            row.set_use_markup(False)
            row.set_title(title)
            row.set_icon_name(icon)
            row.connect("notify::selected", self._on_default_selected, key)
            grp_defaults.add(row)
            self._default_rows[key] = row
            self._default_mimes[key] = mimes
        main_box.append(grp_defaults)

        # ── Startup Applications Section ───────────────────────────────────────
        startup_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        startup_hdr.add_css_class("section-title-box")

        left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        left.set_hexpand(True)
        left.set_valign(Gtk.Align.CENTER)
        ic = Gtk.Image.new_from_icon_name("system-run-symbolic")
        ic.add_css_class("category-icon")
        left.append(ic)
        lbl = Gtk.Label(label="Startup Applications")
        lbl.add_css_class("section-title-label")
        left.append(lbl)
        startup_hdr.append(left)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_valign(Gtk.Align.CENTER)

        btn_custom = Gtk.Button(label="Custom Command")
        btn_custom.add_css_class("net-action-btn")
        btn_custom.add_css_class("pill")
        btn_custom.set_tooltip_text("Add a custom shell command to run at login")
        btn_custom.connect("clicked", self._on_add_custom_clicked)
        actions.append(btn_custom)

        btn_add = Gtk.Button()
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add_box.append(Gtk.Label(label="Add App"))
        btn_add.set_child(add_box)
        btn_add.add_css_class("suggested-action")
        btn_add.add_css_class("pill")
        btn_add.set_tooltip_text("Pick an installed application to launch at login")
        btn_add.connect("clicked", self._on_add_app_clicked)
        actions.append(btn_add)

        startup_hdr.append(actions)
        main_box.append(startup_hdr)

        # Standalone Wayland WMs do not execute ~/.config/autostart unless launched via uwsm or dex
        if (
            not detect_full_de_settings()
            and os.environ.get("WAYLAND_DISPLAY")
            and not os.environ.get("UWSM_FINALIZE_VARNAMES")
        ):
            wm_note = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            wm_note.add_css_class("de-info-banner")
            ic_note = Gtk.Image.new_from_icon_name("dialog-information-symbolic")
            ic_note.set_valign(Gtk.Align.CENTER)
            wm_note.append(ic_note)
            lbl_note = Gtk.Label(
                label="Standalone Wayland window managers only run ~/.config/autostart entries if your session uses uwsm or a launcher like dex -a."
            )
            lbl_note.set_wrap(True)
            lbl_note.set_xalign(0.0)
            lbl_note.set_hexpand(True)
            wm_note.append(lbl_note)
            main_box.append(wm_note)

        self.startup_list = Gtk.ListBox()
        self.startup_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.startup_list.add_css_class("boxed-list")
        main_box.append(self.startup_list)

        return scrolled

    # ── Async Data Load ────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self._pending_refresh = False

        def worker():
            try:
                defaults = apps_backend.get_default_apps_state()
                startups = apps_backend.get_startup_apps()
            except Exception:
                defaults, startups = [], []
            GLib.idle_add(self._apply_state, defaults, startups)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, defaults: list[dict], startups: list[dict]) -> bool:
        self._refreshing = False
        self._defaults = defaults
        self._startups = startups

        enabled_count = sum(1 for s in startups if s["enabled"])
        self.hero_badge.set_label(f"{enabled_count} Startup Enabled • {len(startups)} Total")

        self._updating = True
        try:
            for item in defaults:
                key = item["key"]
                row = self._default_rows.get(key)
                if not row:
                    continue
                choices = item["choices"]
                if not choices:
                    labels = ["No compatible app installed"]
                    ids = [""]
                    row.set_sensitive(False)
                    sel = 0
                else:
                    labels = [c["name"] for c in choices]
                    ids = [c["id"] for c in choices]
                    row.set_sensitive(True)
                    sel = ids.index(item["default_id"]) if item["default_id"] in ids else 0

                if self._default_combo_cache.get(key) != labels:
                    self._default_combo_cache[key] = list(labels)
                    self._default_ids[key] = list(ids)
                    row.set_model(Gtk.StringList.new(labels))
                else:
                    self._default_ids[key] = list(ids)

                if row.get_selected() != sel:
                    row.set_selected(sel)

            self._render_startups()
        finally:
            self._updating = False
        if getattr(self, "_pending_refresh", False):
            self.refresh_async()
        return False

    def _render_startups(self) -> None:
        while child := self.startup_list.get_first_child():
            self.startup_list.remove(child)

        if not self._startups:
            empty = Adw.ActionRow()
            empty.set_use_markup(False)
            empty.set_title("No startup applications")
            empty.set_subtitle("Click Add App or Custom Command to launch apps automatically at login")
            empty.set_icon_name("system-run-symbolic")
            self.startup_list.append(empty)
            return

        for entry in self._startups:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(entry["name"])
            row.set_subtitle(entry["comment"] or entry["exec"] or entry["filename"])
            row.set_title_lines(1)
            row.set_subtitle_lines(1)
            raw_icon = entry.get("icon") or ""
            safe_icon = (
                raw_icon
                if raw_icon and "/" not in raw_icon
                else "application-x-executable-symbolic"
            )
            row.set_icon_name(safe_icon)

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.set_valign(Gtk.Align.CENTER)

            if entry.get("is_system"):
                chip = Gtk.Label(label="System")
                chip.add_css_class("info-chip")
                chip.set_tooltip_text("Provided by /etc/xdg/autostart — toggle switch to disable for your user")
                box.append(chip)

            sw = Gtk.Switch()
            sw.set_active(bool(entry["enabled"]))
            sw.set_valign(Gtk.Align.CENTER)
            sw.connect("state-set", self._on_startup_toggled, entry)
            box.append(sw)

            if not entry.get("is_system"):
                btn_del = Gtk.Button(icon_name="user-trash-symbolic")
                btn_del.add_css_class("flat")
                btn_del.add_css_class("destructive-action")
                btn_del.set_tooltip_text(f"Remove {entry['name']} from startup")
                btn_del.connect("clicked", self._on_remove_startup_clicked, entry)
                box.append(btn_del)

            row.add_suffix(box)
            self.startup_list.append(row)

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_default_selected(self, combo: Adw.ComboRow, _spec, key: str) -> None:
        if self._updating:
            return
        ids = self._default_ids.get(key) or []
        idx = combo.get_selected()
        if idx < 0 or idx >= len(ids) or not ids[idx]:
            return
        app_id = ids[idx]
        mimes = self._default_mimes.get(key) or []
        GLib.idle_add(self._apply_default_async, mimes, app_id)

    def _apply_default_async(self, mimes: list[str], app_id: str) -> bool:
        def worker():
            ok, msg = apps_backend.set_default_app_for_category(mimes, app_id)
            GLib.idle_add(self._on_default_apply_done, ok, msg)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _on_default_apply_done(self, ok: bool, msg: str) -> bool:
        self.app._show_toast(msg)
        if not ok:
            self.refresh_async()
        return False

    def _on_startup_toggled(self, switch: Gtk.Switch, state: bool, entry: dict) -> bool:
        if self._updating:
            return False
        switch.set_sensitive(False)

        def worker():
            ok, msg = apps_backend.set_startup_app_enabled(entry, state)
            GLib.idle_add(self._on_startup_change_done, msg)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _on_startup_change_done(self, msg: str) -> bool:
        self.app._show_toast(msg)
        self.refresh_async()
        return False

    def _on_remove_startup_clicked(self, _btn, entry: dict) -> None:
        dialog = Adw.AlertDialog.new(
            f"Remove {entry['name']} from startup?",
            "This deletes the autostart entry from ~/.config/autostart. The application itself will remain installed.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "remove":
                def worker():
                    ok, msg = apps_backend.remove_startup_app(entry)
                    GLib.idle_add(self._on_startup_change_done, msg)

                threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_add_app_clicked(self, _btn) -> None:
        dialog = Adw.Dialog()
        dialog.set_title("Add Startup Application")
        dialog.set_content_width(480)
        dialog.set_content_height(560)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(16)
        box.set_margin_end(16)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search installed applications…")
        box.append(search)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        scrolled.set_child(listbox)
        box.append(scrolled)

        toolbar.set_content(box)
        dialog.set_child(toolbar)

        all_apps = apps_backend.list_installable_apps()

        def populate(query: str = ""):
            while child := listbox.get_first_child():
                listbox.remove(child)
            q = query.strip().lower()
            matches = [
                a for a in all_apps
                if not q or q in a["name"].lower() or q in a["description"].lower()
            ]
            for a in matches[:100]:
                row = Adw.ActionRow()
                row.set_use_markup(False)
                row.set_title(a["name"])
                row.set_subtitle(a["description"] or a["id"])
                row.set_title_lines(1)
                row.set_subtitle_lines(1)
                row.set_activatable(True)
                row.connect("activated", lambda _r, item=a: pick_app(item))
                listbox.append(row)

            if not matches:
                empty = Adw.ActionRow()
                empty.set_title("No matching applications")
                empty.set_sensitive(False)
                listbox.append(empty)

        def pick_app(item: dict):
            dialog.close()

            def worker():
                ok, msg = apps_backend.add_startup_app_from_desktop(item)
                GLib.idle_add(self._on_startup_change_done, msg)

            threading.Thread(target=worker, daemon=True).start()

        search.connect("search-changed", lambda e: populate(e.get_text()))
        populate()
        dialog.present(self.app.win)

    def _on_add_custom_clicked(self, _btn) -> None:
        dialog = Adw.AlertDialog.new(
            "Add Custom Startup Command",
            "Create a startup entry inside ~/.config/autostart.",
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("Name (e.g. Syncthing)")
        box.append(name_entry)

        cmd_entry = Gtk.Entry()
        cmd_entry.set_placeholder_text("Command (e.g. /usr/bin/syncthing serve --no-browser)")
        box.append(cmd_entry)

        desc_entry = Gtk.Entry()
        desc_entry.set_placeholder_text("Comment (optional)")
        box.append(desc_entry)

        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add")
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"]:
                return
            name = name_entry.get_text().strip()
            cmd = cmd_entry.get_text().strip()
            desc = desc_entry.get_text().strip()
            if not name or not cmd:
                self.app._show_toast("Please enter both a Name and a Command")
                return
            submitted["done"] = True

            def worker():
                ok, msg = apps_backend.add_custom_startup_app(name, cmd, desc)
                GLib.idle_add(self._on_startup_change_done, msg)

            threading.Thread(target=worker, daemon=True).start()

        def on_enter(_e):
            if not submitted["done"]:
                submit()
                if submitted["done"]:
                    dialog.close()

        name_entry.connect("activate", on_enter)
        cmd_entry.connect("activate", on_enter)
        desc_entry.connect("activate", on_enter)

        def on_response(_d, response):
            if response == "add":
                submit()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)
