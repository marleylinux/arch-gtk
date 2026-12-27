"""Multi-compositor display configuration backend and laptop backlight control for arch-gtk."""
import copy
import json
import logging
import os
import re
import shutil
import subprocess
import time
from typing import Any

from gi.repository import Gdk, Gio, GLib

from constants import atomic_write, detect_full_de_settings, is_managed_config, remove_managed_config

log = logging.getLogger(__name__)

ORIENTATION_LABELS = [
    (0, "Landscape (0°)"),
    (1, "Portrait Left (90°)"),
    (2, "Landscape Flipped (180°)"),
    (3, "Portrait Right (270°)"),
]

STANDARD_SCALES = [0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]

_STR_TO_TRANSFORM = {
    "normal": 0,
    "0": 0,
    "90": 1,
    "left": 1,
    "180": 2,
    "inverted": 2,
    "270": 3,
    "right": 3,
    "flipped": 0,
    "flipped-90": 1,
    "flipped90": 1,
    "flipped-180": 2,
    "flipped180": 2,
    "flipped-270": 3,
    "flipped270": 3,
}
_TRANSFORM_TO_WLR_STR = {0: "normal", 1: "90", 2: "180", 3: "270"}


def _run_cmd(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if res.returncode == 0:
            return True, res.stdout
        return False, (res.stderr or res.stdout).strip()
    except FileNotFoundError:
        return False, f"{args[0]} not found"
    except subprocess.TimeoutExpired:
        return False, f"{args[0]} timed out"
    except Exception as e:
        return False, str(e)


def _dedupe_sort_modes(modes: list[dict]) -> list[dict]:
    """Deduplicate modes by (width, height, rounded Hz) and sort largest/fastest first."""
    seen: dict[tuple[int, int, int], dict] = {}
    for m in modes:
        w = int(m.get("width", 0))
        h = int(m.get("height", 0))
        hz = float(m.get("refresh_hz", 60.0))
        if w <= 0 or h <= 0 or hz <= 0:
            continue
        key = (w, h, round(hz * 100))
        existing = seen.get(key)
        if existing is None or (m.get("preferred") and not existing.get("preferred")):
            seen[key] = {
                "id": str(m.get("id") or f"{w}x{h}@{hz:.2f}"),
                "width": w,
                "height": h,
                "refresh_hz": hz,
                "preferred": bool(m.get("preferred", False)),
            }
    return sorted(seen.values(), key=lambda x: (-x["width"] * x["height"], -x["width"], -x["refresh_hz"]))


def logical_size(mon: dict) -> tuple[int, int]:
    """Return effective logical width/height accounting for scale and 90/270 rotation."""
    w = max(1, int(mon.get("width", 1920)))
    h = max(1, int(mon.get("height", 1080)))
    scale = max(0.5, float(mon.get("scale", 1.0)))
    if int(mon.get("transform", 0)) % 2 == 1:
        w, h = h, w
    return max(1, round(w / scale)), max(1, round(h / scale))


def _resolve_exact_hz(mon: dict) -> float:
    """Match the exact mode refresh_hz (millihertz precision) for strict compositors like Niri/Sway/wlr-randr."""
    w = int(mon.get("width", 0))
    h = int(mon.get("height", 0))
    hz = float(mon.get("refresh_hz", 60.0))
    same_res = [
        float(m["refresh_hz"])
        for m in (mon.get("modes") or [])
        if int(m.get("width", 0)) == w and int(m.get("height", 0)) == h
    ]
    if same_res:
        nearest = min(same_res, key=lambda r: abs(r - hz))
        if abs(nearest - hz) <= 0.05:
            return nearest
    return hz


# ── Hyprland Backend (0.56/0.57+ Lua eval + legacy hyprlang fallback) ──────────

def _parse_hyprland_monitors(raw_list: list[dict]) -> list[dict]:
    monitors: list[dict] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        make = str(item.get("make") or "").strip()
        model = str(item.get("model") or "").strip()
        desc = " ".join(x for x in (make, model) if x) or str(item.get("description") or name)

        modes: list[dict] = []
        for idx, mstr in enumerate(item.get("availableModes") or []):
            m = re.match(r"^\s*(\d+)x(\d+)@([\d.]+)", str(mstr))
            if m:
                w, h, hz = int(m.group(1)), int(m.group(2)), float(m.group(3))
                modes.append({
                    "id": f"{w}x{h}@{hz:.2f}",
                    "width": w,
                    "height": h,
                    "refresh_hz": hz,
                    "preferred": idx == 0,
                })

        cur_w = int(item.get("width", 0))
        cur_h = int(item.get("height", 0))
        cur_hz = float(item.get("refreshRate", 60.0))
        if cur_w > 0 and cur_h > 0:
            modes.append({
                "id": f"{cur_w}x{cur_h}@{cur_hz:.2f}",
                "width": cur_w,
                "height": cur_h,
                "refresh_hz": cur_hz,
                "preferred": False,
            })

        mirror_of = str(item.get("mirrorOf") or "")
        if mirror_of.lower() == "none":
            mirror_of = ""

        hw_details = item.get("hardwareDetails")
        if isinstance(hw_details, dict) and "vrrCapable" in hw_details:
            supports_vrr = bool(hw_details["vrrCapable"])
        else:
            supports_vrr = True

        monitors.append({
            "name": name,
            "description": desc,
            "enabled": not bool(item.get("disabled", False)),
            "primary": bool(item.get("focused", False)),
            "x": int(item.get("x", 0)),
            "y": int(item.get("y", 0)),
            "width": cur_w or (modes[0]["width"] if modes else 1920),
            "height": cur_h or (modes[0]["height"] if modes else 1080),
            "refresh_hz": cur_hz or (modes[0]["refresh_hz"] if modes else 60.0),
            "scale": round(float(item.get("scale", 1.0)), 2),
            "transform": int(item.get("transform", 0)) % 4,
            "vrr": bool(item.get("vrr", False)),
            "supports_vrr": supports_vrr,
            "modes": _dedupe_sort_modes(modes),
            "mirror_of": mirror_of,
        })
    return monitors


def _lua_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _write_file_atomic(path: str, content: str) -> None:
    atomic_write(path, content)


def _validate_monitors(monitors: list[dict]) -> tuple[bool, str]:
    """Never allow applying or saving a layout with zero active monitors or invalid modes."""
    enabled = [m for m in monitors if m.get("enabled", True)]
    if not enabled:
        return False, "At least one display must remain enabled."
    for m in enabled:
        if int(m.get("width", 0)) <= 0 or int(m.get("height", 0)) <= 0:
            modes = m.get("modes") or []
            if modes:
                m["width"] = modes[0]["width"]
                m["height"] = modes[0]["height"]
                m["refresh_hz"] = modes[0]["refresh_hz"]
            else:
                return False, f"Invalid resolution on {m.get('name', 'display')}."
    return True, ""


def reflow_contiguous_positions(monitors: list[dict]) -> None:
    """Keep 1D multi-monitor enabled layouts contiguous (no gaps/overlaps) when sizes or scales change."""
    enabled = [m for m in monitors if m.get("enabled", True) and not m.get("mirror_of")]
    if len(enabled) <= 1:
        return
    xs = [m["x"] for m in enabled]
    ys = [m["y"] for m in enabled]
    # Preserve custom 2D layouts on 3+ monitors instead of flattening them onto one axis
    if len(enabled) > 2 and len(set(ys)) > 1 and len(set(xs)) > 1:
        return
    horizontal = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    if horizontal:
        ordered = sorted(enabled, key=lambda m: (m["x"], m["y"]))
        cur_x = 0
        for m in ordered:
            m["x"] = cur_x
            m["y"] = 0
            cur_x += logical_size(m)[0]
    else:
        ordered = sorted(enabled, key=lambda m: (m["y"], m["x"]))
        cur_y = 0
        for m in ordered:
            m["x"] = 0
            m["y"] = cur_y
            cur_y += logical_size(m)[1]


def _ensure_include_line(main_conf: str, check_tokens: tuple[str, ...], append_block: str) -> bool:
    """Append a loader line to the end of a WM config atomically if safe and not already present."""
    if not os.path.isfile(main_conf):
        return False
    try:
        with open(main_conf, "r", errors="replace") as f:
            content = f.read()
        is_kdl = main_conf.endswith(".kdl")
        comment_prefix = "--" if main_conf.endswith(".lua") else ("//" if is_kdl else "#")
        active_lines = []
        for ln in content.splitlines():
            s = ln.strip()
            if not s or s.startswith(comment_prefix):
                continue
            if is_kdl and s.startswith("/-"):
                continue
            active_lines.append(s.split(comment_prefix, 1)[0])
        if any(tok in ln for ln in active_lines for tok in check_tokens):
            return False
        if main_conf.endswith(".lua"):
            non_empty = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("--")]
            if non_empty and re.match(r"^return\b", non_empty[-1]):
                log.info("Skipping auto-link in %s because file ends with a return statement", main_conf)
                return False
        prefix = "\n" if (content and not content.endswith("\n")) else ""
        _write_file_atomic(main_conf, f"{content}{prefix}\n{append_block}\n")
        return True
    except Exception as e:
        log.warning("Could not link monitors file in %s: %s", main_conf, e)
        return False


