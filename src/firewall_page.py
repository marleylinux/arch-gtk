"""Clean Firewall settings page (UFW & firewalld) for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import firewall
import pkg_install


class FirewallPageController:
    """Manages firewall enable/disable toggle, default policies, and port/service rules."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._refreshing = False
        self._updating = False
        self._busy = False
        self._unlocked_ufw_rules: list[dict] | None = None

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("firewall")
        scrolled.get_title = lambda: "Firewall"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("security-low-symbolic")
        self.status_page.set_title("No Firewall Installed")
        self.status_page.set_description(
            "Install `ufw` (recommended) or `firewalld` to manage your system firewall here."
        )
        fw_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        fw_actions.set_halign(Gtk.Align.CENTER)

        btn_install_ufw = pkg_install.make_install_button(
            self.app,
            "Install UFW",
            ["ufw"],
            enable_service="ufw",
            suggested=True,
        )
        fw_actions.append(btn_install_ufw)

        btn_install_fwd = pkg_install.make_install_button(
            self.app,
            "Install firewalld",
            ["firewalld"],
            enable_service="firewalld",
            suggested=False,
        )
        fw_actions.append(btn_install_fwd)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.add_css_class("net-action-btn")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async())
        fw_actions.append(btn_retry)

        self.status_page.set_child(fw_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Firewall UI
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
        self.status_pill = Gtk.Label(label="● Firewall")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        self.hero_icon = Gtk.Image.new_from_icon_name("security-high-symbolic")
        self.hero_icon.set_pixel_size(48)
        self.hero_icon.add_css_class("hero-icon")
        hero_mid.append(self.hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Firewall")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Backend")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Checking…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(34)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)

        # Firewall Enable Switch + Policies
        grp_main = Adw.PreferencesGroup()

        self.row_enabled = Adw.SwitchRow()
        self.row_enabled.set_use_markup(False)
        self.row_enabled.set_title("Firewall Protection")
        self.row_enabled.set_subtitle("Filter incoming network connections")
        self.row_enabled.set_icon_name("security-high-symbolic")
        self.row_enabled.connect("notify::active", self._on_toggle_enabled)
        grp_main.add(self.row_enabled)

        self.row_policy = Adw.ActionRow()
        self.row_policy.set_use_markup(False)
        self.row_policy.set_title("Default Policy")
        self.row_policy.set_subtitle("Incoming: Deny  •  Outgoing: Allow")
        self.row_policy.set_icon_name("preferences-system-network-symbolic")
        grp_main.add(self.row_policy)

        main_box.append(grp_main)

        # Rules Header + Add Rule button (cleanly centered inside .section-title-box)
        rules_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rules_hdr.add_css_class("section-title-box")

        left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        left.set_hexpand(True)
        left.set_valign(Gtk.Align.CENTER)
        ic = Gtk.Image.new_from_icon_name("security-medium-symbolic")
        ic.add_css_class("category-icon")
        left.append(ic)
        lbl = Gtk.Label(label="Rules & Open Ports")
        lbl.add_css_class("section-title-label")
        left.append(lbl)
        rules_hdr.append(left)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_valign(Gtk.Align.CENTER)

        self.spinner = Gtk.Spinner()
        self.spinner.set_visible(False)
        actions.append(self.spinner)

        self.btn_add_rule = Gtk.Button()
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add_box.append(Gtk.Label(label="Add Rule"))
        self.btn_add_rule.set_child(add_box)
        self.btn_add_rule.add_css_class("suggested-action")
        self.btn_add_rule.add_css_class("pill")
        self.btn_add_rule.connect("clicked", self._on_add_rule_clicked)
        actions.append(self.btn_add_rule)

        rules_hdr.append(actions)
        main_box.append(rules_hdr)

        self.rules_list = Gtk.ListBox()
        self.rules_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.rules_list.add_css_class("boxed-list")
        main_box.append(self.rules_list)

        return scrolled

    # ── Async Loading ──────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            state = firewall.get_firewall_state()
            GLib.idle_add(self._apply_state, state)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict) -> bool:
        self._refreshing = False
        self._state = state

        if not state.get("available"):
            self.status_page.set_description(
                state.get("error") or "Install ufw or firewalld to manage firewall rules."
            )
            self.stack.set_visible_child_name("unavailable")
            return False

        self.stack.set_visible_child_name("ready")
        enabled = bool(state.get("enabled"))
        backend = state.get("backend")
        backend_label = state.get("backend_label", "Firewall")
        zone = state.get("zone", "")
        fwd_stopped = backend == "firewalld" and not enabled

        self._updating = True
        try:
            self.row_enabled.set_active(enabled)
            self.row_enabled.set_sensitive(not self._busy)
            self.btn_add_rule.set_sensitive((not self._busy) and (not fwd_stopped))
            self.btn_add_rule.set_tooltip_text(
                "Enable firewalld above before adding rules" if fwd_stopped else "Allow or block a port or service"
            )

            self.status_pill.remove_css_class("off")
            if enabled:
                self.status_pill.set_label("● Active")
                self.hero_icon.set_from_icon_name("security-high-symbolic")
            else:
                self.status_pill.add_css_class("off")
                self.status_pill.set_label("● Inactive")
                self.hero_icon.set_from_icon_name("security-low-symbolic")

            self.hero_badge.set_label(f"{backend_label} ({zone})" if zone else backend_label)
            self.row_policy.set_subtitle(
                f"Incoming: {state.get('default_incoming', 'Deny')}  •  Outgoing: {state.get('default_outgoing', 'Allow')}"
            )

            rules = state.get("rules", [])
            if (
                backend == "ufw"
                and enabled
                and state.get("rules_unreadable")
                and self._unlocked_ufw_rules is not None
            ):
                rules = self._unlocked_ufw_rules
            self._render_rules(rules)
        finally:
            self._updating = False
        return False

    def _render_rules(self, rules: list[dict]) -> None:
        while child := self.rules_list.get_first_child():
            self.rules_list.remove(child)

        if not rules:
            empty = Adw.ActionRow()
            empty.set_use_markup(False)
            backend = self._state.get("backend")
            enabled = bool(self._state.get("enabled"))
            if not enabled:
                label = "firewalld" if backend == "firewalld" else "UFW"
                empty.set_title(f"{label} is currently disabled")
                empty.set_subtitle(
                    "Turn on Firewall Protection above to filter incoming traffic"
                    if backend != "firewalld"
                    else "Turn on Firewall Protection above to view and manage firewalld rules"
                )
            elif self._state.get("rules_unreadable") and self._unlocked_ufw_rules is None:
                empty.set_title("Existing UFW rules require root to list")
                empty.set_subtitle(
                    "UFW rule files are root only on this system. Unlock them below or add new rules above."
                )
                btn_unlock = Gtk.Button(label="Unlock Rules")
                btn_unlock.add_css_class("net-action-btn")
                btn_unlock.add_css_class("pill")
                btn_unlock.set_valign(Gtk.Align.CENTER)
                btn_unlock.set_sensitive(not self._busy)
                btn_unlock.connect("clicked", self._on_unlock_ufw_rules_clicked)
                empty.add_suffix(btn_unlock)
            else:
                empty.set_title("No custom port rules")
                empty.set_subtitle(
                    "All unsolicited incoming connections are blocked by default. Click Add Rule to open a port (like SSH 22 or KDE Connect)."
                )
            empty.set_icon_name("security-high-symbolic")
            self.rules_list.append(empty)
            return

        for rule in rules:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(rule["spec"])
            dir_tag = "Outbound  •  " if rule.get("direction") == "out" else ""
            row.set_subtitle(f"{dir_tag}From {rule['source']}  •  {rule['ip_version']}")

            pill = Gtk.Label(label=rule["action"].capitalize())
            pill.set_valign(Gtk.Align.CENTER)
            pill.add_css_class("service-pill-active" if rule["action"] == "allow" else "service-pill-failed")
            row.add_suffix(pill)

            btn_del = Gtk.Button(icon_name="user-trash-symbolic")
            btn_del.add_css_class("flat")
            btn_del.add_css_class("destructive-action")
            btn_del.set_valign(Gtk.Align.CENTER)
            btn_del.set_sensitive(not self._busy)
            btn_del.set_tooltip_text(f"Delete rule {rule['spec']}")
            btn_del.connect("clicked", self._on_delete_rule_clicked, rule)
            row.add_suffix(btn_del)

            self.rules_list.append(row)

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.spinner.set_visible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()
        fwd_stopped = self._state.get("backend") == "firewalld" and not self._state.get("enabled")
        self.row_enabled.set_sensitive(not busy)
        self.btn_add_rule.set_sensitive((not busy) and (not fwd_stopped))

    def _on_unlock_ufw_rules_clicked(self, _btn) -> None:
        if self._busy:
            return
        self._set_busy(True)

        def worker():
            ok, rules, err = firewall.get_ufw_rules_privileged()
            GLib.idle_add(self._on_unlock_ufw_done, ok, rules, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_unlock_ufw_done(self, ok: bool, rules: list[dict], err: str) -> bool:
        self._set_busy(False)
        if ok:
            self._unlocked_ufw_rules = rules
            self.app._show_toast(
                f"Loaded {len(rules)} UFW rule(s)" if rules else "No custom UFW rules configured"
            )
            self._render_rules(rules)
        else:
            self.app._show_toast(err or "Could not load UFW rules")
        return False

    def _on_toggle_enabled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating or self._busy:
            return
        enabled = switch_row.get_active()
        backend = self._state.get("backend")
        if not backend:
            return
        self._set_busy(True)

        def worker():
            ok, err = firewall.set_firewall_enabled(backend, enabled)
            state = firewall.get_firewall_state()
            GLib.idle_add(self._on_action_done, "Firewall enabled" if enabled else "Firewall disabled", ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_add_rule_clicked(self, _btn) -> None:
        backend = self._state.get("backend")
        if not backend or self._busy:
            return

        dialog = Adw.AlertDialog.new(
            "Add Firewall Rule",
            "Enter a port (e.g. 22, 8080), port range with TCP/UDP selected (e.g. 1714:1764 for KDE Connect), or service name (e.g. ssh, http).",
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        port_entry = Gtk.Entry()
        port_entry.set_placeholder_text("Port, range, or service (e.g. 22 or 8080)")
        box.append(port_entry)

        proto_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        proto_lbl = Gtk.Label(label="Protocol:")
        proto_lbl.set_hexpand(True)
        proto_lbl.set_halign(Gtk.Align.START)
        proto_dd = Gtk.DropDown.new_from_strings(["TCP & UDP", "TCP", "UDP"])
        proto_row.append(proto_lbl)
        proto_row.append(proto_dd)
        box.append(proto_row)

        action_dd = None
        if backend == "ufw":
            act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            act_lbl = Gtk.Label(label="Action:")
            act_lbl.set_hexpand(True)
            act_lbl.set_halign(Gtk.Align.START)
            action_dd = Gtk.DropDown.new_from_strings(["Allow", "Deny"])
            act_row.append(act_lbl)
            act_row.append(action_dd)
            box.append(act_row)

        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add Rule")
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"] or self._busy:
                return
            port_val = port_entry.get_text().strip()
            proto_map = {0: "any", 1: "tcp", 2: "udp"}
            proto = proto_map.get(proto_dd.get_selected(), "any")
            action = "deny" if (action_dd is not None and action_dd.get_selected() == 1) else "allow"

            ok_v, _spec, err = firewall.validate_port_spec(port_val, proto)
            if not ok_v:
                self.app._show_toast(err)
                return

            submitted["done"] = True
            self._set_busy(True)

            def worker():
                ok, err_msg = firewall.add_firewall_rule(backend, action, port_val, proto)
                state = firewall.get_firewall_state()
                GLib.idle_add(self._on_action_done, f"Added rule for {port_val}", ok, err_msg, state)

            threading.Thread(target=worker, daemon=True).start()

        def on_enter(_e):
            if not submitted["done"]:
                submit()
                if submitted["done"]:
                    dialog.close()

        port_entry.connect("activate", on_enter)

        def on_response(_d, response):
            if response == "add":
                submit()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_delete_rule_clicked(self, _btn, rule: dict) -> None:
        backend = self._state.get("backend")
        if not backend or self._busy:
            return

        dialog = Adw.AlertDialog.new(
            f"Remove rule {rule['spec']}?",
            f"This removes the {rule['action']} rule for {rule['spec']} from your firewall.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Remove")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response != "delete" or self._busy:
                return
            self._set_busy(True)

            def worker():
                ok, err = firewall.delete_firewall_rule(backend, rule)
                state = firewall.get_firewall_state()
                GLib.idle_add(self._on_action_done, f"Removed rule {rule['spec']}", ok, err, state)

            threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_action_done(self, ok_msg: str, ok: bool, err: str, state: dict) -> bool:
        self._set_busy(False)
        if ok:
            if (
                state.get("backend") == "ufw"
                and state.get("rules_unreadable")
                and isinstance(err, str)
                and "Status:" in err
            ):
                self._unlocked_ufw_rules = firewall.parse_ufw_status_numbered(err)
            else:
                self._unlocked_ufw_rules = None
        self.app._show_toast(ok_msg if ok else (err or "Firewall update failed"))
        self._apply_state(state)
        return False
