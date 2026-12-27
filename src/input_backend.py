"""Multi-compositor Input backend (Hyprland, Sway, Niri, River, Wayfire, X11) for arch-gtk."""
import json
import logging
import os
import re
import shlex
import shutil
import subprocess

from constants import atomic_write, detect_full_de_settings, is_managed_config, remove_managed_config

log = logging.getLogger(__name__)

# Common keyboard layouts shown in the picker
KB_LAYOUTS: list[tuple[str, str]] = [
    ("us", "English (US)"),
    ("gb", "English (UK)"),
    ("de", "German (DE)"),
    ("fr", "French (FR)"),
    ("es", "Spanish (ES)"),
    ("it", "Italian (IT)"),
    ("pt", "Portuguese (PT)"),
    ("br", "Portuguese (Brazil)"),
    ("nl", "Dutch (NL)"),
    ("pl", "Polish (PL)"),
    ("se", "Swedish (SE)"),
    ("no", "Norwegian (NO)"),
    ("dk", "Danish (DK)"),
    ("fi", "Finnish (FI)"),
    ("ch", "Swiss (CH)"),
    ("ca", "Canadian (CA)"),
    ("ru", "Russian (RU)"),
    ("jp", "Japanese (JP)"),
    ("kr", "Korean (KR)"),
]

DEFAULT_INPUT = {
    "sensitivity": 0.0,
    "accel_profile": "adaptive",  # "adaptive" | "flat"
    "natural_scroll": False,
    "left_handed": False,
    "repeat_rate": 25,
    "repeat_delay": 600,
    "kb_layout": "us",
    "touchpad_tap": True,
    "touchpad_natural_scroll": True,
    "touchpad_dwt": True,
}


_TOUCHPAD_KEYWORDS = ("touchpad", "trackpad", "synaptics", "elan", "bcm5974", "appletouch")