def format_hyprland_lua(mon: dict) -> str:
    """Format a Hyprland 0.56+ Lua hl.monitor({...}) call."""
    name = _lua_quote(mon["name"])
    if not mon.get("enabled", True):
        return f"hl.monitor({{ output = {name}, disabled = true }})"

    hz = _resolve_exact_hz(mon)
    fields = [
        f"output = {name}",
        f'mode = "{int(mon["width"])}x{int(mon["height"])}@{hz:.2f}"',
        f'position = "{int(mon["x"])}x{int(mon["y"])}"',
        f"scale = {float(mon['scale']):g}",
        f"transform = {int(mon.get('transform', 0))}",
        f"mirror = {_lua_quote(mon.get('mirror_of') or '')}",
    ]
    if mon.get("supports_vrr"):
        fields.append(f"vrr = {1 if mon.get('vrr') else 0}")
    return "hl.monitor({ " + ", ".join(fields) + " })"


def format_hyprland_line(mon: dict) -> str:
    """Format a legacy Hyprland hyprlang monitor=... rule."""
    name = mon["name"]
    if not mon.get("enabled", True):
        return f"monitor={name},disable"
    w = int(mon["width"])
    h = int(mon["height"])
    hz = _resolve_exact_hz(mon)
    x = int(mon["x"])
    y = int(mon["y"])
    scale = f"{float(mon['scale']):g}"
    rule = f"monitor={name},{w}x{h}@{hz:.2f},{x}x{y},{scale}"
    if int(mon.get("transform", 0)) != 0:
        rule += f",transform,{int(mon['transform'])}"
    if mon.get("mirror_of"):
        rule += f",mirror,{mon['mirror_of']}"
    if mon.get("supports_vrr"):
        rule += ",vrr,1" if mon.get("vrr") else ",vrr,0"
    return rule


