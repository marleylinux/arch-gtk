"""Hardware vendor detection and community-best companion tool recommendations for arch-gtk."""
import glob
import json
import os
import re
import shutil
import subprocess
import urllib.request

# USB Interface Class codes (hex strings from sysfs bInterfaceClass)
_CLS_AUDIO = "01"
_CLS_HID = "03"
_CLS_STORAGE = "08"
_CLS_HUB = "09"
_CLS_VIDEO = "0e"

_LOGI_GAMING_MOUSE_KW = (
    "g pro", "superlight", "lightspeed", "gaming mouse", "g102", "g203",
    "g302", "g303", "g304", "g305", "g402", "g403", "g500", "g502",
    "g600", "g602", "g603", "g604", "g703", "g900", "g903",
)
_LOGI_KEYBOARD_KW = (
    "keyboard", "g915", "g815", "g715", "g515", "g512", "g413", "g213",
    "mx keys", "mx mechanical", "k380", "k400", "k780", "k850", "ergo k860",
)
_AUDIO_NON_HEADSET_KW = (
    "quadcast", "solocast", "duocast", "procast",
    "seiren", "nommo", "leviathan",
    "arena", "alias",
    "yeti", "blue snowball", "snowball", "blue micro",
    "webcam", "camera", "brio", "streamcam", "c920", "c922", "c930", "c270", "c310",
    "speaker", "soundbar", "microphone", "capture", "mixer", "wave:1", "wave:3", "wave xlr",
)
_LOGI_SKIP_KW = (
    "webcam", "camera", "brio", "streamcam", "c920", "c922", "c930", "c270",
    "c310", "driving force", "g29", "g920", "g923", "gamepad", "f310", "f710",
    "joystick", "extreme 3d", "yeti", "blue snowball",
)
_CORSAIR_COOLER_KW = (
    "hydro", "commander", "lighting node", "h60", "h80", "h100",
    "h110", "h115", "h150", "h170", "pump", "cooler", "obsidian",
)
_CORSAIR_LINK_KW = (
    "icue link", "link system hub", "titan 240", "titan 280", "titan 360", "titan rx",
    "qx120", "qx140", "rx120", "rx140",
)
_CORSAIR_MODERN_HID_KW = (
    "wireless", "receiver", "dongle", "slipstream",
    "k70 core", "k70 pro", "k70 max", "k65 plus", "k65 pro", "k100 air",
    "sabre", "m75", "m55", "darkstar", "nightsabre", "scimitar", "dark core", "katar pro xt",
)
_CORSAIR_OPENLINKHUB_HEADSET_KW = (
    "hs80", "virtuoso", "hs65", "hs55", "void wireless v2", "void v2", "max", "slipstream",
)
_CORSAIR_MOUSE_KW = (
    "mouse", "sabre", "m75", "m65", "m55", "darkstar", "nightsabre",
    "scimitar", "dark core", "harpoon", "ironclaw", "katar", "glaive",
)
_MOUSE_KW = (
    "mouse", "rival", "aerox", "sensei", "prime", "model o", "model d",
    "kone", "kain", "burst", "gladius", "keris", "harpe",
    "spatha", "chakram", "pugio", "basilisk", "deathadder",
    "viper", "naga", "orochi", "cobra",
)
_GLORIOUS_PIPER_SKIP_KW = ("wireless", "model o 2", "model d 2", "model i", "pro", "v2")