def _run_cmd(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
        if res.returncode == 0:
            return True, res.stdout
        return False, (res.stderr or res.stdout).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def has_touchpad() -> bool:
    """Detect whether this system has a touchpad/trackpad via /proc/bus/input/devices."""
    try:
        with open("/proc/bus/input/devices", "r", errors="replace") as f:
            txt = f.read().lower()
        return any(kw in txt for kw in _TOUCHPAD_KEYWORDS)
    except OSError:
        return False


def _strip_lua_comments(src: str) -> str:
    """Strip Lua line comments outside quoted strings so device names containing -- stay intact."""
    out_lines: list[str] = []
    for line in src.splitlines():
        in_quote = ""
        escaped = False
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if in_quote:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = ""
            else:
                if ch in ('"', "'"):
                    in_quote = ch
                elif ch == "-" and i + 1 < len(line) and line[i + 1] == "-":
                    cut = i
                    break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def _atomic_write(path: str, content: str) -> None:
    atomic_write(path, content)


def _clean_layout(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", str(raw or "us")).lower() or "us"


_HYPR_LUA_CACHE: bool | None = None


def _is_hyprland_lua() -> bool:
    """Detect Hyprland Lua config mode (hyprland.lua, or Hyprland 0.56+ live eval fallback)."""
    global _HYPR_LUA_CACHE
    hypr_dir = os.path.expanduser("~/.config/hypr")
    if os.path.isfile(os.path.join(hypr_dir, "hyprland.lua")):
        return True
    if os.path.isfile(os.path.join(hypr_dir, "hyprland.conf")):
        return False
    if _HYPR_LUA_CACHE is None:
        ok, out = _run_cmd(["hyprctl", "eval", "return 1"], timeout=2.0)
        _HYPR_LUA_CACHE = bool(ok and out.strip().lower() == "ok")
    return _HYPR_LUA_CACHE


def _is_proc_running(proc_name: str) -> bool:
    ok, _ = _run_cmd(["pgrep", "-u", str(os.getuid()), "-x", proc_name], timeout=1.5)
    return ok


def _has_active_token(content: str, token: str, comment_prefix: str) -> bool:
    is_kdl = comment_prefix == "//"
    for line in content.splitlines():
        s = line.strip()
        if not s or s.startswith(comment_prefix):
            continue
        if is_kdl and s.startswith("/-"):
            continue
        code = s.split(comment_prefix, 1)[0]
        if token in code:
            return True
    return False


def _detect_compositor() -> str:
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        return "hyprland"
    if os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
        return "sway"
    if os.environ.get("NIRI_SOCKET") and shutil.which("niri"):
        return "niri"
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    if detect_full_de_settings():
        return "managed_de"
    if os.environ.get("WAYLAND_DISPLAY"):
        if shutil.which("riverctl") and ("river" in desktop or _is_proc_running("river")):
            ok_r, _ = _run_cmd(["riverctl", "list-inputs"], timeout=2.0)
            if ok_r:
                return "river"
        if "wayfire" in desktop or os.environ.get("WAYFIRE_CONFIG_FILE") or _is_proc_running("wayfire"):
            return "wayfire"
        return "unsupported"
    if os.environ.get("DISPLAY"):
        if shutil.which("xinput") or shutil.which("xset"):
            return "x11"
        return "missing_x11_tools"
    return "unsupported"


# ── Hyprland Backend (Lua 0.56+ & Legacy .conf) ────────────────────────────────


def _hypr_get_opt(opt: str):
    ok, out = _run_cmd(["hyprctl", "getoption", opt, "-j"], timeout=3.0)
    if not ok or not out.strip():
        return None
    try:
        data = json.loads(out)
        for key in ("float", "int", "bool", "str"):
            if key in data:
                return data[key]
    except json.JSONDecodeError:
        pass
    return None


def _read_hyprland_input() -> dict:
    cfg = dict(DEFAULT_INPUT)
    sens = _hypr_get_opt("input:sensitivity")
    if isinstance(sens, (int, float)):
        cfg["sensitivity"] = max(-1.0, min(1.0, round(float(sens), 2)))

    accel = _hypr_get_opt("input:accel_profile")
    if isinstance(accel, str):
        cfg["accel_profile"] = "flat" if accel.strip().lower() == "flat" else "adaptive"

    for key, opt in (
        ("natural_scroll", "input:natural_scroll"),
        ("left_handed", "input:left_handed"),
        ("touchpad_tap", "input:touchpad:tap-to-click"),
        ("touchpad_natural_scroll", "input:touchpad:natural_scroll"),
        ("touchpad_dwt", "input:touchpad:disable_while_typing"),
    ):
        val = _hypr_get_opt(opt)
        if isinstance(val, bool):
            cfg[key] = val
        elif isinstance(val, int):
            cfg[key] = bool(val)

    rate = _hypr_get_opt("input:repeat_rate")
    if isinstance(rate, int) and 1 <= rate <= 200:
        cfg["repeat_rate"] = rate

    delay = _hypr_get_opt("input:repeat_delay")
    if isinstance(delay, int) and 100 <= delay <= 2000:
        cfg["repeat_delay"] = delay

    layout = _hypr_get_opt("input:kb_layout")
    if isinstance(layout, str) and layout and layout != "[[EMPTY]]":
        cfg["kb_layout"] = _clean_layout(layout.split(",")[0].strip())

    return cfg


def _parse_bool_token(val: str) -> bool | None:
    low = val.strip().lower()
    if low in ("true", "1", "yes", "on"):
        return True
    if low in ("false", "0", "no", "off"):
        return False
    return None


def _get_hypr_connected_mice() -> set[str] | None:
    """Return currently connected mouse names from `hyprctl devices -j`, or None if unavailable."""
    ok, out = _run_cmd(["hyprctl", "devices", "-j"], timeout=2.5)
    if not ok or not out.strip():
        return None
    try:
        data = json.loads(out)
        mice = data.get("mice")
        if isinstance(mice, list):
            return {str(m.get("name")).strip() for m in mice if isinstance(m, dict) and m.get("name")}
    except json.JSONDecodeError:
        pass
    return None


def _detect_hypr_device_overrides() -> list[dict]:
    """Find per device mouse blocks in input.lua / hyprland.lua / input.conf / hyprland.conf."""
    overrides: list[dict] = []
    seen: set[str] = set()
    connected_mice = _get_hypr_connected_mice()

    for fname in ("input.lua", "hyprland.lua"):
        lua_path = os.path.expanduser(f"~/.config/hypr/{fname}")
        if not os.path.isfile(lua_path):
            continue
        try:
            with open(lua_path, "r", errors="replace") as f:
                raw_src = f.read()
            src = _strip_lua_comments(raw_src)
            for m in re.finditer(r"hl\.device\s*\(\s*\{(.*?)\}\s*\)", src, re.DOTALL):
                body = m.group(1)
                nm = re.search(r'name\s*=\s*["\']([^"\']+)["\']', body)
                if not nm:
                    continue
                name = nm.group(1).strip()
                if not name or name in seen:
                    continue
                if connected_mice is not None and name == "epic-mouse-v1" and name not in connected_mice:
                    continue
                seen.add(name)
                sm = re.search(r"\bsensitivity\s*=\s*(-?\d+(?:\.\d+)?)", body)
                am = re.search(r'\baccel_profile\s*=\s*["\'](flat|adaptive)["\']', body, re.IGNORECASE)
                ns = re.search(r"\bnatural_scroll\s*=\s*(true|false|0|1)", body, re.IGNORECASE)
                lh = re.search(r"\bleft_handed\s*=\s*(true|false|0|1)", body, re.IGNORECASE)
                overrides.append({
                    "name": name,
                    "connected": (name in connected_mice) if connected_mice is not None else False,
                    "sensitivity": float(sm.group(1)) if sm else None,
                    "accel_profile": am.group(1).lower() if am else None,
                    "natural_scroll": _parse_bool_token(ns.group(1)) if ns else None,
                    "left_handed": _parse_bool_token(lh.group(1)) if lh else None,
                })
        except OSError:
            pass

    for fname in ("input.conf", "hyprland.conf"):
        conf_path = os.path.expanduser(f"~/.config/hypr/{fname}")
        if not os.path.isfile(conf_path):
            continue
        try:
            with open(conf_path, "r", errors="replace") as f:
                raw_src = f.read()
            src = "\n".join(ln.split("#", 1)[0] for ln in raw_src.splitlines())
            for m in re.finditer(r"device\s*\{(.*?)\}", src, re.DOTALL):
                body = m.group(1)
                nm = re.search(r"\bname\s*=\s*([^\n#]+)", body)
                if not nm:
                    continue
                name = nm.group(1).strip()
                if not name or name in seen:
                    continue
                if connected_mice is not None and name == "epic-mouse-v1" and name not in connected_mice:
                    continue
                seen.add(name)
                sm = re.search(r"\bsensitivity\s*=\s*(-?\d+(?:\.\d+)?)", body)
                am = re.search(r"\baccel_profile\s*=\s*(flat|adaptive)\b", body, re.IGNORECASE)
                ns = re.search(r"\bnatural_scroll\s*=\s*(true|false|yes|no|0|1)\b", body, re.IGNORECASE)
                lh = re.search(r"\bleft_handed\s*=\s*(true|false|yes|no|0|1)\b", body, re.IGNORECASE)
                overrides.append({
                    "name": name,
                    "connected": (name in connected_mice) if connected_mice is not None else False,
                    "sensitivity": float(sm.group(1)) if sm else None,
                    "accel_profile": am.group(1).lower() if am else None,
                    "natural_scroll": _parse_bool_token(ns.group(1)) if ns else None,
                    "left_handed": _parse_bool_token(lh.group(1)) if lh else None,
                })
        except OSError:
            pass

    return overrides


def _extract_existing_hypr_lua(path: str, exclude_dev: str) -> tuple[str, list[str]]:
    """Preserve saved global mouse lines and other hl.device blocks from a managed input.lua."""
    if not is_managed_config(path):
        return "", []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return "", []

    mouse_lines: list[str] = []
    in_input = False
    in_touchpad = False
    for ln in txt.splitlines():
        s = ln.strip()
        if re.match(r"^input\s*=\s*\{", s):
            in_input = True
            continue
        if in_input:
            if re.match(r"^touchpad\s*=\s*\{", s):
                in_touchpad = True
                continue
            if in_touchpad:
                if s.startswith("}"):
                    in_touchpad = False
                continue
            if s.startswith("}"):
                in_input = False
                continue
            if re.match(r"^(sensitivity|accel_profile|natural_scroll|left_handed)\s*=", s):
                mouse_lines.append("        " + s + ("" if s.endswith(",") else ","))

    devices: list[str] = []
    for m in re.finditer(r"hl\.device\s*\(\s*\{([^{}]*)\}\s*\)", txt, re.DOTALL):
        nm = re.search(r'\bname\s*=\s*["\']([^"\']+)["\']', m.group(1))
        if nm and nm.group(1).strip() != exclude_dev:
            devices.append(m.group(0).strip() + "\n")

    return ("\n".join(mouse_lines) + "\n") if mouse_lines else "", devices


def _extract_existing_hypr_conf(path: str, exclude_dev: str) -> tuple[str, list[str]]:
    """Preserve saved global mouse lines and other device blocks from a managed input.conf."""
    if not is_managed_config(path):
        return "", []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return "", []

    mouse_lines: list[str] = []
    in_input = False
    in_touchpad = False
    for ln in txt.splitlines():
        s = ln.strip()
        if re.match(r"^input\s*\{", s):
            in_input = True
            continue
        if in_input:
            if re.match(r"^touchpad\s*\{", s):
                in_touchpad = True
                continue
            if in_touchpad:
                if s.startswith("}"):
                    in_touchpad = False
                continue
            if s.startswith("}"):
                in_input = False
                continue
            if re.match(r"^(sensitivity|accel_profile|natural_scroll|left_handed)\s*=", s):
                mouse_lines.append("    " + s)

    devices: list[str] = []
    for m in re.finditer(r"device\s*\{([^{}]*)\}", txt, re.DOTALL):
        nm = re.search(r"^\s*name\s*=\s*(.+?)\s*$", m.group(1), re.MULTILINE)
        if nm and nm.group(1).strip() != exclude_dev:
            devices.append(m.group(0).strip() + "\n")

    return ("\n".join(mouse_lines) + "\n") if mouse_lines else "", devices


def _apply_hyprland(cfg: dict, save: bool) -> tuple[bool, str]:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    accel = "flat" if cfg["accel_profile"] == "flat" else "adaptive"
    nat = bool(cfg["natural_scroll"])
    left = bool(cfg["left_handed"])
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))
    tp_tap = bool(cfg["touchpad_tap"])
    tp_nat = bool(cfg["touchpad_natural_scroll"])
    tp_dwt = bool(cfg["touchpad_dwt"])
    target_device = str(cfg.get("target_device") or "").strip()
    safe_dev = re.sub(r'[\\"\n\r;\[\]]', "", target_device)

    # When targeting a specific mouse override, leave global mouse settings untouched
    lua_mouse_lines = ""
    if not safe_dev:
        lua_mouse_lines = (
            f"        sensitivity = {sens:.2f},\n"
            f'        accel_profile = "{accel}",\n'
            f"        natural_scroll = {'true' if nat else 'false'},\n"
            f"        left_handed = {'true' if left else 'false'},\n"
        )
    lua_table = (
        "hl.config({\n"
        "    input = {\n"
        + lua_mouse_lines
        + f"        repeat_rate = {rate},\n"
        f"        repeat_delay = {delay},\n"
        f'        kb_layout = "{layout}",\n'
        "        touchpad = {\n"
        f"            tap_to_click = {'true' if tp_tap else 'false'},\n"
        f"            natural_scroll = {'true' if tp_nat else 'false'},\n"
        f"            disable_while_typing = {'true' if tp_dwt else 'false'},\n"
        "        },\n"
        "    },\n"
        "})\n"
    )
    lua_device_block = ""
    if safe_dev:
        lua_device_block = (
            "hl.device({\n"
            f'    name = "{safe_dev}",\n'
            f"    sensitivity = {sens:.2f},\n"
            f'    accel_profile = "{accel}",\n'
            f"    natural_scroll = {'true' if nat else 'false'},\n"
            f"    left_handed = {'true' if left else 'false'},\n"
            "})\n"
        )

    # Hyprland 0.56+ Lua eval wraps one expression, so run hl.config and hl.device separately
    ok, out = _run_cmd(["hyprctl", "eval", lua_table], timeout=4.0)
    is_lua_live = ok and out.strip().lower() == "ok"
    if is_lua_live and lua_device_block:
        ok_d, out_d = _run_cmd(["hyprctl", "eval", lua_device_block], timeout=4.0)
        if not ok_d or out_d.strip().lower() != "ok":
            return False, out_d or "Failed to apply per-device mouse settings"
    if not is_lua_live:
        batch_parts = []
        if not safe_dev:
            batch_parts.extend([
                f"keyword input:sensitivity {sens:.2f}",
                f"keyword input:accel_profile {accel}",
                f"keyword input:natural_scroll {'true' if nat else 'false'}",
                f"keyword input:left_handed {'true' if left else 'false'}",
            ])
        batch_parts.extend([
            f"keyword input:repeat_rate {rate}",
            f"keyword input:repeat_delay {delay}",
            f"keyword input:kb_layout {layout}",
            f"keyword input:touchpad:tap-to-click {'true' if tp_tap else 'false'}",
            f"keyword input:touchpad:natural_scroll {'true' if tp_nat else 'false'}",
            f"keyword input:touchpad:disable_while_typing {'true' if tp_dwt else 'false'}",
        ])
        if safe_dev:
            batch_parts.extend([
                f"keyword device[{safe_dev}]:sensitivity {sens:.2f}",
                f"keyword device[{safe_dev}]:accel_profile {accel}",
                f"keyword device[{safe_dev}]:natural_scroll {'true' if nat else 'false'}",
                f"keyword device[{safe_dev}]:left_handed {'true' if left else 'false'}",
            ])
        ok2, out2 = _run_cmd(["hyprctl", "--batch", "; ".join(batch_parts)], timeout=4.0)
        if not ok2 or "unknown request" in out2.lower():
            return False, out2 or out or "Failed to apply Hyprland input settings"

    if save:
        try:
            hypr_dir = os.path.expanduser("~/.config/hypr")
            if _is_hyprland_lua():
                out_file = os.path.join(hypr_dir, "input.lua")
                prev_mouse, prev_devs = _extract_existing_hypr_lua(out_file, safe_dev)
                saved_mouse = prev_mouse if safe_dev else lua_mouse_lines
                saved_lua_table = (
                    "hl.config({\n"
                    "    input = {\n"
                    + saved_mouse
                    + f"        repeat_rate = {rate},\n"
                    f"        repeat_delay = {delay},\n"
                    f'        kb_layout = "{layout}",\n'
                    "        touchpad = {\n"
                    f"            tap_to_click = {'true' if tp_tap else 'false'},\n"
                    f"            natural_scroll = {'true' if tp_nat else 'false'},\n"
                    f"            disable_while_typing = {'true' if tp_dwt else 'false'},\n"
                    "        },\n"
                    "    },\n"
                    "})\n"
                )
                all_dev_blocks = list(prev_devs)
                if lua_device_block:
                    all_dev_blocks.append(lua_device_block)
                dev_tail = ("\n" + "\n".join(b.rstrip() for b in all_dev_blocks) + "\n") if all_dev_blocks else ""
                _atomic_write(
                    out_file,
                    "-- Managed by arch-gtk\n" + saved_lua_table + dev_tail,
                )
                main_lua = os.path.join(hypr_dir, "hyprland.lua")
                if os.path.isfile(main_lua):
                    with open(main_lua, "r", errors="replace") as f:
                        src = f.read()
                    already_linked = any(
                        _has_active_token(src, tok, "--")
                        for tok in ("input.lua", 'require("input")', "require('input')")
                    )
                    non_empty = [ln.strip() for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("--")]
                    ends_with_return = bool(non_empty and re.match(r"^return\b", non_empty[-1]))
                    if not already_linked and not ends_with_return:
                        _atomic_write(
                            main_lua,
                            src.rstrip() + '\n\n-- Input settings managed by arch-gtk\npcall(dofile, os.getenv("HOME") .. "/.config/hypr/input.lua")\n',
                        )
            else:
                out_file = os.path.join(hypr_dir, "input.conf")
                prev_mouse, prev_devs = _extract_existing_hypr_conf(out_file, safe_dev)
                all_dev_blocks = list(prev_devs)
                if safe_dev:
                    all_dev_blocks.append(
                        "device {\n"
                        f"    name = {safe_dev}\n"
                        f"    sensitivity = {sens:.2f}\n"
                        f"    accel_profile = {accel}\n"
                        f"    natural_scroll = {'true' if nat else 'false'}\n"
                        f"    left_handed = {'true' if left else 'false'}\n"
                        "}\n"
                    )
                conf_mouse_lines = ""
                if not safe_dev:
                    conf_mouse_lines = (
                        f"    sensitivity = {sens:.2f}\n"
                        f"    accel_profile = {accel}\n"
                        f"    natural_scroll = {'true' if nat else 'false'}\n"
                        f"    left_handed = {'true' if left else 'false'}\n"
                    )
                else:
                    conf_mouse_lines = prev_mouse
                dev_tail = ("\n" + "\n".join(b.rstrip() for b in all_dev_blocks) + "\n") if all_dev_blocks else ""
                conf_txt = (
                    "# Managed by arch-gtk\n"
                    "input {\n"
                    + conf_mouse_lines
                    + f"    repeat_rate = {rate}\n"
                    f"    repeat_delay = {delay}\n"
                    f"    kb_layout = {layout}\n"
                    "    touchpad {\n"
                    f"        tap-to-click = {'true' if tp_tap else 'false'}\n"
                    f"        natural_scroll = {'true' if tp_nat else 'false'}\n"
                    f"        disable_while_typing = {'true' if tp_dwt else 'false'}\n"
                    "    }\n"
                    "}\n"
                    + dev_tail
                )
                _atomic_write(out_file, conf_txt)
                main_conf = os.path.join(hypr_dir, "hyprland.conf")
                if os.path.isfile(main_conf):
                    with open(main_conf, "r", errors="replace") as f:
                        src = f.read()
                    if not _has_active_token(src, "input.conf", "#"):
                        _atomic_write(
                            main_conf,
                            src.rstrip() + "\n\n# Input settings managed by arch-gtk\nsource = ~/.config/hypr/input.conf\n",
                        )
        except OSError as e:
            return True, f"Applied live, but could not save config: {e}"
    else:
        hypr_dir = os.path.expanduser("~/.config/hypr")
        if _is_hyprland_lua():
            remove_managed_config(
                os.path.join(hypr_dir, "input.lua"),
                "Managed by arch-gtk",
                main_conf=os.path.join(hypr_dir, "hyprland.lua"),
                include_tokens=("input.lua",),
            )
        else:
            remove_managed_config(
                os.path.join(hypr_dir, "input.conf"),
                "Managed by arch-gtk",
                main_conf=os.path.join(hypr_dir, "hyprland.conf"),
                include_tokens=("input.conf",),
            )

    return True, "Applied and saved to Hyprland config" if save else "Applied to Hyprland"