class HyprlandBackend:
    id = "hyprland"
    label = "Hyprland"
    can_apply = True
    can_save_file = True
    supports_mirror = True

    def __init__(self):
        self._uses_lua: bool | None = None

    def _detect_lua_mode(self) -> bool:
        if self._uses_lua is not None:
            return self._uses_lua
        ok, out = _run_cmd(["hyprctl", "eval", "return 1"], timeout=2.0)
        if ok and out.strip().lower() == "ok":
            self._uses_lua = True
            return True
        if os.path.exists(os.path.expanduser("~/.config/hypr/hyprland.lua")):
            self._uses_lua = True
            return True
        self._uses_lua = False
        return False

    def _uses_lua_config_file(self) -> bool:
        lua_conf = os.path.expanduser("~/.config/hypr/hyprland.lua")
        legacy_conf = os.path.expanduser("~/.config/hypr/hyprland.conf")
        if os.path.exists(lua_conf):
            return True
        if os.path.exists(legacy_conf):
            return False
        return self._detect_lua_mode()

    @property
    def save_label(self) -> str:
        return (
            "Save to ~/.config/hypr/monitors.lua"
            if self._uses_lua_config_file()
            else "Save to ~/.config/hypr/monitors.conf"
        )

    def has_saved_file(self) -> bool:
        return is_managed_config(self._saved_file_path())

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        self._detect_lua_mode()
        ok, out = _run_cmd(["hyprctl", "monitors", "all", "-j"])
        if not ok:
            ok, out = _run_cmd(["hyprctl", "monitors", "-j"])
        if not ok:
            return False, [], out
        try:
            data = json.loads(out)
        except json.JSONDecodeError as e:
            return False, [], str(e)
        return True, _parse_hyprland_monitors(data), ""

    def _apply_one_lua(self, mon: dict) -> tuple[bool, str]:
        expr = format_hyprland_lua(mon)
        ok, out = _run_cmd(["hyprctl", "eval", expr])
        resp = out.strip()
        if ok and resp.lower() == "ok":
            return True, ""
        return False, resp or "hyprctl eval rejected monitor config"

    def _apply_one_legacy(self, mon: dict) -> tuple[bool, str]:
        spec = format_hyprland_line(mon).split("=", 1)[1]
        ok, out = _run_cmd(["hyprctl", "keyword", "monitor", spec])
        resp = out.strip()
        if ok and resp.lower() == "ok":
            return True, ""
        return False, resp or "hyprctl keyword rejected monitor config"

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v

        ordered = sorted(
            monitors,
            key=lambda m: (not m.get("enabled", True), bool(m.get("mirror_of"))),
        )
        use_lua = self._detect_lua_mode()

        for mon in ordered:
            if use_lua:
                ok, err = self._apply_one_lua(mon)
                if not ok and "unknown request" in err.lower():
                    self._uses_lua = False
                    use_lua = False
                    ok, err = self._apply_one_legacy(mon)
            else:
                ok, err = self._apply_one_legacy(mon)
                if not ok and "unknown request" in err.lower():
                    self._uses_lua = True
                    use_lua = True
                    ok, err = self._apply_one_lua(mon)
            if not ok:
                return False, err or f"Failed to configure {mon['name']}"
        return True, ""

    def format_config_snippet(self, monitors: list[dict]) -> str:
        if self._uses_lua_config_file():
            return "\n".join(format_hyprland_lua(m) for m in monitors)
        return "\n".join(format_hyprland_line(m) for m in monitors)

    def _saved_file_path(self) -> str:
        if self._uses_lua_config_file():
            return os.path.expanduser("~/.config/hypr/monitors.lua")
        return os.path.expanduser("~/.config/hypr/monitors.conf")

    def save_config_file(self, monitors: list[dict], link_main: bool = True) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v

        is_lua = self._uses_lua_config_file()
        path = self._saved_file_path()
        if is_lua:
            header = "-- Generated by arch-gtk (display settings)\n"
            main_conf = os.path.expanduser("~/.config/hypr/hyprland.lua")
            check_tokens = ("monitors.lua", 'require("monitors")', "require('monitors')")
            append_block = (
                "-- Loaded by arch-gtk (display settings)\n"
                'pcall(dofile, os.getenv("HOME") .. "/.config/hypr/monitors.lua")'
            )
            main_name = "hyprland.lua"
        else:
            header = "# Generated by arch-gtk (display settings)\n"
            main_conf = os.path.expanduser("~/.config/hypr/hyprland.conf")
            check_tokens = ("monitors.conf",)
            append_block = (
                "# Loaded by arch-gtk (display settings)\n"
                "source = ~/.config/hypr/monitors.conf"
            )
            main_name = "hyprland.conf"

        try:
            _write_file_atomic(path, header + self.format_config_snippet(monitors) + "\n")
            linked = _ensure_include_line(main_conf, check_tokens, append_block) if link_main else False
            if linked:
                return True, f"Saved {os.path.basename(path)} and linked in {main_name}"
            return True, f"Saved to {path}"
        except Exception as e:
            return False, str(e)

    def remove_saved_file(self) -> tuple[bool, bool, str]:
        is_lua = self._uses_lua_config_file()
        path = self._saved_file_path()
        main_conf = os.path.expanduser("~/.config/hypr/hyprland.lua" if is_lua else "~/.config/hypr/hyprland.conf")
        tokens = ("monitors.lua",) if is_lua else ("monitors.conf",)
        return remove_managed_config(path, "arch-gtk", main_conf=main_conf, include_tokens=tokens)


# ── Sway Backend (native swaymsg) ──────────────────────────────────────────────

def _parse_sway_outputs(raw_list: list[dict]) -> list[dict]:
    monitors: list[dict] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        make = str(item.get("make") or "").strip()
        model = str(item.get("model") or "").strip()
        desc = " ".join(x for x in (make, model) if x) or name

        modes: list[dict] = []
        for idx, m in enumerate(item.get("modes") or []):
            if not isinstance(m, dict):
                continue
            w = int(m.get("width") or 0)
            h = int(m.get("height") or 0)
            raw_r = float(m.get("refresh") or 60000)
            hz = raw_r / 1000.0 if raw_r > 1000 else raw_r
            modes.append({"id": f"{w}x{h}@{hz:.2f}", "width": w, "height": h, "refresh_hz": hz, "preferred": idx == 0})

        cur = item.get("current_mode") or {}
        cur_w = int(cur.get("width") or 0)
        cur_h = int(cur.get("height") or 0)
        cur_raw = float(cur.get("refresh") or 60000)
        cur_hz = cur_raw / 1000.0 if cur_raw > 1000 else cur_raw

        deduped = _dedupe_sort_modes(modes)
        if cur_w <= 0 and deduped:
            cur_w, cur_h, cur_hz = deduped[0]["width"], deduped[0]["height"], deduped[0]["refresh_hz"]

        rect = item.get("rect") or {}
        raw_scale = float(item.get("scale") or 1.0)
        scale = round(raw_scale, 2) if raw_scale > 0 else 1.0
        t_str = str(item.get("transform") or "normal").lower()
        vrr_status = str(item.get("adaptive_sync_status") or "").lower()

        monitors.append({
            "name": name,
            "description": desc,
            "enabled": bool(item.get("active", True)),
            "primary": bool(item.get("focused", False)),
            "x": int(rect.get("x") or 0),
            "y": int(rect.get("y") or 0),
            "width": cur_w or 1920,
            "height": cur_h or 1080,
            "refresh_hz": cur_hz or 60.0,
            "scale": scale,
            "transform": _STR_TO_TRANSFORM.get(t_str, 0),
            "vrr": vrr_status == "enabled",
            "supports_vrr": vrr_status in ("enabled", "disabled"),
            "modes": deduped,
            "mirror_of": "",
        })
    return monitors


