"""Lightweight Firewall backend supporting UFW and firewalld for arch-gtk."""
import logging
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)

_UFW_TUPLE_RE = re.compile(
    r"^###\s+tuple\s+###\s+(allow|deny|reject|limit)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(in|out)(?:_\S+)?(?:\s|$)"
)
_UFW_NUMBERED_RE = re.compile(
    r"^\[\s*(\d+)\]\s+(.+?)\s+(ALLOW|DENY|REJECT|LIMIT)(?:\s+(IN|OUT|FWD))?\s+(.+?)\s*$",
    re.IGNORECASE,
)
_SAFE_SERVICE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,31}$")
_PORT_RANGE_RE = re.compile(r"^(\d{1,5})(?::(\d{1,5}))?$")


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


def detect_backend() -> str | None:
    """Detect installed firewall tool, preferring whichever service is active."""
    has_ufw = shutil.which("ufw") is not None
    has_fwd = shutil.which("firewall-cmd") is not None

    if has_ufw and has_fwd:
        ok_f, out_f = _run_cmd(["systemctl", "is-active", "firewalld"], timeout=3.0)
        if ok_f and out_f.strip() == "active":
            return "firewalld"
        return "ufw"
    if has_ufw:
        return "ufw"
    if has_fwd:
        return "firewalld"
    return None


def validate_port_spec(port_or_service: str, proto: str = "any") -> tuple[bool, str, str]:
    """Validate user port/range/service and protocol strictly before passing to ufw/firewalld."""
    raw = port_or_service.strip()
    proto = proto.strip().lower()
    if proto not in ("any", "tcp", "udp"):
        return False, "", "Protocol must be any, tcp, or udp"
    if not raw:
        return False, "", "Enter a port number (e.g. 22), range (e.g. 8000:8010), or service name"

    m = _PORT_RANGE_RE.match(raw)
    if m:
        p1 = int(m.group(1))
        p2 = int(m.group(2)) if m.group(2) else None
        if not (1 <= p1 <= 65535):
            return False, "", "Port must be between 1 and 65535"
        if p2 is not None:
            if not (1 <= p2 <= 65535) or p2 <= p1:
                return False, "", "Port range end must be greater than start (1–65535)"
            if proto == "any":
                return False, "", "Port ranges require TCP or UDP protocol"
        spec = f"{raw}/{proto}" if proto != "any" else raw
        return True, spec, ""

    if _SAFE_SERVICE_RE.match(raw):
        spec = f"{raw}/{proto}" if proto != "any" else raw
        return True, spec, ""

    return False, "", "Use a port (22), range (8000:8010), or service name (ssh, http, https)"


def parse_ufw_rules_text(text: str, ip_version: str = "IPv4") -> list[dict]:
    """Parse UFW user.rules / user6.rules tuple header comments without needing root."""
    rules: list[dict] = []
    for line in text.splitlines():
        m = _UFW_TUPLE_RE.match(line.strip())
        if not m:
            continue
        action, proto, dport, _dst, _sport, src, direction = m.groups()
        if dport == "any":
            continue
        spec = f"{dport}/{proto}" if proto != "any" else dport
        from_txt = "Anywhere" if src in ("0.0.0.0/0", "::/0", "any") else src
        rules.append({
            "action": action,
            "proto": proto,
            "port": dport,
            "spec": spec,
            "direction": direction,
            "source": from_txt,
            "ip_version": ip_version,
        })
    return rules