# ── Sway Backend (swaymsg -t get_inputs + swaymsg + optional input.conf) ───────


def _parse_sway_inputs(devices: list[dict]) -> dict:
    cfg = dict(DEFAULT_INPUT)
    got_mouse = False
    got_tp = False
    got_kb = False

    for dev in devices:
        if not isinstance(dev, dict):
            continue
        dtype = dev.get("type", "")
        lib = dev.get("libinput") or {}
        if dtype == "pointer" and not got_mouse:
            found_prop = False
            if isinstance(lib.get("accel_speed"), (int, float)):
                found_prop = True
                cfg["sensitivity"] = max(-1.0, min(1.0, round(float(lib["accel_speed"]), 2)))
            if lib.get("accel_profile") in ("flat", "adaptive"):
                found_prop = True
                cfg["accel_profile"] = lib["accel_profile"]
            if lib.get("natural_scroll") in ("enabled", "disabled"):
                found_prop = True
                cfg["natural_scroll"] = lib["natural_scroll"] == "enabled"
            if lib.get("left_handed") in ("enabled", "disabled"):
                found_prop = True
                cfg["left_handed"] = lib["left_handed"] == "enabled"
            if found_prop:
                got_mouse = True
        elif dtype == "touchpad" and not got_tp:
            found_tp = False
            if lib.get("tap") in ("enabled", "disabled"):
                found_tp = True
                cfg["touchpad_tap"] = lib["tap"] == "enabled"
            if lib.get("natural_scroll") in ("enabled", "disabled"):
                found_tp = True
                cfg["touchpad_natural_scroll"] = lib["natural_scroll"] == "enabled"
            if lib.get("dwt") in ("enabled", "disabled"):
                found_tp = True
                cfg["touchpad_dwt"] = lib["dwt"] == "enabled"
            if found_tp:
                got_tp = True
        elif dtype == "keyboard" and not got_kb:
            if isinstance(dev.get("repeat_rate"), int) and 10 <= dev["repeat_rate"] <= 100:
                cfg["repeat_rate"] = dev["repeat_rate"]
            if isinstance(dev.get("repeat_delay"), int) and 150 <= dev["repeat_delay"] <= 1000:
                cfg["repeat_delay"] = dev["repeat_delay"]
            active_lay = str(dev.get("xkb_active_layout_name") or "").lower()
            if active_lay:
                matched_code = None
                for code, label in KB_LAYOUTS:
                    if label.lower() == active_lay:
                        matched_code = code
                        break
                if matched_code is None:
                    # Match region variants like "English (UK, extended)" before generic language prefix
                    for code, label in KB_LAYOUTS:
                        prefix = label.rstrip(")").lower()
                        if active_lay.startswith(prefix) and (
                            len(active_lay) == len(prefix)
                            or active_lay[len(prefix)] in (")", ",", " ")
                        ):
                            matched_code = code
                            break
                if matched_code is None:
                    for code, label in KB_LAYOUTS:
                        if label.split("(")[0].strip().lower() in active_lay:
                            matched_code = code
                            break
                if matched_code:
                    cfg["kb_layout"] = matched_code
            got_kb = True
    return cfg