def _read_sysfs(path: str) -> str:
    try:
        with open(path, "r", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _clean_device_name(mfg: str, prod: str, fallback: str) -> str:
    prod = " ".join(prod.split()).strip()
    mfg = " ".join(mfg.split()).strip()
    if prod:
        if mfg and mfg.lower() not in prod.lower():
            return f"{mfg} {prod}"
        return prod
    return mfg or fallback


def scan_usb_devices() -> list[dict]:
    """Read connected USB devices from /sys/bus/usb/devices (no root, no subprocess)."""
    devices: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for dev_dir in sorted(glob.glob("/sys/bus/usb/devices/*")):
        vid = _read_sysfs(os.path.join(dev_dir, "idVendor")).lower()
        pid = _read_sysfs(os.path.join(dev_dir, "idProduct")).lower()
        if not vid or not pid or vid == "1d6b":
            continue
        mfg = _read_sysfs(os.path.join(dev_dir, "manufacturer"))
        prod = _read_sysfs(os.path.join(dev_dir, "product"))
        classes: set[str] = set()
        for iface in glob.glob(os.path.join(dev_dir, "*:*", "bInterfaceClass")):
            c = _read_sysfs(iface).lower()
            if c:
                classes.add(c)
        if _CLS_HUB in classes or (classes == {_CLS_STORAGE}):
            continue
        key = (vid, pid, prod.lower())
        if key in seen:
            continue
        seen.add(key)
        devices.append({
            "vid": vid,
            "pid": pid,
            "manufacturer": mfg,
            "product": prod,
            "classes": classes,
        })
    return devices


def _match_usb_device(dev: dict) -> dict | None:
    """Return at most ONE community-best recommendation for a given USB device."""
    vid = dev["vid"]
    mfg = dev["manufacturer"]
    prod = dev["product"]
    classes = dev["classes"]
    blob = f"{mfg} {prod}".lower()

    is_audio = _CLS_AUDIO in classes
    is_hid = _CLS_HID in classes
    is_video = _CLS_VIDEO in classes

    # 1. Gaming USB headsets -> OpenLinkHub (modern Corsair) or HeadsetControl (Sound tab)
    if is_audio and not is_video and not any(kw in blob for kw in _AUDIO_NON_HEADSET_KW):
        if vid == "1b1c" and (
            dev.get("pid", "").startswith("2a")
            or any(kw in blob for kw in _CORSAIR_OPENLINKHUB_HEADSET_KW)
        ):
            return {
                "tab": "sound",
                "device_name": _clean_device_name(mfg, prod, "Corsair Wireless Headset"),
                "tool_name": "OpenLinkHub",
                "binary": "OpenLinkHub",
                "alt_binaries": ("openlinkhub",),
                "alt_paths": ("/opt/OpenLinkHub/OpenLinkHub", "/opt/openlinkhub/OpenLinkHub"),
                "packages": ["openlinkhub-bin"],
                "aur": True,
                "enable_service": "openlinkhub",
                "reason": "Battery readout, EQ, sidetone, and RGB control for Corsair headsets (AUR)",
                "icon": "audio-headset-symbolic",
            }

        is_supported_headset = False
        if vid in ("046d", "1b1c", "1038", "1532", "1e7d", "1395"):
            is_supported_headset = True
        elif vid in ("0951", "03f0") and ("hyperx" in blob or "cloud" in blob):
            is_supported_headset = True

        if is_supported_headset:
            return {
                "tab": "sound",
                "device_name": _clean_device_name(mfg, prod, "USB Gaming Headset"),
                "tool_name": "HeadsetControl",
                "binary": "headsetcontrol",
                "packages": ["headsetcontrol"],
                "enable_service": None,
                "reason": "Battery readout, sidetone, and LED control",
                "icon": "audio-headset-symbolic",
            }

    # 2. AIO liquid coolers -> OpenLinkHub (Corsair iCUE LINK) or CoolerControl (Power tab)
    if vid == "1e71" and ("kraken" in blob or "smart device" in blob or "rgb" in blob or "grid" in blob):
        return {
            "tab": "power",
            "device_name": _clean_device_name(mfg, prod, "NZXT Cooler"),
            "tool_name": "CoolerControl",
            "binary": "coolercontrol",
            "packages": ["coolercontrol"],
            "enable_service": "coolercontrold",
            "reason": "AIO pump, fan curves, and thermal monitoring",
            "icon": "weather-clear-symbolic",
        }
    if vid == "1b1c" and any(kw in blob for kw in _CORSAIR_LINK_KW):
        return {
            "tab": "power",
            "device_name": _clean_device_name(mfg, prod, "Corsair iCUE LINK Hub"),
            "tool_name": "OpenLinkHub",
            "binary": "OpenLinkHub",
            "alt_binaries": ("openlinkhub",),
            "alt_paths": ("/opt/OpenLinkHub/OpenLinkHub", "/opt/openlinkhub/OpenLinkHub"),
            "packages": ["openlinkhub-bin"],
            "aur": True,
            "enable_service": "openlinkhub",
            "reason": "Native Corsair iCUE LINK hub, AIO pump, LCD, fans, and RGB control (AUR)",
            "icon": "weather-clear-symbolic",
        }
    if vid == "1b1c" and any(kw in blob for kw in _CORSAIR_COOLER_KW):
        return {
            "tab": "power",
            "device_name": _clean_device_name(mfg, prod, "Corsair Cooler"),
            "tool_name": "CoolerControl",
            "binary": "coolercontrol",
            "packages": ["coolercontrol"],
            "enable_service": "coolercontrold",
            "reason": "AIO pump, fan curves, and thermal monitoring",
            "icon": "weather-clear-symbolic",
        }

    # 3. HID Input devices (Mouse & Keyboard tab) — skip audio/video devices
    if not is_hid or is_audio or is_video:
        return None

    # Logitech (046d): gaming mice -> Piper, Unifying/Bolt/MX/office/keyboards -> Solaar
    if vid == "046d":
        if any(kw in blob for kw in _LOGI_SKIP_KW):
            return None
        is_logi_kb = any(kw in blob for kw in _LOGI_KEYBOARD_KW)
        if not is_logi_kb and any(kw in blob for kw in _LOGI_GAMING_MOUSE_KW):
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "Logitech Gaming Mouse"),
                "tool_name": "Piper",
                "binary": "piper",
                "packages": ["piper"],
                "enable_service": None,
                "reason": "DPI stages, polling rate, onboard profiles, and buttons",
                "icon": "input-mouse-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Logitech Keyboard" if is_logi_kb else "Logitech Device"),
            "tool_name": "Solaar",
            "binary": "solaar",
            "packages": ["solaar"],
            "enable_service": None,
            "reason": "Wireless battery, Unifying/Bolt pairing, and device settings",
            "icon": "input-keyboard-symbolic" if is_logi_kb else "input-mouse-symbolic",
        }

    # Corsair keyboards & mice (1b1c): wireless/receivers/2bxx PIDs/modern models -> OpenLinkHub, classic wired -> ckb-next
    if vid == "1b1c":
        is_corsair_mouse = any(kw in blob for kw in _CORSAIR_MOUSE_KW)
        is_modern_corsair = dev.get("pid", "").startswith("2b") or any(kw in blob for kw in _CORSAIR_MODERN_HID_KW)
        if is_modern_corsair:
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "Corsair Mouse" if is_corsair_mouse else "Corsair Peripheral"),
                "tool_name": "OpenLinkHub",
                "binary": "OpenLinkHub",
                "alt_binaries": ("openlinkhub",),
                "alt_paths": ("/opt/OpenLinkHub/OpenLinkHub", "/opt/openlinkhub/OpenLinkHub"),
                "packages": ["openlinkhub-bin"],
                "aur": True,
                "enable_service": "openlinkhub",
                "reason": "Modern Corsair wireless & iCUE peripheral RGB, DPI, and profiles (AUR)",
                "icon": "input-mouse-symbolic" if is_corsair_mouse else "input-keyboard-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Corsair Mouse" if is_corsair_mouse else "Corsair Peripheral"),
            "tool_name": "ckb-next",
            "binary": "ckb-next",
            "packages": ["ckb-next"],
            "enable_service": "ckb-next-daemon",
            "reason": "Corsair keyboard and mouse RGB, macros, DPI, and profiles",
            "icon": "input-mouse-symbolic" if is_corsair_mouse else "input-keyboard-symbolic",
        }

    # SteelSeries (1038), Roccat (1e7d): mice -> Piper, keyboards -> OpenRGB
    if vid in ("1038", "1e7d"):
        if any(kw in blob for kw in _MOUSE_KW):
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "Gaming Mouse"),
                "tool_name": "Piper",
                "binary": "piper",
                "packages": ["piper"],
                "enable_service": None,
                "reason": "DPI stages, polling rate, LEDs, and button mapping",
                "icon": "input-mouse-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Gaming Keyboard"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-keyboard-symbolic",
        }

    # Glorious (258a / 320f): wired original Model O/D -> Piper, others -> OpenRGB
    if vid in ("258a", "320f") and "glorious" in blob:
        if ("model o" in blob or "model d" in blob) and not any(kw in blob for kw in _GLORIOUS_PIPER_SKIP_KW):
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "Glorious Mouse"),
                "tool_name": "Piper",
                "binary": "piper",
                "packages": ["piper"],
                "enable_service": None,
                "reason": "DPI stages, polling rate, LEDs, and button mapping",
                "icon": "input-mouse-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Glorious Peripheral"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-mouse-symbolic" if any(kw in blob for kw in ("mouse", "model o", "model d", "model i")) else "input-keyboard-symbolic",
        }

    # Razer (1532) -> OpenRGB (official Arch extra, no DKMS needed)
    if vid == "1532":
        is_razer_mouse = any(kw in blob for kw in _MOUSE_KW)
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Razer Mouse" if is_razer_mouse else "Razer Peripheral"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control for Razer gear",
            "icon": "input-mouse-symbolic" if is_razer_mouse else "input-keyboard-symbolic",
        }

    # HyperX (0951 / 03f0) -> OpenRGB (libratbag/Piper does not support Pulsefire mice)
    if vid in ("0951", "03f0") and ("hyperx" in blob or "alloy" in blob or "pulsefire" in blob):
        is_hx_mouse = "pulsefire" in blob or "mouse" in blob
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "HyperX Mouse" if is_hx_mouse else "HyperX Keyboard"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-mouse-symbolic" if is_hx_mouse else "input-keyboard-symbolic",
        }

    # ASUS ROG / TUF peripherals (0b05)
    if vid == "0b05" and any(kw in blob for kw in ("rog", "strix", "tuf", "aura", "gladius", "keris", "harpe", "chakram", "spatha", "falchion", "azoth", "scope")):
        if any(kw in blob for kw in _MOUSE_KW):
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "ASUS ROG Mouse"),
                "tool_name": "Piper",
                "binary": "piper",
                "packages": ["piper"],
                "enable_service": None,
                "reason": "DPI stages, polling rate, and button mapping",
                "icon": "input-mouse-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "ASUS ROG Peripheral"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-keyboard-symbolic",
        }

    # Keychron (3434) -> OpenRGB
    if vid == "3434":
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Keychron Keyboard"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-keyboard-symbolic",
        }

    return None


