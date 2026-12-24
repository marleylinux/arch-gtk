"""System information and telemetry retrieval for arch-gtk."""
import logging
import os
import platform
import re
import socket
import subprocess

log = logging.getLogger(__name__)

_DMI_PLACEHOLDERS = {
    "system product name",
    "system version",
    "to be filled by o.e.m.",
    "default string",
    "not specified",
    "none",
    "invalid",
    "unknown",
    "n/a",
}


def get_os_info() -> dict:
    """Read distro details from /etc/os-release."""
    info = {
        "name": "Linux",
        "version": "",
        "pretty_name": "Linux",
        "logo": "linux",
        "id": "linux",
        "id_like": "",
    }
    if os.path.exists("/etc/os-release"):
        try:
            with open("/etc/os-release", "r") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    v = v.strip("\"'")
                    if k == "NAME":
                        info["name"] = v
                    elif k == "VERSION":
                        info["version"] = v
                    elif k == "PRETTY_NAME":
                        info["pretty_name"] = v
                    elif k == "LOGO":
                        info["logo"] = v
                    elif k == "ID":
                        info["id"] = v
                    elif k == "ID_LIKE":
                        info["id_like"] = v
        except Exception as e:
            log.debug("Failed to parse /etc/os-release: %s", e)
    return info


def get_host_info() -> str:
    """Read machine model name from sysfs DMI or device tree."""
    product = None
    version = None
    try:
        if os.path.exists("/sys/devices/virtual/dmi/id/product_name"):
            with open("/sys/devices/virtual/dmi/id/product_name", "r") as f:
                product = f.read().strip()
        if os.path.exists("/sys/devices/virtual/dmi/id/product_version"):
            with open("/sys/devices/virtual/dmi/id/product_version", "r") as f:
                version = f.read().strip()
    except Exception:
        pass

    if product and product.lower() not in _DMI_PLACEHOLDERS:
        if version and version.lower() not in _DMI_PLACEHOLDERS:
            return f"{product} ({version})"
        return product

    try:
        dt_path = "/sys/firmware/devicetree/base/model"
        if os.path.exists(dt_path):
            with open(dt_path, "r") as f:
                return f.read().strip().replace("\x00", "")
    except Exception:
        pass

    return platform.node() or "Generic Hardware"


def get_uptime_raw() -> float:
    try:
        with open("/proc/uptime", "r") as f:
            return float(f.readline().split()[0])
    except Exception:
        return 0.0