def _read_sway_input() -> dict:
    cfg = dict(DEFAULT_INPUT)
    ok, out = _run_cmd(["swaymsg", "-t", "get_inputs"], timeout=3.0)
    if ok and out.strip():
        try:
            cfg = _parse_sway_inputs(json.loads(out))
        except json.JSONDecodeError:
            pass

    # Prefer explicit xkb_layout from Sway config so non-US layouts are never clobbered
    for fname in ("input.conf", "config"):
        path = os.path.expanduser(f"~/.config/sway/{fname}")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", errors="replace") as f:
                for line in f:
                    s = line.strip()
                    if s.startswith("#"):
                        continue
                    code = s.split("#", 1)[0]
                    m = re.search(r'\bxkb_layout\s+"?([^"\s,#;]+)', code)
                    if m:
                        cfg["kb_layout"] = _clean_layout(m.group(1))
                        return cfg
        except OSError:
            pass
    return cfg


def _apply_sway(cfg: dict, save: bool) -> tuple[bool, str]:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    accel = "flat" if cfg["accel_profile"] == "flat" else "adaptive"
    nat = "enabled" if cfg["natural_scroll"] else "disabled"
    left = "enabled" if cfg["left_handed"] else "disabled"
    tp_tap = "enabled" if cfg["touchpad_tap"] else "disabled"
    tp_nat = "enabled" if cfg["touchpad_natural_scroll"] else "disabled"
    tp_dwt = "enabled" if cfg["touchpad_dwt"] else "disabled"
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))

    # Use `--` so negative sensitivity values (e.g. -0.50) are never parsed as swaymsg CLI flags
    cmds = [
        ["swaymsg", "--", "input", "type:pointer", "pointer_accel", f"{sens:.2f}"],
        ["swaymsg", "--", "input", "type:pointer", "accel_profile", accel],
        ["swaymsg", "--", "input", "type:pointer", "natural_scroll", nat],
        ["swaymsg", "--", "input", "type:pointer", "left_handed", left],
        ["swaymsg", "--", "input", "type:touchpad", "tap", tp_tap],
        ["swaymsg", "--", "input", "type:touchpad", "natural_scroll", tp_nat],
        ["swaymsg", "--", "input", "type:touchpad", "dwt", tp_dwt],
        ["swaymsg", "--", "input", "type:keyboard", "repeat_rate", str(rate)],
        ["swaymsg", "--", "input", "type:keyboard", "repeat_delay", str(delay)],
        ["swaymsg", "--", "input", "type:keyboard", "xkb_layout", layout],
    ]
    ok_any = False
    last_err = ""
    for cmd in cmds:
        ok, err = _run_cmd(cmd, timeout=3.0)
        if ok:
            ok_any = True
        elif err:
            last_err = err
    if not ok_any:
        return False, last_err or "swaymsg failed"

    if save:
        try:
            sway_dir = os.path.expanduser("~/.config/sway")
            conf_txt = (
                "# Managed by arch-gtk\n"
                "input type:pointer {\n"
                f"    pointer_accel {sens:.2f}\n"
                f"    accel_profile {accel}\n"
                f"    natural_scroll {nat}\n"
                f"    left_handed {left}\n"
                "}\n"
                "input type:touchpad {\n"
                f"    tap {tp_tap}\n"
                f"    natural_scroll {tp_nat}\n"
                f"    dwt {tp_dwt}\n"
                "}\n"
                "input type:keyboard {\n"
                f"    repeat_rate {rate}\n"
                f"    repeat_delay {delay}\n"
                f"    xkb_layout {layout}\n"
                "}\n"
            )
            _atomic_write(os.path.join(sway_dir, "input.conf"), conf_txt)
            main_conf = os.path.join(sway_dir, "config")
            if os.path.isfile(main_conf):
                with open(main_conf, "r", errors="replace") as f:
                    src = f.read()
                if not _has_active_token(src, "input.conf", "#"):
                    _atomic_write(
                        main_conf,
                        src.rstrip() + "\n\n# Input settings managed by arch-gtk\ninclude ~/.config/sway/input.conf\n",
                    )
        except OSError as e:
            return True, f"Applied live, but could not save config: {e}"
    else:
        sway_dir = os.path.expanduser("~/.config/sway")
        remove_managed_config(
            os.path.join(sway_dir, "input.conf"),
            "Managed by arch-gtk",
            main_conf=os.path.join(sway_dir, "config"),
            include_tokens=("input.conf",),
        )

    return True, "Applied and saved to Sway config" if save else "Applied to Sway session"


