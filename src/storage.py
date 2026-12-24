"""Storage & Drives backend (lsblk, sysfs drive temps, udisksctl mount/eject, Trash, fstrim)."""
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)

_SAFE_DEV_RE = re.compile(r"^/dev/[a-zA-Z0-9][a-zA-Z0-9._-]*$")


def _is_safe_dev(path: str) -> bool:
    return bool(path) and ".." not in path and bool(_SAFE_DEV_RE.match(path))


def _to_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes")
    return False


def format_bytes(num_bytes: int) -> str:
    if num_bytes >= 1024 ** 4:
        return f"{num_bytes / (1024 ** 4):.2f} TiB"
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.1f} GiB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MiB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KiB"
    return f"{num_bytes} B"


_C_ENV = {**os.environ, "LC_ALL": "C"}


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


def _read_disk_temp_c(disk_kname: str) -> float | None:
    """Read NVMe or SATA drive temperature from sysfs hwmon (no root required)."""
    if not disk_kname:
        return None
    patterns = [
        f"/sys/block/{disk_kname}/device/hwmon*/temp1_input",
        f"/sys/block/{disk_kname}/device/hwmon/hwmon*/temp1_input",
        f"/sys/block/{disk_kname}/device/device/hwmon*/temp1_input",
        f"/sys/block/{disk_kname}/device/device/hwmon/hwmon*/temp1_input",
    ]
    for pat in patterns:
        for path in glob.glob(pat):
            try:
                with open(path, "r") as f:
                    val = int(f.read().strip())
                if 0 < val < 150000:
                    return round(val / 1000.0, 1)
            except (OSError, ValueError):
                pass
    return None


def _to_int(val) -> int:
    if val is None:
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def parse_lsblk_devices(raw_data: dict) -> tuple[list[dict], list[dict]]:
    """Extract (mounted_volumes, unmounted_removable) from `lsblk -J -b` JSON."""
    mounted: list[dict] = []
    removable_unmounted: list[dict] = []
    seen_mounts: set[str] = set()

    def walk(node: dict, parent_disk: str, parent_model: str, parent_tran: str, parent_rm: bool):
        ntype = str(node.get("type") or "")
        kname = str(node.get("kname") or node.get("name") or "")
        model = str(node.get("model") or "").strip() or parent_model
        tran = str(node.get("tran") or "").strip().lower() or parent_tran
        is_rm = _to_bool(node.get("rm")) or _to_bool(node.get("hotplug")) or tran == "usb" or parent_rm
        disk_name = kname if ntype == "disk" else parent_disk
        fstype = str(node.get("fstype") or "").strip()
        label = str(node.get("label") or "").strip()
        raw_mps = node.get("mountpoints")
        if isinstance(raw_mps, list):
            mps = [str(m).strip() for m in raw_mps if m and str(m).strip()]
        else:
            single_mp = str(node.get("mountpoint") or "").strip()
            mps = [single_mp] if single_mp else []
        size = _to_int(node.get("size"))

        children = node.get("children") or []

        for mp in mps:
            if mp and mp != "[SWAP]" and fstype != "swap" and mp not in seen_mounts:
                seen_mounts.add(mp)
                fssize = _to_int(node.get("fssize")) or size
                fsused = _to_int(node.get("fsused"))
                fsavail = _to_int(node.get("fsavail"))

                # Fall back to statvfs when lsblk returns null for btrfs subvolumes / crypt mounts
                if (fssize <= 0 or (fsused <= 0 and fsavail <= 0)) and os.path.exists(mp):
                    try:
                        st = os.statvfs(mp)
                        fssize = st.f_blocks * st.f_frsize
                        fsavail = st.f_bavail * st.f_frsize
                        fsused = max(0, fssize - (st.f_bfree * st.f_frsize))
                    except OSError:
                        pass

                pct = (fsused / fssize * 100.0) if fssize > 0 else 0.0
                mounted.append({
                    "device": f"/dev/{kname}",
                    "parent_disk": f"/dev/{disk_name}" if disk_name else "",
                    "disk_kname": disk_name,
                    "model": model or kname,
                    "label": label,
                    "fstype": fstype or "fs",
                    "mountpoint": mp,
                    "total_bytes": fssize,
                    "used_bytes": fsused,
                    "avail_bytes": fsavail,
                    "used_pct": round(min(100.0, max(0.0, pct)), 1),
                    "removable": is_rm,
                    "tran": tran,
                    "temp_c": _read_disk_temp_c(disk_name),
                })

        if is_rm and not mps and not children and ntype in ("part", "disk") and size > 0 and fstype != "swap":
            removable_unmounted.append({
                "device": f"/dev/{kname}",
                "parent_disk": f"/dev/{disk_name}" if disk_name else "",
                "model": model or kname,
                "label": label,
                "fstype": fstype,
                "size_bytes": size,
                "tran": tran or "usb",
            })

        for child in children:
            if isinstance(child, dict):
                walk(child, disk_name, model, tran, is_rm)

    for top in raw_data.get("blockdevices") or []:
        if not isinstance(top, dict):
            continue
        if str(top.get("type") or "") in ("loop", "zram"):
            continue
        walk(top, "", "", "", False)

    # Sort mounted: root '/' first, then '/home', then other internal, then boot, then removable
    def sort_key(v: dict):
        mp = v["mountpoint"]
        if mp == "/":
            prio = 0
        elif mp == "/home":
            prio = 1
        elif mp.startswith("/boot"):
            prio = 3
        elif v["removable"]:
            prio = 4
        else:
            prio = 2
        return (prio, mp)

    mounted.sort(key=sort_key)
    return mounted, removable_unmounted


