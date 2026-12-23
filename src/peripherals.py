"""Hardware vendor detection and community-best companion tool recommendations for arch-gtk."""
import glob
import os
import re
import shutil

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
    "hydro", "commander", "icue link", "lighting node", "h60", "h80", "h100",
    "h110", "h115", "h150", "h170", "pump", "cooler", "obsidian",
)
_MOUSE_KW = (
    "mouse", "rival", "aerox", "sensei", "prime", "model o", "model d",
    "model i", "kone", "kain", "burst", "gladius", "keris", "harpe",
    "spatha", "chakram", "pugio", "pulsefire", "basilisk", "deathadder",
    "viper", "naga", "orochi", "cobra",
)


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

    # 1. Gaming USB headsets -> HeadsetControl (Sound tab)
    if is_audio and not is_video and not any(kw in blob for kw in _AUDIO_NON_HEADSET_KW):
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

    # 2. AIO liquid coolers -> CoolerControl (Power tab)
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

    # Corsair keyboards & mice (1b1c) -> ckb-next
    if vid == "1b1c":
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Corsair Peripheral"),
            "tool_name": "ckb-next",
            "binary": "ckb-next",
            "packages": ["ckb-next"],
            "enable_service": "ckb-next-daemon",
            "reason": "Corsair keyboard and mouse RGB, macros, DPI, and profiles",
            "icon": "input-keyboard-symbolic",
        }

    # SteelSeries (1038), Glorious (258a / 320f), Roccat (1e7d): mice -> Piper, keyboards -> OpenRGB
    if vid in ("1038", "1e7d") or (vid in ("258a", "320f") and "glorious" in blob):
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

    # Razer (1532) -> OpenRGB (official Arch extra, no DKMS needed)
    if vid == "1532":
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "Razer Peripheral"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control for Razer gear",
            "icon": "input-keyboard-symbolic",
        }

    # HyperX (0951 / 03f0) -> Piper for Pulsefire mice, OpenRGB for Alloy keyboards
    if vid in ("0951", "03f0") and ("hyperx" in blob or "alloy" in blob or "pulsefire" in blob):
        if "pulsefire" in blob or "mouse" in blob:
            return {
                "tab": "input",
                "device_name": _clean_device_name(mfg, prod, "HyperX Mouse"),
                "tool_name": "Piper",
                "binary": "piper",
                "packages": ["piper"],
                "enable_service": None,
                "reason": "DPI stages, polling rate, and button mapping",
                "icon": "input-mouse-symbolic",
            }
        return {
            "tab": "input",
            "device_name": _clean_device_name(mfg, prod, "HyperX Keyboard"),
            "tool_name": "OpenRGB",
            "binary": "openrgb",
            "packages": ["openrgb"],
            "enable_service": None,
            "reason": "Open source RGB lighting control",
            "icon": "input-keyboard-symbolic",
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
        "packages": ["asusctl"],
        "enable_service": None,
        "reason": "Fan curves, battery charge limits, and ASUS laptop controls",
        "icon": "computer-symbolic",
    }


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
        rec["installed"] = shutil.which(rec["binary"]) is not None
        recs.append(rec)

    if tab == "power":
        asus = _detect_asus_rog_laptop()
        if asus:
            asus["installed"] = shutil.which(asus["binary"]) is not None
            recs.append(asus)

    # Show actionable (uninstalled) recommendations first, then subtle installed ticks
    recs.sort(key=lambda r: (r["installed"], r["device_name"].lower()))
    return recs
