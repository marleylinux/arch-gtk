"""Shared constants, defaults, and theme palettes for arch-gtk."""
import os
import threading

APP_ID = "com.marley.arch-gtk"
APP_NAME = "arch-gtk"
APP_VER = "1.0.7"
REPO_URL = "https://github.com/marleylinux/arch-gtk"
ISSUE_URL = f"{REPO_URL}/issues"

# Single source of truth for Overview rows and Settings toggles:
# (stat_key, overview_label, settings_title, default_visible)
OVERVIEW_FIELDS = [
    ("os_pretty", "OS", "OS Information", True),
    ("host", "Host", "Hardware Host", True),
    ("kernel", "Kernel", "Kernel Version", True),
    ("uptime", "Uptime", "System Uptime", True),
    ("packages", "Packages", "Installed Packages", True),
    ("shell", "Shell", "Shell Information", True),
    ("de", "DE", "Desktop Environment", True),
    ("wm", "WM", "Window Manager", True),
    ("terminal", "Terminal", "Active Terminal", True),
    ("cpu_model", "CPU", "Processor Model", True),
    ("cpu_cores", "Cores", "CPU Cores Info", True),
    ("cpu_governor", "CPU Governor", "CPU Governor", False),
    ("cpu_driver", "CPU Driver", "CPU Driver", False),
    ("gpus", "GPU", "Graphics Card (GPU)", True),
    ("mem_str", "Memory", "RAM Utilization", True),
    ("swap_str", "Swap", "Swap Memory", False),
    ("disk_str", "Disk", "Disk Space Utilization", True),
    ("battery_str", "Battery", "Battery Status", True),
    ("process_count", "Processes", "Process Count", False),
    ("load_avg", "Load Average", "Load Average", False),
    ("local_ip", "Local IP", "Local IP Address", False),
]

DEFAULT_SHOW_ITEMS = {key: default for key, _, _, default in OVERVIEW_FIELDS}

THEME_PALETTES = {
    "default": {
        "accent": None,
        "accent_text": None,
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#c77dff",
        "gpu_bg": "rgba(199, 125, 255, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "ryzen": {
        "accent": "#ed1c24",
        "accent_text": "#ed1c24",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#ed1c24",
        "gpu_bg": "rgba(237, 28, 36, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#a78bfa",
        "memory_bg": "rgba(167, 139, 250, 0.14)",
    },
    "geforce": {
        "accent": "#76b900",
        "accent_text": "#76b900",
        "accent_fg": "#0b1400",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#76b900",
        "gpu_bg": "rgba(118, 185, 0, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "intel": {
        "accent": "#0071c5",
        "accent_text": "#1e90ff",
        "cpu_fg": "#00c7fd",
        "cpu_bg": "rgba(0, 199, 253, 0.14)",
        "gpu_fg": "#5ac8fa",
        "gpu_bg": "rgba(90, 200, 250, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#a78bfa",
        "memory_bg": "rgba(167, 139, 250, 0.14)",
    },
    "arch": {
        "accent": "#1793d1",
        "accent_text": "#1793d1",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#38bdf8",
        "gpu_bg": "rgba(56, 189, 248, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#c084fc",
        "memory_bg": "rgba(192, 132, 252, 0.14)",
    },
    "saints": {
        "accent": "#7c3aed",
        "accent_text": "#7c3aed",
        "cpu_fg": "#4cc9f0",
        "cpu_bg": "rgba(76, 201, 240, 0.14)",
        "gpu_fg": "#a855f7",
        "gpu_bg": "rgba(168, 85, 247, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#5ac8fa",
        "memory_bg": "rgba(90, 200, 250, 0.14)",
    },
    "noctua": {
        "accent": "#653025",
        "accent_text": "#c68b59",
        "accent_fg": "#f5ebe0",
        "cpu_fg": "#e7ceb5",
        "cpu_bg": "rgba(231, 206, 181, 0.14)",
        "gpu_fg": "#d4a373",
        "gpu_bg": "rgba(212, 163, 115, 0.14)",
        "thermal_fg": "#ff9f0a",
        "thermal_bg": "rgba(255, 159, 10, 0.14)",
        "voltage_fg": "#ffd60a",
        "voltage_bg": "rgba(255, 214, 10, 0.14)",
        "live_fg": "#30d158",
        "live_bg": "rgba(48, 209, 88, 0.14)",
        "memory_fg": "#e7ceb5",
        "memory_bg": "rgba(231, 206, 181, 0.14)",
    },
}