# ── Niri Backend (~/.config/niri/input.kdl, auto-reloaded live by Niri) ────────


def build_niri_input_kdl(cfg: dict) -> str:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    accel = "flat" if cfg["accel_profile"] == "flat" else "adaptive"
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))

    mouse_lines = [f"        accel-speed {sens:.2f}", f'        accel-profile "{accel}"']
    if cfg.get("natural_scroll"):
        mouse_lines.append("        natural-scroll")
    if cfg.get("left_handed"):
        mouse_lines.append("        left-handed")

    tp_lines = []
    if cfg.get("touchpad_tap"):
        tp_lines.append("        tap")
    if cfg.get("touchpad_natural_scroll"):
        tp_lines.append("        natural-scroll")
    if cfg.get("touchpad_dwt"):
        tp_lines.append("        dwt")

    return (
        "// Managed by arch-gtk\n"
        "input {\n"
        "    mouse {\n"
        + "\n".join(mouse_lines) + "\n"
        "    }\n"
        "    touchpad {\n"
        + ("\n".join(tp_lines) + "\n" if tp_lines else "") +
        "    }\n"
        "    keyboard {\n"
        "        xkb {\n"
        f'            layout "{layout}"\n'
        "        }\n"
        f"        repeat-delay {delay}\n"
        f"        repeat-rate {rate}\n"
        "    }\n"
        "}\n"
    )


def _strip_kdl_comments(txt: str) -> str:
    """Strip /* ... */ block comments, // line comments, and /- slashdash nodes/blocks."""
    cleaned = re.sub(r"/\*.*?\*/", "", txt, flags=re.DOTALL)
    no_line_comments = "\n".join(ln.split("//", 1)[0] for ln in cleaned.splitlines())
    out_lines: list[str] = []
    skip_depth = 0
    for ln in no_line_comments.splitlines():
        s = ln.strip()
        if skip_depth > 0:
            skip_depth += ln.count("{") - ln.count("}")
            if skip_depth < 0:
                skip_depth = 0
            continue
        if s.startswith("/-"):
            delta = ln.count("{") - ln.count("}")
            if delta > 0:
                skip_depth = delta
            continue
        out_lines.append(ln)
    return "\n".join(out_lines)


def _extract_kdl_block(txt: str, block_name: str) -> str | None:
    """Return the uncommented body inside the first active `<block_name> { ... }` KDL block, or None."""
    cleaned = _strip_kdl_comments(txt)
    m = re.search(rf"(?m)^\s*{re.escape(block_name)}\s*\{{", cleaned)
    if not m:
        return None
    start = m.end()
    depth = 1
    i = start
    while i < len(cleaned) and depth > 0:
        if cleaned[i] == "{":
            depth += 1
        elif cleaned[i] == "}":
            depth -= 1
        i += 1
    return cleaned[start : i - 1] if depth == 0 else cleaned[start:]


def _parse_niri_kdl_text(txt: str) -> dict:
    cfg = dict(DEFAULT_INPUT)
    mouse_blk = _extract_kdl_block(txt, "mouse")
    tp_blk = _extract_kdl_block(txt, "touchpad")
    kb_blk = _extract_kdl_block(txt, "keyboard")

    if mouse_blk is not None:
        m_sens = re.search(r"(?m)^\s*accel-speed\s+(-?\d+(?:\.\d+)?)", mouse_blk)
        if m_sens:
            cfg["sensitivity"] = max(-1.0, min(1.0, round(float(m_sens.group(1)), 2)))
        m_prof = re.search(r'(?m)^\s*accel-profile\s+"(flat|adaptive)"', mouse_blk)
        if m_prof:
            cfg["accel_profile"] = m_prof.group(1)
        cfg["natural_scroll"] = bool(re.search(r"(?m)^\s*natural-scroll\b", mouse_blk))
        cfg["left_handed"] = bool(re.search(r"(?m)^\s*left-handed\b", mouse_blk))

    if tp_blk is not None:
        cfg["touchpad_tap"] = bool(re.search(r"(?m)^\s*tap\b", tp_blk))
        cfg["touchpad_natural_scroll"] = bool(re.search(r"(?m)^\s*natural-scroll\b", tp_blk))
        cfg["touchpad_dwt"] = bool(re.search(r"(?m)^\s*dwt\b", tp_blk))

    kb_src = kb_blk if kb_blk is not None else _strip_kdl_comments(txt)
    m_rate = re.search(r"(?m)^\s*repeat-rate\s+(\d+)", kb_src)
    if m_rate:
        cfg["repeat_rate"] = max(10, min(100, int(m_rate.group(1))))
    m_delay = re.search(r"(?m)^\s*repeat-delay\s+(\d+)", kb_src)
    if m_delay:
        cfg["repeat_delay"] = max(150, min(1000, int(m_delay.group(1))))
    m_lay = re.search(r'(?m)^\s*layout\s+"([^"]+)"', kb_src)
    if m_lay:
        cfg["kb_layout"] = _clean_layout(m_lay.group(1).split(",")[0])
    return cfg


def _read_niri_input() -> dict:
    main_kdl = os.path.expanduser("~/.config/niri/config.kdl")
    input_kdl = os.path.expanduser("~/.config/niri/input.kdl")
    input_linked = False
    if os.path.isfile(main_kdl):
        try:
            with open(main_kdl, "r", errors="replace") as f:
                input_linked = _has_active_token(f.read(), "input.kdl", "//")
        except OSError:
            pass
    order = (input_kdl, main_kdl) if input_linked else (main_kdl, input_kdl)
    for path in order:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", errors="replace") as f:
                txt = f.read()
            if path == input_kdl or _niri_has_input_block(txt):
                return _parse_niri_kdl_text(txt)
        except OSError:
            pass
    return dict(DEFAULT_INPUT)


def _niri_has_input_block(src: str) -> bool:
    """Detect an uncommented top-level `input {` block in Niri's config.kdl."""
    cleaned = _strip_kdl_comments(src)
    for line in cleaned.splitlines():
        stripped = line.strip()
        if re.match(r"^input\s*\{", stripped):
            return True
    return False


def _apply_niri(cfg: dict) -> tuple[bool, str]:
    try:
        niri_dir = os.path.expanduser("~/.config/niri")
        input_kdl = os.path.join(niri_dir, "input.kdl")
        main_kdl = os.path.join(niri_dir, "config.kdl")

        orig_input = None
        if os.path.isfile(input_kdl):
            with open(input_kdl, "r", errors="replace") as f:
                orig_input = f.read()

        _atomic_write(input_kdl, build_niri_input_kdl(cfg))

        if os.path.isfile(main_kdl):
            with open(main_kdl, "r", errors="replace") as f:
                orig_src = f.read()

            linked_now = False
            if not _has_active_token(orig_src, "input.kdl", "//"):
                if _niri_has_input_block(orig_src):
                    return (
                        True,
                        'Saved ~/.config/niri/input.kdl. Your config.kdl already has an input {} block; replace it with `include "input.kdl"` to apply live.',
                    )
                new_src = orig_src.rstrip() + '\n\n// Input settings managed by arch-gtk\ninclude "input.kdl"\n'
                _atomic_write(main_kdl, new_src)
                linked_now = True

            if shutil.which("niri"):
                ok_v, err_v = _run_cmd(["niri", "validate"], timeout=4.0)
                if not ok_v:
                    if linked_now:
                        _atomic_write(main_kdl, orig_src)
                    if orig_input is not None:
                        _atomic_write(input_kdl, orig_input)
                    elif os.path.exists(input_kdl):
                        os.remove(input_kdl)
                    return False, f"Niri config validation failed (reverted): {err_v}"

        return True, "Saved ~/.config/niri/input.kdl (Niri reloads automatically)"
    except OSError as e:
        return False, f"Failed to write Niri input config: {e}"


