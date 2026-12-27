"""GNOME-simple Audio settings page styled for arch-gtk."""
import threading
import time

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import audio
import peripherals
import pkg_install
from widgets import (
    _bar_class,
    _build_section_header,
    append_de_notice_if_needed,
    create_companion_section,
    populate_companion_section,
    prevent_scroll_hijack,
)


def _resolve_app_icon(icon_name: str, fallback: str = "audio-x-generic-symbolic") -> str:
    if not icon_name:
        return fallback
    display = Gdk.Display.get_default()
    if display:
        theme = Gtk.IconTheme.get_for_display(display)
        if theme.has_icon(icon_name):
            return icon_name
        sym = f"{icon_name}-symbolic"
        if theme.has_icon(sym):
            return sym
    return fallback


def _run_async(fn, *args) -> None:
    threading.Thread(target=fn, args=args, daemon=True).start()


def _style_vol_badge(badge: Gtk.Label, pct: int, muted: bool) -> None:
    badge.set_text("Muted" if muted else f"{pct}%")
    badge.remove_css_class("muted")
    badge.remove_css_class("overamp")
    if muted:
        badge.add_css_class("muted")
    elif pct > 100:
        badge.add_css_class("overamp")


def _style_mute_btn(btn: Gtk.Button, pct: int, muted: bool, is_input: bool = False) -> None:
    btn.set_icon_name(audio.volume_icon_name(pct, muted, is_input=is_input))
    if muted:
        btn.add_css_class("muted")
        btn.set_tooltip_text("Unmute")
    else:
        btn.remove_css_class("muted")
        btn.set_tooltip_text("Mute")