def detect_full_de_settings() -> str:
    """Return the native settings app name on full DEs, or empty string on standalone WMs."""
    if (
        os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        or os.environ.get("SWAYSOCK")
        or os.environ.get("NIRI_SOCKET")
        or os.environ.get("I3SOCK")
        or os.environ.get("WAYFIRE_CONFIG_FILE")
    ):
        return ""
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    desktop_tokens = {t.strip() for t in desktop.split(":") if t.strip()}
    if desktop_tokens & {"hyprland", "sway", "niri", "river", "wayfire", "labwc", "dwl", "i3", "bspwm", "dwm", "awesome", "qtile"}:
        return ""
    for token, label in (
        ("budgie", "Budgie Control Center"),
        ("cinnamon", "Cinnamon Settings"),
        ("mate", "MATE Control Center"),
        ("xfce", "XFCE Settings"),
        ("cosmic", "COSMIC Settings"),
        ("lxqt", "LXQt Configuration Center"),
        ("kde", "KDE System Settings"),
        ("plasma", "KDE System Settings"),
        ("gnome", "GNOME Settings"),
        ("ubuntu", "GNOME Settings"),
    ):
        if token in desktop:
            return label
    return ""


def atomic_write(path: str, content: str) -> None:
    """Write text atomically, resolving symlinks and cleaning up temp files on error."""
    target = os.path.realpath(path) if os.path.islink(path) else path
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def is_managed_config(path: str, marker: str = "arch-gtk") -> bool:
    """Return True only if path exists and contains marker near the top."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return marker in f.read(512)
    except OSError:
        return False


def remove_managed_config(
    path: str,
    marker: str = "arch-gtk",
    main_conf: str | None = None,
    include_tokens: tuple[str, ...] = (),
) -> tuple[bool, bool, str]:
    """Remove an arch-gtk managed config file and its include line safely.

    Returns (ok, removed, error_message). Never deletes files lacking `marker`.
    """
    if not os.path.isfile(path):
        return True, False, ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(512)
        if marker not in head:
            return True, False, ""

        if main_conf and include_tokens and os.path.isfile(main_conf):
            with open(main_conf, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            new_lines: list[str] = []
            changed = False
            for ln in lines:
                if any(tok in ln for tok in include_tokens):
                    if new_lines and "arch-gtk" in new_lines[-1]:
                        new_lines.pop()
                    changed = True
                    continue
                new_lines.append(ln)
            if changed:
                while new_lines and not new_lines[-1].strip():
                    new_lines.pop()
                atomic_write(main_conf, ("\n".join(new_lines) + "\n") if new_lines else "")

        os.unlink(path)
        return True, True, ""
    except OSError as e:
        return False, False, str(e)


DEFAULT_TRAY_ITEMS: dict[str, str] = {
    "headset_battery": "off",
    "kbm_battery": "off",
    "cpu_telemetry": "menu",
    "gpu_telemetry": "menu",
    "npu_telemetry": "off",
    "ram_telemetry": "menu",
    "disk_usage": "off",
    "power_profile": "off",
    "night_light": "menu",
    "vpn_status": "off",
    "audio_mute": "menu",
    "arch_updates": "off",
    "reboot_updates": "off",
}


def make_default_ui_settings() -> dict:
    return {
        "theme": "default",
        "refresh_interval": 2000,
        "custom_username": "",
        "custom_hostname": "",
        "show_logo": True,
        "show_palette": True,
        "audio_over_amplification": False,
        "clock_24h": True,
        "night_light_temp": 4500,
        "tray_enabled": False,
        "tray_icon_style": "color",
        "tray_click_action": "quick_panel",
        "tray_low_battery_notify": True,
        "tray_items": dict(DEFAULT_TRAY_ITEMS),
        "sidebar_expanded": [],
        "wallpaper_folder": "",
        "show_items": dict(DEFAULT_SHOW_ITEMS),
    }