class SwayBackend:
    id = "sway"
    label = "Sway"
    can_apply = True
    can_save_file = True
    save_label = "Save to ~/.config/sway/monitors.conf"
    supports_mirror = False

    def has_saved_file(self) -> bool:
        return is_managed_config(os.path.expanduser("~/.config/sway/monitors.conf"))

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        ok, out = _run_cmd(["swaymsg", "-t", "get_outputs"])
        if not ok:
            return False, [], out
        try:
            data = json.loads(out)
        except json.JSONDecodeError as e:
            return False, [], str(e)
        return True, _parse_sway_outputs(data), ""

    def _format_rule(self, mon: dict) -> str:
        n = mon["name"]
        if not mon.get("enabled", True):
            return f"output {n} disable"
        t_str = _TRANSFORM_TO_WLR_STR.get(int(mon.get("transform", 0)), "normal")
        hz = _resolve_exact_hz(mon)
        parts = [
            f"output {n} enable",
            f"mode {int(mon['width'])}x{int(mon['height'])}@{hz:.3f}Hz",
            f"pos {int(mon['x'])} {int(mon['y'])}",
            f"scale {float(mon['scale']):g}",
            f"transform {t_str}",
        ]
        if mon.get("supports_vrr"):
            parts.append(f"adaptive_sync {'on' if mon.get('vrr') else 'off'}")
        return " ".join(parts)

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        ordered = sorted(monitors, key=lambda m: not m.get("enabled", True))
        for mon in ordered:
            ok, err = _run_cmd(["swaymsg", "--", self._format_rule(mon)])
            if not ok:
                return False, err or f"swaymsg failed for {mon['name']}"
        return True, ""

    def format_config_snippet(self, monitors: list[dict]) -> str:
        return "\n".join(self._format_rule(m) for m in monitors)

    def save_config_file(self, monitors: list[dict], link_main: bool = True) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        path = os.path.expanduser("~/.config/sway/monitors.conf")
        main_conf = os.path.expanduser("~/.config/sway/config")
        try:
            _write_file_atomic(
                path,
                "# Generated by arch-gtk (display settings)\n" + self.format_config_snippet(monitors) + "\n",
            )
            linked = (
                _ensure_include_line(
                    main_conf,
                    ("monitors.conf",),
                    "# Loaded by arch-gtk (display settings)\ninclude ~/.config/sway/monitors.conf",
                )
                if link_main
                else False
            )
            if linked:
                return True, "Saved monitors.conf and linked in sway config"
            return True, f"Saved to {path}"
        except Exception as e:
            return False, str(e)

    def remove_saved_file(self) -> tuple[bool, bool, str]:
        path = os.path.expanduser("~/.config/sway/monitors.conf")
        main_conf = os.path.expanduser("~/.config/sway/config")
        return remove_managed_config(path, "arch-gtk", main_conf=main_conf, include_tokens=("monitors.conf",))


# ── Niri Backend (native niri msg) ─────────────────────────────────────────────

def _parse_niri_outputs(raw_data: Any) -> list[dict]:
    items: list[tuple[str, dict]] = []
    if isinstance(raw_data, dict):
        for k, v in raw_data.items():
            if isinstance(v, dict):
                items.append((str(v.get("name") or k), v))
    elif isinstance(raw_data, list):
        for v in raw_data:
            if isinstance(v, dict):
                items.append((str(v.get("name") or ""), v))

    monitors: list[dict] = []
    for name, item in items:
        if not name:
            continue
        make = str(item.get("make") or "").strip()
        model = str(item.get("model") or "").strip()
        desc = " ".join(x for x in (make, model) if x) or name

        raw_modes = item.get("modes") or []
        modes: list[dict] = []
        for idx, m in enumerate(raw_modes):
            if not isinstance(m, dict):
                continue
            w = int(m.get("width", 0))
            h = int(m.get("height", 0))
            raw_r = float(m.get("refresh_rate", 60000))
            hz = raw_r / 1000.0 if raw_r > 1000 else raw_r
            modes.append({
                "id": f"{w}x{h}@{hz:.3f}",
                "width": w,
                "height": h,
                "refresh_hz": hz,
                "preferred": bool(m.get("is_preferred", idx == 0)),
            })

        cur_w, cur_h, cur_hz = 0, 0, 60.0
        cur_mode = item.get("current_mode")
        if isinstance(cur_mode, int) and 0 <= cur_mode < len(modes):
            cur_w, cur_h, cur_hz = modes[cur_mode]["width"], modes[cur_mode]["height"], modes[cur_mode]["refresh_hz"]
        elif isinstance(cur_mode, dict):
            cur_w = int(cur_mode.get("width", 0))
            cur_h = int(cur_mode.get("height", 0))
            raw_r = float(cur_mode.get("refresh_rate", 60000))
            cur_hz = raw_r / 1000.0 if raw_r > 1000 else raw_r

        deduped = _dedupe_sort_modes(modes)
        if cur_w <= 0 and deduped:
            cur_w, cur_h, cur_hz = deduped[0]["width"], deduped[0]["height"], deduped[0]["refresh_hz"]

        logical = item.get("logical")
        enabled = logical is not None
        lx = int(logical.get("x", 0)) if isinstance(logical, dict) else 0
        ly = int(logical.get("y", 0)) if isinstance(logical, dict) else 0
        scale = round(float(logical.get("scale", 1.0)), 2) if isinstance(logical, dict) else 1.0
        t_raw = (logical.get("transform") if isinstance(logical, dict) else None) or item.get("transform") or "normal"
        t_str = str(t_raw).lower().replace("_", "-")

        monitors.append({
            "name": name,
            "description": desc,
            "enabled": enabled,
            "primary": False,
            "x": lx,
            "y": ly,
            "width": cur_w or 1920,
            "height": cur_h or 1080,
            "refresh_hz": cur_hz or 60.0,
            "scale": scale,
            "transform": _STR_TO_TRANSFORM.get(t_str, 0),
            "vrr": bool(item.get("vrr_enabled", False)),
            "supports_vrr": bool(item.get("vrr_supported", False)),
            "modes": deduped,
            "mirror_of": "",
        })
    return monitors


