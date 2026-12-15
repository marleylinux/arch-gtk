"""Power profiles, laptop battery health, and systemd power actions for arch-gtk."""
import glob
import logging
import os
import shutil
import subprocess

log = logging.getLogger(__name__)
_C_ENV = {**os.environ, "LC_ALL": "C"}

VALID_PROFILES = ("power-saver", "balanced", "performance")
VALID_POWER_ACTIONS = {"suspend", "reboot", "reboot-uefi", "poweroff"}


def _read_text(path: str) -> str:
    try:
        with open(path, "r") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_int(path: str) -> int | None:
    raw = _read_text(path)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _run_cmd(args: list[str], timeout: float = 8.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, env=_C_ENV)
        if res.returncode == 0:
            return True, res.stdout.strip()
        if args and args[0] == "pkexec" and res.returncode == 126:
            return False, "Authentication dismissed"
        return False, (res.stderr or res.stdout).strip()
    except FileNotFoundError:
        return False, f"{args[0]} not found"
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:
        return False, str(e)


def _get_power_profiles() -> dict:
    """Detect active and available profiles via powerprofilesctl or tuned-adm."""
    if shutil.which("powerprofilesctl"):
        ok_cur, cur = _run_cmd(["powerprofilesctl", "get"], timeout=4.0)
        ok_lst, lst = _run_cmd(["powerprofilesctl", "list"], timeout=4.0)
        available: list[str] = []
        if ok_lst:
            for p in VALID_PROFILES:
                if f"{p}:" in lst:
                    available.append(p)
        if not available and ok_cur and cur in VALID_PROFILES:
            available = list(VALID_PROFILES)
        if ok_cur and cur in VALID_PROFILES:
            return {
                "supported": True,
                "backend": "power-profiles-daemon",
                "active": cur,
                "available": available or ["power-saver", "balanced"],
            }

    if shutil.which("tuned-adm"):
        ok_cur, cur = _run_cmd(["tuned-adm", "active"], timeout=4.0)
        if ok_cur and ("Current active profile:" in cur or "No current active profile" in cur):
            prof_name = cur.split(":", 1)[1].strip() if ":" in cur else ""
            mapped = "balanced"
            low = prof_name.lower()
            if "powersave" in low or "battery" in low:
                mapped = "power-saver"
            elif "throughput" in low or "latency" in low or "performance" in low:
                mapped = "performance"
            return {
                "supported": True,
                "backend": "tuned",
                "active": mapped,
                "available": list(VALID_PROFILES),
                "raw_name": prof_name,
            }

    return {
        "supported": False,
        "backend": None,
        "active": "",
        "available": [],
    }


def _get_batteries() -> list[dict]:
    """Read system laptop battery details from /sys/class/power_supply."""
    batteries: list[dict] = []
    for bat_dir in sorted(glob.glob("/sys/class/power_supply/*")):
        if not os.path.isdir(bat_dir):
            continue
        name = os.path.basename(bat_dir)
        ptype = _read_text(os.path.join(bat_dir, "type")).lower()
        scope = _read_text(os.path.join(bat_dir, "scope")).lower()
        if scope == "device":
            continue
        if ptype != "battery" and not name.startswith("BAT"):
            continue
        cap = _read_int(os.path.join(bat_dir, "capacity"))
        status = _read_text(os.path.join(bat_dir, "status")) or "Unknown"
        model = _read_text(os.path.join(bat_dir, "model_name"))
        vendor = _read_text(os.path.join(bat_dir, "manufacturer"))
        cycles = _read_int(os.path.join(bat_dir, "cycle_count"))

        # Battery health % from energy_full / energy_full_design or charge_full / charge_full_design
        full = _read_int(os.path.join(bat_dir, "energy_full")) or _read_int(os.path.join(bat_dir, "charge_full"))
        design = _read_int(os.path.join(bat_dir, "energy_full_design")) or _read_int(
            os.path.join(bat_dir, "charge_full_design")
        )
        health_pct: float | None = None
        if full and design and design > 0:
            health_pct = min(100.0, round((full / design) * 100.0, 1))

        # Power draw in Watts
        power_w: float | None = None
        p_uw = _read_int(os.path.join(bat_dir, "power_now"))
        if p_uw is not None:
            power_w = round(abs(p_uw) / 1_000_000.0, 1)
        else:
            v_uv = _read_int(os.path.join(bat_dir, "voltage_now"))
            i_ua = _read_int(os.path.join(bat_dir, "current_now"))
            if v_uv is not None and i_ua is not None:
                power_w = round((abs(v_uv) * abs(i_ua)) / 1_000_000_000_000.0, 1)

        threshold = _read_int(os.path.join(bat_dir, "charge_control_end_threshold"))

        batteries.append({
            "name": name,
            "label": " ".join(x for x in (vendor, model) if x) or name,
            "capacity": cap,
            "status": status,
            "health_pct": health_pct,
            "cycles": cycles if (cycles is not None and cycles >= 0) else None,
            "power_w": power_w,
            "charge_limit": threshold,
        })
    return batteries


def _get_cpu_power_info() -> tuple[str, str]:
    gov = _read_text("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor") or "Unknown"
    drv = _read_text("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver") or "Unknown"
    return gov, drv


def get_power_state() -> dict:
    """Return full power snapshot (profiles, batteries, CPU governor, UEFI flag)."""
    gov, drv = _get_cpu_power_info()
    return {
        "profiles": _get_power_profiles(),
        "batteries": _get_batteries(),
        "cpu_governor": gov,
        "cpu_driver": drv,
        "is_uefi": os.path.isdir("/sys/firmware/efi"),
        "has_systemctl": shutil.which("systemctl") is not None,
    }


def set_power_profile(profile: str) -> tuple[bool, str]:
    if profile not in VALID_PROFILES:
        return False, f"Invalid profile: {profile}"

    ppd_err = ""
    if shutil.which("powerprofilesctl"):
        ok, out = _run_cmd(["powerprofilesctl", "set", profile], timeout=6.0)
        if ok:
            return True, ""
        ppd_err = out

    if shutil.which("tuned-adm"):
        mapping = {
            "power-saver": "powersave",
            "balanced": "balanced",
            "performance": "throughput-performance",
        }
        target = mapping[profile]
        ok, out = _run_cmd(["tuned-adm", "profile", target], timeout=8.0)
        if not ok and shutil.which("pkexec"):
            ok, out = _run_cmd(["pkexec", "tuned-adm", "profile", target], timeout=90.0)
        if ok:
            return True, ""
        if "dismissed" in out.lower() or "not authorized" in out.lower():
            return False, "Authentication cancelled"
        return False, out or ppd_err or "Could not switch tuned profile"

    if ppd_err:
        return False, ppd_err
    return False, "Install power-profiles-daemon or tuned to switch power profiles"


def run_power_action(action: str) -> tuple[bool, str]:
    """Execute suspend, reboot, reboot to UEFI firmware, or poweroff via systemd."""
    if action not in VALID_POWER_ACTIONS:
        return False, f"Invalid power action: {action}"
    if not shutil.which("systemctl"):
        return False, "systemctl not found"

    cmd_map = {
        "suspend": ["systemctl", "suspend"],
        "reboot": ["systemctl", "reboot"],
        "reboot-uefi": ["systemctl", "reboot", "--firmware-setup"],
        "poweroff": ["systemctl", "poweroff"],
    }
    ok, out = _run_cmd(cmd_map[action], timeout=10.0)
    return (True, "") if ok else (False, out or f"Failed to run {action}")