# ── X11 Backend (xinput libinput properties + xset + setxkbmap) ────────────────


def _parse_xinput_props(props_text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in props_text.splitlines():
        m = re.match(r"^\s*([^:(]+?)\s*\(\d+\):\s*(.+)$", line)
        if m:
            props[m.group(1).strip()] = m.group(2).strip()
    return props


def _read_x11_input() -> dict:
    cfg = dict(DEFAULT_INPUT)
    got_mouse = False
    got_tp = False
    for dev_id, is_tp in _xinput_pointer_ids():
        if got_mouse and got_tp:
            break
        ok_p, out_p = _run_cmd(["xinput", "list-props", dev_id], timeout=2.0)
        if not ok_p:
            continue
        props = _parse_xinput_props(out_p)
        if not is_tp and not got_mouse:
            found_prop = False
            if "libinput Accel Speed" in props:
                found_prop = True
                try:
                    cfg["sensitivity"] = max(-1.0, min(1.0, round(float(props["libinput Accel Speed"]), 2)))
                except ValueError:
                    pass
            if "libinput Accel Profile Enabled" in props:
                found_prop = True
                toks = [t.strip() for t in props["libinput Accel Profile Enabled"].split(",")]
                if len(toks) >= 2 and toks[1] == "1":
                    cfg["accel_profile"] = "flat"
                elif len(toks) >= 1 and toks[0] == "1":
                    cfg["accel_profile"] = "adaptive"
            if "libinput Natural Scrolling Enabled" in props:
                found_prop = True
                cfg["natural_scroll"] = props["libinput Natural Scrolling Enabled"].strip() == "1"
            if "libinput Left Handed Enabled" in props:
                found_prop = True
                cfg["left_handed"] = props["libinput Left Handed Enabled"].strip() == "1"
            if found_prop:
                got_mouse = True
        elif is_tp and not got_tp:
            found_tp = False
            if "libinput Tapping Enabled" in props:
                found_tp = True
                cfg["touchpad_tap"] = props["libinput Tapping Enabled"].strip() == "1"
            if "libinput Natural Scrolling Enabled" in props:
                found_tp = True
                cfg["touchpad_natural_scroll"] = props["libinput Natural Scrolling Enabled"].strip() == "1"
            if "libinput Disable While Typing Enabled" in props:
                found_tp = True
                cfg["touchpad_dwt"] = props["libinput Disable While Typing Enabled"].strip() == "1"
            if found_tp:
                got_tp = True

    ok_x, out_x = _run_cmd(["xset", "q"], timeout=2.0)
    if ok_x:
        m = re.search(r"auto repeat delay:\s*(\d+)\s+repeat rate:\s*(\d+)", out_x)
        if m:
            cfg["repeat_delay"] = max(150, min(1000, int(m.group(1))))
            cfg["repeat_rate"] = max(10, min(100, int(m.group(2))))

    if shutil.which("setxkbmap"):
        ok_k, out_k = _run_cmd(["setxkbmap", "-query"], timeout=2.0)
        if ok_k:
            m = re.search(r"layout:\s*(\S+)", out_k)
            if m:
                cfg["kb_layout"] = _clean_layout(m.group(1).split(",")[0])
    return cfg


def _xinput_pointer_ids() -> list[tuple[str, bool]]:
    """Return [(device_id, is_touchpad)] for X11 slave pointer devices."""
    if not shutil.which("xinput"):
        return []
    ok, out = _run_cmd(["xinput", "list", "--short"], timeout=3.0)
    if not ok:
        return []
    devices: list[tuple[str, bool]] = []
    for line in out.splitlines():
        if "slave  pointer" not in line or "XTEST" in line:
            continue
        m = re.search(r"id=(\d+)", line)
        if not m:
            continue
        dev_id = m.group(1)
        low = line.lower()
        is_tp = any(kw in low for kw in ("touchpad", "trackpad", "synaptics", "elan", "bcm5974", "appletouch"))
        devices.append((dev_id, is_tp))
    return devices


def _apply_x11(cfg: dict) -> tuple[bool, str]:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    is_flat = cfg["accel_profile"] == "flat"
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))

    any_ok = False
    last_err = ""

    def _run_track(cmd: list[str], timeout: float = 2.5) -> None:
        nonlocal any_ok, last_err
        ok, err = _run_cmd(cmd, timeout=timeout)
        if ok:
            any_ok = True
        elif err:
            last_err = err

    for dev_id, is_tp in _xinput_pointer_ids():
        ok_p, out_p = _run_cmd(["xinput", "list-props", dev_id], timeout=2.0)
        if not ok_p:
            continue
        props = _parse_xinput_props(out_p)
        if is_tp:
            if "libinput Tapping Enabled" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Tapping Enabled", "1" if cfg["touchpad_tap"] else "0"])
            if "libinput Natural Scrolling Enabled" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Natural Scrolling Enabled", "1" if cfg["touchpad_natural_scroll"] else "0"])
            if "libinput Disable While Typing Enabled" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Disable While Typing Enabled", "1" if cfg["touchpad_dwt"] else "0"])
        else:
            if "libinput Accel Speed" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Accel Speed", f"{sens:.2f}"])
            if "libinput Accel Profile Enabled" in props:
                n_vals = len([t for t in props["libinput Accel Profile Enabled"].split(",") if t.strip()])
                prof_args = (["0", "1", "0"] if is_flat else ["1", "0", "0"]) if n_vals >= 3 else (["0", "1"] if is_flat else ["1", "0"])
                _run_track(["xinput", "set-prop", dev_id, "libinput Accel Profile Enabled", *prof_args])
            if "libinput Natural Scrolling Enabled" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Natural Scrolling Enabled", "1" if cfg["natural_scroll"] else "0"])
            if "libinput Left Handed Enabled" in props:
                _run_track(["xinput", "set-prop", dev_id, "libinput Left Handed Enabled", "1" if cfg["left_handed"] else "0"])

    if shutil.which("xset"):
        _run_track(["xset", "r", "rate", str(delay), str(rate)], timeout=3.0)
    if shutil.which("setxkbmap"):
        _run_track(["setxkbmap", layout], timeout=3.0)
    if not any_ok:
        return False, last_err or "Could not apply X11 input settings"
    return True, "Applied mouse & keyboard settings on X11"


# ── River Backend (river-classic / River 0.3 riverctl live IPC) ────────────────


def _parse_river_list_inputs(out: str) -> tuple[list[str], list[str]]:
    """Parse `riverctl list-inputs` into (pointer_devices, touchpad_devices)."""
    pointers: list[str] = []
    touchpads: list[str] = []
    tp_keywords = ("touchpad", "trackpad", "synaptics", "elan", "bcm5974", "appletouch")
    for line in out.splitlines():
        s = line.strip()
        if not s:
            continue
        dev = s.split()[0]
        low = dev.lower()
        if low.startswith("touchpad-") or (low.startswith("pointer-") and any(kw in low for kw in tp_keywords)):
            if dev not in touchpads:
                touchpads.append(dev)
        elif low.startswith("pointer-"):
            if dev not in pointers:
                pointers.append(dev)
    return pointers, touchpads


