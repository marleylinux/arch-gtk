"""Multi-compositor Wallpaper backend (awww/swww, hyprpaper v0.8+, Sway, swaybg, feh)."""
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import time

from constants import atomic_write, detect_full_de_settings, is_managed_config, remove_managed_config

log = logging.getLogger(__name__)

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

# Fit modes exposed in UI: (key, label)
FIT_MODES: list[tuple[str, str]] = [
    ("cover", "Cover / Fill"),
    ("contain", "Fit (Contain)"),
    ("fill", "Stretch"),
    ("tile", "Tile"),
]


def _run_cmd(args: list[str], timeout: float = 8.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
        if res.returncode == 0:
            return True, res.stdout.strip()
        return False, (res.stderr or res.stdout).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


_SPAWNED_SWAYBG: list[subprocess.Popen] = []


def _atomic_write(path: str, content: str) -> None:
    atomic_write(path, content)


def _is_valid_image(path: str) -> bool:
    return bool(path) and os.path.isfile(path) and path.lower().endswith(IMAGE_EXTS)


def detect_wallpaper_backend() -> dict:
    """Detect the active or best available wallpaper backend for this window manager."""
    is_hypr = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))
    is_sway = bool(os.environ.get("SWAYSOCK"))
    is_niri = bool(os.environ.get("NIRI_SOCKET"))
    session_type = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    is_wayland = session_type == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")) or is_hypr or is_sway or is_niri
    uid_str = str(os.getuid())

    # Full DEs manage their own wallpaper natively
    de_settings = detect_full_de_settings()
    if de_settings:
        return {"available": False, "id": "managed_de", "label": de_settings, "can_save": False, "save_label": "", "save_managed": False}

    # 1. Prefer whichever wallpaper daemon is ALREADY running so we never fight the user's setup
    if is_wayland:
        for tool in ("awww", "swww"):
            if shutil.which(tool):
                ok_q, _ = _run_cmd([tool, "query"], timeout=2.0)
                if ok_q:
                    return {"available": True, "id": tool, "label": tool, "can_save": False, "save_label": "", "save_managed": False}

    def _hyprpaper_info() -> dict:
        hp_conf = os.path.expanduser("~/.config/hypr/hyprpaper.conf")
        managed = False
        if os.path.isfile(hp_conf):
            try:
                with open(hp_conf, "r", errors="replace") as f:
                    managed = "Managed by arch-gtk" in f.read(256)
            except OSError:
                pass
        return {
            "available": True,
            "id": "hyprpaper",
            "label": "Hyprpaper",
            "can_save": True,
            "save_label": "Save to ~/.config/hypr/hyprpaper.conf",
            "save_managed": managed,
        }

    def _swaybg_info() -> dict:
        auto_file = os.path.expanduser("~/.config/autostart/arch-gtk-wallpaper.desktop")
        return {
            "available": True,
            "id": "swaybg",
            "label": "swaybg",
            "can_save": True,
            "save_label": "Restore via ~/.config/autostart (requires uwsm or dex)",
            "save_managed": os.path.isfile(auto_file),
        }

    if is_hypr and shutil.which("hyprpaper") and shutil.which("hyprctl"):
        ok_hp, _ = _run_cmd(["pgrep", "-u", uid_str, "-x", "hyprpaper"], timeout=2.0)
        if ok_hp:
            return _hyprpaper_info()

    if is_wayland and not is_sway and shutil.which("swaybg"):
        ok_sb, _ = _run_cmd(["pgrep", "-u", uid_str, "-x", "swaybg"], timeout=2.0)
        if ok_sb:
            return _swaybg_info()

    # 2. Nothing actively running yet — pick the best installed backend for this WM
    if is_hypr and shutil.which("hyprpaper") and shutil.which("hyprctl"):
        return _hyprpaper_info()

    if is_sway and shutil.which("swaymsg") and shutil.which("swaybg"):
        sw_conf = os.path.expanduser("~/.config/sway/wallpaper.conf")
        return {
            "available": True,
            "id": "sway",
            "label": "Sway",
            "can_save": True,
            "save_label": "Save to ~/.config/sway/wallpaper.conf",
            "save_managed": is_managed_config(sw_conf),
        }

    if is_wayland:
        for tool in ("awww", "swww"):
            if shutil.which(tool):
                return {"available": True, "id": tool, "label": tool, "can_save": False, "save_label": "", "save_managed": False}

    if is_wayland and shutil.which("swaybg"):
        return _swaybg_info()

    if not is_wayland and os.environ.get("DISPLAY") and shutil.which("feh"):
        return {"available": True, "id": "feh", "label": "X11 (feh)", "can_save": False, "save_label": "", "save_managed": False}

    return {
        "available": False,
        "id": "none",
        "label": "Not Installed",
        "can_save": False,
        "save_label": "",
        "save_managed": False,
        "is_hypr": is_hypr,
        "is_wayland": is_wayland,
    }


