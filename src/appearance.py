"""System Appearance backend (GTK/Icon/Cursor themes, fonts, dark mode) for arch-gtk."""
import configparser
import io
import logging
import os
import shutil
import subprocess

from constants import atomic_write

log = logging.getLogger(__name__)

CURSOR_SIZES = [16, 20, 24, 28, 32, 36, 48, 64]

DEFAULT_APPEARANCE = {
    "color_scheme": "prefer-dark",  # "default" | "prefer-light" | "prefer-dark"
    "gtk_theme": "Adwaita",
    "icon_theme": "Adwaita",
    "cursor_theme": "Adwaita",
    "cursor_size": 24,
    "font_name": "Adwaita Sans 11",
    "document_font_name": "Adwaita Sans 12",
    "monospace_font_name": "Adwaita Mono 11",
    "text_scaling_factor": 1.0,
}


def _run_cmd(args: list[str], timeout: float = 4.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
        if res.returncode == 0:
            return True, res.stdout.strip()
        return False, (res.stderr or res.stdout).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def scan_gtk_themes() -> list[str]:
    """Find installed GTK3/GTK4 themes across standard system and user directories."""
    found: set[str] = set()
    roots = [
        "/usr/share/themes",
        os.path.expanduser("~/.themes"),
        os.path.expanduser("~/.local/share/themes"),
    ]
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_dir():
                        continue
                    p = entry.path
                    if (
                        os.path.isdir(os.path.join(p, "gtk-3.0"))
                        or os.path.isdir(os.path.join(p, "gtk-4.0"))
                        or os.path.isfile(os.path.join(p, "index.theme"))
                    ):
                        found.add(entry.name)
        except OSError:
            pass
    found.add("Adwaita")
    return sorted(found, key=lambda s: (s.lower() != "adwaita", s.lower()))


def scan_icon_themes() -> list[str]:
    """Find installed icon themes (excluding cursor-only packs and hicolor fallback)."""
    found: set[str] = set()
    skip = {"default", "hicolor", "locolor"}
    roots = [
        "/usr/share/icons",
        os.path.expanduser("~/.icons"),
        os.path.expanduser("~/.local/share/icons"),
    ]
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_dir() or entry.name.lower() in skip:
                        continue
                    idx = os.path.join(entry.path, "index.theme")
                    if not os.path.isfile(idx):
                        continue
                    try:
                        with open(idx, "r", errors="replace") as f:
                            txt = f.read(4096)
                        if "Directories=" in txt:
                            found.add(entry.name)
                    except OSError:
                        pass
        except OSError:
            pass
    found.add("Adwaita")
    return sorted(found, key=lambda s: (s.lower() != "adwaita", s.lower()))


def scan_cursor_themes() -> list[str]:
    """Find installed XCursor themes containing a non-empty cursors/ directory."""
    found: set[str] = set()
    roots = [
        "/usr/share/icons",
        os.path.expanduser("~/.icons"),
        os.path.expanduser("~/.local/share/icons"),
    ]
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_dir() or entry.name.lower() == "default":
                        continue
                    cdir = os.path.join(entry.path, "cursors")
                    if os.path.isdir(cdir):
                        try:
                            with os.scandir(cdir) as cit:
                                if any(cit):
                                    found.add(entry.name)
                        except OSError:
                            pass
        except OSError:
            pass
    found.add("Adwaita")
    return sorted(found, key=lambda s: (s.lower() != "adwaita", s.lower()))


def _read_gtk_ini(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not os.path.isfile(path):
        return out
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read(path)
        if cp.has_section("Settings"):
            out.update(cp["Settings"])
    except Exception:
        pass
    return out


def _write_gtk_ini(path: str, updates: dict[str, str], remove_keys: tuple[str, ...] = ()) -> None:
    target = os.path.realpath(path) if os.path.islink(path) else path
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        cp.read(target, encoding="utf-8")
    if not cp.has_section("Settings"):
        cp.add_section("Settings")
    for k, v in updates.items():
        cp.set("Settings", k, str(v))
    for k in remove_keys:
        if cp.has_option("Settings", k):
            cp.remove_option("Settings", k)

    buf = io.StringIO()
    cp.write(buf, space_around_delimiters=False)
    atomic_write(path, buf.getvalue())


def get_preferred_color_scheme() -> str | None:
    """Read user's configured color scheme quickly (in-process Gio.Settings, then GTK settings.ini).

    Returns 'prefer-dark', 'prefer-light', 'default', or None if unset.
    """
    try:
        from gi.repository import Gio

        src = Gio.SettingsSchemaSource.get_default()
        schema = src.lookup("org.gnome.desktop.interface", True) if src else None
        if schema and schema.has_key("color-scheme"):
            settings = Gio.Settings.new("org.gnome.desktop.interface")
            if settings.get_user_value("color-scheme") is not None:
                cs = settings.get_string("color-scheme")
                if cs in ("default", "prefer-light", "prefer-dark"):
                    return cs
    except Exception:
        pass

    for path in (
        os.path.expanduser("~/.config/gtk-4.0/settings.ini"),
        os.path.expanduser("~/.config/gtk-3.0/settings.ini"),
    ):
        ini = _read_gtk_ini(path)
        pref_dark = (ini.get("gtk-application-prefer-dark-theme") or "").strip().lower()
        if pref_dark in ("1", "true"):
            return "prefer-dark"
        if pref_dark in ("0", "false"):
            return "prefer-light"
    return None


def _gget(key: str) -> str:
    ok, out = _run_cmd(["gsettings", "get", "org.gnome.desktop.interface", key], timeout=2.0)
    return out.strip().strip("'") if ok else ""


def get_appearance_state() -> dict:
    """Read current theme/font/cursor state and scan all installed themes."""
    cfg = dict(DEFAULT_APPEARANCE)
    has_gsettings = shutil.which("gsettings") is not None

    # Seed from GTK3 settings.ini first, then prefer live gsettings when present
    ini3 = _read_gtk_ini(os.path.expanduser("~/.config/gtk-3.0/settings.ini"))
    if ini3.get("gtk-theme-name"):
        cfg["gtk_theme"] = ini3["gtk-theme-name"]
    if ini3.get("gtk-icon-theme-name"):
        cfg["icon_theme"] = ini3["gtk-icon-theme-name"]
    if ini3.get("gtk-cursor-theme-name"):
        cfg["cursor_theme"] = ini3["gtk-cursor-theme-name"]
    if ini3.get("gtk-cursor-theme-size"):
        try:
            cfg["cursor_size"] = int(ini3["gtk-cursor-theme-size"])
        except ValueError:
            pass
    if ini3.get("gtk-font-name"):
        cfg["font_name"] = ini3["gtk-font-name"]
    pref_dark = (ini3.get("gtk-application-prefer-dark-theme") or "").strip().lower()
    if pref_dark in ("1", "true"):
        cfg["color_scheme"] = "prefer-dark"
    elif pref_dark in ("0", "false"):
        cfg["color_scheme"] = "prefer-light"

    if has_gsettings:
        cs = _gget("color-scheme")
        if cs in ("default", "prefer-light", "prefer-dark"):
            cfg["color_scheme"] = cs
        for key, gkey in (
            ("gtk_theme", "gtk-theme"),
            ("icon_theme", "icon-theme"),
            ("cursor_theme", "cursor-theme"),
            ("font_name", "font-name"),
            ("document_font_name", "document-font-name"),
            ("monospace_font_name", "monospace-font-name"),
        ):
            val = _gget(gkey)
            if val:
                cfg[key] = val
        csize = _gget("cursor-size")
        if csize:
            try:
                cfg["cursor_size"] = int(csize.split()[-1])
            except (ValueError, IndexError):
                pass
        tscale = _gget("text-scaling-factor")
        if tscale:
            try:
                cfg["text_scaling_factor"] = max(0.8, min(1.5, round(float(tscale), 2)))
            except ValueError:
                pass

    return {
        "has_gsettings": has_gsettings,
        "gtk_themes": scan_gtk_themes(),
        "icon_themes": scan_icon_themes(),
        "cursor_themes": scan_cursor_themes(),
        "settings": cfg,
    }


def apply_appearance(cfg: dict) -> tuple[bool, str]:
    """Apply theme, icon, cursor, dark/light scheme, and fonts across gsettings, GTK3/4, and WM."""
    scheme = cfg.get("color_scheme", "prefer-dark")
    if scheme not in ("default", "prefer-light", "prefer-dark"):
        scheme = "prefer-dark"

    gtk_theme = str(cfg.get("gtk_theme") or "Adwaita").strip()
    icon_theme = str(cfg.get("icon_theme") or "Adwaita").strip()
    cursor_theme = str(cfg.get("cursor_theme") or "Adwaita").strip()
    cursor_size = max(16, min(64, int(cfg.get("cursor_size", 24))))
    font_name = str(cfg.get("font_name") or "Adwaita Sans 11").strip()
    doc_font = str(cfg.get("document_font_name") or "Adwaita Sans 12").strip()
    mono_font = str(cfg.get("monospace_font_name") or "Adwaita Mono 11").strip()
    text_scale = max(0.8, min(1.5, round(float(cfg.get("text_scaling_factor", 1.0)), 2)))

    prefer_dark_val = "1" if scheme == "prefer-dark" else "0"

    # 1. Update gsettings (used by xdg-desktop-portal-gtk, Libadwaita, GNOME, and Flatpak apps)
    gsettings_failed = False
    gsettings_err = ""
    if shutil.which("gsettings"):
        pairs = [
            ("color-scheme", scheme),
            ("gtk-theme", gtk_theme),
            ("icon-theme", icon_theme),
            ("cursor-theme", cursor_theme),
            ("cursor-size", str(cursor_size)),
            ("font-name", font_name),
            ("document-font-name", doc_font),
            ("monospace-font-name", mono_font),
            ("text-scaling-factor", f"{text_scale:.2f}"),
        ]
        for key, val in pairs:
            ok_g, err_g = _run_cmd(["gsettings", "set", "org.gnome.desktop.interface", key, val], timeout=2.0)
            if not ok_g:
                gsettings_failed = True
                if not gsettings_err and err_g:
                    gsettings_err = err_g

    # 2. Update GTK 3 and GTK 4 settings.ini atomically (preserving unrelated user keys)
    ini_updates = {
        "gtk-theme-name": gtk_theme,
        "gtk-icon-theme-name": icon_theme,
        "gtk-cursor-theme-name": cursor_theme,
        "gtk-cursor-theme-size": str(cursor_size),
        "gtk-font-name": font_name,
    }
    remove_keys: tuple[str, ...] = ()
    if scheme == "default":
        remove_keys = ("gtk-application-prefer-dark-theme",)
    else:
        ini_updates["gtk-application-prefer-dark-theme"] = prefer_dark_val
    try:
        _write_gtk_ini(os.path.expanduser("~/.config/gtk-3.0/settings.ini"), ini_updates, remove_keys=remove_keys)
        _write_gtk_ini(os.path.expanduser("~/.config/gtk-4.0/settings.ini"), ini_updates, remove_keys=remove_keys)
    except OSError as e:
        return False, f"Could not write GTK settings.ini: {e}"

    # 3. Standard XCursor fallback (~/.icons/default/index.theme)
    try:
        atomic_write(
            os.path.expanduser("~/.icons/default/index.theme"),
            f"[Icon Theme]\nName=Default\nComment=Managed by arch-gtk\nInherits={cursor_theme}\n",
        )
    except OSError as e:
        log.debug("Could not write ~/.icons/default/index.theme: %s", e)

    # 4. Live cursor update on running Wayland compositors
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        _run_cmd(["hyprctl", "setcursor", cursor_theme, str(cursor_size)], timeout=3.0)
    elif os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
        safe_cursor = cursor_theme.replace("\\", "\\\\").replace('"', '\\"')
        _run_cmd(["swaymsg", "--", f'seat seat0 xcursor_theme "{safe_cursor}" {cursor_size}'], timeout=3.0)

    if gsettings_failed:
        note = f" ({gsettings_err})" if gsettings_err else ""
        return True, f"Saved GTK3/GTK4 configs, but gsettings failed{note}"
    return True, "Appearance applied across GTK3, GTK4, and desktop settings"
