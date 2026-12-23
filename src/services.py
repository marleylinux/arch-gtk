"""Systemd service inspection, control, and journald log backend for arch-gtk."""
import json
import logging
import os
import re
import shutil
import subprocess

log = logging.getLogger(__name__)
_C_ENV = {**os.environ, "LC_ALL": "C"}
_SAFE_UNIT_RE = re.compile(r"^[a-zA-Z0-9:_.@\\-]+\.service$")

# Critical services that warrant an extra confirmation before stopping or disabling
CRITICAL_SERVICES = {
    "dbus.service",
    "dbus-broker.service",
    "systemd-journald.service",
    "systemd-logind.service",
    "systemd-udevd.service",
    "systemd-networkd.service",
    "systemd-resolved.service",
    "polkit.service",
    "NetworkManager.service",
    "iwd.service",
    "sshd.service",
    "gdm.service",
    "sddm.service",
    "lightdm.service",
    "ly.service",
    "greetd.service",
    "display-manager.service",
}

VALID_ACTIONS = {"start", "stop", "restart", "enable", "disable", "reset-failed"}


def is_systemctl_available() -> bool:
    return shutil.which("systemctl") is not None


def _run_cmd(args: list[str], timeout: float = 15.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, env=_C_ENV)
        if res.returncode == 0:
            return True, res.stdout
        if args and args[0] == "pkexec" and res.returncode == 126:
            return False, "Authentication dismissed"
        return False, (res.stderr or res.stdout).strip()
    except FileNotFoundError:
        return False, f"{args[0]} not found"
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:
        return False, str(e)


def _parse_services_json(units_raw: list[dict], unit_files_raw: list[dict]) -> list[dict]:
    """Merge `systemctl list-units` and `list-unit-files` JSON payloads into clean service dicts."""
    by_name: dict[str, dict] = {}

    for item in unit_files_raw:
        if not isinstance(item, dict):
            continue
        unit = str(item.get("unit_file") or item.get("unit") or "").strip()
        if not unit.endswith(".service") or "@.service" in unit:
            continue
        state = str(item.get("state") or "unknown").strip().lower()
        by_name[unit] = {
            "unit": unit,
            "short_name": unit[:-8],
            "description": "",
            "load": "loaded",
            "active": "inactive",
            "sub": "dead",
            "unit_file_state": state,
            "can_toggle_enable": state in ("enabled", "disabled"),
            "is_critical": unit in CRITICAL_SERVICES,
        }

    for item in units_raw:
        if not isinstance(item, dict):
            continue
        unit = str(item.get("unit") or "").strip()
        if not unit.endswith(".service") or "@.service" in unit:
            continue
        active = str(item.get("active") or "inactive").strip().lower()
        sub = str(item.get("sub") or "dead").strip().lower()
        load = str(item.get("load") or "loaded").strip().lower()
        desc = str(item.get("description") or "").strip()

        if load == "not-found" and unit not in by_name:
            continue

        if unit in by_name:
            entry = by_name[unit]
            entry["description"] = desc or entry["description"]
            entry["load"] = load
            entry["active"] = active
            entry["sub"] = sub
        else:
            by_name[unit] = {
                "unit": unit,
                "short_name": unit[:-8],
                "description": desc,
                "load": load,
                "active": active,
                "sub": sub,
                "unit_file_state": "static",
                "can_toggle_enable": False,
                "is_critical": unit in CRITICAL_SERVICES,
            }

    services = list(by_name.values())
    # Sort: failed first, then active/running, then enabled, then alphabetically
    services.sort(
        key=lambda s: (
            s["active"] != "failed",
            s["active"] != "active",
            s["unit_file_state"] != "enabled",
            s["short_name"].lower(),
        )
    )
    return services


def get_services(scope: str = "system") -> dict:
    """Fetch systemd services for 'system' or 'user' scope."""
    if not is_systemctl_available():
        return {
            "available": False,
            "error": "systemctl not found on this system.",
            "scope": scope,
            "services": [],
            "counts": {"total": 0, "active": 0, "failed": 0, "enabled": 0},
        }

    scope_flag = ["--user"] if scope == "user" else ["--system"]

    ok_u, out_u = _run_cmd(
        ["systemctl", *scope_flag, "list-units", "--type=service", "--all", "--no-pager", "--output=json"],
        timeout=6.0,
    )
    if not ok_u:
        return {
            "available": False,
            "error": out_u or f"Could not query systemd ({scope} scope).",
            "scope": scope,
            "services": [],
            "counts": {"total": 0, "active": 0, "failed": 0, "enabled": 0},
        }

    ok_f, out_f = _run_cmd(
        ["systemctl", *scope_flag, "list-unit-files", "--type=service", "--no-pager", "--output=json"],
        timeout=6.0,
    )

    try:
        units_raw = json.loads(out_u) if out_u.strip() else []
    except json.JSONDecodeError:
        units_raw = []

    try:
        files_raw = json.loads(out_f) if (ok_f and out_f.strip()) else []
    except json.JSONDecodeError:
        files_raw = []

    services = _parse_services_json(units_raw, files_raw)
    counts = {
        "total": len(services),
        "active": sum(1 for s in services if s["active"] == "active"),
        "failed": sum(1 for s in services if s["active"] == "failed"),
        "enabled": sum(1 for s in services if s["unit_file_state"] == "enabled"),
    }

    return {
        "available": True,
        "error": None,
        "scope": scope,
        "services": services,
        "counts": counts,
    }


def run_service_action(unit: str, action: str, scope: str = "system") -> tuple[bool, str]:
    """Start, stop, restart, enable, or disable a systemd service safely."""
    if action not in VALID_ACTIONS:
        return False, f"Invalid action: {action}"
    if not unit or unit.startswith("-") or not _SAFE_UNIT_RE.match(unit):
        return False, f"Invalid service unit name: {unit}"

    if scope == "user":
        cmd = ["systemctl", "--user", action, "--", unit]
    else:
        if not shutil.which("pkexec"):
            return False, "pkexec (polkit) is required to manage system services."
        cmd = ["pkexec", "systemctl", action, "--", unit]

    ok, out = _run_cmd(cmd, timeout=90.0)
    if not ok:
        if "dismissed" in out.lower() or "not authorized" in out.lower():
            return False, "Authentication cancelled"
        return False, out or f"Failed to {action} {unit}"
    return True, ""


def get_service_logs(unit: str, scope: str = "system", lines: int = 80) -> tuple[bool, str]:
    """Read recent journald logs for a service unit."""
    if not shutil.which("journalctl"):
        return False, "journalctl is not installed."
    if not unit or unit.startswith("-") or not _SAFE_UNIT_RE.match(unit):
        return False, "Invalid service unit."

    cmd = ["journalctl"]
    if scope == "user":
        cmd.append("--user")
    cmd.extend(["-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5.0, env=_C_ENV)
        if res.returncode != 0:
            return False, (res.stderr or res.stdout).strip() or "Could not read journal logs."
        text = res.stdout.strip()
        if text:
            return True, text
        hint = res.stderr.strip()
        if hint:
            return True, hint
        return True, "(No recent log entries for this service)"
    except Exception as e:
        return False, str(e)