def _parse_river_script(txt: str) -> dict:
    cfg = dict(DEFAULT_INPUT)
    for line in txt.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.search(r"pointer-accel\s+(-?\d+(?:\.\d+)?)", s)
        if m:
            cfg["sensitivity"] = max(-1.0, min(1.0, round(float(m.group(1)), 2)))
        m = re.search(r"accel-profile\s+(flat|adaptive)", s)
        if m:
            cfg["accel_profile"] = m.group(1)
        m = re.search(r"left-handed\s+(enabled|disabled)", s)
        if m:
            cfg["left_handed"] = m.group(1) == "enabled"
        m = re.search(r"\btap\s+(enabled|disabled)", s)
        if m:
            cfg["touchpad_tap"] = m.group(1) == "enabled"
        m = re.search(r"disable-while-typing\s+(enabled|disabled)", s)
        if m:
            cfg["touchpad_dwt"] = m.group(1) == "enabled"
        m = re.search(r"natural-scroll\s+(enabled|disabled)", s)
        if m:
            val = m.group(1) == "enabled"
            if any(kw in s.lower() for kw in _TOUCHPAD_KEYWORDS):
                cfg["touchpad_natural_scroll"] = val
            else:
                cfg["natural_scroll"] = val
        m = re.search(r"set-repeat\s+(\d+)\s+(\d+)", s)
        if m:
            cfg["repeat_rate"] = max(10, min(100, int(m.group(1))))
            cfg["repeat_delay"] = max(150, min(1000, int(m.group(2))))
        m = re.search(r'keyboard-layout\s+(?:-\S+\s+"[^"]*"\s+|-\S+\s+\S+\s+)*"?([a-zA-Z0-9_-]+)', s)
        if m:
            cfg["kb_layout"] = _clean_layout(m.group(1))
    return cfg


def _read_river_input() -> dict:
    for fname in ("input.sh", "init"):
        path = os.path.expanduser(f"~/.config/river/{fname}")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", errors="replace") as f:
                return _parse_river_script(f.read())
        except OSError:
            pass
    return dict(DEFAULT_INPUT)


def _apply_river(cfg: dict, save: bool) -> tuple[bool, str]:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    accel = "flat" if cfg["accel_profile"] == "flat" else "adaptive"
    nat = "enabled" if cfg["natural_scroll"] else "disabled"
    left = "enabled" if cfg["left_handed"] else "disabled"
    tp_tap = "enabled" if cfg["touchpad_tap"] else "disabled"
    tp_nat = "enabled" if cfg["touchpad_natural_scroll"] else "disabled"
    tp_dwt = "enabled" if cfg["touchpad_dwt"] else "disabled"
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))

    ok_l, out_l = _run_cmd(["riverctl", "list-inputs"], timeout=3.0)
    pointers, touchpads = _parse_river_list_inputs(out_l) if ok_l else ([], [])
    if not pointers:
        pointers = ["pointer-*"]

    cmds: list[list[str]] = []
    for dev in pointers:
        cmds.extend([
            ["riverctl", "input", dev, "pointer-accel", f"{sens:.2f}"],
            ["riverctl", "input", dev, "accel-profile", accel],
            ["riverctl", "input", dev, "natural-scroll", nat],
            ["riverctl", "input", dev, "left-handed", left],
        ])
    for dev in touchpads:
        cmds.extend([
            ["riverctl", "input", dev, "tap", tp_tap],
            ["riverctl", "input", dev, "natural-scroll", tp_nat],
            ["riverctl", "input", dev, "disable-while-typing", tp_dwt],
        ])
    cmds.append(["riverctl", "set-repeat", str(rate), str(delay)])
    cmds.append(["riverctl", "keyboard-layout", layout])

    ok_any = False
    last_err = ""
    for cmd in cmds:
        ok, err = _run_cmd(cmd, timeout=3.0)
        if ok:
            ok_any = True
        elif err:
            last_err = err
    if not ok_any:
        return False, last_err or "riverctl failed"

    if save:
        try:
            script_lines = ["#!/bin/sh", "# Managed by arch-gtk"]
            for dev in pointers:
                qdev = shlex.quote(dev)
                script_lines.extend([
                    f"riverctl input {qdev} pointer-accel {sens:.2f}",
                    f"riverctl input {qdev} accel-profile {accel}",
                    f"riverctl input {qdev} natural-scroll {nat}",
                    f"riverctl input {qdev} left-handed {left}",
                ])
            for dev in touchpads:
                qdev = shlex.quote(dev)
                script_lines.extend([
                    f"riverctl input {qdev} tap {tp_tap}",
                    f"riverctl input {qdev} natural-scroll {tp_nat}",
                    f"riverctl input {qdev} disable-while-typing {tp_dwt}",
                ])
            script_lines.append(f"riverctl set-repeat {rate} {delay}")
            script_lines.append(f"riverctl keyboard-layout {layout}")
            out_file = os.path.expanduser("~/.config/river/input.sh")
            _atomic_write(out_file, "\n".join(script_lines) + "\n")
            os.chmod(out_file, 0o755)
            return True, "Applied live and saved ~/.config/river/input.sh (call it from ~/.config/river/init to restore on boot)"
        except OSError as e:
            return True, f"Applied live, but could not save input.sh: {e}"
    else:
        remove_managed_config(os.path.expanduser("~/.config/river/input.sh"), "Managed by arch-gtk")

    return True, "Applied to River session"


# ── Wayfire Backend (~/.config/wayfire.ini [input], auto-reloaded live) ────────


def _wayfire_config_path() -> str:
    env_p = (os.environ.get("WAYFIRE_CONFIG_FILE") or "").strip()
    return os.path.expanduser(env_p) if env_p else os.path.expanduser("~/.config/wayfire.ini")


def _parse_wayfire_input(src: str) -> dict:
    cfg = dict(DEFAULT_INPUT)
    in_input = False
    for line in src.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            in_input = s[1:-1].strip().lower() == "input"
            continue
        if not in_input or "=" not in s:
            continue
        k, v = [p.strip() for p in s.split("=", 1)]
        v_clean = v.split("#", 1)[0].strip()
        kl = k.lower()
        vl = v_clean.lower()
        if kl == "mouse_cursor_speed":
            try:
                cfg["sensitivity"] = max(-1.0, min(1.0, round(float(v_clean), 2)))
            except ValueError:
                pass
        elif kl == "mouse_accel_profile":
            cfg["accel_profile"] = "flat" if vl == "flat" else "adaptive"
        elif kl == "natural_scroll":
            b = vl in ("true", "1", "yes", "on")
            cfg["natural_scroll"] = b
            cfg["touchpad_natural_scroll"] = b
        elif kl == "left_handed_mode":
            cfg["left_handed"] = vl in ("true", "1", "yes", "on")
        elif kl == "tap_to_click":
            cfg["touchpad_tap"] = vl in ("true", "1", "yes", "on")
        elif kl == "disable_touchpad_while_typing":
            cfg["touchpad_dwt"] = vl in ("true", "1", "yes", "on")
        elif kl == "kb_repeat_rate":
            try:
                cfg["repeat_rate"] = max(10, min(100, int(v_clean)))
            except ValueError:
                pass
        elif kl == "kb_repeat_delay":
            try:
                cfg["repeat_delay"] = max(150, min(1000, int(v_clean)))
            except ValueError:
                pass
        elif kl == "xkb_layout" and v_clean:
            cfg["kb_layout"] = _clean_layout(v_clean.split(",")[0])
    return cfg


def _patch_ini_section(src: str, section_name: str, updates: dict[str, str]) -> str:
    """Update keys inside `[section_name]` while preserving all comments and unrelated sections."""
    lines = src.splitlines()
    out: list[str] = []
    remaining = {k.lower(): (k, v) for k, v in updates.items()}
    seen_keys: set[str] = set()
    found_section = False
    in_section = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and remaining:
                for orig_k, v in remaining.values():
                    out.append(f"{orig_k} = {v}")
                remaining.clear()
            sec = stripped[1:-1].strip().lower()
            in_section = sec == section_name.lower()
            if in_section:
                found_section = True
            out.append(line)
            continue

        if in_section and stripped and not stripped.startswith(("#", ";")) and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            kl = key.lower()
            if kl in remaining:
                orig_k, val = remaining.pop(kl)
                seen_keys.add(kl)
                out.append(f"{orig_k} = {val}")
                continue
            if kl in seen_keys:
                # Drop duplicate overriding keys inside [input]
                continue

        out.append(line)

    if in_section and remaining:
        for orig_k, v in remaining.values():
            out.append(f"{orig_k} = {v}")
        remaining.clear()

    if not found_section:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{section_name}]")
        for k, v in updates.items():
            out.append(f"{k} = {v}")

    return "\n".join(out) + "\n"