class NiriBackend:
    id = "niri"
    label = "Niri"
    can_apply = True
    can_save_file = True
    save_label = "Save to ~/.config/niri/monitors.kdl"
    supports_mirror = False

    def has_saved_file(self) -> bool:
        return is_managed_config(os.path.expanduser("~/.config/niri/monitors.kdl"))

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        ok, out = _run_cmd(["niri", "msg", "-j", "outputs"])
        if not ok:
            return False, [], out
        try:
            data = json.loads(out)
        except json.JSONDecodeError as e:
            return False, [], str(e)
        return True, _parse_niri_outputs(data), ""

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        ordered = sorted(monitors, key=lambda m: not m.get("enabled", True))
        for mon in ordered:
            n = mon["name"]
            if not mon.get("enabled", True):
                ok, err = _run_cmd(["niri", "msg", "output", n, "off"])
                if not ok:
                    return False, err
                continue
            t_str = _TRANSFORM_TO_WLR_STR.get(int(mon.get("transform", 0)), "normal")
            hz = _resolve_exact_hz(mon)
            cmds = [
                ["niri", "msg", "output", n, "on"],
                ["niri", "msg", "output", n, "mode", f"{int(mon['width'])}x{int(mon['height'])}@{hz:.3f}"],
                ["niri", "msg", "output", n, "scale", f"{float(mon['scale']):g}"],
                ["niri", "msg", "output", n, "transform", t_str],
                ["niri", "msg", "output", n, "position", "set", "--", str(int(mon["x"])), str(int(mon["y"]))],
            ]
            if mon.get("supports_vrr"):
                cmds.append(["niri", "msg", "output", n, "vrr", "on" if mon.get("vrr") else "off"])
            for cmd in cmds:
                ok, err = _run_cmd(cmd)
                if not ok:
                    return False, err or f"niri msg failed for {n}"
        return True, ""

    def format_config_snippet(self, monitors: list[dict]) -> str:
        blocks = []
        for mon in monitors:
            n = mon["name"]
            if not mon.get("enabled", True):
                blocks.append(f'output "{n}" {{\n    off\n}}')
                continue
            t_str = _TRANSFORM_TO_WLR_STR.get(int(mon.get("transform", 0)), "normal")
            hz = _resolve_exact_hz(mon)
            lines = [
                f'output "{n}" {{',
                f'    mode "{int(mon["width"])}x{int(mon["height"])}@{hz:.3f}"',
                f"    scale {float(mon['scale']):g}",
                f'    transform "{t_str}"',
                f"    position x={int(mon['x'])} y={int(mon['y'])}",
            ]
            if mon.get("supports_vrr") and mon.get("vrr"):
                lines.append("    variable-refresh-rate")
            lines.append("}")
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def save_config_file(self, monitors: list[dict], link_main: bool = True) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        path = os.path.expanduser("~/.config/niri/monitors.kdl")
        main_conf = os.path.expanduser("~/.config/niri/config.kdl")
        try:
            orig_main = None
            if link_main and os.path.isfile(main_conf):
                with open(main_conf, "r", errors="replace") as f:
                    orig_main = f.read()

            orig_monitors = None
            if os.path.isfile(path):
                with open(path, "r", errors="replace") as f:
                    orig_monitors = f.read()

            _write_file_atomic(
                path,
                "// Generated by arch-gtk (display settings)\n" + self.format_config_snippet(monitors) + "\n",
            )
            linked = (
                _ensure_include_line(
                    main_conf,
                    ("monitors.kdl",),
                    '// Loaded by arch-gtk (display settings)\ninclude "monitors.kdl"',
                )
                if link_main
                else False
            )
            if shutil.which("niri") and os.path.isfile(main_conf):
                ok_val, err_val = _run_cmd(["niri", "validate"], timeout=4.0)
                if not ok_val:
                    if linked and orig_main is not None:
                        _write_file_atomic(main_conf, orig_main)
                    if orig_monitors is not None:
                        _write_file_atomic(path, orig_monitors)
                    elif os.path.exists(path):
                        os.remove(path)
                    return False, f"Niri config validation failed (reverted changes): {err_val}"
            if linked:
                return True, "Saved monitors.kdl and linked in config.kdl"
            return True, f"Saved to {path}"
        except Exception as e:
            return False, str(e)

    def remove_saved_file(self) -> tuple[bool, bool, str]:
        path = os.path.expanduser("~/.config/niri/monitors.kdl")
        main_conf = os.path.expanduser("~/.config/niri/config.kdl")
        if not os.path.isfile(path):
            return True, False, ""
        orig_main = None
        orig_mon = None
        try:
            if os.path.isfile(main_conf):
                with open(main_conf, "r", errors="replace") as f:
                    orig_main = f.read()
            with open(path, "r", errors="replace") as f:
                orig_mon = f.read()
        except OSError as e:
            return False, False, str(e)

        ok, removed, err = remove_managed_config(
            path, "arch-gtk", main_conf=main_conf, include_tokens=("monitors.kdl",)
        )
        if not ok or not removed:
            return ok, removed, err

        if shutil.which("niri") and os.path.isfile(main_conf):
            ok_val, err_val = _run_cmd(["niri", "validate"], timeout=4.0)
            if not ok_val:
                if orig_main is not None:
                    _write_file_atomic(main_conf, orig_main)
                if orig_mon is not None:
                    _write_file_atomic(path, orig_mon)
                return False, False, f"Niri validation failed when removing monitors.kdl (reverted): {err_val}"
        return True, True, ""


# ── wlr-randr Backend (River / labwc / Wayfire / generic wlroots) ──────────────