def _detect_asus_rog_laptop() -> dict | None:
    """Detect ASUS ROG/TUF laptops for asusctl recommendation on the Power tab."""
    vendor = _read_sysfs("/sys/class/dmi/id/sys_vendor").lower()
    product = _read_sysfs("/sys/class/dmi/id/product_name")
    if "asus" not in vendor:
        return None
    if not re.search(r"\b(rog|tuf|zephyrus|strix|flow)\b", product, re.IGNORECASE):
        return None
    return {
        "tab": "power",
        "device_name": product.strip() or "ASUS ROG / TUF Laptop",
        "tool_name": "asusctl",
        "binary": "asusctl",
        "packages": ["asusctl", "rog-control-center"],
        "enable_service": None,
        "reason": "Fan curves, battery charge limits, and ROG Control Center GUI",
        "icon": "computer-symbolic",
    }


def _is_tool_installed(rec: dict) -> bool:
    for b in (rec["binary"], *rec.get("alt_binaries", ())):
        if shutil.which(b):
            return True
    for p in rec.get("alt_paths", ()):
        if os.path.isfile(p):
            return True
    return False


def get_recommendations_for_tab(tab: str, usb_devices: list[dict] | None = None) -> list[dict]:
    """Return deduplicated companion tool recommendations for a specific tab ('sound', 'input', 'power')."""
    devs = scan_usb_devices() if usb_devices is None else usb_devices
    recs: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for dev in devs:
        rec = _match_usb_device(dev)
        if not rec or rec["tab"] != tab:
            continue
        key = (rec["device_name"].lower(), rec["binary"])
        if key in seen:
            continue
        seen.add(key)
        rec["installed"] = _is_tool_installed(rec)
        recs.append(rec)

    if tab == "power":
        asus = _detect_asus_rog_laptop()
        if asus:
            asus["installed"] = _is_tool_installed(asus)
            recs.append(asus)

    # Show actionable (uninstalled) recommendations first, then subtle installed ticks
    recs.sort(key=lambda r: (r["installed"], r["device_name"].lower()))
    return recs


