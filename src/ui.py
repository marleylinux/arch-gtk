"""Main application window layout with collapsible icon categories, search, and pages."""
from gi.repository import Adw, Gio, GObject, Gtk

from appearance_page import AppearancePageController
from apps_page import AppsPageController
from arch_maint_page import ArchMaintPageController
from audio_page import AudioPageController
from bluetooth_page import BluetoothPageController
from constants import APP_NAME
from datetime_page import DateTimePageController
from displays_page import DisplaysPageController
from firewall_page import FirewallPageController
from input_page import InputPageController
from pages import _build_dashboard_page, _build_overview_page, _build_settings_page
from power_page import PowerPageController
from services_page import ServicesPageController
from storage_page import StoragePageController
from users_page import UsersPageController
from wallpaper_page import WallpaperPageController
from wifi_page import WifiPageController

# Top level quick items (always visible, ungrouped) with unique symbolic icons
TOP_NAV_ITEMS: list[tuple[str, str, str, str]] = [
    ("dashboard", "Dashboard", "view-grid-symbolic", "dashboard cpu gpu npu ram swap memory temp telemetry live monitor"),
    ("overview", "System Info", "computer-symbolic", "system info about fetch neofetch fastfetch kernel os host specs"),
]

SETTINGS_KEYWORDS = (
    "settings preferences reset factory refresh rate accent theme color about "
    "tray quick panel minimized notifications battery"
)

# Collapsible sidebar categories: (category_title, category_icon, [(page_id, label, icon, keywords)])
# Every single icon across top items, categories, children, and pinned Settings is unique.
SIDEBAR_CATEGORIES: list[tuple[str, str, list[tuple[str, str, str, str]]]] = [
    (
        "Network",
        "network-workgroup-symbolic",
        [
            ("wifi", "Internet", "network-wireless-symbolic", "internet network wifi wireless ethernet wired lan dns vpn wireguard tailscale ip mac"),
            ("bluetooth", "Bluetooth", "bluetooth-symbolic", "bluetooth pair headphones speaker controller wireless"),
            ("firewall", "Firewall", "security-high-symbolic", "firewall security ufw firewalld ports rules allow deny"),
        ],
    ),
    (
        "Devices",
        "video-display-symbolic",
        [
            ("displays", "Displays", "preferences-desktop-display-symbolic", "displays monitors screen resolution refresh hz scale rotation vrr brightness backlight night light hyprsunset wlsunset gammastep"),
            ("audio", "Sound", "audio-speakers-symbolic", "sound audio volume speaker mic microphone pipewire pulseaudio overamp mute"),
            ("input", "Mouse & Keyboard", "input-mouse-symbolic", "mouse keyboard input touchpad sensitivity dpi accel flat scroll layout repeat"),
            ("storage", "Storage", "drive-harddisk-symbolic", "storage drives disks ssd nvme usb mount eject trash trim fstrim space"),
        ],
    ),
    (
        "Personalize",
        "preferences-color-symbolic",
        [
            ("wallpaper", "Wallpaper", "preferences-desktop-wallpaper-symbolic", "wallpaper background image picture hyprpaper swww awww swaybg desktop"),
            ("appearance", "Themes", "color-select-symbolic", "themes appearance gtk icons cursor font dark light scaling"),
            ("apps", "Apps & Startup", "view-app-grid-symbolic", "apps default browser files editor startup autostart login"),
        ],
    ),
    (
        "System",
        "emblem-system-symbolic",
        [
            ("power", "Power", "power-profile-balanced-symbolic", "power battery profile performance saver balanced suspend reboot bios uefi shutdown"),
            ("users", "Users & Host", "avatar-default-symbolic", "users account hostname shell bash zsh fish groups wheel password chsh"),
            ("datetime", "Date & Time", "preferences-system-time-symbolic", "date time clock ntp timezone region 24h rtc"),
            ("services", "Services", "system-run-symbolic", "services systemd daemon unit journalctl logs failed boot"),
            ("arch", "Arch Updates", "system-software-install-symbolic", "arch updates pacman yay paru aur packages cache orphans pacnew news mirrors log"),
        ],
    ),
]