def _scan_trash() -> tuple[int, int]:
    """Return (total_bytes, item_count) inside ~/.local/share/Trash/files."""
    trash_files = os.path.expanduser("~/.local/share/Trash/files")
    if not os.path.isdir(trash_files):
        return 0, 0

    total = 0
    items = 0
    try:
        with os.scandir(trash_files) as it:
            for entry in it:
                items += 1
                if entry.is_file(follow_symlinks=False):
                    try:
                        total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
                elif entry.is_dir(follow_symlinks=False):
                    for root, _, filenames in os.walk(entry.path):
                        for fn in filenames:
                            try:
                                total += os.lstat(os.path.join(root, fn)).st_size
                            except OSError:
                                pass
    except OSError:
        pass
    return total, items


def get_storage_state() -> dict:
    if not shutil.which("lsblk"):
        return {"available": False, "error": "lsblk (util-linux) is not installed."}

    ok, out = _run_cmd(
        [
            "lsblk", "-J", "-b",
            "-o", "NAME,KNAME,LABEL,FSTYPE,SIZE,FSUSED,FSSIZE,FSAVAIL,MOUNTPOINTS,RM,TRAN,MODEL,TYPE,HOTPLUG",
        ],
        timeout=5.0,
    )
    if not ok:
        return {"available": False, "error": out or "Could not query block devices."}

    try:
        raw = json.loads(out)
    except json.JSONDecodeError as e:
        return {"available": False, "error": str(e)}

    mounted, removable_unmounted = parse_lsblk_devices(raw)
    trash_bytes, trash_items = _scan_trash()

    return {
        "available": True,
        "error": None,
        "mounted": mounted,
        "removable_unmounted": removable_unmounted,
        "trash_bytes": trash_bytes,
        "trash_items": trash_items,
        "has_udisksctl": shutil.which("udisksctl") is not None,
        "has_fstrim": shutil.which("fstrim") is not None,
    }


def mount_partition(dev_path: str) -> tuple[bool, str]:
    if not _is_safe_dev(dev_path):
        return False, "Invalid device path"
    if not shutil.which("udisksctl"):
        return False, "Install udisks2 (`udisksctl`) to mount drives cleanly"
    ok, out = _run_cmd(["udisksctl", "mount", "-b", dev_path], timeout=15.0)
    if ok:
        return True, out.strip() or f"Mounted {dev_path}"
    return False, out or f"Failed to mount {dev_path}"