def parse_ufw_status_numbered(text: str) -> list[dict]:
    """Parse `ufw status numbered` output into the same merged rule dict format."""
    merged: dict[tuple[str, str, str, str], dict] = {}
    for line in text.splitlines():
        m = _UFW_NUMBERED_RE.match(line.strip())
        if not m:
            continue
        rule_num = int(m.group(1))
        to_raw = m.group(2).strip()
        action = m.group(3).strip().lower()
        direction = (m.group(4) or "in").strip().lower()
        src_raw = m.group(5).strip()

        is_v6 = "(v6)" in to_raw or "(v6)" in src_raw
        to_clean = re.sub(r"\s*\(v6\)\s*", "", to_raw).strip()
        # Strip trailing interface qualifier like "on eth0" while preserving multiword app profiles
        to_tok = re.sub(r"\s+on\s+\S+$", "", to_clean).strip()
        if not to_tok:
            continue

        if "/" in to_tok and " " not in to_tok:
            port, proto = to_tok.split("/", 1)
            proto = proto.lower()
        else:
            port, proto = to_tok, "any"

        spec = f"{port}/{proto}" if proto != "any" else port
        src_no_comment = re.sub(r"\s+#.*$", "", src_raw).strip()
        src_clean = re.sub(r"\s*\(v6\)\s*", "", src_no_comment).strip()
        source = "Anywhere" if src_clean.lower() == "anywhere" else src_clean
        ip_ver = "IPv6" if is_v6 else "IPv4"

        key = (action, spec, direction, source)
        if key in merged:
            merged[key]["rule_nums"].append(rule_num)
            if merged[key]["ip_version"] != ip_ver:
                merged[key]["ip_version"] = "IPv4 & IPv6"
        else:
            merged[key] = {
                "action": action,
                "proto": proto,
                "port": port,
                "spec": spec,
                "direction": direction,
                "source": source,
                "ip_version": ip_ver,
                "rule_nums": [rule_num],
            }
    return list(merged.values())


def get_ufw_rules_privileged() -> tuple[bool, list[dict], str]:
    """Query active UFW rules via `pkexec ufw status numbered` when rule files are root only."""
    if not shutil.which("pkexec"):
        return False, [], "pkexec (polkit) is required to list root only UFW rules."
    ok, out = _run_cmd(["pkexec", "ufw", "status", "numbered"], timeout=90.0)
    if not ok:
        if "dismissed" in out.lower() or "not authorized" in out.lower():
            return False, [], "Authentication cancelled"
        return False, [], out or "Could not query UFW rules"
    return True, parse_ufw_status_numbered(out), ""


def _read_ufw_state() -> dict:
    enabled = False
    try:
        with open("/etc/ufw/ufw.conf", "r") as f:
            for line in f:
                s = line.strip()
                if s.startswith("ENABLED="):
                    enabled = s.split("=", 1)[1].strip().lower() == "yes"
    except OSError:
        pass

    default_in = "Deny"
    default_out = "Allow"
    try:
        with open("/etc/default/ufw", "r") as f:
            for line in f:
                s = line.strip()
                if s.startswith("DEFAULT_INPUT_POLICY="):
                    val = s.split("=", 1)[1].strip().strip('"').upper()
                    default_in = "Allow" if val == "ACCEPT" else ("Reject" if val == "REJECT" else "Deny")
                elif s.startswith("DEFAULT_OUTPUT_POLICY="):
                    val = s.split("=", 1)[1].strip().strip('"').upper()
                    default_out = "Allow" if val == "ACCEPT" else "Deny"
    except OSError:
        pass

    # Merge IPv4 + IPv6 rules cleanly
    merged: dict[tuple[str, str, str, str], dict] = {}
    rules_unreadable = False
    for path, ver in (("/etc/ufw/user.rules", "IPv4"), ("/etc/ufw/user6.rules", "IPv6")):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r") as f:
                parsed = parse_ufw_rules_text(f.read(), ip_version=ver)
        except PermissionError:
            rules_unreadable = True
            parsed = []
        except OSError:
            parsed = []
        for r in parsed:
            key = (r["action"], r["spec"], r["direction"], r["source"])
            if key in merged:
                merged[key]["ip_version"] = "IPv4 & IPv6"
            else:
                merged[key] = r

    return {
        "available": True,
        "backend": "ufw",
        "backend_label": "UFW (Uncomplicated Firewall)",
        "enabled": enabled,
        "rules_unreadable": rules_unreadable and not merged,
        "default_incoming": default_in,
        "default_outgoing": default_out,
        "zone": "",
        "rules": list(merged.values()),
        "error": None,
    }


def _map_firewalld_target(target: str) -> str:
    t = (target or "").strip().upper()
    if t == "ACCEPT":
        return "Allow"
    if t == "DROP":
        return "Drop"
    if t in ("REJECT", "%%REJECT%%"):
        return "Reject"
    return "Deny"


