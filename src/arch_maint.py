"""Arch Linux package stats, safe update checks, cache/orphan maintenance, and history."""
import logging
import os
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse

import pkg_install

log = logging.getLogger(__name__)

MIRRORLIST_PATH = "/etc/pacman.d/mirrorlist"
_MIRROR_LINE_RE = re.compile(r"^\s*Server\s*=\s*(\S+)\s*$")

_PACMAN_LOG_RE = re.compile(
    r"^\[([^\]]+)\]\s+\[ALPM\]\s+(installed|upgraded|removed)\s+(\S+)\s+\((.+)\)$"
)


def is_pacman_available() -> bool:
    return shutil.which("pacman") is not None


def detect_aur_helper() -> str | None:
    for helper in ("yay", "paru"):
        if shutil.which(helper):
            return helper
    return None


def _run_cmd(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout, res.stderr
    except FileNotFoundError:
        return 127, "", f"{args[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "", "Command timed out"
    except Exception as e:
        return 1, "", str(e)


def format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f} GiB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MiB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KiB"
    return f"{num_bytes} B"


def _scan_pacman_cache() -> tuple[int, int]:
    """Return (total_bytes, pkg_file_count) inside /var/cache/pacman/pkg."""
    cache_dir = "/var/cache/pacman/pkg"
    total_bytes = 0
    file_count = 0
    if not os.path.isdir(cache_dir):
        return 0, 0
    try:
        with os.scandir(cache_dir) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False):
                    try:
                        total_bytes += entry.stat(follow_symlinks=False).st_size
                        if ".pkg.tar" in entry.name:
                            file_count += 1
                    except OSError:
                        pass
    except OSError:
        pass
    return total_bytes, file_count


def _scan_pacnew_files(root: str = "/etc", max_depth: int = 4) -> list[str]:
    """Find .pacnew / .pacsave files under /etc without crossing huge trees."""
    found: list[str] = []
    if not os.path.isdir(root):
        return found
    base_depth = root.rstrip("/").count("/")
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath.rstrip("/").count("/") - base_depth
            if depth >= max_depth:
                dirnames.clear()
            for fn in filenames:
                if fn.endswith((".pacnew", ".pacsave")):
                    found.append(os.path.join(dirpath, fn))
                    if len(found) >= 50:
                        return sorted(found)
    except OSError:
        pass
    return sorted(found)


def _parse_recent_pacman_log(path: str = "/var/log/pacman.log", limit: int = 20) -> list[dict]:
    """Read the tail of /var/log/pacman.log for recent install/upgrade/remove events."""
    if not os.path.isfile(path):
        return []
    entries: list[dict] = []
    try:
        # Read only the last ~64 KiB so huge logs open instantly
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            raw = f.read().decode("utf-8", errors="replace")
        for line in reversed(raw.splitlines()):
            m = _PACMAN_LOG_RE.match(line.strip())
            if not m:
                continue
            ts_raw, action, pkg, ver_detail = m.groups()
            ts_short = ts_raw[:16].replace("T", " ")
            entries.append({
                "time": ts_short,
                "action": action,
                "package": pkg,
                "detail": ver_detail,
            })
            if len(entries) >= limit:
                break
    except OSError:
        pass
    return entries


def parse_update_lines(text: str, source: str) -> list[dict]:
    """Parse lines like `pkg 1.0-1 -> 1.1-1` from checkupdates / yay -Qua / paru -Qua."""
    updates: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "->":
            updates.append({
                "name": parts[0],
                "old": parts[1],
                "new": parts[3],
                "source": source,
            })
    return updates