def read_upower_dump() -> str:
    """Run `upower -d` once and return stdout (or empty string if unavailable/failed)."""
    if not shutil.which("upower"):
        return ""
    try:
        res = subprocess.run(["upower", "-d"], capture_output=True, text=True, timeout=2.0)
        return res.stdout if res.returncode == 0 and res.stdout else ""
    except Exception:
        return ""


def get_input_batteries(upower_output: str | None = None) -> list[dict]:
    """Read connected wireless mouse and keyboard battery levels.

    Sources:
      1. OpenLinkHub local API (DeviceType 0 = keyboard, 1 = mouse)
      2. UPower (Logitech hidpp/Solaar, Bluetooth KBM, kernel HID devices)
      3. /sys/class/power_supply/* with scope == Device (fallback)
    """
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, device: str, level: int | None, charging: bool) -> None:
        if level is None and not charging:
            return
        key = (kind, device.strip().lower())
        if key in seen:
            return
        seen.add(key)
        results.append({
            "kind": kind,  # "mouse" | "keyboard"
            "device": device.strip() or ("Wireless Mouse" if kind == "mouse" else "Wireless Keyboard"),
            "level": level,
            "charging": charging,
        })

    # 1. OpenLinkHub (Corsair wireless keyboards & mice)
    try:
        with urllib.request.urlopen("http://127.0.0.1:27003/api/batteryStats", timeout=0.6) as resp:
            if getattr(resp, "status", 200) == 200:
                payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    for item in data.values():
                        if not isinstance(item, dict):
                            continue
                        if item.get("Connected") is False:
                            continue
                        dtype = item.get("DeviceType")
                        if dtype == 0:
                            kind = "keyboard"
                        elif dtype == 1:
                            kind = "mouse"
                        else:
                            continue
                        raw_lvl = item.get("Level")
                        lvl = max(0, min(100, int(round(raw_lvl)))) if isinstance(raw_lvl, (int, float)) and raw_lvl >= 0 else None
                        chg_lbl = str(item.get("ChargingLabel") or "").strip().lower()
                        charging = chg_lbl == "charging" or item.get("Charging") == 1
                        _add(kind, str(item.get("Device") or ""), lvl, charging)
    except Exception:
        pass

    # 2. UPower (Logitech Unifying/Bolt/Lightspeed, Bluetooth mice & keyboards, kernel HID)
    upower_raw = read_upower_dump() if upower_output is None else upower_output
    if upower_raw:
        for blk in ("\n" + upower_raw).split("\nDevice: ")[1:]:
            lines = blk.splitlines()
            dev_path = lines[0].strip().lower()
            kind = ""
            if "mouse" in dev_path:
                kind = "mouse"
            elif "keyboard" in dev_path:
                kind = "keyboard"
            model = ""
            pct: int | None = None
            state = ""
            for line in lines[1:]:
                s = line.strip()
                if s.startswith("model:"):
                    model = s.split(":", 1)[1].strip()
                elif s.startswith("percentage:"):
                    m = re.search(r"(\d+)", s)
                    if m:
                        pct = max(0, min(100, int(m.group(1))))
                elif s.startswith("state:"):
                    state = s.split(":", 1)[1].strip().lower()
                elif not kind and s.startswith("icon-name:"):
                    low = s.lower()
                    if "mouse" in low:
                        kind = "mouse"
                    elif "keyboard" in low:
                        kind = "keyboard"
            if not kind and model:
                ml = model.lower()
                if any(k in ml for k in ("mouse", "superlight", "deathadder", "viper", "basilisk", "mx master", "mx anywhere", "sabre", "aerox", "rival")):
                    kind = "mouse"
                elif any(k in ml for k in ("keyboard", "mx keys", "keychron", "k65", "k70", "g915", "apex")):
                    kind = "keyboard"
            if kind:
                _add(kind, model, pct, state == "charging")

    # 3. Direct sysfs power_supply fallback (hidpp_battery_* / Device-scoped HID batteries)
    ps_root = "/sys/class/power_supply"
    if os.path.isdir(ps_root):
        try:
            for entry in sorted(os.listdir(ps_root)):
                pdir = os.path.join(ps_root, entry)
                if _read_sysfs(os.path.join(pdir, "scope")).lower() != "device":
                    continue
                model = _read_sysfs(os.path.join(pdir, "model_name")) or entry
                ml = model.lower()
                kind = ""
                if any(k in ml for k in ("mouse", "superlight", "g502", "g305", "mx master", "mx anywhere", "trackball", "sabre")):
                    kind = "mouse"
                elif any(k in ml for k in ("keyboard", "mx keys", "k65", "k70", "g915", "keychron")):
                    kind = "keyboard"
                if not kind:
                    continue
                cap_s = _read_sysfs(os.path.join(pdir, "capacity"))
                pct = max(0, min(100, int(cap_s))) if cap_s.isdigit() else None
                status = _read_sysfs(os.path.join(pdir, "status")).lower()
                _add(kind, model, pct, status == "charging")
        except OSError:
            pass

    results.sort(key=lambda x: (0 if x["kind"] == "mouse" else 1, x["device"].lower()))
    return results
