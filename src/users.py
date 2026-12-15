"""User account, hostname, login shell, and groups backend for arch-gtk."""
import grp
import logging
import os
import pwd
import re
import shutil
import socket
import subprocess

import pkg_install

log = logging.getLogger(__name__)

_HOSTNAME_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
_SKIP_SHELLS = {"rbash", "git-shell", "nologin", "false", "systemd-home-fallback-shell"}


_C_ENV = {**os.environ, "LC_ALL": "C"}


def _run_cmd(args: list[str], timeout: float = 15.0) -> tuple[bool, str]:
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


def list_login_shells(current_shell: str = "") -> list[dict]:
    """Read real interactive login shells from /etc/shells, deduplicated cleanly by name."""
    by_name: dict[str, str] = {}
    cur_base = os.path.basename(current_shell) if current_shell else ""

    if os.path.isfile("/etc/shells"):
        try:
            with open("/etc/shells", "r", errors="replace") as f:
                for line in f:
                    p = line.strip()
                    if not p or p.startswith("#") or not os.path.isfile(p):
                        continue
                    base = os.path.basename(p)
                    if base in _SKIP_SHELLS:
                        continue
                    # Prefer exact current_shell path if basename matches, else prefer /usr/bin/*
                    if base not in by_name:
                        by_name[base] = p
                    elif p == current_shell:
                        by_name[base] = p
                    elif by_name[base] != current_shell and p.startswith("/usr/bin/"):
                        by_name[base] = p
        except OSError:
            pass

    if current_shell and cur_base and cur_base not in by_name:
        by_name[cur_base] = current_shell

    return [{"name": k, "path": v} for k, v in sorted(by_name.items(), key=lambda kv: kv[0].lower())]


def get_user_state() -> dict:
    """Read current user profile, UID, home, shell, groups, and system hostname."""
    uid = os.getuid()
    try:
        pw = pwd.getpwuid(uid)
        username = pw.pw_name
        full_name = (pw.pw_gecos.split(",")[0] if pw.pw_gecos else "").strip() or username
        home = pw.pw_dir
        shell = pw.pw_shell
        primary_gid = pw.pw_gid
    except KeyError:
        username = os.environ.get("USER", "user")
        full_name = username
        home = os.path.expanduser("~")
        shell = os.environ.get("SHELL", "/bin/bash")
        primary_gid = os.getgid()

    groups: list[str] = []
    try:
        gids = set(os.getgroups()) | {primary_gid}
        for gid in gids:
            try:
                groups.append(grp.getgrgid(gid).gr_name)
            except KeyError:
                pass
        for g in grp.getgrall():
            if username in g.gr_mem and g.gr_name not in groups:
                groups.append(g.gr_name)
    except Exception:
        pass

    groups = sorted(set(groups), key=lambda g: (g != "wheel", g.lower()))
    is_admin = "wheel" in groups or "sudo" in groups or uid == 0

    hostname = socket.gethostname()
    if shutil.which("hostnamectl"):
        ok, out = _run_cmd(["hostnamectl", "--static"], timeout=3.0)
        if ok and out:
            hostname = out

    return {
        "username": username,
        "full_name": full_name,
        "uid": uid,
        "home": home,
        "shell": shell,
        "shells": list_login_shells(shell),
        "groups": groups,
        "is_admin": is_admin,
        "hostname": hostname,
        "has_hostnamectl": shutil.which("hostnamectl") is not None,
    }


def validate_hostname(hostname: str) -> tuple[bool, str]:
    h = hostname.strip()
    if not h:
        return False, "Hostname cannot be empty"
    if not _HOSTNAME_RE.match(h):
        return False, "Use only letters, numbers, and hyphens (cannot start or end with a hyphen)"
    return True, h


def set_hostname(hostname: str) -> tuple[bool, str]:
    ok_v, clean = validate_hostname(hostname)
    if not ok_v:
        return False, clean
    if not shutil.which("hostnamectl"):
        return False, "hostnamectl is not available"

    ok, out = _run_cmd(["hostnamectl", "set-hostname", clean], timeout=25.0)
    if ok:
        return True, f"Hostname changed to '{clean}'"
    low = out.lower()
    if "dismissed" in low or "cancelled" in low or "canceled" in low:
        return False, "Authentication cancelled"
    if shutil.which("pkexec"):
        ok2, out2 = _run_cmd(["pkexec", "hostnamectl", "set-hostname", clean], timeout=90.0)
        if ok2:
            return True, f"Hostname changed to '{clean}'"
        if "dismissed" in out2.lower() or "not authorized" in out2.lower():
            return False, "Authentication cancelled"
        return False, out2 or out
    return False, out or "Could not change hostname"


def set_login_shell(username: str, shell_path: str) -> tuple[bool, str]:
    """Change the current user's default login shell via pkexec chsh (validated against /etc/shells)."""
    all_valid_shells: set[str] = set()
    try:
        with open("/etc/shells", "r") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#"):
                    all_valid_shells.add(s)
    except OSError:
        all_valid_shells = {s["path"] for s in list_login_shells()}
    if shell_path not in all_valid_shells:
        return False, "Selected shell is not listed in /etc/shells"
    if not shutil.which("chsh"):
        return False, "chsh is not installed"
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to change login shell"

    try:
        real_user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return False, "Could not determine current user"

    ok, out = _run_cmd(["pkexec", "chsh", "-s", shell_path, "--", real_user], timeout=90.0)
    if ok:
        return True, f"Default shell set to {os.path.basename(shell_path)} (applies on next login)"
    if "dismissed" in out.lower() or "not authorized" in out.lower():
        return False, "Authentication cancelled"
    return False, out or "Could not change login shell"


def launch_password_change_in_terminal() -> tuple[bool, str]:
    """Open an interactive terminal running `passwd` so passwords are never handled by the GUI."""
    return pkg_install.launch_in_terminal("passwd")