def eject_drive(dev_path: str, parent_disk: str = "", power_off: bool = True) -> tuple[bool, str]:
    if not _is_safe_dev(dev_path):
        return False, "Invalid device path"
    if not shutil.which("udisksctl"):
        return False, "Install udisks2 (`udisksctl`) to safely eject drives"

    ok_u, out_u = _run_cmd(["udisksctl", "unmount", "-b", dev_path], timeout=15.0)
    if not ok_u and "not mounted" not in out_u.lower():
        return False, out_u or f"Failed to unmount {dev_path}"

    if power_off and parent_disk and _is_safe_dev(parent_disk):
        ok_p, out_p = _run_cmd(["udisksctl", "power-off", "-b", parent_disk], timeout=10.0)
        if ok_p:
            return True, f"Safely ejected {os.path.basename(parent_disk)}. Safe to unplug."
        return True, f"Unmounted {os.path.basename(dev_path)} ({out_p})"

    return True, f"Unmounted {os.path.basename(dev_path)}"


def power_off_disk(parent_disk: str) -> tuple[bool, str]:
    if not _is_safe_dev(parent_disk):
        return False, "Invalid disk path"
    if not shutil.which("udisksctl"):
        return False, "Install udisks2 (`udisksctl`) to power off drives"
    ok, out = _run_cmd(["udisksctl", "power-off", "-b", parent_disk], timeout=10.0)
    if ok:
        return True, f"Safely powered off {os.path.basename(parent_disk)}. Safe to unplug."
    return False, out or "Could not power off drive"


def empty_trash() -> tuple[bool, str]:
    trash_root = os.path.realpath(os.path.expanduser("~/.local/share/Trash"))
    removed = 0
    errors: list[str] = []
    for sub in ("files", "info"):
        sub_dir = os.path.join(trash_root, sub)
        if os.path.islink(sub_dir) or not os.path.isdir(sub_dir):
            continue
        sub_real = os.path.realpath(sub_dir)
        if not (sub_real == trash_root or sub_real.startswith(trash_root + os.sep)):
            continue

        def _on_rm_error(func, path, _exc):
            # Only chmod parent dir / non-symlink path strictly inside this Trash subdirectory
            parent = os.path.dirname(path)
            try:
                p_real = os.path.realpath(parent)
                if p_real == sub_real or p_real.startswith(sub_real + os.sep):
                    os.chmod(parent, 0o700)
                if not os.path.islink(path):
                    t_real = os.path.realpath(path)
                    if t_real == sub_real or t_real.startswith(sub_real + os.sep):
                        os.chmod(path, 0o700)
                func(path)
            except OSError as retry_err:
                errors.append(str(retry_err))

        rm_kw = {"onexc": _on_rm_error} if sys.version_info >= (3, 12) else {"onerror": _on_rm_error}
        try:
            with os.scandir(sub_dir) as it:
                for entry in it:
                    target = os.path.join(sub_dir, entry.name)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            shutil.rmtree(target, **rm_kw)
                        else:
                            os.unlink(target)
                        if sub == "files" and not os.path.lexists(target):
                            removed += 1
                    except OSError as e:
                        errors.append(str(e))
        except OSError as e:
            errors.append(str(e))
    if errors:
        return False, f"Emptied {removed} item(s), some files could not be removed: {errors[0]}"
    return True, f"Emptied Trash ({removed} item(s) removed)"


def run_ssd_trim() -> tuple[bool, str]:
    if not shutil.which("fstrim"):
        return False, "fstrim (util-linux) is not installed"
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to run fstrim"
    ok, out = _run_cmd(["pkexec", "fstrim", "-av"], timeout=90.0)
    if not ok:
        if "dismissed" in out.lower() or "not authorized" in out.lower():
            return False, "Authentication cancelled"
        return False, out or "fstrim failed"
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if lines:
        return True, f"TRIM complete: {lines[0]}" + (f" (+{len(lines) - 1} more)" if len(lines) > 1 else "")
    return True, "SSD TRIM complete"
