"""Date, time, timezone, and NTP sync backend via systemd timedatectl."""
import logging
import os
import shutil
import subprocess

log = logging.getLogger(__name__)
_C_ENV = {**os.environ, "LC_ALL": "C"}


def is_timedatectl_available() -> bool:
    return shutil.which("timedatectl") is not None


def _run_cmd(args: list[str], timeout: float = 10.0) -> tuple[bool, str]:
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


def parse_timedatectl_show(text: str) -> dict:
    props: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return {
        "timezone": props.get("Timezone") or "UTC",
        "local_rtc": props.get("LocalRTC", "no").lower() == "yes",
        "can_ntp": props.get("CanNTP", "no").lower() == "yes",
        "ntp_enabled": props.get("NTP", "no").lower() == "yes",
        "ntp_synced": props.get("NTPSynchronized", "no").lower() == "yes",
    }


def get_datetime_state() -> dict:
    if not is_timedatectl_available():
        return {"available": False, "error": "timedatectl is not available on this system."}

    ok, out = _run_cmd(["timedatectl", "show"], timeout=5.0)
    if not ok:
        return {"available": False, "error": out or "Could not query systemd-timedated."}

    data = parse_timedatectl_show(out)
    data["available"] = True
    data["error"] = None
    return data


def list_timezones() -> list[str]:
    if not is_timedatectl_available():
        return []
    ok, out = _run_cmd(["timedatectl", "list-timezones", "--no-pager"], timeout=5.0)
    if not ok:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _run_timedatectl_privileged(sub_args: list[str]) -> tuple[bool, str]:
    """Run timedatectl (triggers Polkit natively on desktop, or falls back to pkexec)."""
    ok, out = _run_cmd(["timedatectl", *sub_args], timeout=25.0)
    if ok:
        return True, ""
    low = out.lower()
    if "dismissed" in low or "cancelled" in low or "canceled" in low:
        return False, "Authentication cancelled"
    if shutil.which("pkexec"):
        ok2, out2 = _run_cmd(["pkexec", "timedatectl", *sub_args], timeout=90.0)
        if ok2:
            return True, ""
        if "dismissed" in out2.lower() or "not authorized" in out2.lower():
            return False, "Authentication cancelled"
        return False, out2 or out
    return False, out or "timedatectl command failed"


def set_ntp_enabled(enabled: bool) -> tuple[bool, str]:
    return _run_timedatectl_privileged(["set-ntp", "true" if enabled else "false"])


def set_timezone(tz: str) -> tuple[bool, str]:
    tz = tz.strip()
    if not tz or tz.startswith("-") or any(c.isspace() for c in tz) or ".." in tz:
        return False, "Invalid timezone"
    return _run_timedatectl_privileged(["set-timezone", "--", tz])