def get_arch_summary() -> dict:
    """Fast local snapshot of pacman stats, orphans, cache size, .pacnew files, and recent log."""
    if not is_pacman_available():
        return {
            "available": False,
            "error": "pacman was not found — this tab is designed for Arch-based distributions.",
        }

    rc_all, out_all, _ = _run_cmd(["pacman", "-Qq"], timeout=5.0)
    rc_exp, out_exp, _ = _run_cmd(["pacman", "-Qeq"], timeout=5.0)
    rc_for, out_for, _ = _run_cmd(["pacman", "-Qmq"], timeout=5.0)
    rc_orp, out_orp, _ = _run_cmd(["pacman", "-Qdtq"], timeout=5.0)

    total_pkgs = len(out_all.splitlines()) if rc_all == 0 else 0
    explicit_pkgs = len(out_exp.splitlines()) if rc_exp == 0 else 0
    foreign_pkgs = len(out_for.splitlines()) if rc_for == 0 else 0
    orphans = [ln.strip() for ln in out_orp.splitlines() if ln.strip()] if rc_orp == 0 else []

    cache_bytes, cache_files = _scan_pacman_cache()
    pacnew_files = _scan_pacnew_files()
    recent = _parse_recent_pacman_log()

    return {
        "available": True,
        "error": None,
        "aur_helper": detect_aur_helper(),
        "has_checkupdates": shutil.which("checkupdates") is not None,
        "has_paccache": shutil.which("paccache") is not None,
        "has_reflector": shutil.which("reflector") is not None,
        "total_packages": total_pkgs,
        "explicit_packages": explicit_pkgs,
        "foreign_packages": foreign_pkgs,
        "orphans": orphans,
        "cache_bytes": cache_bytes,
        "cache_files": cache_files,
        "pacnew_files": pacnew_files,
        "mirrors": get_active_mirrors(),
        "recent_activity": recent,
    }


def check_official_updates() -> dict:
    """Safely check official repo updates via checkupdates (isolated DB, never partial-upgrades)."""
    if not shutil.which("checkupdates"):
        return {
            "ok": False,
            "checked": False,
            "updates": [],
            "note": "Install pacman-contrib (`checkupdates`) to check official updates safely.",
        }

    rc, out, err = _run_cmd(["checkupdates"], timeout=35.0)
    if rc in (0, 2):
        updates = parse_update_lines(out, "Official")
        updates.sort(key=lambda u: u["name"].lower())
        return {"ok": True, "checked": True, "updates": updates, "note": ""}

    return {
        "ok": False,
        "checked": False,
        "updates": [],
        "note": (err or out or "checkupdates failed").strip(),
    }


def check_aur_updates() -> dict:
    """Check AUR updates via yay -Qua or paru -Qua."""
    helper = detect_aur_helper()
    if not helper:
        return {"ok": False, "checked": False, "updates": [], "note": ""}

    rc, out, err = _run_cmd([helper, "-Qua"], timeout=25.0)
    if rc in (0, 1):
        updates = parse_update_lines(out, f"AUR ({helper})")
        updates.sort(key=lambda u: u["name"].lower())
        return {"ok": True, "checked": True, "updates": updates, "note": ""}

    return {
        "ok": False,
        "checked": False,
        "updates": [],
        "note": (err or out or f"{helper} -Qua failed").strip(),
    }


def check_updates() -> dict:
    """Check both official repos and AUR and return a combined payload."""
    off = check_official_updates()
    aur = check_aur_updates()
    return {
        "ok": off["ok"],
        "official_checked": off["checked"],
        "aur_checked": aur["checked"],
        "official_updates": off["updates"],
        "aur_updates": aur["updates"],
        "updates": off["updates"] + aur["updates"],
        "note": off["note"] or aur["note"],
    }


def get_official_update_command() -> str:
    return "sudo pacman -Syu"


def get_aur_update_command() -> str | None:
    helper = detect_aur_helper()
    return f"{helper} -Sua" if helper else None


def launch_command_in_terminal(cmd_str: str) -> tuple[bool, str]:
    """Open an interactive terminal running a package command so prompts are never bypassed."""
    return pkg_install.launch_in_terminal(cmd_str)


def launch_official_update_in_terminal() -> tuple[bool, str]:
    """Upgrade official Arch repo packages strictly with pacman."""
    return launch_command_in_terminal(get_official_update_command())


def launch_aur_update_in_terminal() -> tuple[bool, str]:
    """Upgrade AUR packages only with yay -Sua / paru -Sua."""
    cmd = get_aur_update_command()
    if not cmd:
        return False, "No AUR helper (yay or paru) found."
    return launch_command_in_terminal(cmd)


