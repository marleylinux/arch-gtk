"""Default Applications (XDG mimeapps) and Startup Applications (~/.config/autostart) backend."""
import configparser
import io
import logging
import os
import re
import shutil

from gi.repository import Gio

from constants import atomic_write

log = logging.getLogger(__name__)

# (key, display_title, icon_name, mime_types)
DEFAULT_APP_CATEGORIES: list[tuple[str, str, str, list[str]]] = [
    ("browser", "Web Browser", "web-browser-symbolic", ["x-scheme-handler/https", "x-scheme-handler/http", "text/html"]),
    ("files", "File Manager", "system-file-manager-symbolic", ["inode/directory"]),
    ("editor", "Text Editor", "accessories-text-editor-symbolic", ["text/plain"]),
    ("image", "Image Viewer", "image-x-generic-symbolic", ["image/png", "image/jpeg", "image/webp"]),
    ("video", "Video Player", "video-x-generic-symbolic", ["video/mp4", "video/x-matroska", "video/webm"]),
    ("audio", "Audio Player", "audio-x-generic-symbolic", ["audio/mpeg", "audio/flac", "audio/ogg"]),
    ("pdf", "PDF Viewer", "x-office-document-symbolic", ["application/pdf"]),
    ("mail", "Email Client", "mail-unread-symbolic", ["x-scheme-handler/mailto"]),
]

USER_AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")
SYS_AUTOSTART_DIR = "/etc/xdg/autostart"


def get_default_apps_state() -> list[dict]:
    """Query default and available apps for each XDG MIME category via Gio.AppInfo."""
    rows: list[dict] = []
    for key, title, icon, mimes in DEFAULT_APP_CATEGORIES:
        primary_mime = mimes[0]
        default_info = Gio.AppInfo.get_default_for_type(primary_mime, False)
        default_id = default_info.get_id() if default_info else ""

        seen_ids: set[str] = set()
        choices: list[dict] = []

        # Include default first if valid, then all registered apps for primary MIME
        candidates = []
        if default_info:
            candidates.append(default_info)
        candidates.extend(Gio.AppInfo.get_all_for_type(primary_mime))

        for info in candidates:
            app_id = info.get_id()
            if not app_id or app_id in seen_ids:
                continue
            seen_ids.add(app_id)
            choices.append({
                "id": app_id,
                "name": info.get_display_name() or info.get_name() or app_id,
            })

        choices.sort(key=lambda c: c["name"].lower())
        rows.append({
            "key": key,
            "title": title,
            "icon": icon,
            "mimes": mimes,
            "default_id": default_id,
            "choices": choices,
        })
    return rows


def set_default_app_for_category(mimes: list[str], app_id: str) -> tuple[bool, str]:
    """Set an application (.desktop ID) as the XDG default for all MIME types in a category."""
    if not app_id or not mimes:
        return False, "Invalid application selection"
    target = None
    for info in Gio.AppInfo.get_all():
        if info.get_id() == app_id:
            target = info
            break
    if target is None:
        return False, f"Application '{app_id}' not found"

    try:
        for mime in mimes:
            target.set_as_default_for_type(mime)
        return True, f"Default set to {target.get_display_name() or app_id}"
    except Exception as e:
        return False, f"Failed to update default app: {e}"


# ── XDG Autostart Management ───────────────────────────────────────────────────


def _current_desktops() -> set[str]:
    raw = os.environ.get("XDG_CURRENT_DESKTOP") or ""
    return {tok.strip().lower() for tok in raw.split(":") if tok.strip()}


def _desktop_matches_session(only_show_in: str, not_show_in: str, desktops: set[str]) -> bool:
    """Evaluate XDG OnlyShowIn / NotShowIn against XDG_CURRENT_DESKTOP."""
    only_list = [d.strip().lower() for d in only_show_in.split(";") if d.strip()]
    if only_list and not (desktops & set(only_list)):
        return False
    not_list = [d.strip().lower() for d in not_show_in.split(";") if d.strip()]
    if not_list and (desktops & set(not_list)):
        return False
    return True


