"""Arch Linux updates, cache cleaning, orphan removal, and pacman history page."""
import threading

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

import arch_maint
import backend
import pkg_install
from widgets import _build_monitor_card, _build_reboot_banner, _build_section_header

MAX_VISIBLE_UPDATES = 100


class ArchMaintPageController:
    """Manages Arch package stats, safe update checks, cache/orphan cleanup, and pacman log."""

    def __init__(self, app):
        self.app = app
        self._summary: dict = {}
        self._official_updates: list[dict] = []
        self._aur_updates: list[dict] = []
        self._checked_official = False
        self._checked_aur = False
        self._show_all_official = False
        self._show_all_aur = False
        self._refreshing_summary = False
        self._checking_official = False
        self._checking_aur = False
        self._cleaning_cache = False
        self._removing_orphans = False
        self._editing_mirrors = False
        self._orphan_rows: list[Gtk.Widget] = []
        self._pacnew_rows: list[Gtk.Widget] = []
        self._mirror_rows: list[Gtk.Widget] = []
        self._mirror_action_btns: list[tuple[Gtk.Button, bool]] = []
        self._history_rows: list[Gtk.Widget] = []

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("arch")
        scrolled.get_title = lambda: "Arch"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Non-Arch fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("system-software-install-symbolic")
        self.status_page.set_title("Arch Maintenance Unavailable")
        self.status_page.set_description(
            "pacman was not found — this page is built for Arch-based Linux distributions."
        )
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Arch Maintenance UI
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
        self.status_pill = Gtk.Label(label="● Arch Linux")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("system-software-install-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Arch Updates")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Pacman")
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

        # Kernel upgrade reboot required banner (auto-hidden when not needed)
        self.reboot_banner = _build_reboot_banner(self.app)
        main_box.append(self.reboot_banner)

        # 4 Glassmorphic Summary Cards (2x2 Grid)
        grid = Gtk.Grid()
        grid.set_row_spacing(12)
        grid.set_column_spacing(12)
        grid.set_column_homogeneous(True)
        grid.set_margin_bottom(8)

        self.card_updates = _build_monitor_card(
            "Pending Updates", "", "software-update-available-symbolic", "—", "Updates", "live"
        )
        self.card_orphans = _build_monitor_card(
            "Orphan Packages", "", "user-trash-symbolic", "—", "Cleanup", "energy"
        )
        self.card_cache = _build_monitor_card(
            "Package Cache", "", "drive-harddisk-symbolic", "—", "Cache", "perf"
        )
        self.card_packages = _build_monitor_card(
            "Installed Packages", "", "package-x-generic-symbolic", "—", "Pacman", "system"
        )

        grid.attach(self.card_updates, 0, 0, 1, 1)
        grid.attach(self.card_orphans, 1, 0, 1, 1)
        grid.attach(self.card_cache, 0, 1, 1, 1)
        grid.attach(self.card_packages, 1, 1, 1, 1)
        main_box.append(grid)

        # ── Official Updates Section (Pacman) ──────────────────────────────────
        upd_header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        upd_header_row.add_css_class("section-title-box")

        upd_title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        upd_title_box.set_hexpand(True)
        upd_title_box.set_valign(Gtk.Align.CENTER)
        upd_icon = Gtk.Image.new_from_icon_name("software-update-available-symbolic")
        upd_icon.add_css_class("category-icon")
        upd_title_box.append(upd_icon)
        upd_title_lbl = Gtk.Label(label="Official Updates (Pacman)")
        upd_title_lbl.add_css_class("section-title-label")
        upd_title_box.append(upd_title_lbl)
        upd_header_row.append(upd_title_box)

        upd_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        upd_actions.set_valign(Gtk.Align.CENTER)

        self.official_spinner = Gtk.Spinner()
        self.official_spinner.set_visible(False)
        upd_actions.append(self.official_spinner)

        self.btn_check_official = Gtk.Button(label="Check Updates")
        self.btn_check_official.add_css_class("net-action-btn")
        self.btn_check_official.add_css_class("pill")
        self.btn_check_official.set_tooltip_text("Safely check official Arch repos with checkupdates")
        self.btn_check_official.connect("clicked", lambda _b: self.check_official_async())
        upd_actions.append(self.btn_check_official)

        self.btn_copy_official = Gtk.Button(icon_name="edit-copy-symbolic")
        self.btn_copy_official.add_css_class("flat")
        self.btn_copy_official.set_tooltip_text("Copy `sudo pacman -Syu`")
        self.btn_copy_official.connect("clicked", self._on_copy_official_cmd)
        upd_actions.append(self.btn_copy_official)

        self.btn_update_official = Gtk.Button()
        term_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        term_box.append(Gtk.Image.new_from_icon_name("utilities-terminal-symbolic"))
        term_box.append(Gtk.Label(label="Update System"))
        self.btn_update_official.set_child(term_box)
        self.btn_update_official.add_css_class("suggested-action")
        self.btn_update_official.add_css_class("pill")
        self.btn_update_official.set_tooltip_text("Open terminal running `sudo pacman -Syu`")
        self.btn_update_official.connect("clicked", self._on_launch_official_update)
        upd_actions.append(self.btn_update_official)

        upd_header_row.append(upd_actions)
        main_box.append(upd_header_row)

        # Notice banner (e.g., pacman-contrib missing or checkupdates warning)
        self.notice_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.notice_banner.add_css_class("display-notice-banner")
        self.notice_banner.set_visible(False)
        self.notice_banner.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self.notice_lbl = Gtk.Label(label="")
        self.notice_lbl.set_wrap(True)
        self.notice_lbl.set_halign(Gtk.Align.START)
        self.notice_lbl.set_hexpand(True)
        self.notice_banner.append(self.notice_lbl)

        self.btn_install_contrib = pkg_install.make_install_button(
            self.app,
            "Install pacman-contrib",
            ["pacman-contrib"],
            suggested=False,
        )
        self.btn_install_contrib.set_visible(False)
        self.notice_banner.append(self.btn_install_contrib)
        main_box.append(self.notice_banner)

        self.official_updates_list = Gtk.ListBox()
        self.official_updates_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.official_updates_list.add_css_class("boxed-list")
        main_box.append(self.official_updates_list)

        # ── AUR Updates Section (Symmetrical with Official, shown when yay/paru exists) ─
        self.aur_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.aur_section.set_visible(False)

        aur_header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        aur_header_row.add_css_class("section-title-box")

        aur_title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        aur_title_box.set_hexpand(True)
        aur_title_box.set_valign(Gtk.Align.CENTER)
        aur_icon = Gtk.Image.new_from_icon_name("folder-download-symbolic")
        aur_icon.add_css_class("category-icon")
        aur_title_box.append(aur_icon)
        self.aur_title_lbl = Gtk.Label(label="AUR Updates")
        self.aur_title_lbl.add_css_class("section-title-label")
        aur_title_box.append(self.aur_title_lbl)
        aur_header_row.append(aur_title_box)

        aur_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        aur_actions.set_valign(Gtk.Align.CENTER)

        self.aur_spinner = Gtk.Spinner()
        self.aur_spinner.set_visible(False)
        aur_actions.append(self.aur_spinner)

        self.btn_check_aur = Gtk.Button(label="Check Updates")
        self.btn_check_aur.add_css_class("net-action-btn")
        self.btn_check_aur.add_css_class("pill")
        self.btn_check_aur.set_tooltip_text("Check for AUR package updates")
        self.btn_check_aur.connect("clicked", lambda _b: self.check_aur_async())
        aur_actions.append(self.btn_check_aur)

        self.btn_copy_aur = Gtk.Button(icon_name="edit-copy-symbolic")
        self.btn_copy_aur.add_css_class("flat")
        self.btn_copy_aur.set_tooltip_text("Copy AUR update command")
        self.btn_copy_aur.connect("clicked", self._on_copy_aur_cmd)
        aur_actions.append(self.btn_copy_aur)

        self.btn_update_aur = Gtk.Button()
        aur_term_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        aur_term_box.append(Gtk.Image.new_from_icon_name("utilities-terminal-symbolic"))
        aur_term_box.append(Gtk.Label(label="Update AUR"))
        self.btn_update_aur.set_child(aur_term_box)
        self.btn_update_aur.add_css_class("suggested-action")
        self.btn_update_aur.add_css_class("pill")
        self.btn_update_aur.set_tooltip_text("Update AUR packages only (does not touch official repos)")
        self.btn_update_aur.connect("clicked", self._on_launch_aur_update)
        aur_actions.append(self.btn_update_aur)

        aur_header_row.append(aur_actions)
        self.aur_section.append(aur_header_row)

        # Keep Official and AUR action buttons aligned in identical vertical columns
        self._update_btn_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
        self._update_btn_group.add_widget(self.btn_update_official)
        self._update_btn_group.add_widget(self.btn_update_aur)

        self.aur_updates_list = Gtk.ListBox()
        self.aur_updates_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.aur_updates_list.add_css_class("boxed-list")
        self.aur_section.append(self.aur_updates_list)

        main_box.append(self.aur_section)
        self._rebuild_updates_lists()

        # ── Cleanup & Maintenance Section ──────────────────────────────────────
        main_box.append(_build_section_header("Cleanup & Hygiene", "edit-clear-all-symbolic"))

        grp_cleanup = Adw.PreferencesGroup()

        # 1. Package cache row
        self.row_cache = Adw.ActionRow()
        self.row_cache.set_use_markup(False)
        self.row_cache.set_title("Pacman Package Cache")
        self.row_cache.set_subtitle("Scanning /var/cache/pacman/pkg…")
        self.row_cache.set_icon_name("drive-harddisk-symbolic")

        cache_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cache_box.set_valign(Gtk.Align.CENTER)
        self.cache_spinner = Gtk.Spinner()
        self.cache_spinner.set_visible(False)
        cache_box.append(self.cache_spinner)

        self.btn_clean_cache = Gtk.Button(label="Clean Cache")
        self.btn_clean_cache.add_css_class("net-action-btn")
        self.btn_clean_cache.add_css_class("pill")
        self.btn_clean_cache.set_tooltip_text("Run paccache -rk3 (keeps last 3 versions of each package)")
        self.btn_clean_cache.connect("clicked", self._on_clean_cache_clicked)
        cache_box.append(self.btn_clean_cache)
        self.row_cache.add_suffix(cache_box)
        grp_cleanup.add(self.row_cache)

        # 2. Orphan packages expander
        self.row_orphans = Adw.ExpanderRow()
        self.row_orphans.set_use_markup(False)
        self.row_orphans.set_title("Orphan Packages")
        self.row_orphans.set_subtitle("Checking unused dependencies…")
        self.row_orphans.set_icon_name("user-trash-symbolic")

        orphan_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        orphan_hdr.set_valign(Gtk.Align.CENTER)
        self.orphan_spinner = Gtk.Spinner()
        self.orphan_spinner.set_visible(False)
        orphan_hdr.append(self.orphan_spinner)

        self.btn_remove_orphans = Gtk.Button(label="Remove All")
        self.btn_remove_orphans.add_css_class("destructive-action")
        self.btn_remove_orphans.add_css_class("pill")
        self.btn_remove_orphans.set_visible(False)
        self.btn_remove_orphans.connect("clicked", self._on_remove_orphans_clicked)
        orphan_hdr.append(self.btn_remove_orphans)
        self.row_orphans.add_suffix(orphan_hdr)
        grp_cleanup.add(self.row_orphans)

        # 3. .pacnew / .pacsave files expander
        self.row_pacnew = Adw.ExpanderRow()
        self.row_pacnew.set_use_markup(False)
        self.row_pacnew.set_title("Config Files (.pacnew / .pacsave)")
        self.row_pacnew.set_subtitle("Scanning /etc…")
        self.row_pacnew.set_icon_name("dialog-warning-symbolic")
        grp_cleanup.add(self.row_pacnew)

        # 4. Arch News quick link
        row_news = Adw.ActionRow()
        row_news.set_use_markup(False)
        row_news.set_title("Arch Linux News")
        row_news.set_subtitle("Check latest manual-intervention announcements before major upgrades")
        row_news.set_icon_name("web-browser-symbolic")
        btn_news = Gtk.Button(label="Open News")
        btn_news.add_css_class("net-action-btn")
        btn_news.add_css_class("pill")
        btn_news.set_valign(Gtk.Align.CENTER)
        btn_news.connect("clicked", self._on_open_arch_news)
        row_news.add_suffix(btn_news)
        grp_cleanup.add(row_news)

        # 5. Pacman Mirrors manager (always visible; offers Reflector or 1-click Install reflector)
        self.row_mirrors = Adw.ExpanderRow()
        self.row_mirrors.set_use_markup(False)
        self.row_mirrors.set_title("Pacman Mirrors")
        self.row_mirrors.set_subtitle("Scanning /etc/pacman.d/mirrorlist…")
        self.row_mirrors.set_icon_name("network-server-symbolic")

        mirror_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mirror_hdr.set_valign(Gtk.Align.CENTER)

        self.mirror_spinner = Gtk.Spinner()
        self.mirror_spinner.set_visible(False)
        mirror_hdr.append(self.mirror_spinner)

        self.btn_add_mirror = Gtk.Button()
        add_m_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_m_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add_m_box.append(Gtk.Label(label="Add Mirror"))
        self.btn_add_mirror.set_child(add_m_box)
        self.btn_add_mirror.add_css_class("net-action-btn")
        self.btn_add_mirror.add_css_class("pill")
        self.btn_add_mirror.set_tooltip_text("Add a mirror URL to /etc/pacman.d/mirrorlist")
        self.btn_add_mirror.connect("clicked", self._on_add_mirror_clicked)
        mirror_hdr.append(self.btn_add_mirror)

        self.btn_refresh_mirrors = Gtk.Button(label="Reflector")
        self.btn_refresh_mirrors.add_css_class("net-action-btn")
        self.btn_refresh_mirrors.add_css_class("pill")
        self.btn_refresh_mirrors.set_tooltip_text("Rank the 15 fastest HTTPS mirrors in terminal using reflector")
        self.btn_refresh_mirrors.set_visible(False)
        self.btn_refresh_mirrors.connect("clicked", self._on_refresh_mirrors)
        mirror_hdr.append(self.btn_refresh_mirrors)

        self.btn_install_reflector = pkg_install.make_install_button(
            self.app,
            "Install reflector",
            ["reflector"],
            suggested=False,
        )
        self.btn_install_reflector.set_visible(False)
        mirror_hdr.append(self.btn_install_reflector)

        self.row_mirrors.add_suffix(mirror_hdr)
        grp_cleanup.add(self.row_mirrors)

        main_box.append(grp_cleanup)

        # ── Recent Pacman Activity ─────────────────────────────────────────────
        main_box.append(_build_section_header("Recent Activity", "document-properties-symbolic"))

        grp_history = Adw.PreferencesGroup()
        self.row_history = Adw.ExpanderRow()
        self.row_history.set_use_markup(False)
        self.row_history.set_title("Recent Pacman Activity")
        self.row_history.set_subtitle("Last 20 installs, upgrades, and removals from /var/log/pacman.log")
        self.row_history.set_icon_name("document-properties-symbolic")
        grp_history.add(self.row_history)
        main_box.append(grp_history)

        return scrolled

    # ── Async Data Fetching ────────────────────────────────────────────────────

    def refresh_async(self, check_updates: bool = False) -> None:
        if self._refreshing_summary:
            self._pending_summary_refresh = True
        else:
            self._refreshing_summary = True
            self._pending_summary_refresh = False

            def worker():
                summary = arch_maint.get_arch_summary()
                GLib.idle_add(self._on_summary_done, summary)

            threading.Thread(target=worker, daemon=True).start()

        if check_updates:
            self.check_updates_async()

    def _on_summary_done(self, summary: dict) -> bool:
        self._refreshing_summary = False
        self._summary = summary

        if not summary.get("available"):
            self.status_page.set_description(
                summary.get("error") or "pacman is not installed on this system."
            )
            self.stack.set_visible_child_name("unavailable")
            if getattr(self, "_pending_summary_refresh", False):
                self.refresh_async(check_updates=False)
            return False

        self.stack.set_visible_child_name("ready")
        self._sync_summary_ui()
        if getattr(self, "_pending_summary_refresh", False):
            self.refresh_async(check_updates=False)
        return False

    def check_updates_async(self) -> None:
        self.check_official_async()
        if arch_maint.detect_aur_helper():
            self.check_aur_async()

    def check_official_async(self) -> None:
        if self._checking_official:
            return
        self._checking_official = True
        self._show_all_official = False
        self.official_spinner.set_visible(True)
        self.official_spinner.start()
        self.btn_check_official.set_sensitive(False)

        def worker():
            res = arch_maint.check_official_updates()
            GLib.idle_add(self._on_official_check_done, res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_official_check_done(self, res: dict) -> bool:
        self._checking_official = False
        self.official_spinner.stop()
        self.official_spinner.set_visible(False)
        self.btn_check_official.set_sensitive(True)

        checked = bool(res.get("checked"))
        if checked:
            self._checked_official = True
            self._official_updates = res.get("updates", [])
        note = res.get("note", "")
        if note:
            self.notice_lbl.set_label(note)
            self.btn_install_contrib.set_visible("pacman-contrib" in note)
            self.notice_banner.set_visible(True)
        elif checked:
            self.notice_banner.set_visible(False)

        self._sync_update_badges()
        self._rebuild_updates_lists()
        return False

    def check_aur_async(self) -> None:
        if self._checking_aur:
            return
        self._checking_aur = True
        self._show_all_aur = False
        self.aur_spinner.set_visible(True)
        self.aur_spinner.start()
        self.btn_check_aur.set_sensitive(False)

        def worker():
            res = arch_maint.check_aur_updates()
            GLib.idle_add(self._on_aur_check_done, res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_aur_check_done(self, res: dict) -> bool:
        self._checking_aur = False
        self.aur_spinner.stop()
        self.aur_spinner.set_visible(False)
        self.btn_check_aur.set_sensitive(True)

        if res.get("checked"):
            self._checked_aur = True
            self._aur_updates = res.get("updates", [])
        if not res.get("ok") and res.get("note"):
            self.app._show_toast(res["note"])

        self._sync_update_badges()
        self._rebuild_updates_lists()
        return False

    def _sync_update_badges(self) -> None:
        if not self._checked_official and not self._checked_aur:
            return
        off_n = len(self._official_updates)
        aur_n = len(self._aur_updates)
        total = off_n + aur_n

        self.card_updates._val_lbl.set_text(str(total))
        self.card_updates.set_tooltip_text(f"{off_n} official • {aur_n} AUR")

        self.status_pill.remove_css_class("off")
        self.status_pill.remove_css_class("warn")
        if total == 0:
            self.status_pill.set_label("● Up to Date")
        else:
            self.status_pill.add_css_class("warn")
            self.status_pill.set_label(f"● {total} Updates")

        if hasattr(self.app, "set_sidebar_badge"):
            self.app.set_sidebar_badge("arch", total, "warn")

    # ── UI Rendering ───────────────────────────────────────────────────────────

    def _sync_summary_ui(self) -> None:
        s = self._summary
        total = s.get("total_packages", 0)
        explicit = s.get("explicit_packages", 0)
        foreign = s.get("foreign_packages", 0)
        helper = s.get("aur_helper")
        orphans = s.get("orphans", [])
        cache_bytes = s.get("cache_bytes", 0)
        cache_files = s.get("cache_files", 0)
        pacnew = s.get("pacnew_files", [])
        recent = s.get("recent_activity", [])

        helper_txt = f" • {helper}" if helper else ""
        self.hero_badge.set_label(f"{total} Packages{helper_txt}")

        if getattr(self, "reboot_banner", None):
            self.reboot_banner.update_reboot_state(*backend.get_reboot_required())

        # Summary cards
        self.card_packages._val_lbl.set_text(str(total))
        self.card_packages.set_tooltip_text(
            f"{explicit} explicitly installed • {foreign} AUR / foreign"
        )

        self.card_orphans._val_lbl.set_text(str(len(orphans)))
        self.card_orphans.set_tooltip_text(
            "Unused dependencies reported by pacman -Qdtq"
        )

        cache_str = arch_maint.format_size(cache_bytes)
        self.card_cache._val_lbl.set_text(cache_str)
        self.card_cache.set_tooltip_text(f"{cache_files} package archive(s) in /var/cache/pacman/pkg")

        # AUR section visibility & tooltips (strictly separate from pacman)
        aur_cmd = arch_maint.get_aur_update_command()
        if helper and aur_cmd:
            self.aur_section.set_visible(True)
            self.aur_title_lbl.set_label(f"AUR Updates ({helper})")
            self.btn_copy_aur.set_tooltip_text(f"Copy `{aur_cmd}`")
            self.btn_update_aur.set_tooltip_text(f"Open terminal running `{aur_cmd}` (AUR packages only)")
        else:
            self.aur_section.set_visible(False)

        # Cache row
        self.row_cache.set_subtitle(
            f"{cache_str} across {cache_files} cached package(s) • keeps last 3 versions (paccache -rk3)"
        )
        has_paccache = s.get("has_paccache", False)
        self.btn_clean_cache.set_sensitive(has_paccache and not self._cleaning_cache)
        if not has_paccache:
            self.btn_clean_cache.set_tooltip_text("Install pacman-contrib to enable safe cache cleaning")
        else:
            self.btn_clean_cache.set_tooltip_text("Trim package cache keeping the last 3 versions (paccache -rk3)")

        has_reflector = bool(s.get("has_reflector"))
        self.btn_refresh_mirrors.set_visible(has_reflector)
        self.btn_install_reflector.set_visible(not has_reflector)
        self.btn_add_mirror.set_sensitive(not self._editing_mirrors)

        # Pacman Mirrors expander
        mirrors = s.get("mirrors") or []
        for r in self._mirror_rows:
            self.row_mirrors.remove(r)
        self._mirror_rows.clear()
        self._mirror_action_btns.clear()

        if mirrors:
            m_word = "mirror" if len(mirrors) == 1 else "mirrors"
            self.row_mirrors.set_subtitle(
                f"{len(mirrors)} active {m_word} in /etc/pacman.d/mirrorlist — expand to manage"
            )
            self.row_mirrors.set_enable_expansion(True)
            can_remove = len(mirrors) > 1
            for idx, m in enumerate(mirrors):
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(f"#{idx + 1}  {m['host']}")
                r.set_subtitle(m["url"])
                r.set_title_lines(1)
                r.set_subtitle_lines(1)

                btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                btns.set_valign(Gtk.Align.CENTER)

                if idx > 0:
                    btn_top = Gtk.Button(icon_name="go-top-symbolic")
                    btn_top.add_css_class("flat")
                    btn_top.set_tooltip_text(f"Move {m['host']} to top priority")
                    btn_top.set_sensitive(not self._editing_mirrors)
                    btn_top.connect("clicked", self._on_move_mirror_top_clicked, m["url"])
                    btns.append(btn_top)
                    self._mirror_action_btns.append((btn_top, True))

                btn_del = Gtk.Button(icon_name="user-trash-symbolic")
                btn_del.add_css_class("flat")
                btn_del.add_css_class("destructive-action")
                btn_del.set_sensitive(can_remove and not self._editing_mirrors)
                btn_del.set_tooltip_text(
                    f"Remove {m['host']}"
                    if can_remove
                    else "At least one active mirror is required"
                )
                btn_del.connect("clicked", self._on_remove_mirror_clicked, m)
                btns.append(btn_del)
                self._mirror_action_btns.append((btn_del, can_remove))

                r.add_suffix(btns)
                self.row_mirrors.add_row(r)
                self._mirror_rows.append(r)
        else:
            self.row_mirrors.set_subtitle("No active mirrors found in /etc/pacman.d/mirrorlist")
            self.row_mirrors.set_expanded(False)
            self.row_mirrors.set_enable_expansion(False)

        # Orphans expander
        for r in self._orphan_rows:
            self.row_orphans.remove(r)
        self._orphan_rows.clear()

        if orphans:
            self.row_orphans.set_subtitle(
                f"{len(orphans)} unused dependency package(s) — expand to review"
            )
            self.row_orphans.set_enable_expansion(True)
            self.btn_remove_orphans.set_visible(True)
            self.btn_remove_orphans.set_sensitive(not self._removing_orphans)
            for pkg in orphans:
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(pkg)
                r.set_subtitle("Unneeded dependency (pacman -Qdtq)")
                self.row_orphans.add_row(r)
                self._orphan_rows.append(r)
        else:
            self.row_orphans.set_subtitle("No orphan packages found — clean system")
            self.row_orphans.set_expanded(False)
            self.row_orphans.set_enable_expansion(False)
            self.btn_remove_orphans.set_visible(False)

        # .pacnew / .pacsave expander
        for r in self._pacnew_rows:
            self.row_pacnew.remove(r)
        self._pacnew_rows.clear()

        if pacnew:
            self.row_pacnew.set_subtitle(
                f"{len(pacnew)} config file(s) in /etc waiting for manual merge"
            )
            self.row_pacnew.set_enable_expansion(True)
            for path in pacnew:
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(path)
                btn_cp = Gtk.Button(icon_name="edit-copy-symbolic")
                btn_cp.add_css_class("flat")
                btn_cp.set_valign(Gtk.Align.CENTER)
                btn_cp.set_tooltip_text("Copy file path")
                btn_cp.connect("clicked", self._on_copy_text, path, "Path copied to clipboard")
                r.add_suffix(btn_cp)
                self.row_pacnew.add_row(r)
                self._pacnew_rows.append(r)
        else:
            self.row_pacnew.set_subtitle("No .pacnew or .pacsave files pending in /etc")
            self.row_pacnew.set_expanded(False)
            self.row_pacnew.set_enable_expansion(False)

        # Recent pacman log
        for r in self._history_rows:
            self.row_history.remove(r)
        self._history_rows.clear()

        if recent:
            self.row_history.set_subtitle("Last 20 installs, upgrades, and removals from /var/log/pacman.log")
            self.row_history.set_enable_expansion(True)
            for entry in recent:
                r = Adw.ActionRow()
                r.set_use_markup(False)
                r.set_title(entry["package"])
                r.set_subtitle(f"{entry['detail']}  •  {entry['time']}")

                pill = Gtk.Label(label=entry["action"].capitalize())
                if entry["action"] == "installed":
                    pill.add_css_class("service-pill-active")
                elif entry["action"] == "removed":
                    pill.add_css_class("service-pill-failed")
                else:
                    pill.add_css_class("update-pill-official")
                pill.set_valign(Gtk.Align.CENTER)
                r.add_suffix(pill)

                self.row_history.add_row(r)
                self._history_rows.append(r)
        else:
            self.row_history.set_subtitle("No recent entries found in /var/log/pacman.log")
            self.row_history.set_enable_expansion(False)

        # Show or clear pacman-contrib banner based on current tool availability
        if not self._checked_official:
            if not s.get("has_checkupdates", True):
                self.notice_lbl.set_label(
                    "Install pacman-contrib (checkupdates & paccache) for safe official update checks and cache trimming."
                )
                self.btn_install_contrib.set_visible(True)
                self.notice_banner.set_visible(True)
            else:
                self.notice_banner.set_visible(False)

    def _rebuild_updates_lists(self) -> None:
        self._fill_update_listbox(
            self.official_updates_list,
            self._official_updates,
            checked=self._checked_official,
            show_all=self._show_all_official,
            on_show_all=self._on_show_all_official,
            unchecked_title="Click Check Updates to scan official Arch repositories",
            unchecked_sub="Uses checkupdates (isolated DB, never partial-upgrades) — upgrades run strictly with sudo pacman -Syu",
            uptodate_title="Official repositories are up to date",
            uptodate_sub="0 pending pacman updates",
            pill_class="update-pill-official",
        )
        helper = self._summary.get("aur_helper") or arch_maint.detect_aur_helper() or "AUR"
        self._fill_update_listbox(
            self.aur_updates_list,
            self._aur_updates,
            checked=self._checked_aur,
            show_all=self._show_all_aur,
            on_show_all=self._on_show_all_aur,
            unchecked_title="Click Check Updates to scan AUR packages",
            unchecked_sub=f"Checks with `{helper} -Qua` — updates run strictly with `{helper} -Sua` (AUR only)",
            uptodate_title="AUR packages are up to date",
            uptodate_sub=f"Checked with {helper} — 0 pending AUR updates",
            pill_class="update-pill-aur",
        )

    def _fill_update_listbox(
        self,
        listbox: Gtk.ListBox,
        items: list[dict],
        *,
        checked: bool,
        show_all: bool,
        on_show_all,
        unchecked_title: str,
        unchecked_sub: str,
        uptodate_title: str,
        uptodate_sub: str,
        pill_class: str,
    ) -> None:
        while child := listbox.get_first_child():
            listbox.remove(child)

        if not checked:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(unchecked_title)
            row.set_subtitle(unchecked_sub)
            row.set_icon_name("software-update-available-symbolic")
            listbox.append(row)
            return

        if not items:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(uptodate_title)
            row.set_subtitle(uptodate_sub)
            row.set_icon_name("object-select-symbolic")
            listbox.append(row)
            return

        limit = len(items) if show_all else min(len(items), MAX_VISIBLE_UPDATES)
        for upd in items[:limit]:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(upd["name"])
            row.set_subtitle(f"{upd['old']}  →  {upd['new']}")
            row.set_title_lines(1)
            row.set_subtitle_lines(1)

            pill = Gtk.Label(label=upd["source"])
            pill.set_valign(Gtk.Align.CENTER)
            pill.add_css_class(pill_class)
            row.add_suffix(pill)
            listbox.append(row)

        remaining = len(items) - limit
        if remaining > 0:
            more = Adw.ActionRow()
            more.set_use_markup(False)
            more.set_title(f"Show {remaining} more pending updates")
            more.set_activatable(True)
            more.connect("activated", on_show_all)
            btn = Gtk.Button(label="Show All")
            btn.add_css_class("net-action-btn")
            btn.add_css_class("pill")
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect("clicked", on_show_all)
            more.add_suffix(btn)
            listbox.append(more)

    # ── Actions ────────────────────────────────────────────────────────────────

    def _on_show_all_official(self, *_args) -> None:
        self._show_all_official = True
        self._rebuild_updates_lists()

    def _on_show_all_aur(self, *_args) -> None:
        self._show_all_aur = True
        self._rebuild_updates_lists()

    def _on_copy_text(self, _btn, text: str, toast: str) -> None:
        display = Gdk.Display.get_default()
        if display:
            display.get_clipboard().set(GObject.Value(str, text))
            self.app._show_toast(toast)

    def _on_copy_official_cmd(self, _btn) -> None:
        cmd = arch_maint.get_official_update_command()
        self._on_copy_text(None, cmd, f"Copied `{cmd}`")

    def _on_copy_aur_cmd(self, _btn) -> None:
        cmd = arch_maint.get_aur_update_command()
        if cmd:
            self._on_copy_text(None, cmd, f"Copied `{cmd}`")

    def _on_launch_official_update(self, _btn) -> None:
        ok, msg = arch_maint.launch_official_update_in_terminal()
        self.app._show_toast(msg)

    def _on_launch_aur_update(self, _btn) -> None:
        ok, msg = arch_maint.launch_aur_update_in_terminal()
        self.app._show_toast(msg)

    def _on_open_arch_news(self, _btn) -> None:
        launcher = Gtk.UriLauncher(uri="https://archlinux.org/news/")
        launcher.launch(self.app.win, None, None)

    def _on_refresh_mirrors(self, _btn) -> None:
        ok, msg = arch_maint.launch_reflector_in_terminal()
        self.app._show_toast(msg)

    def _set_mirrors_busy(self, busy: bool) -> None:
        self._editing_mirrors = busy
        self.mirror_spinner.set_visible(busy)
        if busy:
            self.mirror_spinner.start()
        else:
            self.mirror_spinner.stop()
        self.btn_add_mirror.set_sensitive(not busy)
        for btn, allow_enable in self._mirror_action_btns:
            btn.set_sensitive(allow_enable and not busy)

    def _on_add_mirror_clicked(self, _btn) -> None:
        if self._editing_mirrors:
            return
        dialog = Adw.AlertDialog.new(
            "Add Pacman Mirror",
            "Enter a mirror URL (e.g. https://geo.mirror.pkgbuild.com). `/$repo/os/$arch` is added automatically if omitted.",
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("https://geo.mirror.pkgbuild.com/$repo/os/$arch")
        dialog.set_extra_child(entry)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add Mirror")
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

        submitted = {"done": False}

        def submit():
            if submitted["done"] or self._editing_mirrors:
                return
            raw = entry.get_text().strip()
            ok_v, err_or_url = arch_maint.validate_mirror_url(raw)
            if not ok_v:
                self.app._show_toast(err_or_url)
                return
            submitted["done"] = True
            self._set_mirrors_busy(True)

            def worker():
                ok, msg = arch_maint.add_mirror(err_or_url)
                GLib.idle_add(self._on_mirror_edit_done, ok, msg)

            threading.Thread(target=worker, daemon=True).start()

        def on_enter(_e):
            if not submitted["done"]:
                submit()
                if submitted["done"]:
                    dialog.close()

        entry.connect("activate", on_enter)

        def on_response(_d, response):
            if response == "add":
                submit()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_move_mirror_top_clicked(self, _btn, url: str) -> None:
        if self._editing_mirrors:
            return
        self._set_mirrors_busy(True)

        def worker():
            ok, msg = arch_maint.move_mirror_to_top(url)
            GLib.idle_add(self._on_mirror_edit_done, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_remove_mirror_clicked(self, _btn, mirror: dict) -> None:
        if self._editing_mirrors:
            return
        dialog = Adw.AlertDialog.new(
            f"Remove {mirror['host']}?",
            f"This removes {mirror['url']} from /etc/pacman.d/mirrorlist (a .bak backup is saved automatically).",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "remove" and not self._editing_mirrors:
                self._set_mirrors_busy(True)

                def worker():
                    ok, msg = arch_maint.remove_mirror(mirror["url"])
                    GLib.idle_add(self._on_mirror_edit_done, ok, msg)

                threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_mirror_edit_done(self, ok: bool, msg: str) -> bool:
        self._set_mirrors_busy(False)
        self.app._show_toast(msg)
        self.refresh_async(check_updates=False)
        return False

    def _on_clean_cache_clicked(self, _btn) -> None:
        if self._cleaning_cache:
            return
        cache_str = arch_maint.format_size(self._summary.get("cache_bytes", 0))
        dialog = Adw.AlertDialog.new(
            "Clean Pacman Cache?",
            f"This runs `paccache -rk3` via Polkit, keeping the last 3 versions of every installed package for rollback safety.\n\nCurrent cache size: {cache_str}",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clean", "Clean Cache")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("clean", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response == "clean" and not self._cleaning_cache:
                self._run_clean_cache()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _run_clean_cache(self) -> None:
        self._cleaning_cache = True
        self.cache_spinner.set_visible(True)
        self.cache_spinner.start()
        self.btn_clean_cache.set_sensitive(False)

        def worker():
            ok, msg = arch_maint.clean_pacman_cache()
            GLib.idle_add(self._on_clean_cache_done, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_clean_cache_done(self, ok: bool, msg: str) -> bool:
        self._cleaning_cache = False
        self.cache_spinner.stop()
        self.cache_spinner.set_visible(False)
        self.btn_clean_cache.set_sensitive(True)
        self.app._show_toast(msg)
        self.refresh_async(check_updates=False)
        return False

    def _on_remove_orphans_clicked(self, _btn) -> None:
        orphans = list(self._summary.get("orphans", []))
        if not orphans or self._removing_orphans:
            return

        dialog = Adw.AlertDialog.new(
            f"Remove {len(orphans)} Orphan Package(s)?",
            "This runs `pacman -Rns` via Polkit to remove the unneeded packages below along with any recursive dependencies that only they required:",
        )

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_propagate_natural_height(True)
        scrolled.set_max_content_height(240)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        for pkg in orphans:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(pkg)
            listbox.append(row)
        scrolled.set_child(listbox)
        dialog.set_extra_child(scrolled)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove Orphans")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "remove" and not self._removing_orphans:
                self._run_remove_orphans(orphans)

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _run_remove_orphans(self, orphans: list[str]) -> None:
        self._removing_orphans = True
        self.orphan_spinner.set_visible(True)
        self.orphan_spinner.start()
        self.btn_remove_orphans.set_sensitive(False)

        def worker():
            ok, msg = arch_maint.remove_orphan_packages(orphans)
            GLib.idle_add(self._on_remove_orphans_done, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_remove_orphans_done(self, ok: bool, msg: str) -> bool:
        self._removing_orphans = False
        self.orphan_spinner.stop()
        self.orphan_spinner.set_visible(False)
        self.btn_remove_orphans.set_sensitive(True)
        self.app._show_toast(msg)
        self.refresh_async(check_updates=False)
        return False