def _parse_wlr_randr_monitors(raw_list: list[dict]) -> list[dict]:
    monitors: list[dict] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        make = str(item.get("make") or "").strip()
        model = str(item.get("model") or "").strip()
        desc = " ".join(x for x in (make, model) if x) or str(item.get("description") or name)

        modes: list[dict] = []
        cur_w, cur_h, cur_hz = 0, 0, 60.0
        for m in item.get("modes") or []:
            if not isinstance(m, dict):
                continue
            w = int(m.get("width") or 0)
            h = int(m.get("height") or 0)
            hz = float(m.get("refresh") or 60.0)
            if m.get("current"):
                cur_w, cur_h, cur_hz = w, h, hz
            modes.append({
                "id": f"{w}x{h}@{hz:.2f}",
                "width": w,
                "height": h,
                "refresh_hz": hz,
                "preferred": bool(m.get("preferred", False)),
            })

        deduped = _dedupe_sort_modes(modes)
        if cur_w <= 0 and deduped:
            cur_w, cur_h, cur_hz = deduped[0]["width"], deduped[0]["height"], deduped[0]["refresh_hz"]

        pos = item.get("position") or {}
        t_str = str(item.get("transform") or "normal").lower()
        raw_as = item.get("adaptive_sync")
        if isinstance(raw_as, str):
            vrr_enabled = raw_as.strip().lower() in ("enabled", "true", "on", "1")
            supports_vrr = raw_as.strip().lower() in ("enabled", "disabled", "true", "false", "on", "off")
        elif isinstance(raw_as, bool):
            vrr_enabled = raw_as
            supports_vrr = True
        else:
            vrr_enabled = False
            supports_vrr = False

        monitors.append({
            "name": name,
            "description": desc,
            "enabled": bool(item.get("enabled", True)),
            "primary": False,
            "x": int(pos.get("x") or 0),
            "y": int(pos.get("y") or 0),
            "width": cur_w or 1920,
            "height": cur_h or 1080,
            "refresh_hz": cur_hz or 60.0,
            "scale": round(float(item.get("scale") or 1.0), 2),
            "transform": _STR_TO_TRANSFORM.get(t_str, 0),
            "vrr": vrr_enabled,
            "supports_vrr": supports_vrr,
            "modes": deduped,
            "mirror_of": "",
        })
    return monitors


class WlrRandrBackend:
    id = "wlr-randr"
    label = "Wayland (wlroots)"
    can_apply = True
    can_save_file = False
    supports_mirror = False

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        ok, out = _run_cmd(["wlr-randr", "--json"])
        if not ok:
            return False, [], out
        try:
            data = json.loads(out)
        except json.JSONDecodeError as e:
            return False, [], str(e)
        return True, _parse_wlr_randr_monitors(data), ""

    def _build_args(self, monitors: list[dict]) -> list[str]:
        args = ["wlr-randr"]
        ordered = sorted(monitors, key=lambda m: not m.get("enabled", True))
        for mon in ordered:
            args.extend(["--output", mon["name"]])
            if not mon.get("enabled", True):
                args.append("--off")
            else:
                hz = _resolve_exact_hz(mon)
                args.extend([
                    "--on",
                    "--mode", f"{int(mon['width'])}x{int(mon['height'])}@{hz:.3f}Hz",
                    f"--pos={int(mon['x'])},{int(mon['y'])}",
                    "--scale", f"{float(mon['scale']):g}",
                    "--transform", _TRANSFORM_TO_WLR_STR.get(int(mon.get("transform", 0)), "normal"),
                ])
                if mon.get("supports_vrr"):
                    args.extend(["--adaptive-sync", "enabled" if mon.get("vrr") else "disabled"])
        return args

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        ok, err = _run_cmd(self._build_args(monitors))
        return ok, err

    def format_config_snippet(self, monitors: list[dict]) -> str:
        return " ".join(self._build_args(monitors))


# ── Managed Full DE Placeholder (GNOME / KDE Plasma) ──────────────────────────

class ManagedDEBackend:
    """Placeholder for full DEs (GNOME / KDE Plasma) that ship their own display manager."""
    id = "managed_de"
    can_apply = False
    can_save_file = False
    supports_mirror = False

    def __init__(self, de_settings_name: str):
        self.label = de_settings_name

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        return (
            False,
            [],
            f"Display settings are managed natively by {self.label}. "
            "arch-gtk focuses on Wayland window managers (Hyprland, Sway, Niri, wlroots) — "
            "all other tabs like Dashboard, System Info, Arch Updates, Services, Network, Audio, and Storage work normally.",
        )

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        return False, f"Use {self.label} to configure displays."

    def format_config_snippet(self, monitors: list[dict]) -> str:
        return ""


# ── X11 Backend (xrandr) ───────────────────────────────────────────────────────

_XRANDR_ROT_TO_STR = {0: "normal", 1: "left", 2: "inverted", 3: "right"}


