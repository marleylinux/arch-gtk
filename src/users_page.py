"""Users & Host settings page (hostname, login shell, groups, password) for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import users
from widgets import _build_section_header, append_de_notice_if_needed


class UsersPageController:
    """Manages user profile display, hostname editing, login shell switching, and password."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._refreshing = False
        self._updating = False
        self._shell_paths: list[str] = []
        self._shell_labels: list[str] = []

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("users")
        scrolled.get_title = lambda: "Users & Host"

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
        self.status_pill = Gtk.Label(label="● User")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("avatar-default-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        self.hero_title = Gtk.Label(label="Users & Host")
        self.hero_title.add_css_class("hero-title")
        self.hero_title.set_halign(Gtk.Align.START)
        text_box.append(self.hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Account")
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
        append_de_notice_if_needed(main_box, "User and device settings")

        # ── Device Hostname Section ────────────────────────────────────────────
        main_box.append(_build_section_header("Device Identity", "computer-symbolic"))

        grp_host = Adw.PreferencesGroup()
        self.row_hostname = Adw.ActionRow()
        self.row_hostname.set_use_markup(False)
        self.row_hostname.set_title("Device Hostname")
        self.row_hostname.set_subtitle("Detecting…")
        self.row_hostname.set_icon_name("network-server-symbolic")

        self.btn_edit_host = Gtk.Button(label="Rename")
        self.btn_edit_host.add_css_class("net-action-btn")
        self.btn_edit_host.add_css_class("pill")
        self.btn_edit_host.set_valign(Gtk.Align.CENTER)
        self.btn_edit_host.connect("clicked", self._on_rename_host_clicked)
        self.row_hostname.add_suffix(self.btn_edit_host)
        grp_host.add(self.row_hostname)
        main_box.append(grp_host)

        # ── User Account Section ───────────────────────────────────────────────
        main_box.append(_build_section_header("Account & Shell", "avatar-default-symbolic"))

        grp_user = Adw.PreferencesGroup()

        self.row_shell = Adw.ComboRow()
        self.row_shell.set_use_markup(False)
        self.row_shell.set_title("Default Login Shell")
        self.row_shell.set_subtitle("Shell launched for new login sessions (/etc/shells)")
        self.row_shell.set_icon_name("utilities-terminal-symbolic")
        self.row_shell.connect("notify::selected", self._on_shell_selected)
        grp_user.add(self.row_shell)

        self.row_home = Adw.ActionRow()
        self.row_home.set_use_markup(False)
        self.row_home.set_title("Home Directory")
        self.row_home.set_subtitle("—")
        self.row_home.set_icon_name("folder-open-symbolic")
        grp_user.add(self.row_home)

        self.row_password = Adw.ActionRow()
        self.row_password.set_use_markup(False)
        self.row_password.set_title("Account Password")
        self.row_password.set_subtitle("Opens `passwd` interactively in your terminal")
        self.row_password.set_icon_name("dialog-password-symbolic")
        btn_pw = Gtk.Button(label="Change Password")
        btn_pw.add_css_class("net-action-btn")
        btn_pw.add_css_class("pill")
        btn_pw.set_valign(Gtk.Align.CENTER)
        btn_pw.connect("clicked", self._on_change_password_clicked)
        self.row_password.add_suffix(btn_pw)
        grp_user.add(self.row_password)

        main_box.append(grp_user)

        # ── Groups Card ────────────────────────────────────────────────────────
        main_box.append(_build_section_header("User Groups", "system-users-symbolic"))

        groups_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        groups_card.add_css_class("audio-volume-card")

        grp_hint = Gtk.Label(label="Permissions and hardware access groups your user belongs to:")
        grp_hint.add_css_class("audio-device-subtitle")
        grp_hint.set_halign(Gtk.Align.START)
        groups_card.append(grp_hint)

        self.groups_flow = Gtk.FlowBox()
        self.groups_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.groups_flow.set_column_spacing(8)
        self.groups_flow.set_row_spacing(8)
        self.groups_flow.set_max_children_per_line(8)
        groups_card.append(self.groups_flow)
        main_box.append(groups_card)

        return scrolled

    # ── Async Data Loading ─────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            state = users.get_user_state()
            GLib.idle_add(self._apply_state, state)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict) -> bool:
        self._refreshing = False
        self._state = state

        username = state.get("username", "user")
        hostname = state.get("hostname", "archlinux")
        uid = state.get("uid", 1000)
        is_admin = bool(state.get("is_admin"))

        self.status_pill.set_label("● Administrator" if is_admin else "● Standard User")
        self.hero_title.set_label(state.get("full_name") or username)
        self.hero_badge.set_label(f"{username}@{hostname} • UID {uid}")

        self.row_hostname.set_subtitle(hostname)
        self.btn_edit_host.set_sensitive(bool(state.get("has_hostnamectl")) and not getattr(self, "_busy_host", False))
        self.row_home.set_subtitle(state.get("home", ""))

        # Shells ComboRow
        self._updating = True
        try:
            shells = state.get("shells") or []
            cur_shell = state.get("shell", "")
            labels = [f"{s['name']} ({s['path']})" for s in shells]
            paths = [s["path"] for s in shells]

            if labels != self._shell_labels:
                self._shell_labels = list(labels)
                self._shell_paths = list(paths)
                self.row_shell.set_model(Gtk.StringList.new(labels))
            else:
                self._shell_paths = list(paths)

            if paths:
                sel = paths.index(cur_shell) if cur_shell in paths else 0
                if self.row_shell.get_selected() != sel:
                    self.row_shell.set_selected(sel)
        finally:
            self._updating = False

        # Group pills
        while child := self.groups_flow.get_first_child():
            self.groups_flow.remove(child)
        for g in state.get("groups") or []:
            chip = Gtk.Label(label=g)
            if g in ("wheel", "sudo"):
                chip.add_css_class("connected-pill")
            else:
                chip.add_css_class("info-chip")
            self.groups_flow.append(chip)

        return False

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_rename_host_clicked(self, _btn) -> None:
        if getattr(self, "_busy_host", False):
            return
        current = self._state.get("hostname", "")
        dialog = Adw.AlertDialog.new(
            "Rename Device Hostname",
            "Enter a new hostname (letters, numbers, and hyphens only). Applies immediately via hostnamectl.",
        )
        entry = Gtk.Entry()
        entry.set_text(current)
        entry.set_placeholder_text("e.g. archlinux")
        dialog.set_extra_child(entry)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("apply", "Rename")
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"] or getattr(self, "_busy_host", False):
                return
            new_host = entry.get_text().strip()
            if new_host == current:
                submitted["done"] = True
                return
            ok_v, err_or_clean = users.validate_hostname(new_host)
            if not ok_v:
                self.app._show_toast(err_or_clean)
                return

            submitted["done"] = True
            self._busy_host = True
            self.btn_edit_host.set_sensitive(False)

            def worker():
                try:
                    ok, msg = users.set_hostname(err_or_clean)
                    state = users.get_user_state()
                except Exception as e:
                    ok, msg, state = False, str(e), self._state
                GLib.idle_add(self._on_host_done, ok, msg, state)

            threading.Thread(target=worker, daemon=True).start()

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

    def _on_host_done(self, ok: bool, msg: str, state: dict) -> bool:
        self._busy_host = False
        self.btn_edit_host.set_sensitive(bool(state.get("has_hostnamectl")))
        self.app._show_toast(msg)
        self._apply_state(state)
        if ok:
            self.app.current_stats["hostname"] = state.get("hostname", "")
            self.app._update_ui_values()
        return False

    def _on_shell_selected(self, combo: Adw.ComboRow, _spec) -> None:
        if self._updating or getattr(self, "_busy_shell", False):
            return
        idx = combo.get_selected()
        if idx < 0 or idx >= len(self._shell_paths):
            return
        new_shell = self._shell_paths[idx]
        if new_shell == self._state.get("shell"):
            return
        username = self._state.get("username", "")
        GLib.idle_add(self._apply_shell_async, username, new_shell)

    def _apply_shell_async(self, username: str, new_shell: str) -> bool:
        if getattr(self, "_busy_shell", False):
            return False
        self._busy_shell = True
        self.row_shell.set_sensitive(False)

        def worker():
            ok, msg = users.set_login_shell(username, new_shell)
            state = users.get_user_state()
            GLib.idle_add(self._on_shell_done, msg, state)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _on_shell_done(self, msg: str, state: dict) -> bool:
        self._busy_shell = False
        self.row_shell.set_sensitive(True)
        self.app._show_toast(msg)
        self._apply_state(state)
        return False

    def _on_change_password_clicked(self, _btn) -> None:
        ok, msg = users.launch_password_change_in_terminal()
        self.app._show_toast(msg)