def launch_reflector_in_terminal() -> tuple[bool, str]:
    """Refresh Arch mirrorlist interactively in terminal using reflector."""
    if not shutil.which("reflector"):
        return False, "reflector is not installed"
    return pkg_install.launch_in_terminal(
        "sudo reflector --latest 15 --protocol https --sort rate --save /etc/pacman.d/mirrorlist"
    )


# ── Pacman Mirrorlist Management (/etc/pacman.d/mirrorlist) ────────────────────


def parse_mirrorlist_text(text: str) -> list[dict]:
    """Parse active `Server = ...` entries from a pacman mirrorlist."""
    mirrors: list[dict] = []
    for idx, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _MIRROR_LINE_RE.match(line)
        if not m:
            continue
        url = m.group(1).strip()
        parsed = urlparse(url)
        host = parsed.netloc or url
        mirrors.append({
            "url": url,
            "host": host,
            "scheme": (parsed.scheme or "").lower(),
            "line_index": idx,
        })
    return mirrors


def get_active_mirrors(path: str = MIRRORLIST_PATH) -> list[dict]:
    """Read active mirrors from /etc/pacman.d/mirrorlist without needing root."""
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return parse_mirrorlist_text(f.read())
    except OSError:
        return []


def validate_mirror_url(raw_url: str) -> tuple[bool, str]:
    """Validate and normalize a pacman mirror URL (auto-appends /$repo/os/$arch if omitted)."""
    s = (raw_url or "").strip()
    if not s:
        return False, "Enter a mirror URL (e.g. https://geo.mirror.pkgbuild.com/$repo/os/$arch)"

    # Allow users to paste a full `Server = https://...` line directly
    m_srv = re.match(r"^Server\s*=\s*(.+)$", s, re.IGNORECASE)
    if m_srv:
        s = m_srv.group(1).strip()

    if any(ch.isspace() for ch in s) or any(ch in s for ch in ('"', "'", ";", "\n", "\r")):
        return False, "Mirror URL cannot contain spaces or quotes"

    parsed = urlparse(s)
    if parsed.scheme.lower() not in ("https", "http"):
        return False, "Mirror URL must start with https:// or http://"
    if not parsed.netloc or "." not in parsed.netloc:
        return False, "Enter a valid mirror domain (e.g. https://geo.mirror.pkgbuild.com)"

    if "$repo" not in s:
        s = s.rstrip("/") + "/$repo/os/$arch"
    return True, s


def _write_mirrorlist_privileged(new_content: str, path: str = MIRRORLIST_PATH) -> tuple[bool, str]:
    """Write /etc/pacman.d/mirrorlist atomically via Polkit, keeping a .bak backup."""
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to edit /etc/pacman.d/mirrorlist."

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix="arch-gtk-mirrorlist-", delete=False
        ) as tf:
            tf.write(new_content)
            tmp_path = tf.name

        rc, out, err = _run_cmd(
            [
                "pkexec",
                "sh",
                "-c",
                'cp -p "$2" "$2.bak" 2>/dev/null || true; install -m 644 -o root -g root "$1" "$2.tmp" && mv -f "$2.tmp" "$2"',
                "_",
                tmp_path,
                path,
            ],
            timeout=25.0,
        )
        if rc != 0:
            msg = (err or out).strip()
            if "dismissed" in msg.lower() or "not authorized" in msg.lower():
                return False, "Authentication cancelled"
            return False, msg or "Failed to update mirrorlist"
        return True, ""
    except OSError as e:
        return False, f"Failed to prepare mirrorlist update: {e}"
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def add_mirror(raw_url: str, path: str = MIRRORLIST_PATH) -> tuple[bool, str]:
    """Validate and prepend a new active mirror to /etc/pacman.d/mirrorlist."""
    ok_v, url_or_err = validate_mirror_url(raw_url)
    if not ok_v:
        return False, url_or_err
    url = url_or_err

    lines: list[str] = []
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError as e:
            return False, f"Could not read {path}: {e}"
    else:
        lines = ["## Arch Linux repository mirrorlist", "## Managed with arch-gtk", ""]

    existing = parse_mirrorlist_text("\n".join(lines))
    if any(m["url"] == url for m in existing):
        return False, "That mirror is already in your active mirrorlist"

    new_line = f"Server = {url}"
    if existing:
        lines.insert(existing[0]["line_index"], new_line)
    else:
        lines.append(new_line)

    ok_w, err_w = _write_mirrorlist_privileged("\n".join(lines) + "\n", path=path)
    if not ok_w:
        return False, err_w
    return True, f"Added mirror {urlparse(url).netloc}"


