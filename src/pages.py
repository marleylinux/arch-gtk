"""UI page builders for arch-gtk (Dashboard, System Overview, Settings)."""
import os

from gi.repository import Adw, Gdk, Gtk, Pango

from constants import APP_ID, APP_VER, DEFAULT_TRAY_ITEMS, OVERVIEW_FIELDS, REPO_URL
import tray
from widgets import (
    _build_color_palette_row,
    _build_fetch_row,
    _build_monitor_card,
    _build_monitor_card_with_bar,
    _build_reboot_banner,
    _build_section_header,
)


def _make_page_scaffold(name: str, title: str) -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_vexpand(True)
    scrolled.set_name(name)

    clamp = Adw.Clamp()
    clamp.set_maximum_size(1000)
    clamp.set_margin_top(24)
    clamp.set_margin_bottom(32)
    clamp.set_margin_start(16)
    clamp.set_margin_end(16)
    scrolled.set_child(clamp)

    main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    clamp.set_child(main_box)
    return scrolled, main_box


def update_overview_logo(app) -> None:
    """Resolve and set the best distro or app logo on the Overview card."""
    logo_image = getattr(app, "overview_logo_image", None)
    if not logo_image:
        return

    os_logo = app.current_stats.get("os_logo", "")
    os_id = app.current_stats.get("os_id", "linux")
    id_like = app.current_stats.get("os_id_like", "").split()

    candidates: list[str] = []
    if os_logo and os_logo != "linux":
        candidates.append(os_logo)
    if os_id and os_id != "linux":
        candidates.extend([f"distributor-logo-{os_id}", f"{os_id}-logo", os_id])
    for parent_id in id_like:
        candidates.extend([f"distributor-logo-{parent_id}", f"{parent_id}-logo"])
    candidates.extend(["distributor-logo", "linux-logo", APP_ID])

    display = Gdk.Display.get_default()
    if display:
        theme = Gtk.IconTheme.get_for_display(display)
        for icon_name in candidates:
            if theme.has_icon(icon_name):
                logo_image.set_from_icon_name(icon_name)
                return

    asset_logo = "/usr/share/arch-gtk/assets/com.marley.arch-gtk.png"
    if not os.path.exists(asset_logo):
        curr_dir = os.path.dirname(os.path.abspath(__file__))
        asset_logo = os.path.join(curr_dir, "assets", "com.marley.arch-gtk.png")

    if os.path.exists(asset_logo):
        logo_image.set_from_file(asset_logo)
    else:
        logo_image.set_from_icon_name("computer-symbolic")


def _build_overview_page(app) -> Gtk.ScrolledWindow:
    """Build the classic fastfetch-style System Info overview page."""
    scrolled, main_box = _make_page_scaffold("overview", "System Info")

    fetch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
    fetch_box.add_css_class("fetch-container")
    fetch_box.set_vexpand(True)
    app.fetch_box = fetch_box

    # Left: Distro / App Logo
    logo_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    logo_container.set_valign(Gtk.Align.CENTER)
    logo_container.add_css_class("fetch-logo-box")
    app.logo_container = logo_container
    logo_container.set_visible(app.ui_settings.get("show_logo", True))

    logo_image = Gtk.Image()
    logo_image.add_css_class("fetch-logo-image")
    logo_image.set_pixel_size(160)
    app.overview_logo_image = logo_image
    update_overview_logo(app)

    logo_container.append(logo_image)
    fetch_box.append(logo_container)

    # Right: System Info Rows
    details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    details_box.set_valign(Gtk.Align.CENTER)
    details_box.set_hexpand(True)

    usr = app.ui_settings.get("custom_username") or app.current_stats.get("username", "user")
    host = app.ui_settings.get("custom_hostname") or app.current_stats.get("hostname", "host")
    app.fetch_title = Gtk.Label(label=f"{usr}@{host}")
    app.fetch_title.add_css_class("fetch-title")
    app.fetch_title.set_halign(Gtk.Align.START)
    app.fetch_title.set_xalign(0.0)
    app.fetch_title.set_hexpand(True)
    details_box.append(app.fetch_title)

    separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    separator.add_css_class("fetch-separator")
    details_box.append(separator)

    app.fetch_rows = {}
    for stat_key, label, _, default_vis in OVERVIEW_FIELDS:
        val = app.get_formatted_stat(stat_key)
        row = _build_fetch_row(label, val)
        is_visible = app.ui_settings.get("show_items", {}).get(stat_key, default_vis)
        row.set_visible(is_visible)
        details_box.append(row)
        app.fetch_rows[stat_key] = row

    palette = _build_color_palette_row()
    details_box.append(palette)
    app.palette_row = palette
    palette.set_visible(app.ui_settings.get("show_palette", True))

    fetch_box.append(details_box)
    main_box.append(fetch_box)

    return scrolled


