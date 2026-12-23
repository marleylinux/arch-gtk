"""Systemd services management and journald log viewer page for arch-gtk."""
import threading

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

import services
from widgets import _build_section_header

MAX_VISIBLE_ROWS = 120


class ServicesPageController:
    """Manages systemd service listing, filtering, actions, and journal logs."""

    def __init__(self, app):
        self.app = app
        self._scope = "system"
        self._filter = "all"
        self._search_text = ""
        self._show_all = False
        self._services: list[dict] = []
        self._counts: dict = {"total": 0, "active": 0, "failed": 0, "enabled": 0}
        self._failed_by_scope: dict[str, int] = {"system": 0, "user": 0}
        self._busy_units: set[str] = set()
        self._refreshing = False
        self._pending_refresh = False
        self._updating = False

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("services")
        scrolled.get_title = lambda: "Services"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("system-run-symbolic")
        self.status_page.set_title("Systemd Unavailable")
        self.status_page.set_description("Could not query systemd services on this machine.")

        unavail_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        unavail_btns.set_halign(Gtk.Align.CENTER)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.add_css_class("suggested-action")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async())
        unavail_btns.append(btn_retry)

        self.btn_back_system = Gtk.Button(label="Switch to System Services")
        self.btn_back_system.add_css_class("net-action-btn")
        self.btn_back_system.add_css_class("pill")
        self.btn_back_system.set_visible(False)
        self.btn_back_system.connect("clicked", self._on_back_to_system_clicked)
        unavail_btns.append(self.btn_back_system)

        self.status_page.set_child(unavail_btns)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Services UI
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
        self.status_pill = Gtk.Label(label="● Systemd")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("system-run-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Services")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Systemd")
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

        # Controls card (Scope switch + Search + Filter pills)
        controls_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        controls_card.add_css_class("audio-volume-card")

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top_bar.set_valign(Gtk.Align.CENTER)

        scope_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        scope_box.add_css_class("linked")
        self.btn_scope_system = Gtk.ToggleButton(label="System")
        self.btn_scope_system.set_active(True)
        self.btn_scope_system.set_tooltip_text("System-wide units (uses Polkit for changes)")
        self.btn_scope_user = Gtk.ToggleButton(label="User")
        self.btn_scope_user.set_group(self.btn_scope_system)
        self.btn_scope_user.set_tooltip_text("Your user session units (no password required)")
        self.btn_scope_system.connect("toggled", self._on_scope_toggled, "system")
        self.btn_scope_user.connect("toggled", self._on_scope_toggled, "user")
        scope_box.append(self.btn_scope_system)
        scope_box.append(self.btn_scope_user)
        top_bar.append(scope_box)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_hexpand(True)
        self.search_entry.set_placeholder_text("Search services by name or description…")
        self.search_entry.connect("search-changed", self._on_search_changed)
        top_bar.append(self.search_entry)

        self.spinner = Gtk.Spinner()
        self.spinner.set_visible(False)
        top_bar.append(self.spinner)

        btn_refresh = Gtk.Button(icon_name="view-refresh-symbolic")
        btn_refresh.add_css_class("flat")
        btn_refresh.set_tooltip_text("Reload service list")
        btn_refresh.connect("clicked", lambda _b: self.refresh_async())
        top_bar.append(btn_refresh)
        controls_card.append(top_bar)

        # Filter pills row
        filter_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._filter_buttons: dict[str, Gtk.ToggleButton] = {}
        first_btn = None
        for key, label in (
            ("all", "All"),
            ("running", "Running"),
            ("failed", "Failed"),
            ("enabled", "Enabled"),
        ):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("filter-pill")
            if first_btn is None:
                first_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_filter_toggled, key)
            filter_row.append(btn)
            self._filter_buttons[key] = btn

        self.filter_count_lbl = Gtk.Label(label="")
        self.filter_count_lbl.add_css_class("audio-device-subtitle")
        self.filter_count_lbl.set_hexpand(True)
        self.filter_count_lbl.set_halign(Gtk.Align.END)
        filter_row.append(self.filter_count_lbl)

        controls_card.append(filter_row)
        main_box.append(controls_card)

        # Services list header + boxed list
        main_box.append(_build_section_header("Units", "emblem-system-symbolic"))

        self.services_list = Gtk.ListBox()
        self.services_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.services_list.add_css_class("boxed-list")
        main_box.append(self.services_list)

        return scrolled

    # ── Async Data Fetching ────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self.spinner.set_visible(True)
        self.spinner.start()
        scope = self._scope

        def worker():
            data = services.get_services(scope=scope)
            GLib.idle_add(self._on_refresh_done, data)

        threading.Thread(target=worker, daemon=True).start()

    def _on_refresh_done(self, data: dict) -> bool:
        self._refreshing = False
        self.spinner.stop()
        self.spinner.set_visible(False)

        # Ignore stale response if user switched scope mid-flight
        if data.get("scope") != self._scope:
            if self._pending_refresh:
                self._pending_refresh = False
                self.refresh_async()
            return False

        if not data.get("available"):
            self.status_page.set_description(
                data.get("error") or "Could not query systemd services on this machine."
            )
            self.btn_back_system.set_visible(self._scope == "user")
            self.stack.set_visible_child_name("unavailable")
            if self._pending_refresh:
                self._pending_refresh = False
                self.refresh_async()
            return False

        self.stack.set_visible_child_name("ready")
        self._services = data.get("services", [])
        self._counts = data.get("counts", {"total": 0, "active": 0, "failed": 0, "enabled": 0})
        self._sync_header_and_filters()
        self._rebuild_list()

        if self._pending_refresh:
            self._pending_refresh = False
            self.refresh_async()
        return False

    # ── UI Sync & Filtering ────────────────────────────────────────────────────

    def _sync_header_and_filters(self) -> None:
        total = self._counts.get("total", 0)
        active = self._counts.get("active", 0)
        failed = self._counts.get("failed", 0)
        enabled = self._counts.get("enabled", 0)

        scope_label = "User" if self._scope == "user" else "System"
        self.hero_badge.set_label(f"{active} Active • {total} {scope_label}")

        self.status_pill.remove_css_class("off")
        self.status_pill.remove_css_class("failed")
        if failed > 0:
            self.status_pill.add_css_class("failed")
            self.status_pill.set_label(f"● {failed} Failed")
        else:
            self.status_pill.set_label("● Systemd")

        self._failed_by_scope[self._scope] = failed
        if hasattr(self.app, "set_sidebar_badge"):
            self.app.set_sidebar_badge("services", sum(self._failed_by_scope.values()), "failed")

        self._filter_buttons["all"].set_label(f"All ({total})")
        self._filter_buttons["running"].set_label(f"Running ({active})")
        self._filter_buttons["failed"].set_label(f"Failed ({failed})")
        self._filter_buttons["enabled"].set_label(f"Enabled ({enabled})")

    def _filtered_services(self) -> list[dict]:
        q = self._search_text.strip().lower()
        out = []
        for s in self._services:
            if self._filter == "running" and s["active"] != "active":
                continue
            if self._filter == "failed" and s["active"] != "failed":
                continue
            if self._filter == "enabled" and s["unit_file_state"] != "enabled":
                continue
            if q and q not in s["short_name"].lower() and q not in s["description"].lower():
                continue
            out.append(s)
        return out

    def _rebuild_list(self) -> None:
        self._updating = True
        try:
            while child := self.services_list.get_first_child():
                self.services_list.remove(child)

            items = self._filtered_services()
            self.filter_count_lbl.set_label(f"{len(items)} shown")

            if not items:
                empty = Adw.ActionRow()
                empty.set_title("No matching services")
                if self._filter == "failed":
                    empty.set_subtitle("No failed units — everything looks healthy.")
                else:
                    empty.set_subtitle("Try clearing your search or switching the filter.")
                empty.set_icon_name("object-select-symbolic" if self._filter == "failed" else "system-run-symbolic")
                self.services_list.append(empty)
                return

            limit = len(items) if self._show_all else min(len(items), MAX_VISIBLE_ROWS)
            for svc in items[:limit]:
                self.services_list.append(self._make_service_row(svc))

            remaining = len(items) - limit
            if remaining > 0:
                more_row = Adw.ActionRow()
                more_row.set_title(f"Show {remaining} more services")
                more_row.set_subtitle("Showing the first batch to keep scrolling fast")
                more_row.set_activatable(True)
                more_row.connect("activated", self._on_show_all_clicked)
                more_btn = Gtk.Button(label="Show All")
                more_btn.add_css_class("net-action-btn")
                more_btn.add_css_class("pill")
                more_btn.set_valign(Gtk.Align.CENTER)
                more_btn.connect("clicked", self._on_show_all_clicked)
                more_row.add_suffix(more_btn)
                self.services_list.append(more_row)
        finally:
            self._updating = False

    def _make_service_row(self, svc: dict) -> Adw.ActionRow:
        unit = svc["unit"]
        active = svc["active"]
        sub = svc["sub"]
        uf_state = svc["unit_file_state"]
        is_busy = (self._scope, unit) in self._busy_units

        row = Adw.ActionRow()
        row.set_use_markup(False)
        row.set_title(svc["short_name"])
        row.set_subtitle(svc["description"] or unit)
        row.set_title_lines(1)
        row.set_subtitle_lines(1)

        if active == "failed":
            icon_name = "dialog-error-symbolic"
        elif active == "active":
            icon_name = "media-playback-start-symbolic"
        else:
            icon_name = "system-run-symbolic"
        row.set_icon_name(icon_name)

        # Suffix container
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        controls.set_valign(Gtk.Align.CENTER)

        # Active state pill
        state_pill = Gtk.Label()
        if active == "failed":
            state_pill.set_label("Failed")
            state_pill.add_css_class("service-pill-failed")
        elif active == "active":
            state_pill.set_label("Running" if sub == "running" else f"Active ({sub})")
            state_pill.add_css_class("service-pill-active")
        else:
            state_pill.set_label(active.capitalize())
            state_pill.add_css_class("service-pill-inactive")
        controls.append(state_pill)

        # Boot autostart switch or static/masked chip
        if svc["can_toggle_enable"]:
            sw = Gtk.Switch()
            sw.set_active(uf_state == "enabled")
            sw.set_valign(Gtk.Align.CENTER)
            sw.set_sensitive(not is_busy)
            sw.set_tooltip_text(
                "Enabled at boot — toggle to disable"
                if uf_state == "enabled"
                else "Disabled at boot — toggle to enable"
            )
            sw.connect("state-set", self._on_enable_toggled, svc)
            controls.append(sw)
        else:
            chip = Gtk.Label(label=uf_state.capitalize())
            chip.add_css_class("info-chip")
            chip.set_tooltip_text(f"Unit file state is '{uf_state}' (managed automatically by systemd)")
            controls.append(chip)

        if is_busy:
            sp = Gtk.Spinner()
            sp.start()
            controls.append(sp)
        else:
            # Logs button
            btn_logs = Gtk.Button(icon_name="document-properties-symbolic")
            btn_logs.add_css_class("flat")
            btn_logs.set_tooltip_text(f"View recent logs for {svc['short_name']}")
            btn_logs.connect("clicked", self._on_logs_clicked, svc)
            controls.append(btn_logs)

            # Restart button (when active)
            if active == "active":
                btn_restart = Gtk.Button(icon_name="view-refresh-symbolic")
                btn_restart.add_css_class("flat")
                btn_restart.set_tooltip_text(f"Restart {svc['short_name']}")
                btn_restart.connect("clicked", self._on_action_clicked, svc, "restart")
                controls.append(btn_restart)

            # Reset Failed button (when failed)
            if active == "failed":
                btn_reset = Gtk.Button(icon_name="edit-clear-symbolic")
                btn_reset.add_css_class("flat")
                btn_reset.set_tooltip_text(f"Reset failed state for {svc['short_name']}")
                btn_reset.connect("clicked", self._on_action_clicked, svc, "reset-failed")
                controls.append(btn_reset)

            # Start / Stop button
            if active == "active":
                btn_toggle = Gtk.Button(icon_name="media-playback-stop-symbolic")
                btn_toggle.add_css_class("flat")
                btn_toggle.set_tooltip_text(f"Stop {svc['short_name']}")
                btn_toggle.connect("clicked", self._on_action_clicked, svc, "stop")
            else:
                btn_toggle = Gtk.Button(icon_name="media-playback-start-symbolic")
                btn_toggle.add_css_class("flat")
                if uf_state == "masked":
                    btn_toggle.set_sensitive(False)
                    btn_toggle.set_tooltip_text(f"{svc['short_name']} is masked — cannot be started")
                else:
                    btn_toggle.set_tooltip_text(f"Start {svc['short_name']}")
                    btn_toggle.connect("clicked", self._on_action_clicked, svc, "start")
            controls.append(btn_toggle)

        row.add_suffix(controls)
        return row

    # ── Signal Handlers ────────────────────────────────────────────────────────

    def _on_scope_toggled(self, btn: Gtk.ToggleButton, scope: str) -> None:
        if not btn.get_active() or scope == self._scope:
            return
        self._scope = scope
        self._show_all = False
        self.refresh_async()

    def _on_filter_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active() or key == self._filter:
            return
        self._filter = key
        self._show_all = False
        self._rebuild_list()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text()
        self._show_all = False
        self._rebuild_list()

    def _on_show_all_clicked(self, *_args) -> None:
        self._show_all = True
        self._rebuild_list()

    def _on_back_to_system_clicked(self, _btn) -> None:
        self._scope = "system"
        self.btn_scope_system.set_active(True)
        self.refresh_async()

    def _on_action_clicked(self, _btn, svc: dict, action: str) -> None:
        if svc["is_critical"] and action in ("stop", "restart"):
            self._confirm_critical(svc, action)
            return
        self._execute_action(svc["unit"], action)

    def _on_enable_toggled(self, switch: Gtk.Switch, state: bool, svc: dict) -> bool:
        if self._updating:
            return False
        action = "enable" if state else "disable"
        if svc["is_critical"] and action == "disable":
            # Keep switch at previous visual state until user confirms
            self._confirm_critical(svc, action, revert_switch=switch)
            return True
        self._execute_action(svc["unit"], action)
        return True

    def _confirm_critical(self, svc: dict, action: str, revert_switch: Gtk.Switch | None = None) -> None:
        verb_map = {"stop": ("Stop", "Stopping"), "restart": ("Restart", "Restarting"), "disable": ("Disable", "Disabling")}
        verb, gerund = verb_map.get(action, (action.capitalize(), f"{action.capitalize()}ing"))
        dialog = Adw.AlertDialog.new(
            f"{verb} critical service?",
            f"{svc['unit']} is an important system service. {gerund} it may disrupt networking, graphics, or your desktop session.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("proceed", f"{verb} Anyway")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("proceed", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "proceed":
                self._execute_action(svc["unit"], action)
            elif revert_switch is not None:
                self._updating = True
                revert_switch.set_active(svc["unit_file_state"] == "enabled")
                self._updating = False

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _execute_action(self, unit: str, action: str) -> None:
        scope = self._scope
        busy_key = (scope, unit)
        if busy_key in self._busy_units:
            return
        self._busy_units.add(busy_key)
        self._rebuild_list()

        def worker():
            ok, err = services.run_service_action(unit, action, scope=scope)
            GLib.idle_add(self._on_action_done, scope, unit, action, ok, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_action_done(self, scope: str, unit: str, action: str, ok: bool, err: str) -> bool:
        self._busy_units.discard((scope, unit))
        short = unit[:-8] if unit.endswith(".service") else unit
        if ok:
            past = {
                "start": "Started",
                "stop": "Stopped",
                "restart": "Restarted",
                "enable": "Enabled",
                "disable": "Disabled",
                "reset-failed": "Reset failed state on",
            }.get(action, action.capitalize())
            self.app._show_toast(f"{past} {short}")
        else:
            self.app._show_toast(err or f"Failed to {action} {short}")
        self.refresh_async()
        return False

    # ── Journald Log Viewer Dialog ─────────────────────────────────────────────

    def _on_logs_clicked(self, _btn, svc: dict) -> None:
        unit = svc["unit"]
        scope = self._scope

        dialog = Adw.Dialog()
        dialog.set_title(f"Logs — {svc['short_name']}")
        dialog.set_content_width(780)
        dialog.set_content_height(520)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        btn_copy = Gtk.Button(icon_name="edit-copy-symbolic")
        btn_copy.set_tooltip_text("Copy logs to clipboard")
        header.pack_start(btn_copy)

        btn_reload = Gtk.Button(icon_name="view-refresh-symbolic")
        btn_reload.set_tooltip_text("Refresh logs")
        header.pack_start(btn_reload)

        toolbar.add_top_bar(header)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)

        text_view = Gtk.TextView()
        text_view.set_editable(False)
        text_view.set_cursor_visible(False)
        text_view.set_monospace(True)
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_top_margin(12)
        text_view.set_bottom_margin(12)
        text_view.set_left_margin(14)
        text_view.set_right_margin(14)
        text_view.add_css_class("log-view")
        buf = text_view.get_buffer()
        buf.set_text("Loading journal logs…")

        scrolled.set_child(text_view)
        toolbar.set_content(scrolled)
        dialog.set_child(toolbar)

        def load_logs(*_args):
            buf.set_text("Loading journal logs…")

            def worker():
                ok, text = services.get_service_logs(unit, scope=scope, lines=100)
                GLib.idle_add(apply_logs, ok, text)

            threading.Thread(target=worker, daemon=True).start()

        def scroll_to_bottom() -> bool:
            end_iter = buf.get_end_iter()
            text_view.scroll_to_iter(end_iter, 0.0, False, 0.0, 1.0)
            return False

        def apply_logs(ok: bool, text: str) -> bool:
            buf.set_text(text if ok else f"Could not load logs:\n{text}")
            GLib.idle_add(scroll_to_bottom)
            return False

        def copy_logs(_b):
            start, end = buf.get_bounds()
            txt = buf.get_text(start, end, False)
            display = Gdk.Display.get_default()
            if display:
                display.get_clipboard().set(GObject.Value(str, txt))
                self.app._show_toast("Service logs copied to clipboard")

        btn_copy.connect("clicked", copy_logs)
        btn_reload.connect("clicked", load_logs)

        dialog.present(self.app.win)
        load_logs()
