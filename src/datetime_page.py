"""Date & Time settings page (live clock, NTP sync, searchable timezone picker)."""
from datetime import datetime
import threading
import time

from gi.repository import Adw, GLib, Gtk, Pango

import datetime_backend
from widgets import _build_section_header, append_de_notice_if_needed


class DateTimePageController:
    """Manages live clock display, NTP sync toggle, 12h/24h format, and timezone selection."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._timezones: list[str] = []
        self._refreshing = False
        self._updating = False
        self._clock_timer_id: int | None = None

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("datetime")
        scrolled.get_title = lambda: "Date & Time"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("preferences-system-time-symbolic")
        self.status_page.set_title("Date & Time Unavailable")
        self.status_page.set_description("systemd-timedated (timedatectl) is not running.")
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Date & Time UI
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

        # Hero Banner with live ticking clock
        hero_center = Gtk.CenterBox()
        hero_center.add_css_class("hero-box")

        hero_start = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hero_start.set_valign(Gtk.Align.CENTER)
        self.status_pill = Gtk.Label(label="● NTP")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("preferences-system-time-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        self.clock_lbl = Gtk.Label(label="--:--:--")
        self.clock_lbl.add_css_class("hero-title")
        self.clock_lbl.add_css_class("clock-hero-time")
        self.clock_lbl.set_halign(Gtk.Align.START)
        text_box.append(self.clock_lbl)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.date_lbl = Gtk.Label(label="Loading…")
        self.date_lbl.add_css_class("hero-subtitle")
        sub_box.append(self.date_lbl)

        self.tz_badge = Gtk.Label(label="UTC")
        self.tz_badge.add_css_class("hero-cpu-badge")
        self.tz_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.tz_badge.set_max_width_chars(28)
        sub_box.append(self.tz_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Date and time settings")

        # ── Clock & Sync Controls ──────────────────────────────────────────────
        main_box.append(_build_section_header("Time & Region", "alarm-symbolic"))

        grp_main = Adw.PreferencesGroup()

        self.row_ntp = Adw.SwitchRow()
        self.row_ntp.set_use_markup(False)
        self.row_ntp.set_title("Automatic Date & Time")
        self.row_ntp.set_subtitle("Keep system clock synchronized over the network (NTP)")
        self.row_ntp.set_icon_name("preferences-system-network-symbolic")
        self.row_ntp.connect("notify::active", self._on_ntp_toggled)
        grp_main.add(self.row_ntp)

        self.row_24h = Adw.SwitchRow()
        self.row_24h.set_use_markup(False)
        self.row_24h.set_title("24-Hour Clock Display")
        self.row_24h.set_subtitle("Show time in 24-hour format (e.g. 18:30 instead of 6:30 PM)")
        self.row_24h.set_icon_name("preferences-system-time-symbolic")
        self.row_24h.set_active(bool(self.app.ui_settings.get("clock_24h", True)))
        self.row_24h.connect("notify::active", self._on_24h_toggled)
        grp_main.add(self.row_24h)

        self.row_tz = Adw.ActionRow()
        self.row_tz.set_use_markup(False)
        self.row_tz.set_title("Time Zone")
        self.row_tz.set_subtitle("Detecting…")
        self.row_tz.set_icon_name("preferences-system-time-symbolic")
        self.btn_tz = Gtk.Button(label="Change")
        self.btn_tz.add_css_class("net-action-btn")
        self.btn_tz.add_css_class("pill")
        self.btn_tz.set_valign(Gtk.Align.CENTER)
        self.btn_tz.connect("clicked", self._on_change_timezone_clicked)
        self.row_tz.add_suffix(self.btn_tz)
        grp_main.add(self.row_tz)

        main_box.append(grp_main)

        # ── Clock Status Details ───────────────────────────────────────────────
        main_box.append(_build_section_header("Hardware & Sync Details", "emblem-system-symbolic"))

        grp_details = Adw.PreferencesGroup()

        self.row_ntp_status = Adw.ActionRow()
        self.row_ntp_status.set_use_markup(False)
        self.row_ntp_status.set_title("Network Time Sync Status")
        self.row_ntp_status.set_subtitle("Checking…")
        grp_details.add(self.row_ntp_status)

        self.row_rtc = Adw.ActionRow()
        self.row_rtc.set_use_markup(False)
        self.row_rtc.set_title("Hardware Clock (RTC)")
        self.row_rtc.set_subtitle("Checking…")
        grp_details.add(self.row_rtc)

        main_box.append(grp_details)

        self._tick_clock()
        return scrolled

    # ── Live Clock ─────────────────────────────────────────────────────────────

    def on_tab_entered(self) -> None:
        self._tick_clock()
        self._start_clock_timer()
        self.refresh_async()

    def on_tab_left(self) -> None:
        self.cleanup()

    def _start_clock_timer(self) -> None:
        if self._clock_timer_id is None:
            self._clock_timer_id = GLib.timeout_add_seconds(1, self._tick_clock)

    def cleanup(self) -> None:
        if self._clock_timer_id is not None:
            GLib.source_remove(self._clock_timer_id)
            self._clock_timer_id = None

    def _tick_clock(self) -> bool:
        now = datetime.now().astimezone()
        use_24h = bool(self.app.ui_settings.get("clock_24h", True))
        time_str = now.strftime("%H:%M:%S") if use_24h else now.strftime("%I:%M:%S %p").lstrip("0")
        date_str = now.strftime("%A, %d %B %Y")
        tz_abbr = now.tzname() or ""

        self.clock_lbl.set_label(time_str)
        self.date_lbl.set_label(date_str)
        tz_name = self._state.get("timezone", "")
        if tz_name:
            self.tz_badge.set_label(f"{tz_name} ({tz_abbr})" if tz_abbr else tz_name)
        elif tz_abbr:
            self.tz_badge.set_label(tz_abbr)
        return True

    # ── Async State Loading ────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        def worker():
            state = datetime_backend.get_datetime_state()
            GLib.idle_add(self._apply_state, state)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict) -> bool:
        self._refreshing = False
        self._state = state

        if not state.get("available"):
            self.status_page.set_description(
                state.get("error") or "timedatectl is not available."
            )
            self.stack.set_visible_child_name("unavailable")
            return False

        self.stack.set_visible_child_name("ready")
        self._updating = True
        try:
            ntp_on = bool(state.get("ntp_enabled"))
            ntp_synced = bool(state.get("ntp_synced"))
            tz = state.get("timezone", "UTC")
            local_rtc = bool(state.get("local_rtc"))

            self.row_ntp.set_active(ntp_on)
            self.row_ntp.set_sensitive(bool(state.get("can_ntp", True)))
            self.row_tz.set_subtitle(tz)

            self.status_pill.remove_css_class("off")
            if ntp_synced:
                self.status_pill.set_label("● Synced")
            elif ntp_on:
                self.status_pill.set_label("● NTP On")
            else:
                self.status_pill.add_css_class("off")
                self.status_pill.set_label("● Manual")

            if ntp_synced:
                self.row_ntp_status.set_subtitle("Synchronized via systemd-timesyncd / NTP")
            elif ntp_on:
                self.row_ntp_status.set_subtitle("Enabled (waiting for network sync)")
            else:
                self.row_ntp_status.set_subtitle("Disabled (manual clock)")

            self.row_rtc.set_subtitle(
                "Local time (Windows dual-boot mode)"
                if local_rtc
                else "UTC (recommended Linux default)"
            )
            self._tick_clock()
        finally:
            self._updating = False
        return False

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_24h_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if getattr(self.app, "_resetting", False):
            self._tick_clock()
            return
        self.app.ui_settings["clock_24h"] = switch_row.get_active()
        self.app._save_ui_settings()
        self._tick_clock()

    def _on_ntp_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        enabled = switch_row.get_active()
        switch_row.set_sensitive(False)

        def worker():
            ok, err = datetime_backend.set_ntp_enabled(enabled)
            state = datetime_backend.get_datetime_state()
            GLib.idle_add(self._on_ntp_done, enabled, ok, err, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_ntp_done(self, enabled: bool, ok: bool, err: str, state: dict) -> bool:
        self.row_ntp.set_sensitive(True)
        if ok:
            self.app._show_toast("Automatic time sync enabled" if enabled else "Automatic time sync disabled")
        else:
            self.app._show_toast(err or "Failed to change NTP setting")
        self._apply_state(state)
        return False

    def _on_change_timezone_clicked(self, _btn) -> None:
        dialog = Adw.Dialog()
        dialog.set_title("Select Time Zone")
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
        search.set_placeholder_text("Search city or region (e.g. London, New_York, Tokyo)…")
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

        current_tz = self._state.get("timezone", "")

        def populate(query: str = ""):
            while child := listbox.get_first_child():
                listbox.remove(child)
            q = query.strip().lower().replace(" ", "_")
            matches = [tz for tz in self._timezones if (not q or q in tz.lower())]
            for tz in matches[:120]:
                row = Adw.ActionRow()
                row.set_use_markup(False)
                row.set_title(tz.replace("_", " "))
                row.set_activatable(True)
                if tz == current_tz:
                    ic = Gtk.Image.new_from_icon_name("object-select-symbolic")
                    ic.set_valign(Gtk.Align.CENTER)
                    row.add_suffix(ic)
                row.connect("activated", lambda _r, target=tz: apply_tz(target))
                listbox.append(row)

            if not matches:
                empty = Adw.ActionRow()
                empty.set_title("No matching time zones")
                empty.set_sensitive(False)
                listbox.append(empty)

        def apply_tz(target: str):
            if getattr(self, "_busy_tz", False):
                return
            self._busy_tz = True
            self.btn_tz.set_sensitive(False)
            dialog.close()
            self.app._show_toast(f"Setting timezone to {target}…")

            def worker():
                ok, err = datetime_backend.set_timezone(target)
                state = datetime_backend.get_datetime_state()
                GLib.idle_add(self._on_tz_done, target, ok, err, state)

            threading.Thread(target=worker, daemon=True).start()

        search.connect("search-changed", lambda e: populate(e.get_text()))

        dialog.present(self.app.win)

        if self._timezones:
            populate()
        else:
            loading = Adw.ActionRow()
            loading.set_title("Loading time zones…")
            listbox.append(loading)

            def load_tzs():
                tzs = datetime_backend.list_timezones()
                GLib.idle_add(on_tzs_loaded, tzs)

            def on_tzs_loaded(tzs: list[str]) -> bool:
                self._timezones = tzs
                populate(search.get_text())
                return False

            threading.Thread(target=load_tzs, daemon=True).start()

    def _on_tz_done(self, target: str, ok: bool, err: str, state: dict) -> bool:
        self._busy_tz = False
        self.btn_tz.set_sensitive(True)
        if ok:
            if hasattr(time, "tzset"):
                try:
                    time.tzset()
                except Exception:
                    pass
            self.app._show_toast(f"Time zone set to {target}")
        else:
            self.app._show_toast(err or "Failed to set time zone")
        self._apply_state(state)
        return False