def _make_card_grid(cards: list[Gtk.Widget]) -> Gtk.Grid:
    grid = Gtk.Grid()
    grid.set_column_homogeneous(True)
    grid.set_row_homogeneous(False)
    grid.set_column_spacing(16)
    grid.set_row_spacing(16)
    grid.set_hexpand(True)

    count = len(cards)
    for i, card in enumerate(cards):
        if count % 2 == 0 or count > 4:
            grid.attach(card, i % 2, i // 2, 1, 1)
        elif count == 3:
            if i < 2:
                grid.attach(card, i, 0, 1, 1)
            else:
                grid.attach(card, 0, 1, 2, 1)
        else:
            grid.attach(card, 0, i, 2, 1)
    return grid


def _build_dashboard_page(app) -> Gtk.ScrolledWindow:
    """Build the real-time hardware telemetry dashboard."""
    scrolled, main_box = _make_page_scaffold("dashboard", "Dashboard")

    hero_center = Gtk.CenterBox()
    hero_center.add_css_class("hero-box")

    hero_start = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    hero_start.set_valign(Gtk.Align.CENTER)

    app.live_badge = Gtk.Label(label="● Live")
    app.live_badge.add_css_class("live-status-pill")
    if app.ui_settings.get("refresh_interval", 2000) == 0:
        app.live_badge.set_label("● Manual")
        app.live_badge.add_css_class("off")
    hero_start.append(app.live_badge)
    hero_center.set_start_widget(hero_start)

    hero_center_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    hero_center_box.set_halign(Gtk.Align.CENTER)
    hero_center_box.set_valign(Gtk.Align.CENTER)

    hero_icon = Gtk.Image.new_from_icon_name("computer-symbolic")
    hero_icon.set_pixel_size(48)
    hero_icon.add_css_class("hero-icon")
    hero_center_box.append(hero_icon)

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text_box.set_valign(Gtk.Align.CENTER)

    app.hero_title = Gtk.Label(label="System Dashboard")
    app.hero_title.add_css_class("hero-title")
    app.hero_title.set_halign(Gtk.Align.START)
    text_box.append(app.hero_title)

    subtitle_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    subtitle_lbl = Gtk.Label(label="Active monitoring for")
    subtitle_lbl.add_css_class("hero-subtitle")
    subtitle_box.append(subtitle_lbl)

    app.hero_subtitle = Gtk.Label(label=app.current_stats.get("cpu_model", "CPU"))
    app.hero_subtitle.set_ellipsize(Pango.EllipsizeMode.END)
    app.hero_subtitle.add_css_class("hero-cpu-badge")
    subtitle_box.append(app.hero_subtitle)
    text_box.append(subtitle_box)

    hero_center_box.append(text_box)
    hero_center.set_center_widget(hero_center_box)
    main_box.append(hero_center)

    # Kernel upgrade reboot required banner (auto-hidden when not needed)
    app.dashboard_reboot_banner = _build_reboot_banner(app)
    main_box.append(app.dashboard_reboot_banner)

    # Processor Telemetry
    main_box.append(_build_section_header("Processor Telemetry", "system-run-symbolic"))
    app.card_cpu_clock = _build_monitor_card("CPU Speed", "GHz", "system-run-symbolic", tag_text="Clock", tag_class="cpu")
    app.card_cpu_temp = _build_monitor_card("CPU Temp", "°C", "weather-clear-symbolic", tag_text="Thermal", tag_class="thermal")
    app.card_cpu_load = _build_monitor_card_with_bar("CPU Load", "%", "system-run-symbolic", max_limit=100.0, tag_text="Usage", tag_class="live")

    gov = app.current_stats.get("cpu_governor", "Unknown")
    driver = app.current_stats.get("cpu_driver", "Unknown")
    app.card_cpu_gov = _build_monitor_card(
        "CPU Driver / Gov", "", "system-run-symbolic", initial_value=f"{driver} ({gov})", tag_text="Profile", tag_class="voltage"
    )
    main_box.append(_make_card_grid([app.card_cpu_clock, app.card_cpu_temp, app.card_cpu_load, app.card_cpu_gov]))

    # Graphics & AI Accelerators (GPU + NPU — dynamically shown when detected)
    app.accel_section_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    app.accel_section_box.set_visible(False)
    app.accel_section_box.append(_build_section_header("Graphics & AI Accelerators", "video-display-symbolic"))

    app.card_gpu_load = _build_monitor_card_with_bar("GPU Load", "%", "video-display-symbolic", max_limit=100.0, tag_text="GPU", tag_class="gpu")
    app.card_gpu_temp = _build_monitor_card("GPU Temp", "°C", "weather-clear-symbolic", tag_text="Thermal", tag_class="thermal")
    app.card_gpu_vram = _build_monitor_card_with_bar("GPU VRAM", "GiB", "video-display-symbolic", max_limit=8.0, tag_text="VRAM", tag_class="gpu")
    app.card_npu_load = _build_monitor_card_with_bar("NPU Usage", "%", "applications-science-symbolic", max_limit=100.0, tag_text="NPU", tag_class="memory")

    app.accel_grid_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    app.accel_section_box.append(app.accel_grid_container)
    app._accel_layout_key = None
    main_box.append(app.accel_section_box)

    # Memory & Storage
    main_box.append(_build_section_header("Memory & Storage", "drive-harddisk-symbolic"))
    app.card_ram = _build_monitor_card_with_bar(
        "Memory Usage", "GiB", "drive-harddisk-symbolic", max_limit=app.current_stats.get("mem_total", 16.0), tag_text="RAM", tag_class="memory"
    )
    app.card_swap = _build_monitor_card_with_bar(
        "Swap Space", "GiB", "drive-harddisk-symbolic", max_limit=app.current_stats.get("swap_total", 4.0), tag_text="Swap", tag_class="memory"
    )
    app.card_disk = _build_monitor_card_with_bar(
        "Disk Space (/)", "GiB", "drive-harddisk-symbolic", max_limit=app.current_stats.get("disk_total", 256.0), tag_text="Disk", tag_class="memory"
    )

    disks = app.current_stats.get("disks", [])
    disk_model = disks[0] if disks else "Unknown Storage"
    app.card_disk_models = _build_monitor_card(
        "Storage Device", "", "drive-harddisk-solidstate-symbolic", initial_value=disk_model, tag_text="Hardware", tag_class="memory"
    )
    main_box.append(_make_card_grid([app.card_ram, app.card_swap, app.card_disk, app.card_disk_models]))

    # Connectivity & Power
    main_box.append(_build_section_header("Connectivity & Power", "network-wireless-symbolic"))
    iface = app.current_stats.get("net_interface", "None")
    app.card_net_io = _build_monitor_card(
        "Network IO", "", "network-wired-symbolic", initial_value=f"{iface}", tag_text="Traffic", tag_class="live"
    )
    app.card_battery = _build_monitor_card_with_bar(
        "Battery Charge", "", "battery-symbolic", max_limit=100.0, tag_text="Power", tag_class="voltage"
    )
    main_box.append(_make_card_grid([app.card_net_io, app.card_battery]))

    # System Load & Tasks
    main_box.append(_build_section_header("System Load & Tasks", "applications-system-symbolic"))
    app.card_processes = _build_monitor_card("Active Processes", "tasks", "applications-system-symbolic", initial_value="—", tag_text="Tasks", tag_class="cpu")
    app.card_load_avg = _build_monitor_card("Load Averages", "", "applications-system-symbolic", initial_value="—", tag_text="Load", tag_class="live")
    main_box.append(_make_card_grid([app.card_processes, app.card_load_avg]))

    return scrolled


def _build_settings_page(app) -> Gtk.ScrolledWindow:
    """Build modern Libadwaita Settings page (Telemetry, Overview, About, Factory Reset)."""
    scrolled, main_box = _make_page_scaffold("settings", "Settings")

    # Telemetry Options
    main_box.append(_build_section_header("Telemetry & Identity", "preferences-system-symbolic"))

    group_options = Adw.PreferencesGroup()
    group_options.set_description("Configure live monitoring interval and display identity")

    interval_labels = ["1 Second", "2 Seconds", "5 Seconds", "Manual Only"]
    interval_values = [1000, 2000, 5000, 0]

    row_interval = Adw.ComboRow()
    row_interval.set_title("Telemetry Refresh Rate")
    row_interval.set_subtitle("How often live hardware metrics are polled")
    row_interval.set_icon_name("alarm-symbolic")
    row_interval.set_model(Gtk.StringList.new(interval_labels))
    row_interval._interval_values = interval_values

    cur_interval = app.ui_settings.get("refresh_interval", 2000)
    row_interval.set_selected(interval_values.index(cur_interval) if cur_interval in interval_values else 1)
    row_interval.connect("notify::selected", app.on_refresh_interval_changed)
    app.setting_interval_row = row_interval

    btn_reset_interval = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_interval.add_css_class("flat")
    btn_reset_interval.set_tooltip_text("Reset to default (2 seconds)")
    btn_reset_interval.set_valign(Gtk.Align.CENTER)
    btn_reset_interval.connect("clicked", lambda _b: row_interval.set_selected(1))
    row_interval.add_suffix(btn_reset_interval)
    group_options.add(row_interval)

    row_custom_user = Adw.EntryRow()
    row_custom_user.set_title("Custom Username")
    row_custom_user.set_text(app.ui_settings.get("custom_username", ""))
    app.setting_entry_user = row_custom_user

    def on_user_entry_changed(entry):
        if getattr(app, "_resetting", False):
            return
        app.ui_settings["custom_username"] = entry.get_text().strip()
        app._save_ui_settings()
        app._update_ui_values()

    row_custom_user.connect("changed", on_user_entry_changed)

    btn_reset_user = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_user.add_css_class("flat")
    btn_reset_user.set_tooltip_text("Clear custom username")
    btn_reset_user.set_valign(Gtk.Align.CENTER)
    btn_reset_user.connect("clicked", lambda _b: row_custom_user.set_text(""))
    row_custom_user.add_suffix(btn_reset_user)
    group_options.add(row_custom_user)

    row_custom_host = Adw.EntryRow()
    row_custom_host.set_title("Custom Hostname")
    row_custom_host.set_text(app.ui_settings.get("custom_hostname", ""))
    app.setting_entry_host = row_custom_host

    def on_host_entry_changed(entry):
        if getattr(app, "_resetting", False):
            return
        app.ui_settings["custom_hostname"] = entry.get_text().strip()
        app._save_ui_settings()
        app._update_ui_values()

    row_custom_host.connect("changed", on_host_entry_changed)

    btn_reset_host = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_host.add_css_class("flat")
    btn_reset_host.set_tooltip_text("Clear custom hostname")
    btn_reset_host.set_valign(Gtk.Align.CENTER)
    btn_reset_host.connect("clicked", lambda _b: row_custom_host.set_text(""))
    row_custom_host.add_suffix(btn_reset_host)
    group_options.add(row_custom_host)

    main_box.append(group_options)

    # System Tray Options
    main_box.append(_build_section_header("System Tray", "preferences-system-notifications-symbolic"))

    group_tray = Adw.PreferencesGroup()
    group_tray.set_description(
        "Show an arch-gtk icon in Waybar, nwg-panel, and other SNI bars. "
        "Left-click opens the Quick Panel; right-click gives Open and Quit."
    )

    tray_enabled = bool(app.ui_settings.get("tray_enabled", False))
    row_tray_enable = Adw.SwitchRow()
    row_tray_enable.set_title("Close to System Tray")
    row_tray_enable.set_subtitle(
        "Keep arch-gtk running in the background when closed (required for tray icons). "
        "Use `arch-gtk --minimized` to start in the tray."
    )
    row_tray_enable.set_icon_name("window-minimize-symbolic")
    row_tray_enable.set_active(tray_enabled)
    app.setting_switch_tray = row_tray_enable
    group_tray.add(row_tray_enable)

    style_labels = ["Color", "Monochrome"]
    style_values = ["color", "mono"]
    row_tray_style = Adw.ComboRow()
    row_tray_style.set_title("Tray Icon Style")
    row_tray_style.set_subtitle("Choose the color or monochrome arch-gtk icon for your bar")
    row_tray_style.set_icon_name("preferences-desktop-appearance-symbolic")
    row_tray_style.set_model(Gtk.StringList.new(style_labels))
    cur_style = str(app.ui_settings.get("tray_icon_style", "color"))
    row_tray_style.set_selected(style_values.index(cur_style) if cur_style in style_values else 0)
    row_tray_style.set_sensitive(tray_enabled)

    def on_tray_style_changed(combo, _spec):
        if getattr(app, "_resetting", False):
            return
        idx = combo.get_selected()
        if 0 <= idx < len(style_values):
            app.ui_settings["tray_icon_style"] = style_values[idx]
            app._save_ui_settings()
            if getattr(app, "tray_manager", None):
                app.tray_manager.sync_from_settings()

    row_tray_style.connect("notify::selected", on_tray_style_changed)
    app.setting_tray_style_row = row_tray_style
    group_tray.add(row_tray_style)

    click_labels = ["Quick Settings Popup", "Open Full Window"]
    click_values = ["quick_panel", "window"]
    row_tray_click = Adw.ComboRow()
    row_tray_click.set_title("Tray Left-Click Action")
    row_tray_click.set_subtitle("Open the compact Quick Panel (volume, toggles, batteries) or full window")
    row_tray_click.set_icon_name("view-grid-symbolic")
    row_tray_click.set_model(Gtk.StringList.new(click_labels))
    cur_click = str(app.ui_settings.get("tray_click_action", "quick_panel"))
    row_tray_click.set_selected(click_values.index(cur_click) if cur_click in click_values else 0)
    row_tray_click.set_sensitive(tray_enabled)

    def on_tray_click_changed(combo, _spec):
        if getattr(app, "_resetting", False):
            return
        idx = combo.get_selected()
        if 0 <= idx < len(click_values):
            app.ui_settings["tray_click_action"] = click_values[idx]
            app._save_ui_settings()

    row_tray_click.connect("notify::selected", on_tray_click_changed)
    app.setting_tray_click_row = row_tray_click
    group_tray.add(row_tray_click)

    row_low_bat = Adw.SwitchRow()
    row_low_bat.set_title("Low-Battery Desktop Alerts")
    row_low_bat.set_subtitle("Send a notification when wireless headset, mouse, or keyboard drops to ≤ 20%")
    row_low_bat.set_icon_name("battery-low-symbolic")
    row_low_bat.set_active(bool(app.ui_settings.get("tray_low_battery_notify", True)))
    row_low_bat.set_sensitive(tray_enabled)

    def on_low_bat_toggled(switch_row, _spec):
        if getattr(app, "_resetting", False):
            return
        app.ui_settings["tray_low_battery_notify"] = switch_row.get_active()
        app._save_ui_settings()

    row_low_bat.connect("notify::active", on_low_bat_toggled)
    app.setting_tray_lowbat_row = row_low_bat
    group_tray.add(row_low_bat)

    mode_labels = ["In Quick Panel", "Solo Tray Icon", "Off"]
    mode_values = ["menu", "solo", "off"]
    app.setting_tray_rows = {}

    row_bulk = Adw.ActionRow()
    row_bulk.set_title("Set All Tray Items")
    row_bulk.set_subtitle("Apply one mode to every tray item below")
    row_bulk.set_icon_name("object-select-symbolic")
    row_bulk.set_sensitive(tray_enabled)

    bulk_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    bulk_box.set_valign(Gtk.Align.CENTER)

    def _set_all_tray_mode(target_mode: str) -> None:
        idx = mode_values.index(target_mode)
        app._resetting = True
        try:
            items_cfg = app.ui_settings.setdefault("tray_items", {})
            for item_key, combo in app.setting_tray_rows.items():
                items_cfg[item_key] = target_mode
                combo.set_selected(idx)
            app._save_ui_settings()
        finally:
            app._resetting = False
        if getattr(app, "tray_manager", None):
            app.tray_manager.sync_from_settings()
        if hasattr(app, "_show_toast"):
            app._show_toast(f"All tray items set to {mode_labels[idx]}")

    for btn_lbl, m_val in (("Quick Panel", "menu"), ("Solo", "solo"), ("Off", "off")):
        b = Gtk.Button(label=btn_lbl)
        b.add_css_class("filter-pill")
        b.connect("clicked", lambda _b, mv=m_val: _set_all_tray_mode(mv))
        bulk_box.append(b)

    row_bulk.add_suffix(bulk_box)
    app.setting_tray_bulk_row = row_bulk
    group_tray.add(row_bulk)

    for key, title, subtitle, icon_name in tray.TRAY_ITEM_DEFS:
        row_t = Adw.ComboRow()
        row_t.set_use_markup(False)
        row_t.set_title(title)
        row_t.set_subtitle(subtitle)
        row_t.set_icon_name(icon_name)
        row_t.set_model(Gtk.StringList.new(mode_labels))
        cur_mode = (app.ui_settings.get("tray_items") or {}).get(key, DEFAULT_TRAY_ITEMS.get(key, "off"))
        row_t.set_selected(mode_values.index(cur_mode) if cur_mode in mode_values else 2)
        row_t.set_sensitive(tray_enabled)

        def on_tray_item_changed(combo, _spec, item_key=key):
            if getattr(app, "_resetting", False):
                return
            idx = combo.get_selected()
            if 0 <= idx < len(mode_values):
                app.ui_settings.setdefault("tray_items", {})[item_key] = mode_values[idx]
                app._save_ui_settings()
                if getattr(app, "tray_manager", None):
                    app.tray_manager.sync_from_settings()

        row_t.connect("notify::selected", on_tray_item_changed)
        app.setting_tray_rows[key] = row_t
        group_tray.add(row_t)

    def on_tray_enabled_toggled(switch_row, _spec):
        if getattr(app, "_resetting", False):
            return
        active = switch_row.get_active()
        app.ui_settings["tray_enabled"] = active
        app._save_ui_settings()
        for r in app.setting_tray_rows.values():
            r.set_sensitive(active)
        if getattr(app, "setting_tray_style_row", None):
            app.setting_tray_style_row.set_sensitive(active)
        if getattr(app, "setting_tray_click_row", None):
            app.setting_tray_click_row.set_sensitive(active)
        if getattr(app, "setting_tray_lowbat_row", None):
            app.setting_tray_lowbat_row.set_sensitive(active)
        if getattr(app, "setting_tray_bulk_row", None):
            app.setting_tray_bulk_row.set_sensitive(active)
        if getattr(app, "tray_manager", None):
            app.tray_manager.sync_from_settings()
        if hasattr(app, "_show_toast"):
            app._show_toast("System tray enabled (close hides to tray)" if active else "System tray disabled")

    row_tray_enable.connect("notify::active", on_tray_enabled_toggled)
    main_box.append(group_tray)

    # Overview Layout Options
    main_box.append(_build_section_header("System Info Layout", "preferences-desktop-appearance-symbolic"))

    group_layout = Adw.PreferencesGroup()

    switch_logo = Adw.SwitchRow()
    switch_logo.set_title("Show Distro Logo")
    switch_logo.set_subtitle("Show or hide the OS logo on the System Info page")
    switch_logo.set_icon_name("computer-symbolic")
    switch_logo.set_active(app.ui_settings.get("show_logo", True))
    app.setting_switch_logo = switch_logo

    def on_logo_toggled(switch_row, _spec):
        if getattr(app, "_resetting", False):
            return
        active = switch_row.get_active()
        app.ui_settings["show_logo"] = active
        app._save_ui_settings()
        if hasattr(app, "logo_container") and app.logo_container:
            app.logo_container.set_visible(active)

    switch_logo.connect("notify::active", on_logo_toggled)

    btn_reset_logo = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_logo.add_css_class("flat")
    btn_reset_logo.set_tooltip_text("Reset to show logo")
    btn_reset_logo.set_valign(Gtk.Align.CENTER)
    btn_reset_logo.connect("clicked", lambda _b: switch_logo.set_active(True))
    switch_logo.add_suffix(btn_reset_logo)
    group_layout.add(switch_logo)

    switch_palette = Adw.SwitchRow()
    switch_palette.set_title("Show Color Palette")
    switch_palette.set_subtitle("Show the terminal color dots at the bottom of System Info")
    switch_palette.set_icon_name("preferences-desktop-appearance-symbolic")
    switch_palette.set_active(app.ui_settings.get("show_palette", True))
    app.setting_switch_palette = switch_palette

    def on_palette_toggled(switch_row, _spec):
        if getattr(app, "_resetting", False):
            return
        active = switch_row.get_active()
        app.ui_settings["show_palette"] = active
        app._save_ui_settings()
        if hasattr(app, "palette_row") and app.palette_row:
            app.palette_row.set_visible(active)

    switch_palette.connect("notify::active", on_palette_toggled)

    btn_reset_palette = Gtk.Button(icon_name="edit-clear-symbolic")
    btn_reset_palette.add_css_class("flat")
    btn_reset_palette.set_tooltip_text("Reset to show color palette")
    btn_reset_palette.set_valign(Gtk.Align.CENTER)
    btn_reset_palette.connect("clicked", lambda _b: switch_palette.set_active(True))
    switch_palette.add_suffix(btn_reset_palette)
    group_layout.add(switch_palette)

    main_box.append(group_layout)

    # Overview Fields
    main_box.append(_build_section_header("System Info Fields", "dialog-information-symbolic"))

    group_fields = Adw.PreferencesGroup()
    group_fields.set_description("Choose which fields appear on the System Info card and copied fetch text")

    app.setting_switches = {}
    for stat_key, _, settings_title, default_val in OVERVIEW_FIELDS:
        switch_row = Adw.SwitchRow()
        switch_row.set_title(settings_title)
        is_active = app.ui_settings.get("show_items", {}).get(stat_key, default_val)
        switch_row.set_active(is_active)
        app.setting_switches[stat_key] = switch_row

        def on_toggle_changed(sr, _spec, key=stat_key):
            if getattr(app, "_resetting", False):
                return
            active = sr.get_active()
            app.ui_settings.setdefault("show_items", {})[key] = active
            app._save_ui_settings()
            if hasattr(app, "fetch_rows") and key in app.fetch_rows:
                app.fetch_rows[key].set_visible(active)

        switch_row.connect("notify::active", on_toggle_changed)

        btn_reset_field = Gtk.Button(icon_name="edit-clear-symbolic")
        btn_reset_field.add_css_class("flat")
        btn_reset_field.set_tooltip_text("Reset to default")
        btn_reset_field.set_valign(Gtk.Align.CENTER)
        btn_reset_field.connect("clicked", lambda _b, s=switch_row, val=default_val: s.set_active(val))
        switch_row.add_suffix(btn_reset_field)
        group_fields.add(switch_row)

    main_box.append(group_fields)

    # About Section
    main_box.append(_build_section_header("About", "help-about-symbolic"))

    group_about = Adw.PreferencesGroup()

    row_version = Adw.ActionRow()
    row_version.set_title("Version")
    row_version.set_subtitle(APP_VER)
    row_version.set_icon_name("dialog-information-symbolic")
    group_about.add(row_version)

    row_author = Adw.ActionRow()
    row_author.set_title("Developer")
    row_author.set_subtitle("Marley (marleylinux)")
    row_author.set_icon_name("user-info-symbolic")
    group_about.add(row_author)

    row_repo = Adw.ActionRow()
    row_repo.set_title("Repository")
    row_repo.set_subtitle(REPO_URL)
    row_repo.set_icon_name("network-server-symbolic")

    btn_link = Gtk.Button(icon_name="document-open-symbolic")
    btn_link.add_css_class("flat")
    btn_link.set_tooltip_text("Open GitHub Repo")
    btn_link.set_valign(Gtk.Align.CENTER)

    def on_open_repo(_b):
        launcher = Gtk.UriLauncher(uri=REPO_URL)
        launcher.launch(app.win, None, None)

    btn_link.connect("clicked", on_open_repo)
    row_repo.add_suffix(btn_link)
    group_about.add(row_repo)

    main_box.append(group_about)

    # Factory Reset
    btn_reset = Gtk.Button()
    btn_reset.set_tooltip_text("Wipe saved settings and restore defaults")
    btn_reset.add_css_class("destructive-action")
    btn_reset.add_css_class("pill")
    btn_reset.set_margin_top(24)
    btn_reset.set_margin_bottom(16)
    btn_reset.set_halign(Gtk.Align.CENTER)

    btn_reset_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_reset_content.append(Gtk.Image.new_from_icon_name("edit-clear-all-symbolic"))
    btn_reset_content.append(Gtk.Label(label="Factory Reset"))
    btn_reset.set_child(btn_reset_content)
    btn_reset.connect("clicked", app.on_factory_reset_clicked)
    main_box.append(btn_reset)

    return scrolled