def _parse_firewalld_zone_xml(xml_text: str) -> tuple[list[dict], str]:
    """Parse /etc/firewalld/zones/<zone>.xml rootlessly when firewall-cmd requires Polkit."""
    rules: list[dict] = []
    target = "default"
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return rules, target
    target = (root.get("target") or "default").strip()
    for elem in root.findall("port"):
        p = (elem.get("port") or "").strip()
        pr = (elem.get("protocol") or "tcp").strip().lower()
        if p:
            rules.append({
                "action": "allow",
                "proto": pr,
                "port": p,
                "spec": f"{p}/{pr}",
                "direction": "in",
                "source": "Anywhere",
                "ip_version": "Port",
                "kind": "port",
            })
    for elem in root.findall("service"):
        svc = (elem.get("name") or "").strip()
        if svc:
            rules.append({
                "action": "allow",
                "proto": "service",
                "port": svc,
                "spec": svc,
                "direction": "in",
                "source": "Anywhere",
                "ip_version": "Service",
                "kind": "service",
            })
    return rules, target


def _read_firewalld_state() -> dict:
    ok_act, out_act = _run_cmd(["systemctl", "is-active", "firewalld"], timeout=3.0)
    enabled = ok_act and out_act.strip() == "active"

    zone = "public"
    default_in = "Deny"
    rules: list[dict] = []
    if enabled:
        ok_z, out_z = _run_cmd(["firewall-cmd", "--get-default-zone"], timeout=4.0)
        if ok_z and out_z.strip():
            zone = out_z.strip()
        elif os.path.isfile("/etc/firewalld/firewalld.conf"):
            try:
                with open("/etc/firewalld/firewalld.conf", "r", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if s.startswith("DefaultZone="):
                            z = s.split("=", 1)[1].strip()
                            if z:
                                zone = z
                                break
            except OSError:
                pass

        ok_t, out_t = _run_cmd(["firewall-cmd", "--zone", zone, "--get-target"], timeout=4.0)
        if ok_t and out_t.strip():
            default_in = _map_firewalld_target(out_t.strip())

        ok_p, out_p = _run_cmd(["firewall-cmd", "--list-ports"], timeout=4.0)
        ok_s, out_s = _run_cmd(["firewall-cmd", "--list-services"], timeout=4.0)

        if ok_p or ok_s:
            if ok_p:
                for tok in out_p.split():
                    parts = tok.split("/", 1)
                    rules.append({
                        "action": "allow",
                        "proto": parts[1] if len(parts) > 1 else "tcp",
                        "port": parts[0],
                        "spec": tok,
                        "direction": "in",
                        "source": "Anywhere",
                        "ip_version": "Port",
                        "kind": "port",
                    })
            if ok_s:
                for svc in out_s.split():
                    rules.append({
                        "action": "allow",
                        "proto": "service",
                        "port": svc,
                        "spec": svc,
                        "direction": "in",
                        "source": "Anywhere",
                        "ip_version": "Service",
                        "kind": "service",
                    })
        else:
            # Rootless fallback: read zone XML directly when firewall-cmd requires Polkit auth
            for base_dir in ("/etc/firewalld/zones", "/usr/lib/firewalld/zones"):
                zfile = os.path.join(base_dir, f"{zone}.xml")
                if os.path.isfile(zfile):
                    try:
                        with open(zfile, "r", errors="replace") as f:
                            rules, xml_target = _parse_firewalld_zone_xml(f.read())
                        if not ok_t:
                            default_in = _map_firewalld_target(xml_target)
                        break
                    except OSError:
                        pass

    return {
        "available": True,
        "backend": "firewalld",
        "backend_label": "firewalld",
        "enabled": enabled,
        "default_incoming": default_in,
        "default_outgoing": "Allow",
        "zone": zone,
        "rules": rules,
        "error": None,
    }


def get_firewall_state() -> dict:
    backend = detect_backend()
    if backend == "ufw":
        return _read_ufw_state()
    if backend == "firewalld":
        return _read_firewalld_state()
    return {
        "available": False,
        "backend": None,
        "backend_label": "",
        "enabled": False,
        "default_incoming": "",
        "default_outgoing": "",
        "zone": "",
        "rules": [],
        "error": "No supported firewall found. Install `ufw` or `firewalld` to manage firewall rules here.",
    }


def _pkexec_run(args: list[str], timeout: float = 90.0, return_stdout: bool = False) -> tuple[bool, str]:
    if not shutil.which("pkexec"):
        return False, "pkexec (polkit) is required to modify firewall settings."
    ok, out = _run_cmd(["pkexec", *args], timeout=timeout)
    if not ok:
        if "dismissed" in out.lower() or "not authorized" in out.lower():
            return False, "Authentication cancelled"
        return False, out or "Firewall command failed"
    return True, (out if return_stdout else "")


def set_firewall_enabled(backend: str, enabled: bool) -> tuple[bool, str]:
    if backend == "ufw":
        if enabled:
            if shutil.which("systemctl"):
                return _pkexec_run(
                    ["sh", "-c", "systemctl enable --now ufw.service && ufw --force enable"]
                )
            return _pkexec_run(["ufw", "--force", "enable"])
        return _pkexec_run(["ufw", "--force", "disable"])
    if backend == "firewalld":
        action = "enable" if enabled else "disable"
        return _pkexec_run(["systemctl", action, "--now", "firewalld"])
    return False, "Unsupported firewall backend"


def add_firewall_rule(backend: str, action: str, port_or_service: str, proto: str = "any") -> tuple[bool, str]:
    action = action.strip().lower()
    if action not in ("allow", "deny"):
        return False, "Action must be allow or deny"

    ok_v, spec, err = validate_port_spec(port_or_service, proto)
    if not ok_v:
        return False, err

    if backend == "ufw":
        return _pkexec_run(
            ["sh", "-c", 'ufw "$@" >/dev/null && ufw status numbered', "_", action, spec],
            return_stdout=True,
        )

    if backend == "firewalld":
        if action != "allow":
            return False, "firewalld blocks incoming ports by default — add Allow rules for open ports."
        ok_act, out_act = _run_cmd(["systemctl", "is-active", "firewalld"], timeout=3.0)
        if not (ok_act and out_act.strip() == "active"):
            return False, "Enable firewalld first to add firewall rules."
        is_port = bool(_PORT_RANGE_RE.match(port_or_service.strip()))
        if is_port:
            p = port_or_service.strip().replace(":", "-")
            if proto in ("tcp", "udp"):
                flags = [f"--add-port={p}/{proto}"]
            else:
                flags = [f"--add-port={p}/tcp", f"--add-port={p}/udp"]
        else:
            flags = [f"--add-service={port_or_service.strip()}"]
        # Run --permanent + --reload in a single Polkit prompt using safe positional args
        return _pkexec_run(
            ["sh", "-c", 'firewall-cmd --permanent "$@" && firewall-cmd --reload', "_", *flags]
        )

    return False, "Unsupported firewall backend"


def delete_firewall_rule(backend: str, rule: dict) -> tuple[bool, str]:
    spec = rule.get("spec", "")
    action = rule.get("action", "allow")
    if not spec:
        return False, "Invalid rule"

    if backend == "ufw":
        # When loaded from `ufw status numbered`, delete by descending rule number so any rule shape works
        raw_nums = rule.get("rule_nums")
        if isinstance(raw_nums, list) and raw_nums:
            nums = sorted({int(n) for n in raw_nums if int(n) > 0}, reverse=True)
            if nums:
                return _pkexec_run(
                    [
                        "sh", "-c",
                        'for n in "$@"; do ufw --force delete "$n" >/dev/null || exit 1; done; ufw status numbered',
                        "_",
                        *[str(n) for n in nums],
                    ],
                    return_stdout=True,
                )

        direction = str(rule.get("direction") or "in").strip().lower()
        dir_args = ["out"] if direction == "out" else []
        source = str(rule.get("source") or "Anywhere").strip()
        port = str(rule.get("port") or "").strip()
        proto = str(rule.get("proto") or "any").strip().lower()
        if source and source != "Anywhere":
            if port and port.lower() != "anywhere":
                cmd = ["--force", "delete", action, *dir_args, "from", source, "to", "any", "port", port]
                if proto in ("tcp", "udp"):
                    cmd.extend(["proto", proto])
            else:
                cmd = ["--force", "delete", action, *dir_args, "from", source]
        else:
            cmd = ["--force", "delete", action, *dir_args, spec]
        return _pkexec_run(
            ["sh", "-c", 'ufw "$@" >/dev/null && ufw status numbered', "_", *cmd],
            return_stdout=True,
        )

    if backend == "firewalld":
        ok_act, out_act = _run_cmd(["systemctl", "is-active", "firewalld"], timeout=3.0)
        if not (ok_act and out_act.strip() == "active"):
            return False, "Enable firewalld first to remove firewall rules."
        kind = rule.get("kind", "port")
        flag = f"--remove-service={spec}" if kind == "service" else f"--remove-port={spec}"
        return _pkexec_run(
            ["sh", "-c", 'firewall-cmd --permanent "$1" && firewall-cmd --reload', "_", flag]
        )

    return False, "Unsupported firewall backend"