def _read_wayfire_input() -> dict:
    path = _wayfire_config_path()
    if os.path.isfile(path):
        try:
            with open(path, "r", errors="replace") as f:
                return _parse_wayfire_input(f.read())
        except OSError:
            pass
    return dict(DEFAULT_INPUT)


def _apply_wayfire(cfg: dict) -> tuple[bool, str]:
    sens = max(-1.0, min(1.0, round(float(cfg["sensitivity"]), 2)))
    accel = "flat" if cfg["accel_profile"] == "flat" else "adaptive"
    nat = bool(cfg["natural_scroll"])
    left = bool(cfg["left_handed"])
    tp_tap = bool(cfg["touchpad_tap"])
    tp_dwt = bool(cfg["touchpad_dwt"])
    rate = max(10, min(100, int(cfg["repeat_rate"])))
    delay = max(150, min(1000, int(cfg["repeat_delay"])))
    layout = _clean_layout(cfg.get("kb_layout", "us"))

    updates = {
        "mouse_cursor_speed": f"{sens:.2f}",
        "mouse_accel_profile": accel,
        "natural_scroll": "true" if nat else "false",
        "left_handed_mode": "true" if left else "false",
        "tap_to_click": "true" if tp_tap else "false",
        "disable_touchpad_while_typing": "true" if tp_dwt else "false",
        "kb_repeat_rate": str(rate),
        "kb_repeat_delay": str(delay),
        "xkb_layout": layout,
    }
    path = _wayfire_config_path()
    try:
        src = ""
        if os.path.isfile(path):
            with open(path, "r", errors="replace") as f:
                src = f.read()
        patched = _patch_ini_section(src, "input", updates)
        _atomic_write(path, patched)
        return True, f"Updated [input] in {path.replace(os.path.expanduser('~'), '~')} (Wayfire reloads automatically)"
    except OSError as e:
        return False, f"Failed to update wayfire.ini: {e}"


# ── Unified Public API ─────────────────────────────────────────────────────────


def get_input_state() -> dict:
    comp = _detect_compositor()
    tp = has_touchpad()

    if comp == "hyprland":
        cfg = _read_hyprland_input()
        is_lua = _is_hyprland_lua()
        save_path = "~/.config/hypr/input.lua" if is_lua else "~/.config/hypr/input.conf"
        save_exists = is_managed_config(os.path.expanduser(save_path))
        overrides = _detect_hypr_device_overrides()
        note = ""
        if overrides:
            names = ", ".join(o["name"] for o in overrides)
            note = (
                f"Per-device mouse override detected in your Hyprland config ({names}). "
                "Pick it under Mouse Target below to adjust its speed directly."
            )
        return {
            "available": True,
            "backend": "hyprland",
            "backend_label": "Hyprland (Lua)" if is_lua else "Hyprland",
            "can_save": True,
            "save_label": f"Save to {save_path}",
            "save_exists": save_exists,
            "has_touchpad": tp,
            "device_overrides": overrides,
            "settings": cfg,
            "note": note,
        }
    if comp == "managed_de":
        de_label = detect_full_de_settings() or "Your Desktop Settings"
        return {
            "available": False,
            "backend": "managed_de",
            "backend_label": de_label,
            "can_save": False,
            "save_label": "",
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": dict(DEFAULT_INPUT),
            "note": (
                f"Mouse, touchpad, and keyboard settings are managed natively by {de_label}. "
                "arch-gtk focuses on Wayland window managers (Hyprland, Sway, Niri, River, Wayfire) — "
                "all other tabs like Dashboard, System Info, Arch Updates, Services, Network, Audio, and Storage work normally."
            ),
        }
    if comp == "sway":
        sway_save = os.path.expanduser("~/.config/sway/input.conf")
        return {
            "available": True,
            "backend": "sway",
            "backend_label": "Sway (swaymsg)",
            "can_save": True,
            "save_label": "Save to ~/.config/sway/input.conf",
            "save_exists": is_managed_config(sway_save),
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": _read_sway_input(),
            "note": "",
        }
    if comp == "niri":
        return {
            "available": True,
            "backend": "niri",
            "backend_label": "Niri (input.kdl)",
            "can_save": False,
            "save_label": "",
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": _read_niri_input(),
            "note": "Writes ~/.config/niri/input.kdl and reloads live automatically.",
        }
    if comp == "river":
        river_save = os.path.expanduser("~/.config/river/input.sh")
        return {
            "available": True,
            "backend": "river",
            "backend_label": "River (riverctl)",
            "can_save": True,
            "save_label": "Save to ~/.config/river/input.sh",
            "save_exists": is_managed_config(river_save),
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": _read_river_input(),
            "note": "",
        }
    if comp == "wayfire":
        wf_path = _wayfire_config_path().replace(os.path.expanduser("~"), "~")
        return {
            "available": True,
            "backend": "wayfire",
            "backend_label": "Wayfire (wayfire.ini)",
            "can_save": False,
            "save_label": "",
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": _read_wayfire_input(),
            "note": f"Updates the [input] section of {wf_path} (preserving comments) and reloads live automatically.",
        }
    if comp == "x11":
        missing_tools = [
            pkg for cmd, pkg in (("xinput", "xorg-xinput"), ("xset", "xorg-xset"), ("setxkbmap", "xorg-setxkbmap"))
            if not shutil.which(cmd)
        ]
        x11_note = "Applies live to your current X11 session via xinput, xset, and setxkbmap."
        if missing_tools:
            x11_note += f" Optional missing tool(s): {', '.join(missing_tools)}."
        return {
            "available": True,
            "backend": "x11",
            "backend_label": "X11 (xinput / xset)",
            "can_save": False,
            "save_label": "",
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": _read_x11_input(),
            "note": x11_note,
        }

    if comp == "missing_x11_tools":
        return {
            "available": False,
            "backend": "missing_x11_tools",
            "backend_label": "X11 Tools Missing",
            "can_save": False,
            "save_label": "",
            "has_touchpad": tp,
            "device_overrides": [],
            "settings": dict(DEFAULT_INPUT),
            "note": "Install X11 input tools (xorg-xinput, xorg-xset, xorg-setxkbmap) to configure mouse and keyboard settings on X11.",
        }

    return {
        "available": False,
        "backend": "unsupported",
        "backend_label": "Unsupported Session",
        "can_save": False,
        "save_label": "",
        "has_touchpad": tp,
        "device_overrides": [],
        "settings": dict(DEFAULT_INPUT),
        "note": "Live input configuration supports Hyprland, Sway, Niri, River, Wayfire, and X11.",
    }


def apply_input_settings(backend: str, cfg: dict, save: bool = False) -> tuple[bool, str]:
    if backend == "hyprland":
        return _apply_hyprland(cfg, save=save)
    if backend == "sway":
        return _apply_sway(cfg, save=save)
    if backend == "niri":
        return _apply_niri(cfg)
    if backend == "river":
        return _apply_river(cfg, save=save)
    if backend == "wayfire":
        return _apply_wayfire(cfg)
    if backend == "x11":
        return _apply_x11(cfg)
    return False, "Input settings cannot be applied on this session"