def remove_mirror(url: str, path: str = MIRRORLIST_PATH) -> tuple[bool, str]:
    """Remove an active mirror from /etc/pacman.d/mirrorlist (never removes the last active mirror)."""
    if not os.path.isfile(path):
        return False, f"{path} not found"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as e:
        return False, f"Could not read {path}: {e}"

    existing = parse_mirrorlist_text("\n".join(lines))
    if len(existing) <= 1:
        return False, "Cannot remove the last active mirror — pacman needs at least one mirror."

    target = next((m for m in existing if m["url"] == url), None)
    if target is None:
        return False, "Mirror not found in active mirrorlist"

    del lines[target["line_index"]]
    ok_w, err_w = _write_mirrorlist_privileged("\n".join(lines) + "\n", path=path)
    if not ok_w:
        return False, err_w
    return True, f"Removed mirror {target['host']}"


def move_mirror_to_top(url: str, path: str = MIRRORLIST_PATH) -> tuple[bool, str]:
    """Move an active mirror to top priority in /etc/pacman.d/mirrorlist."""
    if not os.path.isfile(path):
        return False, f"{path} not found"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as e:
        return False, f"Could not read {path}: {e}"

    existing = parse_mirrorlist_text("\n".join(lines))
    target = next((m for m in existing if m["url"] == url), None)
    if target is None:
        return False, "Mirror not found in active mirrorlist"
    first_idx = existing[0]["line_index"]
    if target["line_index"] == first_idx:
        return True, f"{target['host']} is already your top mirror"

    moved_line = lines.pop(target["line_index"])
    lines.insert(first_idx, moved_line)
    ok_w, err_w = _write_mirrorlist_privileged("\n".join(lines) + "\n", path=path)
    if not ok_w:
        return False, err_w
    return True, f"Moved {target['host']} to top priority"


def clean_pacman_cache() -> tuple[bool, str]:
    """Safely trim pacman cache keeping the last 3 versions via paccache (Polkit)."""
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to clean the package cache."
    if not shutil.which("paccache"):
        return False, "Install pacman-contrib (`paccache`) for safe cache trimming."

    before_bytes, _ = _scan_pacman_cache()
    rc, out, err = _run_cmd(["pkexec", "paccache", "-rk3"], timeout=45.0)
    if rc != 0:
        msg = (err or out).strip()
        if "dismissed" in msg.lower() or "not authorized" in msg.lower():
            return False, "Authentication cancelled"
        if "no candidate packages" in msg.lower():
            return True, "Cache is already clean (nothing to remove)"
        return False, msg or "paccache failed"

    after_bytes, _ = _scan_pacman_cache()
    freed = max(0, before_bytes - after_bytes)
    if freed > 0:
        return True, f"Cleaned cache — freed {format_size(freed)}"
    return True, "Cache is already clean (kept last 3 versions)"


def remove_orphan_packages(orphans: list[str]) -> tuple[bool, str]:
    """Remove verified orphan packages via pacman -Rns (Polkit)."""
    clean_names = [p.strip() for p in orphans if p.strip() and not p.startswith("-")]
    if not clean_names:
        return False, "No orphan packages to remove."
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to remove packages."

    rc, out, err = _run_cmd(
        ["pkexec", "pacman", "-Rns", "--noconfirm", "--", *clean_names],
        timeout=60.0,
    )
    if rc != 0:
        msg = (err or out).strip()
        if "dismissed" in msg.lower() or "not authorized" in msg.lower():
            return False, "Authentication cancelled"
        return False, msg or "Failed to remove orphan packages"
    return True, f"Removed {len(clean_names)} orphan package(s)"