def build_main_window(app) -> Adw.ApplicationWindow:
    """Build the main window, collapsible category sidebar with search, and pages."""
    win = Adw.ApplicationWindow(application=app)
    win.set_default_size(1120, 800)
    win.set_title(APP_NAME)
    win.add_css_class("arch-gtk-win")

    app.btn_refresh = Gtk.Button()
    refresh_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    refresh_box.append(Gtk.Image.new_from_icon_name("view-refresh-symbolic"))
    refresh_box.append(Gtk.Label(label="Refresh"))
    app.btn_refresh.set_child(refresh_box)
    app.btn_refresh.add_css_class("net-action-btn")
    app.btn_refresh.add_css_class("pill")
    app.btn_refresh.set_valign(Gtk.Align.CENTER)
    app.btn_refresh.set_tooltip_text("Refresh current page (F5)")
    app.btn_refresh.connect("clicked", app.on_refresh_clicked)

    app.menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic")
    app.menu_btn.set_tooltip_text("Main Menu")

    # View stack holding all pages
    view_stack = Adw.ViewStack()
    view_stack.set_vexpand(True)
    app.view_stack = view_stack

    view_stack.add_named(_build_dashboard_page(app), "dashboard")
    view_stack.add_named(_build_overview_page(app), "overview")

    app.wifi_controller = WifiPageController(app)
    view_stack.add_named(app.wifi_controller.root, "wifi")

    app.bluetooth_controller = BluetoothPageController(app)
    view_stack.add_named(app.bluetooth_controller.root, "bluetooth")

    app.firewall_controller = FirewallPageController(app)
    view_stack.add_named(app.firewall_controller.root, "firewall")

    app.displays_controller = DisplaysPageController(app)
    view_stack.add_named(app.displays_controller.root, "displays")

    app.audio_controller = AudioPageController(app)
    view_stack.add_named(app.audio_controller.root, "audio")

    app.input_controller = InputPageController(app)
    view_stack.add_named(app.input_controller.root, "input")

    app.storage_controller = StoragePageController(app)
    view_stack.add_named(app.storage_controller.root, "storage")

    app.power_controller = PowerPageController(app)
    view_stack.add_named(app.power_controller.root, "power")

    app.users_controller = UsersPageController(app)
    view_stack.add_named(app.users_controller.root, "users")

    app.wallpaper_controller = WallpaperPageController(app)
    view_stack.add_named(app.wallpaper_controller.root, "wallpaper")

    app.appearance_controller = AppearancePageController(app)
    view_stack.add_named(app.appearance_controller.root, "appearance")

    app.apps_controller = AppsPageController(app)
    view_stack.add_named(app.apps_controller.root, "apps")

    app.datetime_controller = DateTimePageController(app)
    view_stack.add_named(app.datetime_controller.root, "datetime")

    app.services_controller = ServicesPageController(app)
    view_stack.add_named(app.services_controller.root, "services")

    app.arch_controller = ArchMaintPageController(app)
    view_stack.add_named(app.arch_controller.root, "arch")

    view_stack.add_named(_build_settings_page(app), "settings")

    # Sidebar Split View
    split_view = Adw.OverlaySplitView()
    split_view.set_sidebar_position(Gtk.PackType.START)
    split_view.set_min_sidebar_width(220)
    split_view.set_max_sidebar_width(275)
    split_view.set_sidebar_width_fraction(0.22)
    split_view.set_show_sidebar(True)

    sidebar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    sidebar_box.add_css_class("sidebar-pane")

    sidebar_header = Adw.HeaderBar()
    sidebar_header.add_css_class("sidebar-header")
    sidebar_header.set_show_end_title_buttons(False)

    sidebar_title = Gtk.Label(label=APP_NAME)
    sidebar_title.add_css_class("title")
    sidebar_title.add_css_class("bold")
    sidebar_header.set_title_widget(sidebar_title)
    sidebar_header.pack_end(app.menu_btn)
    sidebar_box.append(sidebar_header)

    # Compact keyword search bar at top of sidebar
    search_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    search_wrap.add_css_class("sidebar-search-wrap")
    sidebar_search = Gtk.SearchEntry()
    sidebar_search.set_hexpand(True)
    sidebar_search.set_placeholder_text("Search settings…")
    sidebar_search.set_tooltip_text("Filter sidebar by name or keyword (Ctrl+F)")
    search_wrap.append(sidebar_search)
    sidebar_box.append(search_wrap)
    app.sidebar_search = sidebar_search

    # Scrollable collapsible navigation list
    nav_scroll = Gtk.ScrolledWindow()
    nav_scroll.set_vexpand(True)
    nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

    nav_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    nav_container.add_css_class("sidebar-nav-list")
    nav_scroll.set_child(nav_container)
    sidebar_box.append(nav_scroll)

    nav_buttons: dict[str, Gtk.Button] = {}
    nav_keywords: dict[str, str] = {}
    nav_parent_cat: dict[str, str] = {}
    nav_badges: dict[str, Gtk.Label] = {}
    cat_widgets: dict[str, dict] = {}

    saved_expanded = set(app.ui_settings.get("sidebar_expanded") or [])

    def _make_nav_button(page_id: str, label: str, icon_name: str, is_child: bool = False) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("sidebar-nav-btn")
        if is_child:
            btn.add_css_class("sidebar-child-btn")

        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        ic = Gtk.Image.new_from_icon_name(icon_name)
        ic.add_css_class("sidebar-row-icon")
        inner.append(ic)

        lbl = Gtk.Label(label=label)
        lbl.set_halign(Gtk.Align.START)
        lbl.set_hexpand(True)
        inner.append(lbl)

        badge = Gtk.Label()
        badge.add_css_class("sidebar-count-pill")
        badge.set_valign(Gtk.Align.CENTER)
        badge.set_visible(False)
        inner.append(badge)

        btn.set_child(inner)
        btn.connect("clicked", lambda _b, pid=page_id: _select_page(pid))
        nav_buttons[page_id] = btn
        nav_badges[page_id] = badge
        return btn

    # Top ungrouped items (Dashboard, System Info)
    for page_id, label, icon_name, keywords in TOP_NAV_ITEMS:
        btn = _make_nav_button(page_id, label, icon_name, is_child=False)
        nav_keywords[page_id] = f"{label.lower()} {keywords}"
        nav_container.append(btn)

    top_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    top_sep.add_css_class("sidebar-section-sep")
    nav_container.append(top_sep)

    # Collapsible icon categories
    def _set_category_expanded(cat_name: str, expanded: bool, persist: bool = True) -> None:
        info = cat_widgets.get(cat_name)
        if not info:
            return
        info["revealer"].set_reveal_child(expanded)
        info["chevron"].set_from_icon_name("pan-down-symbolic" if expanded else "pan-end-symbolic")
        if expanded:
            info["header_btn"].add_css_class("expanded")
        else:
            info["header_btn"].remove_css_class("expanded")
        if persist:
            info["user_expanded"] = expanded
            cur = [k for k, v in cat_widgets.items() if v["user_expanded"]]
            app.ui_settings["sidebar_expanded"] = cur
            app._save_ui_settings()

    for cat_title, cat_icon, entries in SIDEBAR_CATEGORIES:
        cat_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        hdr_btn = Gtk.Button()
        hdr_btn.add_css_class("flat")
        hdr_btn.add_css_class("sidebar-cat-btn")

        hdr_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        ic = Gtk.Image.new_from_icon_name(cat_icon)
        ic.add_css_class("sidebar-cat-icon")
        hdr_inner.append(ic)

        lbl = Gtk.Label(label=cat_title)
        lbl.add_css_class("sidebar-cat-label")
        lbl.set_halign(Gtk.Align.START)
        lbl.set_hexpand(True)
        hdr_inner.append(lbl)

        # Subtle dot shown when a child inside this category is active while collapsed
        active_dot = Gtk.Box()
        active_dot.add_css_class("sidebar-cat-dot")
        active_dot.set_valign(Gtk.Align.CENTER)
        active_dot.set_visible(False)
        hdr_inner.append(active_dot)

        is_open = cat_title in saved_expanded
        chevron = Gtk.Image.new_from_icon_name("pan-down-symbolic" if is_open else "pan-end-symbolic")
        chevron.add_css_class("sidebar-chevron")
        hdr_inner.append(chevron)

        hdr_btn.set_child(hdr_inner)
        cat_wrap.append(hdr_btn)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        revealer.set_transition_duration(180)
        revealer.set_reveal_child(is_open)

        children_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        children_box.add_css_class("sidebar-children-box")

        child_ids: list[str] = []
        for page_id, label, icon_name, keywords in entries:
            cbtn = _make_nav_button(page_id, label, icon_name, is_child=True)
            nav_keywords[page_id] = f"{label.lower()} {cat_title.lower()} {keywords}"
            nav_parent_cat[page_id] = cat_title
            children_box.append(cbtn)
            child_ids.append(page_id)

        revealer.set_child(children_box)
        cat_wrap.append(revealer)
        nav_container.append(cat_wrap)

        if is_open:
            hdr_btn.add_css_class("expanded")

        cat_widgets[cat_title] = {
            "wrap": cat_wrap,
            "header_btn": hdr_btn,
            "chevron": chevron,
            "active_dot": active_dot,
            "revealer": revealer,
            "child_ids": child_ids,
            "user_expanded": is_open,
        }

        hdr_btn.connect(
            "clicked",
            lambda _b, cname=cat_title: _set_category_expanded(
                cname, not cat_widgets[cname]["revealer"].get_reveal_child(), persist=True
            ),
        )

    # Empty search placeholder
    empty_search = Adw.StatusPage()
    empty_search.set_icon_name("edit-find-symbolic")
    empty_search.set_title("No Match")
    empty_search.set_description("Try another keyword")
    empty_search.add_css_class("compact")
    empty_search.set_visible(False)
    nav_container.append(empty_search)

    # Pinned bottom Settings button (always visible, never scrolls off-screen)
    footer_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    footer_sep.add_css_class("sidebar-footer-sep")
    sidebar_box.append(footer_sep)

    btn_settings = Gtk.Button()
    btn_settings.add_css_class("flat")
    btn_settings.add_css_class("sidebar-pinned-btn")
    set_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    set_ic = Gtk.Image.new_from_icon_name("preferences-system-symbolic")
    set_ic.add_css_class("sidebar-row-icon")
    set_inner.append(set_ic)
    set_lbl = Gtk.Label(label="Settings")
    set_lbl.set_halign(Gtk.Align.START)
    set_lbl.set_hexpand(True)
    set_inner.append(set_lbl)
    btn_settings.set_child(set_inner)
    sidebar_box.append(btn_settings)
    nav_buttons["settings"] = btn_settings

    def _select_page(page_id: str) -> None:
        view_stack.set_visible_child_name(page_id)
        for pid, btn in nav_buttons.items():
            if pid == page_id:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

        parent_cat = nav_parent_cat.get(page_id)
        for cname, info in cat_widgets.items():
            is_owner = cname == parent_cat
            info["active_dot"].set_visible(is_owner)
            if is_owner:
                info["header_btn"].add_css_class("has-active")
            else:
                info["header_btn"].remove_css_class("has-active")

        if split_view.get_collapsed():
            split_view.set_show_sidebar(False)

    btn_settings.connect("clicked", lambda _b: _select_page("settings"))

    # Live keyword search across top items + collapsible categories
    def _on_search_changed(entry: Gtk.SearchEntry) -> None:
        q = entry.get_text().strip().lower()
        tokens = q.split() if q else []
        any_visible = False

        for page_id, _lbl, _ic, _kw in TOP_NAV_ITEMS:
            match = (not tokens) or all(t in nav_keywords[page_id] for t in tokens)
            nav_buttons[page_id].set_visible(match)
            if match:
                any_visible = True

        top_sep.set_visible(not tokens)

        for cname, info in cat_widgets.items():
            cat_has_match = False
            for pid in info["child_ids"]:
                match = (not tokens) or all(t in nav_keywords[pid] for t in tokens)
                nav_buttons[pid].set_visible(match)
                if match:
                    cat_has_match = True
                    any_visible = True

            if tokens:
                info["wrap"].set_visible(cat_has_match)
                if cat_has_match:
                    _set_category_expanded(cname, True, persist=False)
            else:
                info["wrap"].set_visible(True)
                _set_category_expanded(cname, info["user_expanded"], persist=False)

        settings_match = (not tokens) or all(t in SETTINGS_KEYWORDS for t in tokens)
        if settings_match and tokens:
            any_visible = True
            btn_settings.add_css_class("search-match")
        else:
            btn_settings.remove_css_class("search-match")

        empty_search.set_visible(bool(tokens) and not any_visible)

    def _on_search_activate(entry: Gtk.SearchEntry) -> None:
        q = entry.get_text().strip().lower()
        if not q:
            return
        tokens = q.split()
        for page_id, kw in nav_keywords.items():
            if all(t in kw for t in tokens):
                parent = nav_parent_cat.get(page_id)
                if parent:
                    _set_category_expanded(parent, True, persist=True)
                _select_page(page_id)
                return
        if all(t in SETTINGS_KEYWORDS for t in tokens):
            _select_page("settings")
            return

    sidebar_search.connect("search-changed", _on_search_changed)
    sidebar_search.connect("activate", _on_search_activate)

    # Helper exposed on app for live sidebar badges (e.g., Arch updates, failed services)
    def set_sidebar_badge(page_id: str, count: int, kind: str = "warn") -> None:
        badge = nav_badges.get(page_id)
        if not badge:
            return
        if count <= 0:
            badge.set_visible(False)
            return
        badge.remove_css_class("warn")
        badge.remove_css_class("failed")
        badge.add_css_class(kind)
        badge.set_label(str(count))
        badge.set_visible(True)

    def reset_sidebar_expanded() -> None:
        for cname in cat_widgets:
            _set_category_expanded(cname, False, persist=False)
            cat_widgets[cname]["user_expanded"] = False

    app.set_sidebar_badge = set_sidebar_badge
    app.select_page = _select_page
    app.reset_sidebar_expanded = reset_sidebar_expanded

    split_view.set_sidebar(sidebar_box)

    # Main Content Area
    content_toolbar_view = Adw.ToolbarView()
    content_header = Adw.HeaderBar()
    content_header.add_css_class("main-header")

    app.btn_sidebar = Gtk.ToggleButton(icon_name="sidebar-show-symbolic")
    app.btn_sidebar.set_tooltip_text("Toggle Sidebar")
    content_header.pack_start(app.btn_sidebar)

    split_view.bind_property(
        "show-sidebar",
        app.btn_sidebar,
        "active",
        GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
    )

    app.window_title = Adw.WindowTitle()
    app.window_title.set_title("Dashboard")
    init_usr = app.ui_settings.get("custom_username") or app.current_stats.get("username", "user")
    init_host = app.ui_settings.get("custom_hostname") or app.current_stats.get("hostname", "host")
    app.window_title.set_subtitle(f"{init_usr}@{init_host}")
    content_header.set_title_widget(app.window_title)

    content_header.pack_end(app.btn_refresh)
    content_toolbar_view.add_top_bar(content_header)
    content_toolbar_view.set_content(view_stack)

    # Bottom Action Bar (shown only on System Info for Copy / Screenshot)
    action_bar = Gtk.ActionBar()
    action_bar.add_css_class("preset-row")

    btn_copy = Gtk.Button(label="📋 Copy Fetch Text")
    btn_copy.add_css_class("preset-btn")
    btn_copy.add_css_class("btn-power-saving")
    btn_copy.set_tooltip_text("Copy terminal fetch layout to clipboard")
    btn_copy.connect("clicked", app.on_copy_fetch_clicked)

    btn_screenshot = Gtk.Button(label="📸 Screenshot Overview")
    btn_screenshot.add_css_class("preset-btn")
    btn_screenshot.add_css_class("btn-balance")
    btn_screenshot.set_tooltip_text("Save the system info card as a PNG image")
    btn_screenshot.connect("clicked", app.on_screenshot_clicked)

    app.btn_copy = btn_copy
    app.btn_screenshot = btn_screenshot
    app.bottom_action_bar = action_bar

    overview_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    overview_btns.append(btn_copy)
    overview_btns.append(btn_screenshot)
    action_bar.set_center_widget(overview_btns)

    content_toolbar_view.add_bottom_bar(action_bar)
    split_view.set_content(content_toolbar_view)

    page_titles = {
        "dashboard": "Dashboard",
        "overview": "System Info",
        "wifi": "Internet",
        "bluetooth": "Bluetooth",
        "firewall": "Firewall",
        "displays": "Displays",
        "audio": "Sound",
        "input": "Mouse & Keyboard",
        "storage": "Storage",
        "power": "Power",
        "users": "Users & Host",
        "wallpaper": "Wallpaper",
        "appearance": "Themes",
        "apps": "Apps & Startup",
        "datetime": "Date & Time",
        "services": "Services",
        "arch": "Arch Updates",
        "settings": "Settings",
    }
    prev_page = {"name": None}

    def update_header_title(stack, _paramspec):
        name = stack.get_visible_child_name() or "dashboard"
        old = prev_page["name"]
        prev_page["name"] = name
        app.window_title.set_title(page_titles.get(name, APP_NAME))

        is_overview = name == "overview"
        action_bar.set_visible(is_overview)

        if old == "bluetooth" and name != "bluetooth" and getattr(app, "bluetooth_controller", None):
            app.bluetooth_controller.on_tab_left()
        if old == "audio" and name != "audio" and getattr(app, "audio_controller", None):
            app.audio_controller.on_tab_left()
        if old == "datetime" and name != "datetime" and getattr(app, "datetime_controller", None):
            app.datetime_controller.on_tab_left()

        if name in ("dashboard", "overview") and old not in (None, name):
            if getattr(app, "prev_total", 0.0) > 0.0:
                app._on_telemetry_tick(force=True)
        elif name == "audio" and getattr(app, "audio_controller", None):
            app.audio_controller.on_tab_entered()
        elif name == "wifi" and getattr(app, "wifi_controller", None):
            app.wifi_controller.refresh_async(rescan=False)
        elif name == "bluetooth" and getattr(app, "bluetooth_controller", None):
            app.bluetooth_controller.on_tab_entered()
        elif name == "displays" and getattr(app, "displays_controller", None):
            app.displays_controller.refresh_async()
        elif name == "wallpaper" and getattr(app, "wallpaper_controller", None):
            app.wallpaper_controller.refresh_async()
        elif name == "appearance" and getattr(app, "appearance_controller", None):
            app.appearance_controller.refresh_async()
        elif name == "input" and getattr(app, "input_controller", None):
            app.input_controller.refresh_async()
        elif name == "storage" and getattr(app, "storage_controller", None):
            app.storage_controller.refresh_async()
        elif name == "power" and getattr(app, "power_controller", None):
            app.power_controller.refresh_async()
        elif name == "users" and getattr(app, "users_controller", None):
            app.users_controller.refresh_async()
        elif name == "apps" and getattr(app, "apps_controller", None):
            app.apps_controller.refresh_async()
        elif name == "datetime" and getattr(app, "datetime_controller", None):
            app.datetime_controller.on_tab_entered()
        elif name == "firewall" and getattr(app, "firewall_controller", None):
            app.firewall_controller.refresh_async()
        elif name == "services" and getattr(app, "services_controller", None):
            app.services_controller.refresh_async()
        elif name == "arch" and getattr(app, "arch_controller", None):
            app.arch_controller.refresh_async(check_updates=False)

    def on_win_visible_changed(w, _pspec):
        cur = view_stack.get_visible_child_name()
        if not w.get_visible():
            if getattr(app, "bluetooth_controller", None):
                app.bluetooth_controller.on_tab_left()
            if getattr(app, "audio_controller", None):
                app.audio_controller.on_tab_left()
            if getattr(app, "datetime_controller", None):
                app.datetime_controller.on_tab_left()
        else:
            if cur in ("dashboard", "overview") and getattr(app, "prev_total", 0.0) > 0.0:
                app._on_telemetry_tick(force=True)
            elif cur == "audio" and getattr(app, "audio_controller", None):
                app.audio_controller.on_tab_entered()
            elif cur == "wifi" and getattr(app, "wifi_controller", None):
                app.wifi_controller.refresh_async(rescan=False)
            elif cur == "bluetooth" and getattr(app, "bluetooth_controller", None):
                app.bluetooth_controller.on_tab_entered()
            elif cur == "datetime" and getattr(app, "datetime_controller", None):
                app.datetime_controller.on_tab_entered()

    win.connect("notify::visible", on_win_visible_changed)
    view_stack.connect("notify::visible-child-name", update_header_title)
    _select_page("dashboard")
    update_header_title(view_stack, None)

    toast_overlay = Adw.ToastOverlay()
    toast_overlay.set_child(split_view)
    win.set_content(toast_overlay)
    app.toast_overlay = toast_overlay

    bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 780sp"))
    bp.add_setter(split_view, "collapsed", True)
    win.add_breakpoint(bp)

    # Main Application Menu
    gmenu = Gio.Menu.new()

    theme_menu = Gio.Menu.new()
    theme_menu.append("Adwaita Default", "app.theme-color::default")
    theme_menu.append("Ryzen Red", "app.theme-color::ryzen")
    theme_menu.append("DLSS Green", "app.theme-color::geforce")
    theme_menu.append("14nm+++ Blue", "app.theme-color::intel")
    theme_menu.append("Archbtw Blue", "app.theme-color::arch")
    theme_menu.append("Saints Purple", "app.theme-color::saints")
    theme_menu.append("Noctua Brown", "app.theme-color::noctua")

    section_theme = Gio.Menu.new()
    section_theme.append_submenu("Accent Color", theme_menu)
    gmenu.append_section(None, section_theme)

    section_about = Gio.Menu.new()
    section_about.append(f"About {APP_NAME}", "app.about")
    gmenu.append_section(None, section_about)

    app.menu_btn.set_menu_model(gmenu)

    return win