def get_uptime_str() -> str:
    seconds = get_uptime_raw()
    if seconds <= 0.0:
        return "Unknown"

    days = int(seconds // 86400)
    hours = int((seconds % 86400) // 3600)
    minutes = int((seconds % 3600) // 60)

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


def get_shell() -> str:
    shell_path = os.environ.get("SHELL")
    if not shell_path:
        try:
            import pwd
            shell_path = pwd.getpwuid(os.getuid()).pw_shell
        except Exception:
            shell_path = "/bin/sh"

    shell_name = os.path.basename(shell_path)

    version = ""
    if shell_name not in ("sh", "dash", "ash"):
        try:
            res = subprocess.run([shell_path, "--version"], capture_output=True, text=True, timeout=0.5)
            output = res.stdout.strip() or res.stderr.strip()
            match = re.search(r"\d+\.\d+(\.\d+)?", output)
            if match:
                version = match.group(0)
        except Exception:
            pass

    return f"{shell_name} {version}" if version else shell_name


def get_de_wm() -> tuple[str, str]:
    """Detect Desktop Environment and Window Manager / Compositor."""
    raw_de = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or ""
    de_upper = raw_de.upper()
    if "BUDGIE" in de_upper:
        de = "Budgie"
    elif "CINNAMON" in de_upper:
        de = "Cinnamon"
    elif "MATE" in de_upper:
        de = "MATE"
    elif "XFCE" in de_upper:
        de = "XFCE"
    elif "LXQT" in de_upper:
        de = "LXQt"
    elif "COSMIC" in de_upper:
        de = "COSMIC"
    elif "KDE" in de_upper or "PLASMA" in de_upper:
        de = "KDE Plasma"
    elif "GNOME" in de_upper:
        de = "GNOME"
    elif "HYPRLAND" in de_upper:
        de = "Hyprland"
    elif "SWAY" in de_upper:
        de = "Sway"
    elif "NIRI" in de_upper:
        de = "Niri"
    elif "RIVER" in de_upper:
        de = "River"
    elif "WAYFIRE" in de_upper:
        de = "Wayfire"
    elif "LABWC" in de_upper:
        de = "labwc"
    elif raw_de:
        de = raw_de.split(":")[0]
    else:
        de = "Unknown DE"

    wm = "Unknown WM"
    # Fast environment hints first
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        wm = "Hyprland"
    elif os.environ.get("NIRI_SOCKET"):
        wm = "Niri"
    elif os.environ.get("SWAYSOCK"):
        wm = "Sway"
    elif os.environ.get("I3SOCK"):
        wm = "i3wm"
    elif os.environ.get("WAYFIRE_CONFIG_FILE"):
        wm = "Wayfire"

    if wm == "Unknown WM":
        try:
            my_uid = os.getuid()
            processes = set()
            for pid_str in os.listdir("/proc"):
                if pid_str.isdigit():
                    try:
                        if os.stat(f"/proc/{pid_str}").st_uid != my_uid:
                            continue
                        with open(f"/proc/{pid_str}/comm", "r") as f:
                            processes.add(f.read().strip().lower())
                    except Exception:
                        pass

            known_wms = [
                ("hyprland", "Hyprland"),
                ("niri", "Niri"),
                ("swayfx", "SwayFX"),
                ("sway", "Sway"),
                ("river", "River"),
                ("labwc", "labwc"),
                ("wayfire", "Wayfire"),
                ("dwl", "dwl"),
                ("cosmic-comp", "COSMIC"),
                ("kwin_wayland", "KWin (Wayland)"),
                ("kwin_x11", "KWin (X11)"),
                ("kwin", "KWin"),
                ("gnome-shell", "Mutter"),
                ("mutter", "Mutter"),
                ("budgie-wm", "Budgie WM"),
                ("cinnamon", "Muffin"),
                ("muffin", "Muffin"),
                ("marco", "Marco"),
                ("xfwm4", "Xfwm4"),
                ("i3", "i3wm"),
                ("bspwm", "bspwm"),
                ("awesome", "AwesomeWM"),
                ("qtile", "Qtile"),
                ("openbox", "Openbox"),
                ("fluxbox", "Fluxbox"),
                ("dwm", "dwm"),
                ("weston", "Weston"),
            ]
            for proc_name, nice_name in known_wms:
                if proc_name in processes:
                    wm = nice_name
                    break
        except Exception:
            pass

    session_type = os.environ.get("XDG_SESSION_TYPE")
    if session_type:
        session_cap = session_type.capitalize()
        if wm != "Unknown WM" and session_cap.lower() not in wm.lower():
            wm = f"{wm} ({session_cap})"

    return de, wm


def count_packages() -> str:
    """Count installed packages for common Linux package managers."""
    counts = []

    # Pacman (Arch) — directories only so ALPM_DB_VERSION is not counted
    pacman_dir = "/var/lib/pacman/local"
    if os.path.isdir(pacman_dir):
        try:
            dirs = [
                d for d in os.listdir(pacman_dir)
                if not d.startswith(".") and os.path.isdir(os.path.join(pacman_dir, d))
            ]
            if dirs:
                counts.append(f"{len(dirs)} (pacman)")
        except Exception:
            pass

    # Dpkg (Debian/Ubuntu) — count only installed packages
    if os.path.exists("/var/lib/dpkg/status"):
        try:
            count = 0
            with open("/var/lib/dpkg/status", "r") as f:
                for line in f:
                    if line.strip() == "Status: install ok installed":
                        count += 1
            if count > 0:
                counts.append(f"{count} (dpkg)")
        except Exception:
            pass

    # RPM (Fedora/RHEL)
    if os.path.exists("/var/lib/rpm"):
        try:
            res = subprocess.run(["rpm", "-qa"], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0:
                count = len(res.stdout.strip().splitlines())
                if count > 0:
                    counts.append(f"{count} (rpm)")
        except Exception:
            pass

    # Flatpak
    flatpak_count = 0
    for fp_dir in ("/var/lib/flatpak/app", os.path.expanduser("~/.local/share/flatpak/app")):
        if os.path.isdir(fp_dir):
            try:
                flatpak_count += len(os.listdir(fp_dir))
            except Exception:
                pass
    if flatpak_count > 0:
        counts.append(f"{flatpak_count} (flatpak)")

    # Snap
    snap_dir = "/var/lib/snapd/snaps"
    if os.path.isdir(snap_dir):
        try:
            snaps = [f for f in os.listdir(snap_dir) if f.endswith(".snap")]
            if snaps:
                counts.append(f"{len(snaps)} (snap)")
        except Exception:
            pass

    return ", ".join(counts) if counts else "Unknown"


def get_terminal() -> str:
    """Detect the parent terminal emulator, or return Desktop when launched from a GUI."""
    term_program = os.environ.get("TERM_PROGRAM")
    if term_program:
        return term_program

    nicenames = {
        "ptyxis": "Ptyxis",
        "ghostty": "Ghostty",
        "gnome-terminal": "GNOME Terminal",
        "kgx": "GNOME Console",
        "kitty": "Kitty",
        "alacritty": "Alacritty",
        "konsole": "Konsole",
        "wezterm": "WezTerm",
        "foot": "Foot",
        "xfce4-terminal": "XFCE Terminal",
        "xterm": "Xterm",
        "tilix": "Tilix",
        "rio": "Rio",
        "st": "st",
    }
    wrappers = {"bash", "zsh", "fish", "sh", "dash", "python3", "python", "sudo", "env", "app.py", "arch-gtk"}
    non_terminals = {
        "systemd", "init", "hyprland", "sway", "swayfx", "niri", "river", "wayfire",
        "labwc", "dwl", "i3", "bspwm", "awesome", "openbox", "xfwm4", "xfce4-panel",
        "cinnamon", "gnome-shell", "plasmashell", "kwin_wayland", "kwin_x11",
        "dbus-daemon", "rofi", "wofi", "fuzzel", "tofi", "walker", "dmenu",
        "waybar", "uwsm", "ags", "quickshell",
    }

    try:
        ppid = os.getppid()
        visited = set()
        for _ in range(10):
            if ppid in visited or ppid <= 1:
                break
            visited.add(ppid)

            comm_path = f"/proc/{ppid}/comm"
            if not os.path.exists(comm_path):
                break

            with open(comm_path, "r") as f:
                comm = f.read().strip()

            comm_lower = comm.lower()
            if comm_lower in wrappers:
                status_path = f"/proc/{ppid}/status"
                if os.path.exists(status_path):
                    next_ppid = 0
                    with open(status_path, "r") as f:
                        for line in f:
                            if line.startswith("PPid:"):
                                next_ppid = int(line.split()[1])
                                break
                    ppid = next_ppid
                else:
                    break
            elif comm_lower in non_terminals:
                return "Desktop"
            else:
                if comm_lower in nicenames:
                    return nicenames[comm_lower]
                for k, v in nicenames.items():
                    if len(k) >= 4 and k in comm_lower:
                        return v
                return comm.capitalize()
    except Exception:
        pass

    term_env = os.environ.get("TERM", "")
    if term_env and term_env not in ("dumb", "linux"):
        return term_env
    return "Desktop"


def get_cpu_info() -> dict:
    """Get CPU model name and physical/logical core counts."""
    cpu = {
        "model": "Unknown CPU",
        "cores_logical": os.cpu_count() or 1,
        "cores_physical": 1,
    }

    if os.path.exists("/proc/cpuinfo"):
        try:
            core_pairs = set()
            cur_phys = "0"
            model_name = ""
            fallback_model = ""
            with open("/proc/cpuinfo", "r") as f:
                for line in f:
                    if ":" not in line:
                        continue
                    key, val = [x.strip() for x in line.split(":", 1)]
                    key_low = key.lower()
                    if key_low == "model name" and not model_name and val:
                        name = val.replace("(R)", "").replace("(TM)", "")
                        name = name.replace("Processor", "").replace("CPU", "")
                        model_name = re.sub(r"\s+", " ", name).strip()
                    elif key_low in ("hardware", "model") and not fallback_model and val and not val.isdigit():
                        name = val.replace("(R)", "").replace("(TM)", "")
                        name = name.replace("Processor", "").replace("CPU", "")
                        fallback_model = re.sub(r"\s+", " ", name).strip()
                    elif key_low == "physical id":
                        cur_phys = val
                    elif key_low == "core id":
                        core_pairs.add((cur_phys, val))
            if model_name or fallback_model:
                cpu["model"] = model_name or fallback_model
            cpu["cores_physical"] = len(core_pairs) if core_pairs else cpu["cores_logical"]
        except Exception:
            pass

    if cpu["model"] == "Unknown CPU":
        cpu["model"] = platform.processor() or "Generic Processor"

    return cpu


def get_gpus() -> list[str]:
    gpus = []
    try:
        res = subprocess.run(["lspci"], capture_output=True, text=True, timeout=0.5)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if "VGA compatible controller" in line or "3D controller" in line or "Display controller" in line:
                    parts = line.split(":", 2)
                    if len(parts) >= 3:
                        gpu_name = parts[2].strip()
                        gpu_name = re.sub(r"\[AMD/ATI\]", "", gpu_name)
                        gpu_name = re.sub(r"Corporation", "", gpu_name)
                        gpu_name = re.sub(r"Technologies Inc", "", gpu_name)
                        gpu_name = gpu_name.replace("Advanced Micro Devices, Inc. ", "AMD ")
                        gpu_name = re.sub(r"\(rev \w+\)", "", gpu_name)
                        gpu_name = re.sub(r"\s+", " ", gpu_name).strip()
                        if gpu_name:
                            gpus.append(gpu_name)
    except Exception:
        pass

    if not gpus and os.path.exists("/sys/class/drm"):
        try:
            for card in sorted(os.listdir("/sys/class/drm")):
                if card.startswith("card") and "-" not in card:
                    uevent_path = f"/sys/class/drm/{card}/device/uevent"
                    if os.path.exists(uevent_path):
                        with open(uevent_path, "r") as f:
                            content = f.read()
                        match = re.search(r"PCI_SLOT_NAME=(.+)", content)
                        if match:
                            gpus.append(f"GPU (PCI {match.group(1)})")
        except Exception:
            pass

    if not gpus:
        gpus.append("Software Rasterizer / Unknown GPU")

    seen = set()
    return [x for x in gpus if not (x in seen or seen.add(x))]


def get_memory_and_swap_info() -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Read RAM and swap usage in a single pass over /proc/meminfo."""
    mem_total = 0.0
    mem_avail = 0.0
    swap_total = 0.0
    swap_free = 0.0
    if os.path.exists("/proc/meminfo"):
        try:
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        mem_total = float(line.split()[1]) * 1024
                    elif line.startswith("MemAvailable:"):
                        mem_avail = float(line.split()[1]) * 1024
                    elif line.startswith("SwapTotal:"):
                        swap_total = float(line.split()[1]) * 1024
                    elif line.startswith("SwapFree:"):
                        swap_free = float(line.split()[1]) * 1024
        except Exception:
            pass

    gib = 1024 ** 3
    if mem_total > 0.0:
        mem_used = max(0.0, mem_total - mem_avail)
        mem_info = (mem_used / gib, mem_total / gib, (mem_used / mem_total) * 100.0)
    else:
        mem_info = (0.0, 0.0, 0.0)

    if swap_total > 0.0:
        swap_used = max(0.0, swap_total - swap_free)
        swap_info = (swap_used / gib, swap_total / gib, (swap_used / swap_total) * 100.0)
    else:
        swap_info = (0.0, 0.0, 0.0)

    return mem_info, swap_info


def get_memory_info() -> tuple[float, float, float]:
    return get_memory_and_swap_info()[0]


def get_disk_info() -> tuple[float, float, float]:
    try:
        stat = os.statvfs("/")
        total = stat.f_blocks * stat.f_frsize
        free = stat.f_bfree * stat.f_frsize
        avail = stat.f_bavail * stat.f_frsize
        used = total - free

        total_gb = total / (1024 ** 3)
        used_gb = used / (1024 ** 3)
        percent = (used / (used + avail)) * 100.0 if (used + avail) > 0 else 0.0
        return used_gb, total_gb, percent
    except Exception:
        return 0.0, 0.0, 0.0


def get_battery_info() -> tuple[int | None, str]:
    power_path = "/sys/class/power_supply"
    if os.path.exists(power_path):
        try:
            for supply in sorted(os.listdir(power_path)):
                if supply.startswith("BAT") or "battery" in supply.lower():
                    scope_path = f"{power_path}/{supply}/scope"
                    if os.path.exists(scope_path):
                        try:
                            with open(scope_path, "r") as f:
                                if f.read().strip().lower() == "device":
                                    continue
                        except Exception:
                            pass
                    cap_path = f"{power_path}/{supply}/capacity"
                    stat_path = f"{power_path}/{supply}/status"
                    if os.path.exists(cap_path):
                        try:
                            with open(cap_path, "r") as f:
                                cap = int(f.read().strip())
                            status = "Unknown"
                            if os.path.exists(stat_path):
                                with open(stat_path, "r") as f:
                                    status = f.read().strip()
                            return cap, status
                        except Exception:
                            continue
        except Exception:
            pass
    return None, "No Battery"


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def get_live_cpu_utilization() -> tuple[float, float]:
    try:
        with open("/proc/stat", "r") as f:
            line = f.readline()
        if line.startswith("cpu "):
            parts = [float(x) for x in line.split()[1:]]
            idle = parts[3] + parts[4]
            total = sum(parts)
            return idle, total
    except Exception:
        pass
    return 0.0, 0.0


def get_cpu_temp() -> float | None:
    """Read CPU package/die temperature from hwmon, preferring real CPU drivers over acpitz."""
    preferred_labels = ("tctl", "tdie", "package id 0", "cpu")
    driver_priority = {"k10temp": 0, "zenpower": 0, "coretemp": 0, "fam15h_power": 1, "acpitz": 2}
    best_prio = 99
    best_temp: float | None = None
    try:
        hwmon = "/sys/class/hwmon"
        if os.path.exists(hwmon):
            for hdir in sorted(os.listdir(hwmon)):
                base = f"{hwmon}/{hdir}"
                name_path = f"{base}/name"
                if not os.path.exists(name_path):
                    continue
                try:
                    with open(name_path, "r") as f:
                        name = f.read().strip()
                except Exception:
                    continue
                prio = driver_priority.get(name)
                if prio is None or prio >= best_prio:
                    continue

                inputs = sorted(
                    fn for fn in os.listdir(base)
                    if fn.startswith("temp") and fn.endswith("_input")
                )
                fallback_temp = None
                preferred_temp = None
                for fn in inputs:
                    prefix = fn[:-6]  # strip _input
                    label_path = f"{base}/{prefix}_label"
                    label = ""
                    if os.path.exists(label_path):
                        try:
                            with open(label_path, "r") as f:
                                label = f.read().strip().lower()
                        except Exception:
                            pass
                    try:
                        with open(f"{base}/{fn}", "r") as f:
                            temp_c = float(f.read().strip()) / 1000.0
                    except Exception:
                        continue
                    if fallback_temp is None:
                        fallback_temp = temp_c
                    if any(pref in label for pref in preferred_labels):
                        preferred_temp = temp_c
                        break
                chosen = preferred_temp if preferred_temp is not None else fallback_temp
                if chosen is not None:
                    best_prio = prio
                    best_temp = chosen
                    if best_prio == 0:
                        return best_temp
    except Exception:
        pass
    return best_temp


def get_live_cpu_clocks() -> list[float]:
    freqs = []
    try:
        base_dir = "/sys/devices/system/cpu"
        if os.path.exists(base_dir):
            cpu_dirs = sorted(
                [d for d in os.listdir(base_dir) if re.match(r"^cpu\d+$", d)],
                key=lambda x: int(x[3:]),
            )
            for cpu in cpu_dirs:
                path = f"{base_dir}/{cpu}/cpufreq/scaling_cur_freq"
                if os.path.exists(path):
                    try:
                        with open(path, "r") as f:
                            freqs.append(float(f.read().strip()) / 1000.0)
                    except Exception:
                        pass
    except Exception:
        pass

    if not freqs:
        try:
            with open("/proc/cpuinfo", "r") as f:
                for line in f:
                    if line.strip().startswith("cpu MHz"):
                        try:
                            freqs.append(float(line.split(":", 1)[1].strip()))
                        except ValueError:
                            pass
        except Exception:
            pass
    return freqs


def get_swap_info() -> tuple[float, float, float]:
    return get_memory_and_swap_info()[1]


def get_cpu_governor_driver() -> tuple[str, str]:
    gov = "Unknown"
    driver = "Unknown"
    try:
        gov_path = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
        driver_path = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver"
        if os.path.exists(gov_path):
            with open(gov_path, "r") as f:
                gov = f.read().strip()
        if os.path.exists(driver_path):
            with open(driver_path, "r") as f:
                driver = f.read().strip()
    except Exception:
        pass
    return gov, driver


def get_disk_models() -> list[str]:
    """Find internal storage drives (NVMe, SATA, eMMC, virtio), skipping removable USB sticks."""
    models = []
    try:
        block_dir = "/sys/block"
        if os.path.exists(block_dir):
            for dev in sorted(os.listdir(block_dir)):
                if not dev.startswith(("nvme", "sd", "mmcblk", "vd")):
                    continue
                # Skip removable USB drives so primary storage shows first
                rem_path = f"{block_dir}/{dev}/removable"
                if os.path.exists(rem_path):
                    try:
                        with open(rem_path, "r") as f:
                            if f.read().strip() == "1":
                                continue
                    except Exception:
                        pass

                model_path = f"{block_dir}/{dev}/device/model"
                size_path = f"{block_dir}/{dev}/size"
                rotational_path = f"{block_dir}/{dev}/queue/rotational"

                model_name = dev.upper()
                if os.path.exists(model_path):
                    try:
                        with open(model_path, "r") as f:
                            raw = f.read().strip()
                        raw = raw.replace("SSD", "").replace("Solid State Drive", "")
                        raw = re.sub(r"\s+", " ", raw).strip()
                        if raw:
                            model_name = raw[:24] + "…" if len(raw) > 25 else raw
                    except Exception:
                        pass

                media_type = "SSD"
                if dev.startswith("nvme"):
                    media_type = "NVMe"
                elif os.path.exists(rotational_path):
                    try:
                        with open(rotational_path, "r") as f:
                            media_type = "HDD" if f.read().strip() == "1" else "SSD"
                    except Exception:
                        pass

                size_gb = 0.0
                if os.path.exists(size_path):
                    try:
                        with open(size_path, "r") as f:
                            size_gb = (float(f.read().strip()) * 512) / (1024 ** 3)
                    except Exception:
                        pass

                if size_gb > 0.1:
                    models.append(f"{model_name} ({size_gb:.0f}GB {media_type})")
    except Exception:
        pass
    return models if models else ["Generic Drive"]


def get_network_io() -> tuple[str, int, int]:
    """Find active network interface and cumulative rx/tx bytes since boot."""
    active_iface = "None"
    rx_bytes = 0
    tx_bytes = 0
    virtual_prefixes = ("lo", "docker", "virbr", "veth", "br-", "tailscale", "wg", "tun", "tap", "podman")
    try:
        if os.path.exists("/proc/net/dev"):
            with open("/proc/net/dev", "r") as f:
                lines = f.readlines()

            best_score = (-1, -1)
            for line in lines[2:]:
                if ":" not in line:
                    continue
                iface, data = line.split(":", 1)
                iface = iface.strip()
                if iface == "lo" or any(iface.startswith(p) for p in virtual_prefixes):
                    continue
                parts = data.split()
                if len(parts) >= 9:
                    try:
                        rx = int(parts[0])
                        tx = int(parts[8])
                        total = rx + tx
                    except ValueError:
                        continue
                    oper = ""
                    try:
                        with open(f"/sys/class/net/{iface}/operstate", "r") as sf:
                            oper = sf.read().strip().lower()
                    except OSError:
                        pass
                    is_up = 1 if oper == "up" else 0
                    if not is_up and total == 0:
                        continue
                    score = (is_up, total)
                    if score > best_score:
                        best_score = score
                        active_iface = iface
                        rx_bytes = rx
                        tx_bytes = tx
    except Exception:
        pass
    return active_iface, rx_bytes, tx_bytes


def format_bytes_short(num_bytes: float) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f}G"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f}M"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f}K"
    return f"{num_bytes:.0f}B"


def get_process_count() -> int:
    count = 0
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                count += 1
    except Exception:
        pass
    return count


def get_load_average() -> str:
    try:
        with open("/proc/loadavg", "r") as f:
            return ", ".join(f.read().split()[:3])
    except Exception:
        return "Unknown"


def get_all_system_stats() -> dict:
    """Collect all system overview and initial dashboard stats."""
    os_info = get_os_info()
    de, wm = get_de_wm()
    cpu = get_cpu_info()
    gpus = get_gpus()
    (used_mem, total_mem, mem_pct), (swap_used, swap_total, swap_pct) = get_memory_and_swap_info()
    used_disk, total_disk, disk_pct = get_disk_info()
    bat_pct, bat_status = get_battery_info()
    gov, driver = get_cpu_governor_driver()
    disks = get_disk_models()
    net_iface, net_rx, net_tx = get_network_io()
    proc_count = get_process_count()
    load_avg = get_load_average()

    return {
        "username": os.environ.get("USER") or os.environ.get("LOGNAME") or "user",
        "hostname": socket.gethostname() or "localhost",
        "os_pretty": os_info["pretty_name"],
        "os_id": os_info["id"],
        "os_id_like": os_info["id_like"],
        "os_logo": os_info["logo"],
        "host": get_host_info(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "uptime": get_uptime_str(),
        "packages": count_packages(),
        "shell": get_shell(),
        "de": de,
        "wm": wm,
        "terminal": get_terminal(),
        "cpu_model": cpu["model"],
        "cpu_cores_logical": cpu["cores_logical"],
        "cpu_cores_physical": cpu["cores_physical"],
        "gpus": gpus,
        "mem_used": used_mem,
        "mem_total": total_mem,
        "mem_pct": mem_pct,
        "disk_used": used_disk,
        "disk_total": total_disk,
        "disk_pct": disk_pct,
        "battery_pct": bat_pct,
        "battery_status": bat_status,
        "local_ip": get_local_ip(),
        "swap_used": swap_used,
        "swap_total": swap_total,
        "swap_pct": swap_pct,
        "cpu_governor": gov,
        "cpu_driver": driver,
        "disks": disks,
        "net_interface": net_iface,
        "net_rx": net_rx,
        "net_tx": net_tx,
        "process_count": proc_count,
        "load_avg": load_avg,
    }