def _parse_xrandr_output(text: str) -> list[dict]:
    monitors: list[dict] = []
    current: dict | None = None

    for line in text.splitlines():
        if not line.startswith((" ", "\t")):
            if current is not None:
                current["modes"] = _dedupe_sort_modes(current["modes"])
                if current["width"] <= 0 and current["modes"]:
                    m0 = current["modes"][0]
                    current["width"], current["height"], current["refresh_hz"] = m0["width"], m0["height"], m0["refresh_hz"]
                monitors.append(current)
                current = None

            m = re.match(r"^(\S+)\s+connected\s*(.*)$", line)
            if not m:
                continue
            name = m.group(1)
            rest = m.group(2)
            primary = "primary" in rest.split()
            geom = re.search(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", rest)
            enabled = geom is not None
            w = int(geom.group(1)) if geom else 0
            h = int(geom.group(2)) if geom else 0
            x = int(geom.group(3)) if geom else 0
            y = int(geom.group(4)) if geom else 0

            rot = 0
            before_paren = rest.split("(", 1)[0]
            for rname, rcode in (("normal", 0), ("left", 1), ("inverted", 2), ("right", 3)):
                if f" {rname} " in f" {before_paren} ":
                    rot = rcode
                    break

            current = {
                "name": name,
                "description": name,
                "enabled": enabled,
                "primary": primary,
                "x": x,
                "y": y,
                "width": w,
                "height": h,
                "refresh_hz": 60.0,
                "scale": 1.0,
                "transform": rot,
                "vrr": False,
                "supports_vrr": False,
                "modes": [],
                "mirror_of": "",
            }
        elif current is not None:
            mm = re.match(r"^\s+(\d+)x(\d+)\s+(.+)$", line)
            if not mm:
                continue
            mw, mh = int(mm.group(1)), int(mm.group(2))
            for tok in mm.group(3).split():
                rm = re.match(r"^([\d.]+)([*+]*)$", tok)
                if not rm:
                    continue
                hz = float(rm.group(1))
                flags = rm.group(2)
                if "*" in flags:
                    current["width"] = mw
                    current["height"] = mh
                    current["refresh_hz"] = hz
                current["modes"].append({
                    "id": f"{mw}x{mh}@{hz:.2f}",
                    "width": mw,
                    "height": mh,
                    "refresh_hz": hz,
                    "preferred": "+" in flags,
                })

    if current is not None:
        current["modes"] = _dedupe_sort_modes(current["modes"])
        if current["width"] <= 0 and current["modes"]:
            m0 = current["modes"][0]
            current["width"], current["height"], current["refresh_hz"] = m0["width"], m0["height"], m0["refresh_hz"]
        monitors.append(current)

    return monitors


class XrandrBackend:
    id = "xrandr"
    label = "X11 (xrandr)"
    can_apply = True
    can_save_file = False
    supports_mirror = False

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        ok, out = _run_cmd(["xrandr", "--query"])
        if not ok:
            return False, [], out
        return True, _parse_xrandr_output(out), ""

    def _build_args(self, monitors: list[dict]) -> list[str]:
        args = ["xrandr"]
        ordered = sorted(monitors, key=lambda m: not m.get("enabled", True))
        for mon in ordered:
            args.extend(["--output", mon["name"]])
            if not mon.get("enabled", True):
                args.append("--off")
            else:
                hz = _resolve_exact_hz(mon)
                args.extend([
                    "--mode", f"{int(mon['width'])}x{int(mon['height'])}",
                    "--rate", f"{hz:.2f}",
                    "--pos", f"{int(mon['x'])}x{int(mon['y'])}",
                    "--rotate", _XRANDR_ROT_TO_STR.get(int(mon.get("transform", 0)), "normal"),
                ])
                if mon.get("primary"):
                    args.append("--primary")
        return args

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        ok_v, err_v = _validate_monitors(monitors)
        if not ok_v:
            return False, err_v
        ok, err = _run_cmd(self._build_args(monitors))
        return ok, err

    def format_config_snippet(self, monitors: list[dict]) -> str:
        return " ".join(self._build_args(monitors))


# ── Read-Only GDK Fallback Backend ─────────────────────────────────────────────

class GdkFallbackBackend:
    id = "gdk-readonly"
    label = "Read-Only"
    can_apply = False
    can_save_file = False
    supports_mirror = False
    requires_main_thread = True

    def get_monitors(self) -> tuple[bool, list[dict], str]:
        display = Gdk.Display.get_default()
        if not display:
            return False, [], "No graphical display available."
        monitors: list[dict] = []
        glist = display.get_monitors()
        for i in range(glist.get_n_items()):
            gm = glist.get_item(i)
            geom = gm.get_geometry()
            scale = float(gm.get_scale_factor() or 1)
            phys_w = int(round(geom.width * scale))
            phys_h = int(round(geom.height * scale))
            hz = (gm.get_refresh_rate() / 1000.0) if gm.get_refresh_rate() > 0 else 60.0
            conn = gm.get_connector() or f"Display-{i + 1}"
            desc = gm.get_description() or gm.get_model() or conn
            monitors.append({
                "name": conn,
                "description": desc,
                "enabled": True,
                "primary": i == 0,
                "x": geom.x,
                "y": geom.y,
                "width": phys_w,
                "height": phys_h,
                "refresh_hz": hz,
                "scale": scale,
                "transform": 0,
                "vrr": False,
                "supports_vrr": False,
                "modes": [{"id": f"{phys_w}x{phys_h}@{hz:.2f}", "width": phys_w, "height": phys_h, "refresh_hz": hz, "preferred": True}],
                "mirror_of": "",
            })
        return True, monitors, ""

    def apply(self, monitors: list[dict], persistent: bool = False) -> tuple[bool, str]:
        return False, "Install wlr-randr (wlroots) or run on Hyprland, Sway, Niri, or X11."

    def format_config_snippet(self, monitors: list[dict]) -> str:
        return ""


# ── Backend Auto-Detection ─────────────────────────────────────────────────────

def detect_backend():
    """Auto-detect the best available display configuration backend for the current session."""
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        return HyprlandBackend()

    if os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
        return SwayBackend()

    if os.environ.get("NIRI_SOCKET") and shutil.which("niri"):
        return NiriBackend()

    de_settings = detect_full_de_settings()
    if de_settings:
        return ManagedDEBackend(de_settings)

    session_type = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    is_wayland = session_type == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))

    if is_wayland and shutil.which("wlr-randr"):
        return WlrRandrBackend()

    if not is_wayland and (session_type == "x11" or os.environ.get("DISPLAY")) and shutil.which("xrandr"):
        return XrandrBackend()

    return GdkFallbackBackend()


def clone_monitors(monitors: list[dict]) -> list[dict]:
    return copy.deepcopy(monitors)


# ── Laptop Backlight Control (/sys/class/backlight + systemd-logind D-Bus) ─────

def get_backlight_info() -> dict | None:
    """Return primary laptop backlight device info, or None on desktops/mini-PCs."""
    base_dir = "/sys/class/backlight"
    if not os.path.isdir(base_dir):
        return None
    try:
        entries = sorted(os.listdir(base_dir))
    except Exception:
        return None

    # Prefer kernel `raw` GPU panel backlights (intel_backlight, amdgpu_bl*) over `platform` / `firmware` (acpi_video0)
    type_prio = {"raw": 0, "platform": 1, "firmware": 2}

    def _bl_sort_key(name: str) -> tuple[int, str]:
        try:
            with open(os.path.join(base_dir, name, "type"), "r") as f:
                btype = f.read().strip().lower()
        except OSError:
            btype = "firmware"
        return (type_prio.get(btype, 3), name)

    for name in sorted(entries, key=_bl_sort_key):
        dev_dir = os.path.join(base_dir, name)
        cur_p = os.path.join(dev_dir, "brightness")
        max_p = os.path.join(dev_dir, "max_brightness")
        if not (os.path.exists(cur_p) and os.path.exists(max_p)):
            continue
        try:
            with open(max_p, "r") as f:
                max_val = int(f.read().strip())
            with open(cur_p, "r") as f:
                cur_val = int(f.read().strip())
            if max_val <= 0:
                continue
            pct = max(1, min(100, round((cur_val / max_val) * 100)))
            return {
                "device": name,
                "current": cur_val,
                "max": max_val,
                "percent": pct,
            }
        except Exception:
            continue
    return None