def _parse_desktop_file(path: str, allow_override: bool = False) -> dict | None:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
    except Exception:
        return None
    if not cp.has_section("Desktop Entry"):
        return None
    sec = cp["Desktop Entry"]
    name = (sec.get("Name") or "").strip()
    exec_cmd = (sec.get("Exec") or "").strip()
    hidden = (sec.get("Hidden") or "").strip().lower() == "true"
    gnome_en = (sec.get("X-GNOME-Autostart-enabled") or "true").strip().lower() != "false"
    only_show_in = (sec.get("OnlyShowIn") or "").strip()
    not_show_in = (sec.get("NotShowIn") or "").strip()
    enabled = (not hidden) and gnome_en
    if not name and not exec_cmd:
        if not allow_override:
            return None
        return {
            "filename": os.path.basename(path),
            "path": path,
            "name": "",
            "comment": "",
            "exec": "",
            "icon": "",
            "enabled": enabled,
            "only_show_in": only_show_in,
            "not_show_in": not_show_in,
            "override_only": True,
        }
    return {
        "filename": os.path.basename(path),
        "path": path,
        "name": name or os.path.basename(path),
        "comment": (sec.get("Comment") or "").strip(),
        "exec": exec_cmd,
        "icon": (sec.get("Icon") or "application-x-executable-symbolic").strip(),
        "enabled": enabled,
        "only_show_in": only_show_in,
        "not_show_in": not_show_in,
        "override_only": False,
    }


def get_startup_apps() -> list[dict]:
    """Merge /etc/xdg/autostart and ~/.config/autostart per the XDG Autostart spec."""
    entries: dict[str, dict] = {}
    desktops = _current_desktops()

    if os.path.isdir(SYS_AUTOSTART_DIR):
        try:
            for fn in sorted(os.listdir(SYS_AUTOSTART_DIR)):
                if not fn.endswith(".desktop"):
                    continue
                parsed = _parse_desktop_file(os.path.join(SYS_AUTOSTART_DIR, fn))
                if parsed and _desktop_matches_session(
                    parsed["only_show_in"], parsed["not_show_in"], desktops
                ):
                    parsed["is_system"] = True
                    entries[fn] = parsed
        except OSError:
            pass

    if os.path.isdir(USER_AUTOSTART_DIR):
        try:
            for fn in sorted(os.listdir(USER_AUTOSTART_DIR)):
                if not fn.endswith(".desktop"):
                    continue
                parsed = _parse_desktop_file(os.path.join(USER_AUTOSTART_DIR, fn), allow_override=True)
                if not parsed:
                    continue
                if parsed.get("override_only"):
                    if fn in entries:
                        entries[fn]["enabled"] = parsed["enabled"]
                        entries[fn]["path"] = parsed["path"]
                elif _desktop_matches_session(
                    parsed["only_show_in"], parsed["not_show_in"], desktops
                ):
                    parsed["is_system"] = fn in entries
                    entries[fn] = parsed
                else:
                    entries.pop(fn, None)
        except OSError:
            pass

    result = list(entries.values())
    result.sort(key=lambda e: (not e["enabled"], e["name"].lower()))
    return result


def set_startup_app_enabled(entry: dict, enabled: bool) -> tuple[bool, str]:
    """Enable or disable an autostart entry safely inside ~/.config/autostart."""
    fn = entry.get("filename", "")
    if not fn or "/" in fn or not fn.endswith(".desktop"):
        return False, "Invalid desktop file name"

    try:
        os.makedirs(USER_AUTOSTART_DIR, exist_ok=True)
    except OSError as e:
        return False, f"Could not create autostart directory: {e}"
    user_path = os.path.join(USER_AUTOSTART_DIR, fn)
    sys_path = os.path.join(SYS_AUTOSTART_DIR, fn)

    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    # Load system desktop file first so minimal user Hidden=true overrides preserve Name/Exec when re-enabled
    if os.path.isfile(sys_path):
        try:
            with open(sys_path, "r", encoding="utf-8", errors="replace") as f:
                cp.read_file(f)
        except Exception:
            pass
    if os.path.isfile(user_path):
        try:
            with open(user_path, "r", encoding="utf-8", errors="replace") as f:
                cp.read_file(f)
        except Exception as e:
            return False, f"Could not parse existing autostart file: {e}"
    if not cp.has_section("Desktop Entry"):
        cp.add_section("Desktop Entry")
        cp.set("Desktop Entry", "Type", "Application")
        cp.set("Desktop Entry", "Name", entry.get("name", fn))
        cp.set("Desktop Entry", "Exec", entry.get("exec", ""))

    cp.set("Desktop Entry", "Hidden", "false" if enabled else "true")
    cp.set("Desktop Entry", "X-GNOME-Autostart-enabled", "true" if enabled else "false")

    try:
        buf = io.StringIO()
        cp.write(buf, space_around_delimiters=False)
        atomic_write(user_path, buf.getvalue())
        return True, f"{'Enabled' if enabled else 'Disabled'} {entry.get('name', fn)} at startup"
    except OSError as e:
        return False, f"Could not update autostart file: {e}"