def get_current_wallpaper(backend_id: str) -> str:
    """Best-effort detection of the currently displayed wallpaper path."""
    if backend_id == "hyprpaper":
        ok, out = _run_cmd(["hyprctl", "hyprpaper", "listactive"], timeout=3.0)
        if ok and out:
            for line in out.splitlines():
                parts = re.split(r"\s*[:=]\s*", line.strip(), maxsplit=1)
                if len(parts) == 2:
                    cand = os.path.expanduser(parts[1].strip())
                    if _is_valid_image(cand):
                        return cand
        # Fallback: read path = ... from hyprpaper.conf
        hp_conf = os.path.expanduser("~/.config/hypr/hyprpaper.conf")
        if os.path.isfile(hp_conf):
            try:
                with open(hp_conf, "r", errors="replace") as f:
                    m = re.search(r"^\s*path\s*=\s*(.+)$", f.read(), re.MULTILINE)
                if m:
                    cand = os.path.expanduser(m.group(1).strip())
                    if _is_valid_image(cand):
                        return cand
            except OSError:
                pass

    elif backend_id in ("awww", "swww"):
        ok, out = _run_cmd([backend_id, "query"], timeout=2.0)
        if ok and out:
            m = re.search(r"image:\s*(.+)$", out, re.MULTILINE)
            if m:
                cand = os.path.expanduser(m.group(1).strip())
                if _is_valid_image(cand):
                    return cand

    elif backend_id == "sway":
        for fname in ("wallpaper.conf", "config"):
            sw_path = os.path.expanduser(f"~/.config/sway/{fname}")
            if not os.path.isfile(sw_path):
                continue
            try:
                with open(sw_path, "r", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if not s or s.startswith("#"):
                            continue
                        code = s.split("#", 1)[0]
                        m = re.search(r'\boutput\s+\S+\s+bg\s+(?:"((?:[^"\\]|\\.)+)"|(\S+))', code)
                        if m:
                            raw = m.group(1) if m.group(1) is not None else m.group(2)
                            raw = raw.replace('\\"', '"').replace("\\\\", "\\")
                            cand = os.path.expanduser(raw.strip())
                            if _is_valid_image(cand):
                                return cand
            except OSError:
                pass

    elif backend_id == "swaybg":
        uid_str = str(os.getuid())
        ok_p, pids_out = _run_cmd(["pgrep", "-u", uid_str, "-x", "swaybg"], timeout=2.0)
        if ok_p and pids_out:
            for pid in pids_out.splitlines():
                pid = pid.strip()
                if not pid.isdigit():
                    continue
                try:
                    with open(f"/proc/{pid}/cmdline", "rb") as f:
                        argv = [a.decode("utf-8", errors="replace") for a in f.read().split(b"\x00") if a]
                    for i, arg in enumerate(argv):
                        if arg in ("-i", "--image") and i + 1 < len(argv):
                            cand = os.path.expanduser(argv[i + 1].strip())
                            if _is_valid_image(cand):
                                return cand
                except OSError:
                    pass
        auto_file = os.path.expanduser("~/.config/autostart/arch-gtk-wallpaper.desktop")
        if os.path.isfile(auto_file):
            try:
                with open(auto_file, "r", errors="replace") as f:
                    for line in f:
                        if line.startswith("Exec="):
                            raw_exec = line.split("=", 1)[1].strip().replace("\\\\", "\\").replace("%%", "%")
                            try:
                                toks = shlex.split(raw_exec)
                            except ValueError:
                                toks = []
                            for i, tok in enumerate(toks):
                                if tok in ("-i", "--image") and i + 1 < len(toks):
                                    cand = os.path.expanduser(toks[i + 1].strip())
                                    if _is_valid_image(cand):
                                        return cand
            except OSError:
                pass

    elif backend_id == "feh":
        fehbg = os.path.expanduser("~/.fehbg")
        if os.path.isfile(fehbg):
            try:
                with open(fehbg, "r", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if not s or s.startswith("#"):
                            continue
                        try:
                            toks = shlex.split(s)
                        except ValueError:
                            continue
                        for tok in reversed(toks):
                            cand = os.path.expanduser(tok)
                            if _is_valid_image(cand):
                                return cand
            except OSError:
                pass

    return ""


def default_wallpaper_folders() -> list[str]:
    """Return existing default wallpaper folders to scan."""
    candidates = [
        os.path.expanduser("~/Pictures/Wallpapers"),
        os.path.expanduser("~/Pictures/wallpapers"),
        os.path.expanduser("~/Wallpapers"),
        os.path.expanduser("~/Pictures"),
    ]
    return [d for d in candidates if os.path.isdir(d)]


def scan_wallpapers(folder: str = "", limit: int = 48) -> tuple[str, list[str]]:
    """Scan a folder (or default Pictures/Wallpapers folders) for image files."""
    search_dirs: list[str] = []
    chosen_dir = ""
    if folder and os.path.isdir(folder):
        search_dirs = [folder]
        chosen_dir = folder
    else:
        search_dirs = default_wallpaper_folders()
        chosen_dir = search_dirs[0] if search_dirs else os.path.expanduser("~/Pictures")

    found: list[tuple[float, str]] = []
    seen: set[str] = set()
    for d in search_dirs:
        try:
            with os.scandir(d) as it:
                for entry in it:
                    if not entry.is_file():
                        continue
                    if not entry.name.lower().endswith(IMAGE_EXTS):
                        continue
                    real = os.path.realpath(entry.path)
                    if real in seen:
                        continue
                    seen.add(real)
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    found.append((mtime, entry.path))
        except OSError:
            pass
        if found and not folder:
            chosen_dir = d
            break

    found.sort(key=lambda pair: -pair[0])
    return chosen_dir, [p for _, p in found[:limit]]


def _ensure_daemon_running(proc_name: str, ready_cmd: list[str] | None = None) -> None:
    ok, _ = _run_cmd(["pgrep", "-u", str(os.getuid()), "-x", proc_name], timeout=2.0)
    if ok:
        return
    if shutil.which(proc_name):
        try:
            subprocess.Popen(
                [proc_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            if ready_cmd:
                for _ in range(20):
                    time.sleep(0.1)
                    r_ok, _ = _run_cmd(ready_cmd, timeout=1.0)
                    if r_ok:
                        return
            else:
                time.sleep(0.5)
        except Exception as e:
            log.debug("Failed to start %s: %s", proc_name, e)


def _get_hyprpaper_monitors() -> list[str]:
    """Return active monitor connector names so explicit hyprpaper rules get overridden."""
    names: list[str] = []
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        ok, out = _run_cmd(["hyprctl", "monitors", "-j"], timeout=3.0)
        if ok and out:
            try:
                for mon in json.loads(out):
                    n = str(mon.get("name") or "").strip()
                    if n and n not in names:
                        names.append(n)
            except Exception:
                pass
    # Also include any monitor keys currently active in hyprpaper
    ok2, out2 = _run_cmd(["hyprctl", "hyprpaper", "listactive"], timeout=3.0)
    if ok2 and out2 and not out2.lower().startswith("error"):
        for line in out2.splitlines():
            parts = re.split(r"\s*[:=]\s*", line.strip(), maxsplit=1)
            if len(parts) == 2:
                n = parts[0].strip()
                if n and n.lower() not in ("error", "invalid") and n not in names:
                    names.append(n)
    return names


def apply_wallpaper(backend_id: str, image_path: str, fit_mode: str = "cover", save: bool = False) -> tuple[bool, str]:
    """Apply a static wallpaper image using the detected WM backend."""
    path = os.path.abspath(os.path.expanduser(image_path))
    if "\n" in path or "\r" in path:
        return False, "Wallpaper path cannot contain newline characters."
    if not _is_valid_image(path):
        return False, "Please choose a valid image file (PNG, JPG, WebP, or BMP)."
    if backend_id == "hyprpaper" and "," in path:
        return False, "hyprpaper IPC does not support commas in wallpaper filenames. Rename the file to remove commas."
    if fit_mode not in ("cover", "contain", "fill", "tile"):
        fit_mode = "cover"

    if backend_id in ("awww", "swww"):
        daemon = f"{backend_id}-daemon"
        _ensure_daemon_running(daemon, ready_cmd=[backend_id, "query"])
        resize_map = {"cover": "crop", "contain": "fit", "fill": "stretch", "tile": "no"}
        ok, err = _run_cmd(
            [
                backend_id, "img", path,
                "--resize", resize_map.get(fit_mode, "crop"),
                "--transition-type", "fade",
                "--transition-duration", "0.5",
            ],
            timeout=10.0,
        )
        return (True, f"Wallpaper applied via {backend_id}") if ok else (False, err or f"{backend_id} failed")

    if backend_id == "hyprpaper":
        _ensure_daemon_running("hyprpaper", ready_cmd=["hyprctl", "hyprpaper", "listactive"])
        # In hyprpaper v0.8+, an empty monitor (",<path>,<fit_mode>") is only a fallback and
        # does NOT override monitors that already have an explicit `monitor = <name>` rule.
        # Apply to every active monitor explicitly, plus the wildcard fallback for future hot-plugs.
        targets = _get_hyprpaper_monitors() + [""]
        any_ok = False
        last_err = ""
        use_legacy = False

        for mon in targets:
            ok, out = _run_cmd(["hyprctl", "hyprpaper", "wallpaper", f"{mon},{path},{fit_mode}"], timeout=5.0)
            if ok and "error:" not in out.lower() and "invalid" not in out.lower():
                any_ok = True
            else:
                last_err = out
                if not any_ok:
                    use_legacy = True
                    break

        if use_legacy and not any_ok:
            # Legacy pre-0.8 fallback
            _run_cmd(["hyprctl", "hyprpaper", "preload", path], timeout=5.0)
            for mon in targets:
                ok2, out2 = _run_cmd(["hyprctl", "hyprpaper", "wallpaper", f"{mon},{path}"], timeout=5.0)
                if ok2 and "error:" not in out2.lower():
                    any_ok = True
                else:
                    last_err = out2 or last_err

        if not any_ok:
            return False, last_err or "hyprpaper failed to set wallpaper"

        if save:
            try:
                if use_legacy:
                    conf = (
                        "# Managed by arch-gtk\n"
                        "splash = false\n"
                        "ipc = true\n"
                        f"preload = {path}\n"
                        f"wallpaper = ,{path}\n"
                    )
                else:
                    conf = (
                        "# Managed by arch-gtk\n"
                        "splash = false\n"
                        "ipc = true\n\n"
                        "wallpaper {\n"
                        "    monitor =\n"
                        f"    path = {path}\n"
                        f"    fit_mode = {fit_mode}\n"
                        "}\n"
                    )
                _atomic_write(os.path.expanduser("~/.config/hypr/hyprpaper.conf"), conf)
            except OSError as e:
                return True, f"Applied live, but could not save hyprpaper.conf: {e}"
            return True, "Wallpaper applied and saved to ~/.config/hypr/hyprpaper.conf"
        remove_managed_config(os.path.expanduser("~/.config/hypr/hyprpaper.conf"), "Managed by arch-gtk")
        return True, "Wallpaper applied via hyprpaper"

    if backend_id == "sway":
        sw_mode = {"cover": "fill", "contain": "fit", "fill": "stretch", "tile": "tile"}[fit_mode]
        safe_path = path.replace("\\", "\\\\").replace('"', '\\"')
        ok, err = _run_cmd(["swaymsg", "--", f'output * bg "{safe_path}" {sw_mode}'], timeout=5.0)
        if not ok:
            return False, err or "swaymsg failed"
        if save:
            try:
                sw_dir = os.path.expanduser("~/.config/sway")
                _atomic_write(os.path.join(sw_dir, "wallpaper.conf"), f'# Managed by arch-gtk\noutput * bg "{safe_path}" {sw_mode}\n')
                main_conf = os.path.join(sw_dir, "config")
                if os.path.isfile(main_conf):
                    with open(main_conf, "r", errors="replace") as f:
                        src = f.read()
                    has_inc = any(
                        "wallpaper.conf" in ln.split("#", 1)[0]
                        for ln in src.splitlines()
                        if ln.strip() and not ln.strip().startswith("#")
                    )
                    if not has_inc:
                        _atomic_write(main_conf, src.rstrip() + "\n\n# Wallpaper managed by arch-gtk\ninclude ~/.config/sway/wallpaper.conf\n")
            except OSError as e:
                return True, f"Applied live, but could not save Sway config: {e}"
            return True, "Wallpaper applied and saved to Sway config"
        sw_dir = os.path.expanduser("~/.config/sway")
        remove_managed_config(
            os.path.join(sw_dir, "wallpaper.conf"),
            "Managed by arch-gtk",
            main_conf=os.path.join(sw_dir, "config"),
            include_tokens=("wallpaper.conf",),
        )
        return True, "Wallpaper applied on Sway"

    if backend_id == "swaybg":
        sw_mode = {"cover": "fill", "contain": "fit", "fill": "stretch", "tile": "tile"}[fit_mode]
        try:
            # Start new swaybg before stopping old ones so there's no black flash
            uid_str = str(os.getuid())
            old_ok, old_pids_str = _run_cmd(["pgrep", "-u", uid_str, "-x", "swaybg"], timeout=2.0)
            old_pids = [p.strip() for p in old_pids_str.splitlines() if p.strip().isdigit()] if old_ok else []
            proc = subprocess.Popen(
                ["swaybg", "-i", path, "-m", sw_mode],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            time.sleep(0.25)
            if proc.poll() is not None:
                return False, "swaybg exited immediately (check Wayland display or image format)"
            for pid in old_pids:
                if int(pid) != proc.pid:
                    try:
                        os.kill(int(pid), 15)
                    except OSError:
                        pass
            # Reap any previous swaybg children spawned by arch-gtk so no zombies accumulate
            still_running: list[subprocess.Popen] = []
            for prev in _SPAWNED_SWAYBG:
                try:
                    prev.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    still_running.append(prev)
                except Exception:
                    pass
            _SPAWNED_SWAYBG[:] = still_running + [proc]
        except Exception as e:
            return False, f"swaybg failed: {e}"

        if save:
            try:
                auto_path = os.path.expanduser("~/.config/autostart/arch-gtk-wallpaper.desktop")
                safe_exec = (
                    path.replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("$", "\\$")
                    .replace("`", "\\`")
                    .replace("%", "%%")
                )
                # XDG KeyFile unescapes string values before Exec quote parsing
                safe_exec = safe_exec.replace("\\", "\\\\")
                desktop = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=arch-gtk Wallpaper\n"
                    f'Exec=swaybg -i "{safe_exec}" -m {sw_mode}\n'
                    "Hidden=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                _atomic_write(auto_path, desktop)
            except OSError as e:
                return True, f"Applied live, but could not save autostart: {e}"
            return True, "Wallpaper applied and set to restore on login"
        remove_managed_config(
            os.path.expanduser("~/.config/autostart/arch-gtk-wallpaper.desktop"),
            "arch-gtk Wallpaper",
        )
        return True, "Wallpaper applied via swaybg"

    if backend_id == "feh":
        flag_map = {"cover": "--bg-fill", "contain": "--bg-max", "fill": "--bg-scale", "tile": "--bg-tile"}
        ok, err = _run_cmd(["feh", flag_map[fit_mode], path], timeout=5.0)
        return (True, "Wallpaper applied via feh") if ok else (False, err or "feh failed")

    return False, "No supported wallpaper backend available"