def set_backlight_percent(device: str, max_val: int, pct: int) -> tuple[bool, str]:
    """Set laptop screen brightness via systemd-logind D-Bus (no root needed), clamping >= 1%."""
    pct = max(1, min(100, int(round(pct))))
    raw_val = max(1, min(max_val, round((pct / 100.0) * max_val)))

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        bus.call_sync(
            "org.freedesktop.login1",
            "/org/freedesktop/login1/session/auto",
            "org.freedesktop.login1.Session",
            "SetBrightness",
            GLib.Variant("(ssu)", ("backlight", device, raw_val)),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return True, ""
    except Exception as e:
        log.debug("logind SetBrightness failed, trying brightnessctl fallback: %s", e)

    if shutil.which("brightnessctl"):
        ok, err = _run_cmd(["brightnessctl", "-d", device, "set", f"{pct}%"])
        if ok:
            return True, ""
        return False, err

    return False, "Could not adjust screen brightness (logind unavailable)"


# ── Night Light / Color Temperature Control ────────────────────────────────────

def _find_user_proc_cmdline(proc_name: str) -> list[str] | None:
    """Return cmdline argv list of a running user process matching proc_name, or None."""
    my_uid = os.getuid()
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid != my_uid:
                    continue
                with open(f"/proc/{pid}/comm", "r") as f:
                    comm = f.read().strip()
                if comm != proc_name:
                    continue
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    raw = f.read()
                parts = [p.decode("utf-8", errors="ignore") for p in raw.split(b"\0") if p]
                return parts or [proc_name]
            except OSError:
                continue
    except OSError:
        pass
    return None


def _parse_flag_int(argv: list[str], flag: str) -> int | None:
    for i, arg in enumerate(argv):
        if arg == flag and i + 1 < len(argv):
            val = argv[i + 1].split(":")[-1]
            try:
                return int(val)
            except ValueError:
                return None
        if arg.startswith(flag) and len(arg) > len(flag):
            val = arg[len(flag):].lstrip("=").split(":")[-1]
            try:
                return int(val)
            except ValueError:
                return None
    return None


def get_night_light_info() -> dict:
    """Detect available Night Light backend, active state, and current color temperature."""
    is_hyprland = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))
    is_wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or (os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland")

    if is_hyprland:
        rec_pkg, rec_name = "hyprsunset", "hyprsunset"
        order = ["hyprsunset", "wlsunset", "gammastep"]
    elif is_wayland:
        rec_pkg, rec_name = "wlsunset", "wlsunset"
        order = ["wlsunset", "gammastep", "hyprsunset"]
    else:
        rec_pkg, rec_name = "gammastep", "gammastep"
        order = ["gammastep"]

    backend = next((b for b in order if shutil.which(b)), None)
    if not backend:
        return {
            "backend": None,
            "available": False,
            "active": False,
            "temperature": 4500,
            "recommended_pkg": rec_pkg,
            "recommended_name": rec_name,
        }

    active = False
    temp = 4500

    if backend == "hyprsunset":
        argv = _find_user_proc_cmdline("hyprsunset")
        if argv is not None:
            ok, out = _run_cmd(["hyprctl", "hyprsunset", "temperature"], timeout=2.0)
            if ok and out.strip():
                m = re.search(r"(\d{3,5})", out)
                if m:
                    cur = int(m.group(1))
                    if cur < 6400:
                        active = True
                        temp = max(2500, min(6500, cur))
                    else:
                        active = False
            else:
                # Fallback to cmdline -t if hyprctl temperature query isn't supported on older hyprsunset
                t = _parse_flag_int(argv, "-t")
                if t is not None and t < 6400:
                    active = True
                    temp = max(2500, min(6500, t))
    elif backend == "wlsunset":
        argv = _find_user_proc_cmdline("wlsunset")
        if argv is not None:
            active = True
            t = _parse_flag_int(argv, "-t")
            if t is not None:
                temp = max(2500, min(6500, t))
    elif backend == "gammastep":
        argv = _find_user_proc_cmdline("gammastep")
        if argv is not None:
            active = True
            t = _parse_flag_int(argv, "-O") or _parse_flag_int(argv, "-t")
            if t is not None:
                temp = max(2500, min(6500, t))

    return {
        "backend": backend,
        "available": True,
        "active": active,
        "temperature": temp,
        "recommended_pkg": rec_pkg,
        "recommended_name": rec_name,
    }


def set_night_light(enabled: bool, temperature: int = 4500, backend: str | None = None) -> tuple[bool, str]:
    """Enable, update, or disable Night Light color temperature."""
    temp = max(2500, min(6500, int(round(temperature))))
    if not backend:
        backend = get_night_light_info().get("backend")
    if not backend:
        return False, "No Night Light tool installed (install hyprsunset, wlsunset, or gammastep)"

    if backend == "hyprsunset":
        running = _find_user_proc_cmdline("hyprsunset") is not None
        if enabled:
            if not running:
                try:
                    subprocess.Popen(
                        ["hyprsunset", "-t", str(temp)],
                        start_new_session=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return True, ""
                except Exception as e:
                    return False, f"Failed to start hyprsunset: {e}"
            ok, err = _run_cmd(["hyprctl", "hyprsunset", "temperature", str(temp)], timeout=3.0)
            if ok:
                return True, ""
            # Fallback if running older hyprsunset without IPC socket
            subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "hyprsunset"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.1)
            try:
                subprocess.Popen(
                    ["hyprsunset", "-t", str(temp)],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, ""
            except Exception as e:
                return False, err or str(e)
        else:
            if running:
                ok, _ = _run_cmd(["hyprctl", "hyprsunset", "identity"], timeout=3.0)
                if not ok:
                    subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "hyprsunset"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""

    if backend == "wlsunset":
        subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "wlsunset"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not enabled:
            return True, ""
        time.sleep(0.1)
        # wlsunset requires low temp (-t) strictly less than high temp (-T)
        low_t = min(temp, 6400)
        try:
            subprocess.Popen(
                ["wlsunset", "-T", "6500", "-t", str(low_t)],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, ""
        except Exception as e:
            return False, f"Failed to start wlsunset: {e}"

    if backend == "gammastep":
        subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "gammastep"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.1)
        if not enabled:
            _run_cmd(["gammastep", "-x"], timeout=3.0)
            return True, ""
        try:
            subprocess.Popen(
                ["gammastep", "-P", "-O", str(temp)],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, ""
        except Exception as e:
            return False, f"Failed to start gammastep: {e}"

    return False, f"Unsupported Night Light backend: {backend}"