class AudioPageController:
    """Manages state, live pactl sync, and throttled controls for the Audio tab."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._updating = False
        self._refreshing = False
        self._pending_refresh = False
        self._is_visible_tab = False
        self._mic_test_active = False
        self._mic_meter = audio.MicLevelMonitor(self._on_mic_level)

        # Track user slider interaction timestamps so pactl subscribe echoes don't fight dragging
        self._slider_lock_until: dict[str, float] = {}
        self._throttle_timers: dict[str, int] = {}

        # Stream widget caches keyed by pactl stream index
        self._playback_rows: dict[int, dict] = {}
        self._recording_rows: dict[int, dict] = {}
        self._card_rows: dict[str, Adw.ComboRow] = {}

        # Option lookup tables for ComboRows
        self._sink_names: list[str] = []
        self._sink_port_names: list[str] = []
        self._source_names: list[str] = []
        self._source_port_names: list[str] = []

        self.root = self._build_ui()

    # ── UI Construction ────────────────────────────────────────────────────────

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("audio")
        scrolled.get_title = lambda: "Audio"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable / Error fallback
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("audio-volume-muted-symbolic")
        self.status_page.set_title("Audio Server Unavailable")
        self.status_page.set_description("Connect PipeWire or PulseAudio to manage sound devices.")

        audio_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        audio_actions.set_halign(Gtk.Align.CENTER)

        btn_install_audio = pkg_install.make_install_button(
            self.app,
            "Install PipeWire Audio",
            ["pipewire", "pipewire-pulse", "wireplumber"],
            suggested=True,
        )
        audio_actions.append(btn_install_audio)

        btn_retry = Gtk.Button(label="Retry Connection")
        btn_retry.add_css_class("net-action-btn")
        btn_retry.add_css_class("pill")
        btn_retry.connect("clicked", lambda _b: self.refresh_async())
        audio_actions.append(btn_retry)

        self.status_page.set_child(audio_actions)
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Main Audio Controls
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
        self.server_pill = Gtk.Label(label="● PipeWire")
        self.server_pill.add_css_class("live-status-pill")
        hero_start.append(self.server_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("audio-speakers-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Sound")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Active output")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_output_badge = Gtk.Label(label="Detecting…")
        self.hero_output_badge.add_css_class("hero-cpu-badge")
        self.hero_output_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_output_badge.set_max_width_chars(32)
        sub_box.append(self.hero_output_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)
        append_de_notice_if_needed(main_box, "Sound settings")

        # ── Output Section ─────────────────────────────────────────────────────
        out_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        out_hdr.add_css_class("section-title-box")

        out_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        out_left.set_hexpand(True)
        out_left.set_valign(Gtk.Align.CENTER)
        out_ic = Gtk.Image.new_from_icon_name("audio-speakers-symbolic")
        out_ic.add_css_class("category-icon")
        out_left.append(out_ic)
        out_lbl = Gtk.Label(label="Output")
        out_lbl.add_css_class("section-title-label")
        out_left.append(out_lbl)
        out_hdr.append(out_left)

        self.btn_test_sound = Gtk.Button()
        test_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        test_inner.append(Gtk.Image.new_from_icon_name("audio-volume-high-symbolic"))
        test_inner.append(Gtk.Label(label="Test Sound"))
        self.btn_test_sound.set_child(test_inner)
        self.btn_test_sound.add_css_class("net-action-btn")
        self.btn_test_sound.add_css_class("pill")
        self.btn_test_sound.set_valign(Gtk.Align.CENTER)
        self.btn_test_sound.set_tooltip_text("Play a short chime on the active output device")
        self.btn_test_sound.connect("clicked", self._on_test_sound_clicked)
        out_hdr.append(self.btn_test_sound)
        main_box.append(out_hdr)

        self.out_card = self._build_device_volume_card(is_input=False)
        main_box.append(self.out_card["card"])

        grp_out = Adw.PreferencesGroup()

        self.row_out_device = Adw.ComboRow()
        self.row_out_device.set_title("Output Device")
        self.row_out_device.set_subtitle("Choose your default speakers or headphones")
        self.row_out_device.set_icon_name("audio-speakers-symbolic")
        self.row_out_device.connect("notify::selected", self._on_out_device_selected)
        grp_out.add(self.row_out_device)

        self.row_out_port = Adw.ComboRow()
        self.row_out_port.set_title("Output Port")
        self.row_out_port.set_subtitle("Switch jack or connector on the active device")
        self.row_out_port.set_icon_name("audio-headphones-symbolic")
        self.row_out_port.set_visible(False)
        self.row_out_port.connect("notify::selected", self._on_out_port_selected)
        grp_out.add(self.row_out_port)

        self.row_overamp = Adw.SwitchRow()
        self.row_overamp.set_title("Over-Amplification")
        self.row_overamp.set_subtitle("Allow output volume above 100% (up to 150%)")
        self.row_overamp.set_icon_name("audio-volume-high-symbolic")
        self.row_overamp.set_active(self.app.ui_settings.get("audio_over_amplification", False))
        self.row_overamp.connect("notify::active", self._on_overamp_toggled)
        grp_out.add(self.row_overamp)

        main_box.append(grp_out)

        # ── Input Section ──────────────────────────────────────────────────────
        main_box.append(_build_section_header("Input", "audio-input-microphone-symbolic"))

        self.in_card = self._build_device_volume_card(is_input=True)
        main_box.append(self.in_card["card"])

        grp_in = Adw.PreferencesGroup()

        self.row_in_device = Adw.ComboRow()
        self.row_in_device.set_title("Input Device")
        self.row_in_device.set_subtitle("Choose your default microphone")
        self.row_in_device.set_icon_name("audio-input-microphone-symbolic")
        self.row_in_device.connect("notify::selected", self._on_in_device_selected)
        grp_in.add(self.row_in_device)

        self.row_in_port = Adw.ComboRow()
        self.row_in_port.set_title("Input Port")
        self.row_in_port.set_subtitle("Switch microphone connector on the active device")
        self.row_in_port.set_icon_name("audio-input-microphone-symbolic")
        self.row_in_port.set_visible(False)
        self.row_in_port.connect("notify::selected", self._on_in_port_selected)
        grp_in.add(self.row_in_port)

        main_box.append(grp_in)

        # ── Applications (Playback & Recording) ────────────────────────────────
        main_box.append(_build_section_header("Applications", "applications-multimedia-symbolic"))

        self.grp_playback = Adw.PreferencesGroup()
        self.grp_playback.set_title("Volume Levels")
        self.grp_playback.set_description("Adjust individual app volumes or route an app to another output")

        self.playback_listbox = Gtk.ListBox()
        self.playback_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.playback_listbox.add_css_class("boxed-list")
        self.grp_playback.add(self.playback_listbox)
        main_box.append(self.grp_playback)

        self.grp_recording = Adw.PreferencesGroup()
        self.grp_recording.set_title("Recording")
        self.grp_recording.set_description("Apps currently capturing audio from a microphone")
        self.grp_recording.set_margin_top(16)
        self.grp_recording.set_visible(False)

        self.recording_listbox = Gtk.ListBox()
        self.recording_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.recording_listbox.add_css_class("boxed-list")
        self.grp_recording.add(self.recording_listbox)
        main_box.append(self.grp_recording)

        # ── Hardware Profiles (Collapsed by default) ───────────────────────────
        main_box.append(_build_section_header("Hardware Profiles", "audio-card-symbolic"))

        grp_profiles = Adw.PreferencesGroup()
        self.profiles_expander = Adw.ExpanderRow()
        self.profiles_expander.set_title("Sound Card Profiles")
        self.profiles_expander.set_subtitle("Switch Bluetooth A2DP/Headset, HDMI, or Analog modes")
        self.profiles_expander.set_icon_name("audio-card-symbolic")
        self.profiles_expander.set_expanded(False)
        grp_profiles.add(self.profiles_expander)
        main_box.append(grp_profiles)

        self.companion_section = create_companion_section()
        main_box.append(self.companion_section)

        self._apply_overamp_bounds()
        return scrolled

    def _build_device_volume_card(self, is_input: bool) -> dict:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("audio-volume-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.set_valign(Gtk.Align.CENTER)

        mute_btn = Gtk.Button(
            icon_name="microphone-sensitivity-high-symbolic" if is_input else "audio-volume-high-symbolic"
        )
        mute_btn.add_css_class("audio-mute-btn")
        mute_btn.set_valign(Gtk.Align.CENTER)
        mute_btn.connect("clicked", lambda _b: self._on_device_mute_clicked(is_input))
        top.append(mute_btn)

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info_box.set_hexpand(True)
        info_box.set_valign(Gtk.Align.CENTER)

        title_lbl = Gtk.Label(label="No device selected")
        title_lbl.add_css_class("audio-device-title")
        title_lbl.set_halign(Gtk.Align.START)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_box.append(title_lbl)

        sub_lbl = Gtk.Label(label="Waiting for audio server…")
        sub_lbl.add_css_class("audio-device-subtitle")
        sub_lbl.set_halign(Gtk.Align.START)
        sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_box.append(sub_lbl)

        top.append(info_box)

        battery_box = None
        battery_icon = None
        battery_lbl = None
        if not is_input:
            battery_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            battery_box.add_css_class("battery-pill")
            battery_box.set_valign(Gtk.Align.CENTER)
            battery_box.set_visible(False)

            battery_icon = Gtk.Image.new_from_icon_name("battery-good-symbolic")
            battery_icon.set_pixel_size(14)
            battery_box.append(battery_icon)

            battery_lbl = Gtk.Label(label="")
            battery_box.append(battery_lbl)
            top.append(battery_box)

        vol_badge = Gtk.Label(label="—")
        vol_badge.add_css_class("audio-vol-badge")
        vol_badge.set_valign(Gtk.Align.CENTER)
        top.append(vol_badge)

        card.append(top)

        adj = Gtk.Adjustment(value=50, lower=0, upper=100, step_increment=2, page_increment=10)
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        scale.set_round_digits(0)
        prevent_scroll_hijack(scale)
        scale.connect("value-changed", lambda s: self._on_device_volume_changed(is_input, s))
        card.append(scale)

        mic_bar = None
        mic_state_lbl = None
        mic_test_btn = None
        if is_input:
            meter_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            meter_box.set_margin_top(2)

            meter_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            meter_top.set_valign(Gtk.Align.CENTER)
            meter_lbl = Gtk.Label(label="Input Level")
            meter_lbl.add_css_class("audio-device-subtitle")
            meter_lbl.set_halign(Gtk.Align.START)
            meter_lbl.set_hexpand(True)
            meter_top.append(meter_lbl)

            mic_state_lbl = Gtk.Label(label="Off")
            mic_state_lbl.add_css_class("audio-device-subtitle")
            mic_state_lbl.set_halign(Gtk.Align.END)
            meter_top.append(mic_state_lbl)

            mic_test_btn = Gtk.ToggleButton(label="Test Mic")
            mic_test_btn.add_css_class("filter-pill")
            mic_test_btn.set_valign(Gtk.Align.CENTER)
            mic_test_btn.set_tooltip_text(
                "Start live visual mic level meter (opt in so Bluetooth headsets stay in high quality audio mode)"
            )
            mic_test_btn.connect("toggled", self._on_mic_test_toggled)
            meter_top.append(mic_test_btn)

            meter_box.append(meter_top)

            mic_bar = Gtk.ProgressBar()
            mic_bar.add_css_class("usage-bar")
            mic_bar.add_css_class("mic-level-bar")
            mic_bar.set_fraction(0.0)
            mic_bar.set_tooltip_text("Live microphone input level (visual only, no audio playback)")
            meter_box.append(mic_bar)
            card.append(meter_box)

        return {
            "card": card,
            "mute_btn": mute_btn,
            "title_lbl": title_lbl,
            "sub_lbl": sub_lbl,
            "vol_badge": vol_badge,
            "scale": scale,
            "adj": adj,
            "mic_bar": mic_bar,
            "mic_state_lbl": mic_state_lbl,
            "mic_test_btn": mic_test_btn,
            "battery_box": battery_box,
            "battery_icon": battery_icon,
            "battery_lbl": battery_lbl,
        }

    # ── Async State Refresh ────────────────────────────────────────────────────

    def refresh_async(self, force_peripherals: bool = False) -> None:
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self._pending_refresh = False

        now = time.monotonic()
        last_ts = getattr(self, "_last_periph_poll_ts", 0.0)
        poll_periph = force_peripherals or (now - last_ts) >= 20.0
        cached_recs = getattr(self, "_last_companion_recs", None)
        cached_hs = getattr(self, "_last_headsets", [])

        def worker():
            try:
                state = audio.get_audio_state()
                if poll_periph:
                    recs = peripherals.get_recommendations_for_tab("sound")
                    headsets = audio.get_headset_battery()
                else:
                    recs = cached_recs
                    headsets = cached_hs
            except Exception as e:
                state, recs, headsets = {"available": False, "error": str(e)}, cached_recs, cached_hs
            GLib.idle_add(self._apply_state, state, recs, headsets, poll_periph)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(
        self,
        state: dict,
        recs: list[dict] | None = None,
        headsets: list[dict] | None = None,
        polled_periph: bool = False,
    ) -> bool:
        self._refreshing = False
        self._state = state
        if polled_periph:
            self._last_periph_poll_ts = time.monotonic()
            self._last_headsets = headsets or []

        if not state.get("available"):
            self._mic_meter.stop()
            self._set_mic_bar(0.0, "Unavailable")
            self.status_page.set_description(
                state.get("error") or "Could not connect to PipeWire or PulseAudio."
            )
            self.stack.set_visible_child_name("unavailable")
            if self._pending_refresh:
                self.refresh_async()
            return False

        if getattr(self.app, "audio_monitor", None):
            self.app.audio_monitor.start()

        self.stack.set_visible_child_name("ready")
        self.server_pill.set_text(f"● {state.get('server_name', 'Audio')}")

        if recs is not None and recs != getattr(self, "_last_companion_recs", None):
            self._last_companion_recs = recs
            populate_companion_section(self.companion_section, self.app, recs)

        self._updating = True
        try:
            self._sync_output(state)
            self._sync_headset_battery(headsets or [])
            self._sync_input(state)
            self._sync_streams(state, is_recording=False)
            self._sync_streams(state, is_recording=True)
            self._sync_cards(state)
        finally:
            self._updating = False

        if self._pending_refresh:
            self.refresh_async()
        return False

    def _sync_headset_battery(self, headsets: list[dict]) -> None:
        bat_box = self.out_card.get("battery_box")
        bat_icon = self.out_card.get("battery_icon")
        bat_lbl = self.out_card.get("battery_lbl")
        if not bat_box or not bat_icon or not bat_lbl:
            return
        if not headsets:
            bat_box.set_visible(False)
            return

        dev = headsets[0]
        name = dev.get("device") or "Wireless Headset"
        status = dev.get("status", "")
        level = dev.get("level")

        bat_box.remove_css_class("low")
        if status == "BATTERY_CHARGING":
            bat_icon.set_from_icon_name("battery-full-charging-symbolic")
            bat_lbl.set_text(f"{level}% Charging" if level is not None else "Charging")
            bat_box.set_tooltip_text(f"{name}: Charging" + (f" ({level}%)" if level is not None else ""))
        elif level is not None:
            if level <= 20:
                bat_icon.set_from_icon_name("battery-low-symbolic")
                bat_box.add_css_class("low")
            elif level <= 50:
                bat_icon.set_from_icon_name("battery-medium-symbolic")
            else:
                bat_icon.set_from_icon_name("battery-good-symbolic")
            bat_lbl.set_text(f"{level}%")
            bat_box.set_tooltip_text(f"{name} battery: {level}%")
        else:
            bat_box.set_visible(False)
            return
        bat_box.set_visible(True)

    def _is_slider_locked(self, key: str) -> bool:
        return time.monotonic() < self._slider_lock_until.get(key, 0.0)

    def _lock_slider(self, key: str, duration: float = 0.35) -> None:
        self._slider_lock_until[key] = time.monotonic() + duration

    def _schedule_throttled(self, key: str, fn, *args, delay_ms: int = 45) -> None:
        old_id = self._throttle_timers.pop(key, None)
        if old_id is not None:
            GLib.source_remove(old_id)

        def fire():
            self._throttle_timers.pop(key, None)
            _run_async(fn, *args)
            return False

        self._throttle_timers[key] = GLib.timeout_add(delay_ms, fire)

    def _apply_overamp_bounds(self) -> None:
        overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
        upper = audio.MAX_VOLUME_OVERAMP if overamp else audio.MAX_VOLUME_STANDARD

        # Output master scale
        self.out_card["adj"].set_upper(upper)
        self.out_card["scale"].clear_marks()
        if overamp:
            self.out_card["scale"].add_mark(100, Gtk.PositionType.BOTTOM, "100%")
        elif self.out_card["scale"].get_value() > 100:
            self.out_card["scale"].set_value(100)

        # Active playback app scales
        for item in self._playback_rows.values():
            item["adj"].set_upper(upper)
            item["scale"].clear_marks()
            if overamp:
                item["scale"].add_mark(100, Gtk.PositionType.BOTTOM, "100%")

    @staticmethod
    def _set_combo_options(widget, labels: list[str], selected_idx: int) -> None:
        if getattr(widget, "_last_labels", None) != labels:
            widget._last_labels = list(labels)
            widget.set_model(Gtk.StringList.new(labels))
        if labels and 0 <= selected_idx < len(labels):
            if widget.get_selected() != selected_idx:
                widget.set_selected(selected_idx)

    def _sync_output(self, state: dict) -> None:
        sinks = state.get("sinks", [])
        default_name = state.get("default_sink", "")
        active_sink = next((s for s in sinks if s["name"] == default_name), sinks[0] if sinks else None)

        new_names = [s["name"] for s in sinks]
        labels = [s["description"] for s in sinks] or ["No Output Devices"]
        self._sink_names = new_names

        if active_sink and active_sink["name"] in new_names:
            self._set_combo_options(self.row_out_device, labels, new_names.index(active_sink["name"]))
            self.row_out_device.set_sensitive(True)
        else:
            self._set_combo_options(self.row_out_device, labels, 0)
            self.row_out_device.set_sensitive(False)

        if active_sink:
            self.hero_output_badge.set_text(active_sink["description"])
            self.out_card["card"].set_sensitive(True)
            self.btn_test_sound.set_sensitive(not getattr(self, "_testing_sound", False))
            self.out_card["title_lbl"].set_text(active_sink["description"])

            ports = active_sink.get("ports", [])
            active_port_obj = next((p for p in ports if p["name"] == active_sink["active_port"]), None)
            sub = active_port_obj["description"] if active_port_obj else "Default Output"
            self.out_card["sub_lbl"].set_text(sub)
            self.row_out_device.set_icon_name(active_sink.get("icon", "audio-speakers-symbolic"))

            vol = active_sink["volume"]
            muted = active_sink["mute"]
            if not self._is_slider_locked("sink_master"):
                overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
                base_upper = audio.MAX_VOLUME_OVERAMP if overamp else audio.MAX_VOLUME_STANDARD
                target_upper = max(base_upper, vol) if vol > base_upper else base_upper
                if self.out_card["adj"].get_upper() != target_upper:
                    self.out_card["adj"].set_upper(target_upper)
                self.out_card["scale"].set_value(vol)
                _style_vol_badge(self.out_card["vol_badge"], vol, muted)
                _style_mute_btn(self.out_card["mute_btn"], vol, muted, is_input=False)

            if len(ports) > 1:
                self._sink_port_names = [p["name"] for p in ports]
                sel = self._sink_port_names.index(active_sink["active_port"]) if active_sink["active_port"] in self._sink_port_names else 0
                self._set_combo_options(self.row_out_port, [p["description"] for p in ports], sel)
                self.row_out_port.set_visible(True)
            else:
                self._sink_port_names = []
                self.row_out_port.set_visible(False)
        else:
            self.hero_output_badge.set_text("No Output")
            self.out_card["card"].set_sensitive(False)
            self.btn_test_sound.set_sensitive(False)
            self.out_card["title_lbl"].set_text("No Output Device Found")
            self.out_card["sub_lbl"].set_text("Check your audio hardware or profiles below")
            self.out_card["vol_badge"].set_text("—")
            self.row_out_port.set_visible(False)

    def _sync_input(self, state: dict) -> None:
        sources = state.get("sources", [])
        default_name = state.get("default_source", "")
        active_src = next((s for s in sources if s["name"] == default_name), sources[0] if sources else None)

        new_names = [s["name"] for s in sources]
        labels = [s["description"] for s in sources] or ["No Input Devices"]
        self._source_names = new_names

        if active_src and active_src["name"] in new_names:
            self._set_combo_options(self.row_in_device, labels, new_names.index(active_src["name"]))
            self.row_in_device.set_sensitive(True)
        else:
            self._set_combo_options(self.row_in_device, labels, 0)
            self.row_in_device.set_sensitive(False)

        if active_src:
            self.in_card["card"].set_sensitive(True)
            self.in_card["title_lbl"].set_text(active_src["description"])

            ports = active_src.get("ports", [])
            active_port_obj = next((p for p in ports if p["name"] == active_src["active_port"]), None)
            sub = active_port_obj["description"] if active_port_obj else "Default Microphone"
            self.in_card["sub_lbl"].set_text(sub)
            self.row_in_device.set_icon_name(active_src.get("icon", "audio-input-microphone-symbolic"))

            vol = active_src["volume"]
            muted = active_src["mute"]
            if not self._is_slider_locked("source_master"):
                self.in_card["scale"].set_value(min(100, vol))
                _style_vol_badge(self.in_card["vol_badge"], vol, muted)
                _style_mute_btn(self.in_card["mute_btn"], vol, muted, is_input=True)

            if len(ports) > 1:
                self._source_port_names = [p["name"] for p in ports]
                sel = self._source_port_names.index(active_src["active_port"]) if active_src["active_port"] in self._source_port_names else 0
                self._set_combo_options(self.row_in_port, [p["description"] for p in ports], sel)
                self.row_in_port.set_visible(True)
            else:
                self._source_port_names = []
                self.row_in_port.set_visible(False)

            self._sync_mic_meter(active_src)
        else:
            self.in_card["card"].set_sensitive(False)
            self.in_card["title_lbl"].set_text("No Microphone Found")
            self.in_card["sub_lbl"].set_text("Connect a microphone or headset")
            self.in_card["vol_badge"].set_text("—")
            self.row_in_port.set_visible(False)
            self._sync_mic_meter(None)

    def _sync_streams(self, state: dict, is_recording: bool) -> None:
        streams = state.get("source_outputs" if is_recording else "sink_inputs", [])
        devices = state.get("sources" if is_recording else "sinks", [])
        listbox = self.recording_listbox if is_recording else self.playback_listbox
        cache = self._recording_rows if is_recording else self._playback_rows

        if is_recording:
            self.grp_recording.set_visible(bool(streams))

        current_ids = {s["index"] for s in streams}
        cached_ids = set(cache.keys())

        # Remove dead rows or empty placeholder
        if not streams:
            for stale_id in list(cache.keys()):
                stale_key = f"{'rec' if is_recording else 'play'}_{stale_id}"
                tid = self._throttle_timers.pop(stale_key, None)
                if tid is not None:
                    GLib.source_remove(tid)
                self._slider_lock_until.pop(stale_key, None)
            while True:
                child = listbox.get_first_child()
                if not child:
                    break
                listbox.remove(child)
            cache.clear()
            if not is_recording:
                empty_row = Adw.ActionRow()
                empty_row.set_title("No applications currently playing audio")
                empty_row.set_subtitle("Apps like Firefox, Spotify, or Discord will show up here when active")
                empty_row.set_icon_name("audio-x-generic-symbolic")
                empty_row.set_sensitive(False)
                listbox.append(empty_row)
            return

        # Clear empty placeholder row if transitioning from 0 -> N streams
        if not cached_ids:
            while True:
                child = listbox.get_first_child()
                if not child:
                    break
                listbox.remove(child)

        for stale_id in cached_ids - current_ids:
            item = cache.pop(stale_id)
            listbox.remove(item["row"])
            stale_key = f"{'rec' if is_recording else 'play'}_{stale_id}"
            tid = self._throttle_timers.pop(stale_key, None)
            if tid is not None:
                GLib.source_remove(tid)
            self._slider_lock_until.pop(stale_key, None)

        dev_names = [d["name"] for d in devices]
        dev_indices = [d["index"] for d in devices]
        dev_labels = [d["description"] for d in devices]
        overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
        upper = audio.MAX_VOLUME_OVERAMP if (overamp and not is_recording) else audio.MAX_VOLUME_STANDARD

        for st in streams:
            idx = st["index"]
            if idx not in cache:
                item = self._build_stream_row(idx, is_recording, upper)
                cache[idx] = item
                listbox.append(item["row"])

            item = cache[idx]
            item["title_lbl"].set_text(st["app_name"])
            if st["media_name"]:
                item["sub_lbl"].set_text(st["media_name"])
                item["sub_lbl"].set_visible(True)
            else:
                item["sub_lbl"].set_visible(False)

            fallback = "audio-input-microphone-symbolic" if is_recording else "audio-x-generic-symbolic"
            item["icon"].set_from_icon_name(_resolve_app_icon(st["icon_name"], fallback))

            lock_key = f"{'rec' if is_recording else 'play'}_{idx}"
            vol = st["volume"]
            muted = st["mute"]
            item["muted"] = muted
            if not self._is_slider_locked(lock_key):
                if not is_recording and vol > item["adj"].get_upper():
                    item["adj"].set_upper(max(audio.MAX_VOLUME_OVERAMP, vol))
                elif not is_recording and vol <= upper and item["adj"].get_upper() > upper:
                    item["adj"].set_upper(upper)
                item["scale"].set_value(min(vol, item["adj"].get_upper()))
                _style_vol_badge(item["vol_badge"], vol, muted)
                _style_mute_btn(item["mute_btn"], vol, muted, is_input=is_recording)

            # Update per-app device routing dropdown
            if len(devices) > 1:
                item["device_names"] = dev_names
                target_dev_idx = st["source_index" if is_recording else "sink_index"]
                sel = dev_indices.index(target_dev_idx) if target_dev_idx in dev_indices else 0
                self._set_combo_options(item["route_dd"], dev_labels, sel)
                item["route_dd"].set_visible(True)
            else:
                item["device_names"] = []
                item["route_dd"].set_visible(False)

    def _build_stream_row(self, stream_index: int, is_recording: bool, upper: int) -> dict:
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        row.add_css_class("audio-stream-row")

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        vbox.set_margin_start(6)
        vbox.set_margin_end(6)
        vbox.set_margin_top(6)
        vbox.set_margin_bottom(6)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        icon_box.add_css_class("audio-app-icon-box")
        icon_box.set_halign(Gtk.Align.CENTER)
        icon_box.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(
            "audio-input-microphone-symbolic" if is_recording else "audio-x-generic-symbolic"
        )
        icon.set_pixel_size(18)
        icon.set_hexpand(True)
        icon.set_halign(Gtk.Align.CENTER)
        icon_box.append(icon)
        top.append(icon_box)

        txt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        txt_box.set_hexpand(True)
        txt_box.set_valign(Gtk.Align.CENTER)

        title_lbl = Gtk.Label(label="Application")
        title_lbl.add_css_class("audio-device-title")
        title_lbl.set_halign(Gtk.Align.START)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        txt_box.append(title_lbl)

        sub_lbl = Gtk.Label(label="")
        sub_lbl.add_css_class("audio-device-subtitle")
        sub_lbl.set_halign(Gtk.Align.START)
        sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        sub_lbl.set_visible(False)
        txt_box.append(sub_lbl)
        top.append(txt_box)

        route_dd = Gtk.DropDown()
        route_dd.add_css_class("audio-route-dropdown")
        route_dd.set_valign(Gtk.Align.CENTER)
        route_dd.set_tooltip_text("Input device for this app" if is_recording else "Output device for this app")
        route_dd.set_visible(False)
        top.append(route_dd)

        vbox.append(top)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bottom.set_valign(Gtk.Align.CENTER)

        mute_btn = Gtk.Button(
            icon_name="microphone-sensitivity-high-symbolic" if is_recording else "audio-volume-high-symbolic"
        )
        mute_btn.add_css_class("audio-mute-btn")
        mute_btn.set_valign(Gtk.Align.CENTER)
        bottom.append(mute_btn)

        adj = Gtk.Adjustment(value=100, lower=0, upper=upper, step_increment=2, page_increment=10)
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        scale.set_round_digits(0)
        if not is_recording and upper > 100:
            scale.add_mark(100, Gtk.PositionType.BOTTOM, "100%")
        prevent_scroll_hijack(scale)
        bottom.append(scale)

        vol_badge = Gtk.Label(label="100%")
        vol_badge.add_css_class("audio-vol-badge")
        vol_badge.set_valign(Gtk.Align.CENTER)
        bottom.append(vol_badge)

        vbox.append(bottom)
        row.set_child(vbox)

        item = {
            "row": row,
            "icon": icon,
            "title_lbl": title_lbl,
            "sub_lbl": sub_lbl,
            "route_dd": route_dd,
            "mute_btn": mute_btn,
            "scale": scale,
            "adj": adj,
            "vol_badge": vol_badge,
            "device_names": [],
            "muted": False,
        }

        def on_vol_changed(s):
            if self._updating:
                return
            pct = int(round(s.get_value()))
            lock_key = f"{'rec' if is_recording else 'play'}_{stream_index}"
            self._lock_slider(lock_key)
            _style_vol_badge(vol_badge, pct, item["muted"])
            _style_mute_btn(mute_btn, pct, item["muted"], is_input=is_recording)
            if is_recording:
                self._schedule_throttled(lock_key, audio.set_source_output_volume, stream_index, pct)
            else:
                overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
                self._schedule_throttled(lock_key, audio.set_sink_input_volume, stream_index, pct, overamp)

        def on_mute_clicked(_b):
            if self._updating:
                return
            new_muted = not item["muted"]
            item["muted"] = new_muted
            pct = int(round(scale.get_value()))
            _style_vol_badge(vol_badge, pct, new_muted)
            _style_mute_btn(mute_btn, pct, new_muted, is_input=is_recording)
            if is_recording:
                _run_async(audio.set_source_output_mute, stream_index, new_muted)
            else:
                _run_async(audio.set_sink_input_mute, stream_index, new_muted)

        def on_route_selected(dd, _spec):
            if self._updating:
                return
            sel = dd.get_selected()
            names = item["device_names"]
            if sel < len(names):
                target_name = names[sel]
                if is_recording:
                    _run_async(audio.move_source_output, stream_index, target_name)
                else:
                    _run_async(audio.move_sink_input, stream_index, target_name)

        scale.connect("value-changed", on_vol_changed)
        mute_btn.connect("clicked", on_mute_clicked)
        route_dd.connect("notify::selected", on_route_selected)

        return item

    def _sync_cards(self, state: dict) -> None:
        cards = state.get("cards", [])
        current_names = {c["name"] for c in cards}

        for stale in set(self._card_rows.keys()) - current_names:
            row = self._card_rows.pop(stale)
            self.profiles_expander.remove(row)

        for card in cards:
            cname = card["name"]
            if cname not in self._card_rows:
                row = Adw.ComboRow()
                row.set_use_markup(False)
                row.set_title(card["description"])
                row.set_icon_name(card.get("icon", "audio-card-symbolic"))
                row._card_name = cname
                row._profile_names = []
                row.connect("notify::selected", self._on_card_profile_selected)
                self._card_rows[cname] = row
                self.profiles_expander.add_row(row)

            row = self._card_rows[cname]
            row.set_title(card["description"])
            profiles = card.get("profiles", [])
            pnames = [p["name"] for p in profiles]
            pdescs = [p["description"] for p in profiles]
            row._profile_names = pnames
            sel = pnames.index(card["active_profile"]) if card["active_profile"] in pnames else 0
            self._set_combo_options(row, pdescs, sel)

    # ── User Control Handlers ──────────────────────────────────────────────────

    def _active_sink(self) -> dict | None:
        sinks = self._state.get("sinks", [])
        default_name = self._state.get("default_sink", "")
        return next((s for s in sinks if s["name"] == default_name), sinks[0] if sinks else None)

    def _active_source(self) -> dict | None:
        sources = self._state.get("sources", [])
        default_name = self._state.get("default_source", "")
        return next((s for s in sources if s["name"] == default_name), sources[0] if sources else None)

    def _on_test_sound_clicked(self, _btn) -> None:
        if getattr(self, "_testing_sound", False):
            return
        self._testing_sound = True
        self.btn_test_sound.set_sensitive(False)
        sink = self._state.get("default_sink", "")

        def worker():
            ok, err = audio.play_test_chime(sink)
            GLib.idle_add(self._on_test_sound_done, ok, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_sound_done(self, ok: bool, err: str) -> bool:
        self._testing_sound = False
        self.btn_test_sound.set_sensitive(bool(self._active_sink()))
        if not ok:
            self.app._show_toast(f"Test sound failed: {err}")
        return False

    def _on_out_device_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = row.get_selected()
        if idx < len(self._sink_names):
            _run_async(audio.set_default_sink, self._sink_names[idx])

    def _on_out_port_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        sink = self._active_sink()
        idx = row.get_selected()
        if sink and idx < len(self._sink_port_names):
            _run_async(audio.set_sink_port, sink["name"], self._sink_port_names[idx])

    def _on_in_device_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = row.get_selected()
        if idx < len(self._source_names):
            _run_async(audio.set_default_source, self._source_names[idx])

    def _on_in_port_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        src = self._active_source()
        idx = row.get_selected()
        if src and idx < len(self._source_port_names):
            _run_async(audio.set_source_port, src["name"], self._source_port_names[idx])

    def _on_device_volume_changed(self, is_input: bool, scale: Gtk.Scale) -> None:
        if self._updating:
            return
        dev = self._active_source() if is_input else self._active_sink()
        if not dev:
            return
        pct = int(round(scale.get_value()))
        card = self.in_card if is_input else self.out_card
        lock_key = "source_master" if is_input else "sink_master"
        self._lock_slider(lock_key)

        _style_vol_badge(card["vol_badge"], pct, dev["mute"])
        _style_mute_btn(card["mute_btn"], pct, dev["mute"], is_input=is_input)

        if is_input:
            self._schedule_throttled(lock_key, audio.set_source_volume, dev["name"], pct)
        else:
            overamp = bool(self.app.ui_settings.get("audio_over_amplification", False))
            self._schedule_throttled(lock_key, audio.set_sink_volume, dev["name"], pct, overamp)

    def _on_device_mute_clicked(self, is_input: bool) -> None:
        if self._updating:
            return
        dev = self._active_source() if is_input else self._active_sink()
        if not dev:
            return
        new_muted = not dev["mute"]
        dev["mute"] = new_muted
        card = self.in_card if is_input else self.out_card
        pct = int(round(card["scale"].get_value()))
        _style_vol_badge(card["vol_badge"], pct, new_muted)
        _style_mute_btn(card["mute_btn"], pct, new_muted, is_input=is_input)

        if is_input:
            _run_async(audio.set_source_mute, dev["name"], new_muted)
            self._sync_mic_meter(dev)
        else:
            _run_async(audio.set_sink_mute, dev["name"], new_muted)

    def _on_overamp_toggled(self, switch_row: Adw.SwitchRow, _spec) -> None:
        if self._updating:
            return
        active = switch_row.get_active()
        self.app.ui_settings["audio_over_amplification"] = active
        self.app._save_ui_settings()
        self._updating = True
        try:
            self._apply_overamp_bounds()
        finally:
            self._updating = False

        # If turning off over-amplification while current sink or playback streams are > 100%, clamp down to 100%
        if not active:
            sink = self._active_sink()
            if sink and sink["volume"] > 100:
                _run_async(audio.set_sink_volume, sink["name"], 100, False)
            for st in self._state.get("sink_inputs", []):
                if st.get("volume", 0) > 100:
                    _run_async(audio.set_sink_input_volume, st["index"], 100, False)

    def _on_card_profile_selected(self, row: Adw.ComboRow, _spec) -> None:
        if self._updating:
            return
        idx = row.get_selected()
        if idx < len(row._profile_names):
            _run_async(audio.set_card_profile, row._card_name, row._profile_names[idx])

    def sync_overamp_switch(self, active: bool) -> None:
        self._updating = True
        try:
            self.row_overamp.set_active(active)
            self._apply_overamp_bounds()
        finally:
            self._updating = False
        if not active:
            sink = self._active_sink()
            if sink and sink["volume"] > 100:
                _run_async(audio.set_sink_volume, sink["name"], 100, False)
            for st in self._state.get("sink_inputs", []):
                if st.get("volume", 0) > 100:
                    _run_async(audio.set_sink_input_volume, st["index"], 100, False)

    # ── Live Microphone Visualizer Lifecycle ───────────────────────────────────

    def on_tab_entered(self) -> None:
        self._is_visible_tab = True
        self.refresh_async(force_peripherals=True)
        self._sync_mic_meter(self._active_source())

    def on_tab_left(self) -> None:
        self._is_visible_tab = False
        self._mic_test_active = False
        btn = self.in_card.get("mic_test_btn")
        if btn is not None and btn.get_active():
            prev = self._updating
            self._updating = True
            try:
                btn.set_active(False)
            finally:
                self._updating = prev
        self._mic_meter.stop()
        self._set_mic_bar(0.0, "Off")

    def _on_mic_test_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._updating:
            return
        self._mic_test_active = btn.get_active()
        self._sync_mic_meter(self._active_source())

    def _sync_mic_meter(self, active_src: dict | None) -> None:
        btn = self.in_card.get("mic_test_btn")
        if btn is not None:
            can_test = bool(active_src and not active_src.get("mute"))
            btn.set_sensitive(can_test)
            if not can_test and btn.get_active():
                prev = self._updating
                self._updating = True
                try:
                    btn.set_active(False)
                finally:
                    self._updating = prev
                self._mic_test_active = False

        if not self._is_visible_tab or not active_src:
            self._mic_meter.stop()
            self._set_mic_bar(0.0, "No microphone" if not active_src else "Off")
            return
        if active_src.get("mute"):
            self._mic_meter.stop()
            self._set_mic_bar(0.0, "Muted")
            return
        if not self._mic_test_active:
            self._mic_meter.stop()
            self._set_mic_bar(0.0, "Off")
            return
        self._set_mic_bar(self.in_card["mic_bar"].get_fraction(), "Listening")
        self._mic_meter.start(active_src["name"])

    def _set_mic_bar(self, level: float, status_text: str | None = None) -> None:
        bar = self.in_card.get("mic_bar")
        lbl = self.in_card.get("mic_state_lbl")
        if bar is not None:
            frac = max(0.0, min(1.0, float(level)))
            bar.set_fraction(frac)
            for cls in ("low", "medium", "high"):
                bar.remove_css_class(cls)
            bar.add_css_class(_bar_class(frac))
        if lbl is not None and status_text is not None:
            lbl.set_text(status_text)

    def _on_mic_level(self, level: float) -> bool:
        if not self._is_visible_tab or not self._mic_test_active:
            return False
        src = self._active_source()
        if not src or src.get("mute"):
            self._set_mic_bar(0.0, "Muted" if src else "No microphone")
            return False
        self._set_mic_bar(level, "Active" if level > 0.04 else "Listening")
        return False

    def cleanup(self) -> None:
        self.on_tab_left()
        for tid in list(self._throttle_timers.values()):
            GLib.source_remove(tid)
        self._throttle_timers.clear()