def list_installable_apps() -> list[dict]:
    """List visible desktop apps that can be added to startup."""
    apps: list[dict] = []
    seen: set[str] = set()
    for info in Gio.AppInfo.get_all():
        if not info.should_show():
            continue
        app_id = info.get_id()
        if not app_id or app_id in seen:
            continue
        seen.add(app_id)
        apps.append({
            "id": app_id,
            "name": info.get_display_name() or info.get_name() or app_id,
            "description": info.get_description() or "",
            "filename": info.get_filename() if hasattr(info, "get_filename") else "",
        })
    apps.sort(key=lambda a: a["name"].lower())
    return apps


def add_startup_app_from_desktop(app_entry: dict) -> tuple[bool, str]:
    """Copy an installed app's .desktop file into ~/.config/autostart."""
    src = app_entry.get("filename", "")
    app_id = app_entry.get("id", "")
    if not src or not os.path.isfile(src):
        # Fallback locate by desktop id
        for base in (os.path.expanduser("~/.local/share/applications"), "/usr/share/applications"):
            cand = os.path.join(base, app_id)
            if os.path.isfile(cand):
                src = cand
                break
    if not src or not os.path.isfile(src):
        return False, "Could not locate application .desktop file"

    try:
        os.makedirs(USER_AUTOSTART_DIR, exist_ok=True)
        dest = os.path.join(USER_AUTOSTART_DIR, os.path.basename(src))
        shutil.copy2(src, dest)
        # Ensure Hidden=false & X-GNOME-Autostart-enabled=true
        parsed = _parse_desktop_file(dest) or {"filename": os.path.basename(dest), "name": app_entry.get("name", app_id)}
        ok_en, msg_en = set_startup_app_enabled(parsed, True)
        if not ok_en:
            return False, msg_en
        return True, f"Added {app_entry.get('name', app_id)} to startup apps"
    except OSError as e:
        return False, f"Failed to add startup app: {e}"


def add_custom_startup_app(name: str, exec_cmd: str, comment: str = "") -> tuple[bool, str]:
    """Create a clean custom .desktop file inside ~/.config/autostart."""
    name = " ".join(name.replace("\r", " ").replace("\n", " ").split())
    exec_cmd = " ".join(exec_cmd.replace("\r", " ").replace("\n", " ").split())
    comment = " ".join(comment.replace("\r", " ").replace("\n", " ").split())
    if not name or not exec_cmd:
        return False, "Both Name and Command are required"

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.lower()).strip("-") or "custom-app"
    try:
        os.makedirs(USER_AUTOSTART_DIR, exist_ok=True)
        path = os.path.join(USER_AUTOSTART_DIR, f"arch-gtk-{slug}.desktop")
        n = 2
        while os.path.exists(path):
            path = os.path.join(USER_AUTOSTART_DIR, f"arch-gtk-{slug}-{n}.desktop")
            n += 1

        safe_exec = exec_cmd.replace("%", "%%")
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={name}\n"
            f"Exec={safe_exec}\n"
            + (f"Comment={comment}\n" if comment else "")
            + "Icon=application-x-executable-symbolic\n"
            "Hidden=false\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        atomic_write(path, content)
        return True, f"Added '{name}' to startup apps"
    except OSError as e:
        return False, f"Failed to save startup entry: {e}"


def remove_startup_app(entry: dict) -> tuple[bool, str]:
    """Remove a user-created autostart file (or disable if system-owned)."""
    fn = entry.get("filename", "")
    if not fn or "/" in fn or not fn.endswith(".desktop"):
        return False, "Invalid autostart entry"

    user_path = os.path.join(USER_AUTOSTART_DIR, fn)
    sys_path = os.path.join(SYS_AUTOSTART_DIR, fn)

    if os.path.isfile(sys_path):
        return set_startup_app_enabled(entry, False)

    if os.path.isfile(user_path):
        try:
            os.unlink(user_path)
            return True, f"Removed {entry.get('name', fn)} from startup"
        except OSError as e:
            return False, f"Failed to remove startup entry: {e}"
    return False, "Startup entry not found"
