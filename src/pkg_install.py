"""Shared interactive terminal package installer helper for missing optional tools."""
import logging
import os
import re
import shlex
import shutil
import subprocess

from gi.repository import Gtk

log = logging.getLogger(__name__)

_SAFE_PKG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9@._+-]{0,63}$")
_SAFE_SVC_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9@._-]{0,63}$")


def launch_in_terminal(cmd_str: str) -> tuple[bool, str]:
    """Open an interactive terminal running a shell command so prompts are never bypassed."""
    shell_script = f'{cmd_str}; echo ""; read -p "Done. Press Enter to close..."'

    known = {
        "ptyxis": ["ptyxis", "--", "bash", "-c", shell_script],
        "ghostty": ["ghostty", "-e", "bash", "-c", shell_script],
        "kitty": ["kitty", "bash", "-c", shell_script],
        "alacritty": ["alacritty", "-e", "bash", "-c", shell_script],
        "foot": ["foot", "bash", "-c", shell_script],
        "konsole": ["konsole", "-e", "bash", "-c", shell_script],
        "kgx": ["kgx", "--", "bash", "-c", shell_script],
        "gnome-terminal": ["gnome-terminal", "--", "bash", "-c", shell_script],
        "wezterm": ["wezterm", "start", "--", "bash", "-c", shell_script],
        "xfce4-terminal": ["xfce4-terminal", "-x", "bash", "-c", shell_script],
        "xterm": ["xterm", "-e", "bash", "-c", shell_script],
    }

    order = list(known.keys())
    user_term_raw = (os.environ.get("TERMINAL") or "").strip()
    if user_term_raw:
        try:
            user_parts = shlex.split(user_term_raw)
        except ValueError:
            user_parts = [user_term_raw]
        if user_parts:
            user_bin = user_parts[0]
            user_base = os.path.basename(user_bin)
            if user_base in known and len(user_parts) == 1:
                if shutil.which(user_bin):
                    known[user_bin] = [user_bin] + known[user_base][1:]
                    if user_bin in order:
                        order.remove(user_bin)
                    order.insert(0, user_bin)
            elif shutil.which(user_bin):
                custom_key = user_term_raw
                known[custom_key] = user_parts + ["-e", "bash", "-c", shell_script]
                order.insert(0, custom_key)

    for key in order:
        binary = known[key][0]
        if shutil.which(binary):
            try:
                subprocess.Popen(known[key], start_new_session=True)
                return True, f"Opened {os.path.basename(binary)} running `{cmd_str}`"
            except Exception as e:
                log.warning("Failed to launch %s: %s", binary, e)

    return False, f"No terminal emulator found. Run `{cmd_str}` manually."


def build_install_command(
    packages: list[str],
    enable_service: str | None = None,
    *,
    aur: bool = False,
) -> tuple[bool, str]:
    """Build a safe interactive package install command for Arch (official or AUR, with dnf/apt fallback)."""
    clean_pkgs: list[str] = []
    for raw in packages:
        p = raw.strip()
        if not p or not _SAFE_PKG_RE.match(p):
            return False, "Invalid package name"
        clean_pkgs.append(p)
    if not clean_pkgs:
        return False, "Invalid package name"

    pkg_str = " ".join(clean_pkgs)
    if aur:
        helper = next((h for h in ("yay", "paru") if shutil.which(h)), None)
        if helper:
            cmd = f"{helper} -S --needed {pkg_str}"
        else:
            return False, f"Install {pkg_str} from the AUR (using yay or paru)."
    elif shutil.which("pacman"):
        cmd = f"sudo pacman -S --needed {pkg_str}"
    elif shutil.which("dnf"):
        cmd = f"sudo dnf install {pkg_str}"
    elif shutil.which("apt"):
        cmd = f"sudo apt install {pkg_str}"
    else:
        return False, f"Install {pkg_str} using your distribution's package manager."

    if enable_service:
        svc = enable_service.strip()
        if _SAFE_SVC_RE.match(svc) and shutil.which("systemctl"):
            cmd += f" && sudo systemctl enable --now {svc}"

    return True, cmd


def launch_package_install(
    packages: list[str],
    enable_service: str | None = None,
    *,
    aur: bool = False,
) -> tuple[bool, str]:
    """Open the user's terminal interactively to install missing optional package(s)."""
    ok, cmd = build_install_command(packages, enable_service=enable_service, aur=aur)
    if not ok:
        return False, cmd
    return launch_in_terminal(cmd)


def make_install_button(
    app,
    label: str,
    packages: list[str],
    *,
    enable_service: str | None = None,
    aur: bool = False,
    suggested: bool = True,
) -> Gtk.Button:
    """Create a clean pill button that launches an interactive terminal install for missing packages."""
    btn = Gtk.Button()
    inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    inner.append(Gtk.Image.new_from_icon_name("system-software-install-symbolic"))
    inner.append(Gtk.Label(label=label))
    btn.set_child(inner)
    btn.add_css_class("suggested-action" if suggested else "net-action-btn")
    btn.add_css_class("pill")
    btn.set_valign(Gtk.Align.CENTER)

    ok, cmd_preview = build_install_command(packages, enable_service=enable_service, aur=aur)
    if ok:
        btn.set_tooltip_text(f"Open terminal running `{cmd_preview}`")
    else:
        btn.set_tooltip_text(cmd_preview)

    def on_clicked(_b):
        _ok, msg = launch_package_install(packages, enable_service=enable_service, aur=aur)
        app._show_toast(msg)

    btn.connect("clicked", on_clicked)
    return btn
