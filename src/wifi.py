"""NetworkManager Internet backend (Ethernet, Wi-Fi, DNS, VPN/Tailscale) via nmcli."""
import ipaddress
import json
import logging
import os
import shutil
import subprocess
import threading
from typing import Callable

from gi.repository import GLib

log = logging.getLogger(__name__)
_C_ENV = {**os.environ, "LC_ALL": "C"}

DNS_PRESETS: list[tuple[str, str, str]] = [
    ("auto", "Automatic (DHCP)", ""),
    ("cloudflare", "Cloudflare (1.1.1.1)", "1.1.1.1 1.0.0.1"),
    ("quad9", "Quad9 (9.9.9.9)", "9.9.9.9 149.112.112.112"),
    ("google", "Google (8.8.8.8)", "8.8.8.8 8.8.4.4"),
    ("mullvad", "Mullvad (194.242.2.2)", "194.242.2.2"),
]


def is_nmcli_available() -> bool:
    return shutil.which("nmcli") is not None


def _run_nmcli(*args: str, timeout: float = 15.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["nmcli", *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=_C_ENV,
        )
        if res.returncode == 0:
            return True, res.stdout
        err = (res.stderr or res.stdout).strip()
        return False, err
    except FileNotFoundError:
        return False, "nmcli not found (install networkmanager)"
    except subprocess.TimeoutExpired:
        return False, "NetworkManager request timed out"
    except Exception as e:
        return False, str(e)


def _split_nmcli_line(line: str) -> list[str]:
    """Split a terse `nmcli -t -e yes` line on unescaped colons and unescape values."""
    fields: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            buf.append(line[i + 1])
            i += 2
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    fields.append("".join(buf))
    return fields


def signal_icon_name(signal: int) -> str:
    if signal >= 80:
        return "network-wireless-signal-excellent-symbolic"
    if signal >= 55:
        return "network-wireless-signal-good-symbolic"
    if signal >= 30:
        return "network-wireless-signal-ok-symbolic"
    if signal > 0:
        return "network-wireless-signal-weak-symbolic"
    return "network-wireless-signal-none-symbolic"


def format_frequency_band(freq_str: str) -> str:
    """Convert nmcli frequency like '5180 MHz' into a clean band label."""
    if not freq_str:
        return ""
    digits = "".join(ch for ch in freq_str if ch.isdigit())
    if not digits:
        return ""
    mhz = int(digits)
    if mhz >= 5900:
        return "6 GHz"
    if mhz >= 4900:
        return "5 GHz"
    if mhz >= 2400:
        return "2.4 GHz"
    return f"{mhz} MHz"


def _clean_security(sec: str) -> str:
    sec = (sec or "").strip()
    if not sec or sec == "--":
        return ""
    return sec


def _read_link_speed(device: str) -> str:
    """Read Ethernet link speed in Mb/s or Gb/s from sysfs."""
    path = f"/sys/class/net/{device}/speed"
    try:
        with open(path, "r") as f:
            val = int(f.read().strip())
        if val <= 0:
            return ""
        if val >= 1000 and val % 1000 == 0:
            return f"{val // 1000} Gb/s"
        if val >= 1000:
            return f"{val / 1000:.1f} Gb/s"
        return f"{val} Mb/s"
    except (OSError, ValueError):
        return ""


def _get_device_ip_details(device: str, conn_name: str = "") -> dict[str, str]:
    ok_det, det_out = _run_nmcli(
        "-t", "-e", "yes",
        "-f", "GENERAL.CONNECTION,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,GENERAL.HWADDR",
        "device", "show", device,
        timeout=4.0,
    )
    details: dict[str, str] = {}
    if conn_name:
        details["connection"] = conn_name
    dns_list: list[str] = []
    if ok_det:
        for line in det_out.splitlines():
            parts = _split_nmcli_line(line)
            if len(parts) < 2:
                continue
            key, val = parts[0], parts[1].strip()
            if not val or val == "--":
                continue
            if key.startswith("IP4.ADDRESS") and "ip4" not in details:
                details["ip4"] = val
            elif key == "IP4.GATEWAY":
                details["gateway"] = val
            elif key.startswith("IP4.DNS"):
                dns_list.append(val)
            elif key == "GENERAL.HWADDR":
                details["mac"] = val
    if dns_list:
        details["dns"] = ", ".join(dns_list[:2])
    return details


def _get_connection_dns_config(conn_uuid: str) -> dict:
    """Read configured IPv4 DNS servers & ignore-auto-dns for a connection UUID."""
    cfg = {"uuid": conn_uuid, "servers": "", "ignore_auto": False, "preset": "auto"}
    if not conn_uuid:
        return cfg
    ok, out = _run_nmcli(
        "-t", "-e", "yes",
        "-f", "ipv4.dns,ipv4.ignore-auto-dns",
        "connection", "show", conn_uuid,
        timeout=4.0,
    )
    if not ok:
        return cfg

    servers: list[str] = []
    ignore_auto = False
    for line in out.splitlines():
        parts = _split_nmcli_line(line)
        if len(parts) < 2:
            continue
        k, v = parts[0].strip(), parts[1].strip()
        if k == "ipv4.ignore-auto-dns":
            ignore_auto = v.lower() == "yes"
        elif k.startswith("ipv4.dns") and v and v != "--":
            for tok in v.replace(",", " ").split():
                if tok:
                    servers.append(tok)

    joined = " ".join(servers)
    cfg["servers"] = joined
    cfg["ignore_auto"] = ignore_auto
    if not ignore_auto and not joined:
        cfg["preset"] = "auto"
    else:
        matched = "custom"
        for key, _lbl, preset_ips in DNS_PRESETS:
            if preset_ips and preset_ips == joined:
                matched = key
                break
        cfg["preset"] = matched
    return cfg


def _get_tailscale_status() -> dict:
    """Query Tailscale status quickly if tailscale CLI is installed."""
    if not shutil.which("tailscale"):
        return {"installed": False, "running": False, "ip": "", "state": ""}
    try:
        res = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {"installed": True, "running": False, "ip": "", "state": "Stopped"}
        data = json.loads(res.stdout)
        backend_state = str(data.get("BackendState") or "")
        running = backend_state == "Running"
        ips = (data.get("Self") or {}).get("TailscaleIPs") or []
        ip4 = next((ip for ip in ips if ":" not in ip), ips[0] if ips else "")
        return {
            "installed": True,
            "running": running,
            "ip": ip4,
            "state": backend_state or ("Running" if running else "Stopped"),
        }
    except Exception:
        return {"installed": True, "running": False, "ip": "", "state": "Stopped"}


_UUID_SSID_CACHE: dict[str, str] = {}


def _get_saved_profile_ssid(uuid: str) -> str:
    """Return cached 802-11-wireless.ssid for a saved Wi-Fi connection UUID."""
    cached = _UUID_SSID_CACHE.get(uuid)
    if cached is not None:
        return cached
    ok_s, out_s = _run_nmcli(
        "-g", "802-11-wireless.ssid",
        "connection", "show", "uuid", uuid,
        timeout=2.0,
    )
    val = out_s.strip() if ok_s else ""
    if ok_s:
        _UUID_SSID_CACHE[uuid] = val
    return val


def get_wifi_state(rescan: bool = False) -> dict:
    """Query NetworkManager Ethernet, Wi-Fi, DNS, VPN, and Tailscale state."""
    base = {
        "available": False,
        "error": None,
        "has_device": False,
        "device": "",
        "radio_enabled": False,
        "connected_ssid": "",
        "active_details": {},
        "networks": [],
        "saved_profiles": [],
        "ethernet_devices": [],
        "vpn_connections": [],
        "tailscale": {"installed": False, "running": False, "ip": "", "state": ""},
        "primary_connection": {"name": "", "uuid": "", "type": ""},
        "dns_config": {"uuid": "", "servers": "", "ignore_auto": False, "preset": "auto"},
    }

    if not is_nmcli_available():
        base["error"] = "NetworkManager (nmcli) is not installed."
        return base

    ok, running = _run_nmcli("-t", "-f", "RUNNING", "general", timeout=4.0)
    if not ok or running.strip().lower() != "running":
        base["error"] = "NetworkManager service is not running."
        return base

    base["available"] = True
    base["tailscale"] = _get_tailscale_status()

    # Radio state
    ok_r, radio_out = _run_nmcli("radio", "wifi", timeout=4.0)
    radio_enabled = ok_r and radio_out.strip().lower() == "enabled"
    base["radio_enabled"] = radio_enabled

    # All saved connections (Wi-Fi, Ethernet, VPN, WireGuard)
    saved_profiles: list[dict] = []
    saved_by_name: dict[str, dict] = {}
    conn_uuid_by_name: dict[str, str] = {}
    vpn_connections: list[dict] = []

    ok_c, conn_out = _run_nmcli(
        "-t", "-e", "yes", "-f", "NAME,UUID,TYPE,AUTOCONNECT,ACTIVE",
        "connection", "show", timeout=4.0,
    )
    if ok_c:
        for line in conn_out.splitlines():
            parts = _split_nmcli_line(line)
            if len(parts) < 5:
                continue
            cname, cuuid, ctype, cauto, cactive = parts[0], parts[1], parts[2], parts[3], parts[4]
            is_active = cactive.lower() == "yes"
            if is_active or cname not in conn_uuid_by_name:
                conn_uuid_by_name[cname] = cuuid
            if ctype == "802-11-wireless":
                prof = {
                    "name": cname,
                    "uuid": cuuid,
                    "autoconnect": cauto.lower() == "yes",
                    "active": is_active,
                }
                saved_profiles.append(prof)
                if is_active or cname not in saved_by_name:
                    saved_by_name[cname] = prof
            elif ctype in ("vpn", "wireguard"):
                vpn_connections.append({
                    "name": cname,
                    "uuid": cuuid,
                    "type": "WireGuard" if ctype == "wireguard" else "VPN",
                    "active": is_active,
                })

    saved_profiles.sort(key=lambda p: (not p["active"], p["name"].lower()))
    vpn_connections.sort(key=lambda v: (not v["active"], v["name"].lower()))
    base["saved_profiles"] = saved_profiles
    base["vpn_connections"] = vpn_connections

    # Hardware devices (Ethernet + Wi-Fi)
    ok_d, dev_out = _run_nmcli(
        "-t", "-e", "yes", "-f", "DEVICE,TYPE,STATE,CONNECTION",
        "device", "status", timeout=4.0,
    )
    wifi_device = ""
    active_wifi_conn = ""
    wifi_candidates: list[tuple[str, str, str]] = []
    ethernet_devices: list[dict] = []

    if ok_d:
        for line in dev_out.splitlines():
            parts = _split_nmcli_line(line)
            if len(parts) < 4:
                continue
            dev, dtype, dstate, dconn = parts[0], parts[1], parts[2], parts[3]
            if dtype == "wifi":
                wifi_candidates.append((dev, dstate, dconn))
            elif dtype == "ethernet":
                connected = dstate.startswith("connected")
                details = _get_device_ip_details(dev, dconn) if connected else {}
                ethernet_devices.append({
                    "device": dev,
                    "state": dstate,
                    "connected": connected,
                    "connection": dconn,
                    "uuid": conn_uuid_by_name.get(dconn, "") if dconn else "",
                    "speed": _read_link_speed(dev) if connected else "",
                    "details": details,
                })

    if wifi_candidates:
        wifi_candidates.sort(key=lambda w: (not w[1].startswith("connected"), w[1] in ("unmanaged", "unavailable"), w[0]))
        wifi_device, wstate, wconn = wifi_candidates[0]
        if wstate.startswith("connected"):
            active_wifi_conn = wconn

    ethernet_devices.sort(key=lambda e: (not e["connected"], e["state"] == "unavailable", e["device"]))
    base["ethernet_devices"] = ethernet_devices

    # Determine primary active connection for DNS controls (prefer active Ethernet, then active Wi-Fi)
    active_eth = next((e for e in ethernet_devices if e["connected"] and e["uuid"]), None)
    if active_eth:
        base["primary_connection"] = {
            "name": active_eth["connection"] or active_eth["device"],
            "uuid": active_eth["uuid"],
            "type": "Ethernet",
        }
    elif active_wifi_conn and active_wifi_conn in conn_uuid_by_name:
        base["primary_connection"] = {
            "name": active_wifi_conn,
            "uuid": conn_uuid_by_name[active_wifi_conn],
            "type": "Wi-Fi",
        }

    if base["primary_connection"]["uuid"]:
        base["dns_config"] = _get_connection_dns_config(base["primary_connection"]["uuid"])

    if not wifi_device:
        return base

    base["has_device"] = True
    base["device"] = wifi_device

    if not radio_enabled:
        return base

    # Active Wi-Fi IP / gateway / DNS / MAC details
    if active_wifi_conn:
        base["active_details"] = _get_device_ip_details(wifi_device, active_wifi_conn)

    # Visible Wi-Fi networks
    rescan_flag = "yes" if rescan else "no"
    ok_n, net_out = _run_nmcli(
        "-t", "-e", "yes",
        "-f", "IN-USE,SSID,SIGNAL,SECURITY,FREQ,BSSID",
        "device", "wifi", "list",
        "ifname", wifi_device,
        "--rescan", rescan_flag,
        timeout=12.0 if rescan else 5.0,
    )

    # Resolve actual 802-11-wireless.ssid for saved Wi-Fi profiles so renamed or suffixed profiles match
    saved_by_ssid: dict[str, dict] = {}
    for prof in saved_profiles:
        if prof["active"] or prof["name"] not in saved_by_ssid:
            saved_by_ssid[prof["name"]] = prof

    by_ssid: dict[str, dict] = {}
    if ok_n:
        visible_ssids: set[str] = set()
        raw_net_rows: list[list[str]] = []
        for line in net_out.splitlines():
            parts = _split_nmcli_line(line)
            if len(parts) < 6:
                continue
            ssid = parts[1]
            if not ssid.strip():
                continue
            visible_ssids.add(ssid)
            raw_net_rows.append(parts)

        # Prune cached UUIDs that no longer exist and only query uncached saved profiles
        active_uuids = {p["uuid"] for p in saved_profiles if p.get("uuid")}
        for stale_u in list(_UUID_SSID_CACHE.keys()):
            if stale_u not in active_uuids:
                _UUID_SSID_CACHE.pop(stale_u, None)

        if visible_ssids - set(saved_by_ssid.keys()):
            for prof in saved_profiles:
                if prof["name"] in visible_ssids:
                    continue
                actual_ssid = _get_saved_profile_ssid(prof["uuid"])
                if actual_ssid and (prof["active"] or actual_ssid not in saved_by_ssid):
                    saved_by_ssid[actual_ssid] = prof

        for parts in raw_net_rows:
            in_use = parts[0].strip() == "*"
            ssid = parts[1]
            try:
                signal = int(parts[2].strip() or "0")
            except ValueError:
                signal = 0
            security = _clean_security(parts[3])
            band = format_frequency_band(parts[4])
            bssid = parts[5].strip()

            prof = saved_by_ssid.get(ssid)
            entry = {
                "ssid": ssid,
                "in_use": in_use,
                "signal": signal,
                "security": security,
                "secured": bool(security),
                "band": band,
                "bssid": bssid,
                "saved": prof is not None,
                "profile_name": prof["name"] if prof else "",
                "profile_uuid": prof["uuid"] if prof else "",
                "icon": signal_icon_name(signal),
            }

            existing = by_ssid.get(ssid)
            if existing is None:
                by_ssid[ssid] = entry
            else:
                if in_use and not existing["in_use"]:
                    by_ssid[ssid] = entry
                elif not existing["in_use"] and signal > existing["signal"]:
                    by_ssid[ssid] = entry

    networks = sorted(
        by_ssid.values(),
        key=lambda n: (not n["in_use"], not n["saved"], -n["signal"], n["ssid"].lower()),
    )
    base["networks"] = networks

    active_net = next((n for n in networks if n["in_use"]), None)
    if active_net:
        base["connected_ssid"] = active_net["ssid"]
        base["active_details"].setdefault("signal", f"{active_net['signal']}%")
        if active_net["band"]:
            base["active_details"]["band"] = active_net["band"]
        base["active_details"]["security"] = active_net["security"] or "Open"
    elif active_wifi_conn:
        base["connected_ssid"] = active_wifi_conn

    return base


def set_wifi_enabled(enabled: bool) -> tuple[bool, str]:
    return _run_nmcli("radio", "wifi", "on" if enabled else "off", timeout=6.0)


def rescan_wifi(device: str = "") -> tuple[bool, str]:
    args = ["device", "wifi", "rescan"]
    if device:
        args.extend(["ifname", device])
    return _run_nmcli(*args, timeout=10.0)


def connect_network(
    ssid: str,
    password: str | None = None,
    saved_name: str = "",
    saved_uuid: str = "",
    hidden: bool = False,
    device: str = "",
) -> tuple[bool, str]:
    if saved_uuid and password is None and not hidden:
        return _run_nmcli("connection", "up", "uuid", saved_uuid, timeout=25.0)
    if saved_name and password is None and not hidden:
        return _run_nmcli("connection", "up", "id", saved_name, timeout=25.0)

    args = ["device", "wifi", "connect", ssid]
    if password:
        args.extend(["password", password])
    if hidden:
        args.extend(["hidden", "yes"])
    if device:
        args.extend(["ifname", device])
    return _run_nmcli(*args, timeout=25.0)


def disconnect_wifi(device: str) -> tuple[bool, str]:
    if not device:
        return False, "No Wi-Fi device found"
    return _run_nmcli("device", "disconnect", device, timeout=10.0)


def forget_network(uuid_or_name: str) -> tuple[bool, str]:
    return _run_nmcli("connection", "delete", uuid_or_name, timeout=10.0)


def set_autoconnect(uuid_or_name: str, enabled: bool) -> tuple[bool, str]:
    return _run_nmcli(
        "connection", "modify", uuid_or_name,
        "connection.autoconnect", "yes" if enabled else "no",
        timeout=6.0,
    )


def connect_ethernet(device: str) -> tuple[bool, str]:
    if not device:
        return False, "No Ethernet device specified"
    return _run_nmcli("device", "connect", device, timeout=15.0)


def disconnect_device(device: str) -> tuple[bool, str]:
    if not device:
        return False, "No network device specified"
    return _run_nmcli("device", "disconnect", device, timeout=10.0)


def validate_dns_servers(raw: str) -> tuple[bool, str]:
    """Validate space/comma-separated IPv4 DNS addresses."""
    tokens = [t.strip() for t in raw.replace(",", " ").split() if t.strip()]
    if not tokens:
        return True, ""
    valid: list[str] = []
    for tok in tokens:
        try:
            ipaddress.IPv4Address(tok)
            valid.append(tok)
        except ValueError:
            return False, f"Invalid IPv4 address: {tok}"
    return True, " ".join(valid)


def set_connection_dns(conn_uuid: str, dns_servers: str) -> tuple[bool, str]:
    """Apply DNS servers (or reset to DHCP automatic when empty) and reapply connection."""
    if not conn_uuid:
        return False, "No active network connection"
    ok_v, cleaned = validate_dns_servers(dns_servers)
    if not ok_v:
        return False, cleaned

    if cleaned:
        ok, err = _run_nmcli(
            "connection", "modify", conn_uuid,
            "ipv4.dns", cleaned,
            "ipv4.ignore-auto-dns", "yes",
            "ipv6.ignore-auto-dns", "yes",
            timeout=6.0,
        )
        if not ok:
            ok, err = _run_nmcli(
                "connection", "modify", conn_uuid,
                "ipv4.dns", cleaned,
                "ipv4.ignore-auto-dns", "yes",
                timeout=6.0,
            )
    else:
        ok, err = _run_nmcli(
            "connection", "modify", conn_uuid,
            "ipv4.dns", "",
            "ipv4.ignore-auto-dns", "no",
            "ipv6.ignore-auto-dns", "no",
            timeout=6.0,
        )
        if not ok:
            ok, err = _run_nmcli(
                "connection", "modify", conn_uuid,
                "ipv4.dns", "",
                "ipv4.ignore-auto-dns", "no",
                timeout=6.0,
            )
    if not ok:
        return False, err

    # Reapply cleanly so the new DNS takes effect immediately
    ok_up, err_up = _run_nmcli("connection", "up", conn_uuid, timeout=15.0)
    if not ok_up:
        return False, err_up
    return True, ""


def set_vpn_active(conn_uuid: str, active: bool) -> tuple[bool, str]:
    return _run_nmcli("connection", "up" if active else "down", conn_uuid, timeout=20.0)


def set_tailscale_active(active: bool) -> tuple[bool, str]:
    if not shutil.which("tailscale"):
        return False, "Tailscale is not installed"
    sub = "up" if active else "down"
    try:
        # Try rootless first (works with zero password when user ran `tailscale set --operator=$USER`)
        res = subprocess.run(
            ["tailscale", sub],
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        if res.returncode == 0:
            return True, ""
        msg = (res.stderr or res.stdout).strip()
        needs_root = any(kw in msg.lower() for kw in ("access denied", "root", "permission", "operator"))
        if not needs_root:
            return False, msg or "Tailscale toggle failed"
    except subprocess.TimeoutExpired:
        return False, "Tailscale requires login — run `sudo tailscale up` in terminal"
    except Exception:
        pass

    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to toggle Tailscale"
    try:
        res = subprocess.run(
            ["pkexec", "tailscale", sub],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60.0,
            env=_C_ENV,
        )
        if res.returncode == 0:
            return True, ""
        msg = (res.stderr or res.stdout).strip()
        if res.returncode == 126 or "dismissed" in msg.lower() or "not authorized" in msg.lower():
            return False, "Authentication cancelled"
        return False, msg or "Tailscale toggle failed"
    except subprocess.TimeoutExpired:
        return False, "Tailscale timed out (if login is required, run `sudo tailscale up` in terminal)"
    except Exception as e:
        return False, str(e)


class WifiMonitor:
    """Watches `nmcli monitor` in a daemon thread and triggers debounced UI refreshes."""

    def __init__(self, on_change: Callable[[], None], debounce_sec: float = 0.25):
        self._on_change = on_change
        self._debounce_ms = max(1, int(round(debounce_sec * 1000)))
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._debounce_source_id: int | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if not is_nmcli_available():
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="wifi-monitor")
        self._thread.start()

    def _cancel_debounce(self) -> bool:
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
            self._debounce_source_id = None
        return False

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
            self._proc = None
        if GLib.MainContext.default().is_owner():
            self._cancel_debounce()
        else:
            GLib.idle_add(self._cancel_debounce)
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass

    def _schedule_notify(self) -> None:
        if not self._stop_event.is_set():
            GLib.idle_add(self._arm_debounce)

    def _arm_debounce(self) -> bool:
        if self._stop_event.is_set():
            return False
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
        self._debounce_source_id = GLib.timeout_add(self._debounce_ms, self._fire_notify)
        return False

    def _fire_notify(self) -> bool:
        self._debounce_source_id = None
        if not self._stop_event.is_set():
            self._on_change()
        return False

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["nmcli", "monitor"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    errors="replace",
                    bufsize=1,
                    env=_C_ENV,
                )
                with self._lock:
                    if self._stop_event.is_set():
                        return
                    self._proc = proc

                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop_event.is_set():
                        break
                    if line.strip():
                        self._schedule_notify()
            except Exception as e:
                log.debug("nmcli monitor loop error: %s", e)
            finally:
                if proc is not None:
                    try:
                        if proc.poll() is None:
                            proc.terminate()
                        proc.wait(timeout=0.5)
                    except Exception:
                        try:
                            proc.kill()
                            proc.wait(timeout=0.5)
                        except Exception:
                            pass
                    with self._lock:
                        if self._proc is proc:
                            self._proc = None

            if not self._stop_event.is_set():
                self._stop_event.wait(3.0)
