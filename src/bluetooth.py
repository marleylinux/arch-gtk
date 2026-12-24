"""BlueZ D-Bus backend for Bluetooth control, live signals, battery, and pairing agent."""
import logging
import re
import threading
from typing import Callable

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

BLUEZ_BUS = "org.bluez"
OBJ_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
BATTERY_IFACE = "org.bluez.Battery1"
AGENT_MGR_IFACE = "org.bluez.AgentManager1"
AGENT_PATH = "/com/marley/arch_gtk/bt_agent"

_MAC_LIKE_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

_AGENT_XML = """
<node>
  <interface name="org.bluez.Agent1">
    <method name="Release"/>
    <method name="RequestPinCode">
      <arg name="device" type="o" direction="in"/>
      <arg name="pincode" type="s" direction="out"/>
    </method>
    <method name="DisplayPinCode">
      <arg name="device" type="o" direction="in"/>
      <arg name="pincode" type="s" direction="in"/>
    </method>
    <method name="RequestPasskey">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="out"/>
    </method>
    <method name="DisplayPasskey">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="in"/>
      <arg name="entered" type="q" direction="in"/>
    </method>
    <method name="RequestConfirmation">
      <arg name="device" type="o" direction="in"/>
      <arg name="passkey" type="u" direction="in"/>
    </method>
    <method name="RequestAuthorization">
      <arg name="device" type="o" direction="in"/>
    </method>
    <method name="AuthorizeService">
      <arg name="device" type="o" direction="in"/>
      <arg name="uuid" type="s" direction="in"/>
    </method>
    <method name="Cancel"/>
  </interface>
</node>
"""


def device_icon_name(bluez_icon: str, name: str = "") -> str:
    icon = (bluez_icon or "").strip().lower()
    mapping = {
        "audio-headphones": "audio-headphones-symbolic",
        "audio-headset": "audio-headset-symbolic",
        "audio-card": "audio-speakers-symbolic",
        "audio-speakers": "audio-speakers-symbolic",
        "input-keyboard": "input-keyboard-symbolic",
        "input-mouse": "input-mouse-symbolic",
        "input-gaming": "input-gaming-symbolic",
        "phone": "phone-symbolic",
        "computer": "computer-symbolic",
        "printer": "printer-symbolic",
    }
    if icon in mapping:
        return mapping[icon]

    low = (name or "").lower()
    if any(k in low for k in ("airpod", "bud", "headphone", "wh-1000", "wf-1000", "qc", "bose")):
        return "audio-headphones-symbolic"
    if "headset" in low:
        return "audio-headset-symbolic"
    if any(k in low for k in ("speaker", "soundbar", "jbl", "sonos")):
        return "audio-speakers-symbolic"
    if any(k in low for k in ("mouse", "mx master", "trackpad")):
        return "input-mouse-symbolic"
    if "keyboard" in low:
        return "input-keyboard-symbolic"
    if any(k in low for k in ("controller", "xbox", "dualsense", "dualshock", "gamepad", "joy-con")):
        return "input-gaming-symbolic"
    if any(k in low for k in ("phone", "iphone", "pixel", "galaxy")):
        return "phone-symbolic"
    return "bluetooth-symbolic"


def _get_system_bus() -> Gio.DBusConnection | None:
    try:
        return Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    except Exception as e:
        log.debug("System D-Bus unavailable: %s", e)
        return None


def _call_dbus(
    path: str,
    iface: str,
    method: str,
    params: GLib.Variant | None = None,
    timeout_ms: int = 15000,
) -> tuple[bool, GLib.Variant | None, str]:
    bus = _get_system_bus()
    if not bus:
        return False, None, "System D-Bus unavailable"
    try:
        res = bus.call_sync(
            BLUEZ_BUS,
            path,
            iface,
            method,
            params,
            None,
            Gio.DBusCallFlags.NONE,
            timeout_ms,
            None,
        )
        return True, res, ""
    except GLib.Error as e:
        return False, None, e.message
    except Exception as e:
        return False, None, str(e)


def _set_dbus_prop(path: str, iface: str, prop: str, value: GLib.Variant) -> tuple[bool, str]:
    ok, _, err = _call_dbus(
        path,
        PROPS_IFACE,
        "Set",
        GLib.Variant("(ssv)", (iface, prop, value)),
        timeout_ms=6000,
    )
    return ok, err


def get_bluetooth_state(show_unnamed: bool = False) -> dict:
    """Snapshot active BlueZ adapter, paired/connected devices, nearby devices, and battery levels."""
    base = {
        "available": False,
        "error": None,
        "adapter": None,
        "devices": [],
    }

    ok, res, err = _call_dbus("/", OBJ_MANAGER_IFACE, "GetManagedObjects", None, timeout_ms=4000)
    if not ok or res is None:
        base["error"] = (
            "Bluetooth service is not running. Enable bluetooth.service to use Bluetooth."
            if "not provided" in err.lower() or "no such" in err.lower() or "name" in err.lower()
            else (err or "Could not connect to BlueZ.")
        )
        return base

    objects = res.unpack()[0]
    base["available"] = True

    adapters: list[dict] = []
    devices: list[dict] = []

    for obj_path, ifaces in objects.items():
        if ADAPTER_IFACE in ifaces:
            props = ifaces[ADAPTER_IFACE]
            adapters.append({
                "path": obj_path,
                "name": str(props.get("Name") or "Bluetooth"),
                "alias": str(props.get("Alias") or props.get("Name") or "Bluetooth"),
                "address": str(props.get("Address") or ""),
                "powered": bool(props.get("Powered", False)),
                "discoverable": bool(props.get("Discoverable", False)),
                "discovering": bool(props.get("Discovering", False)),
            })

    if not adapters:
        return base

    # Prefer the first powered adapter, otherwise first adapter
    adapters.sort(key=lambda a: (not a["powered"], a["path"]))
    adapter = adapters[0]
    base["adapter"] = adapter
    adapter_prefix = adapter["path"] + "/"

    for obj_path, ifaces in objects.items():
        if DEVICE_IFACE not in ifaces:
            continue
        if not obj_path.startswith(adapter_prefix):
            continue
        props = ifaces[DEVICE_IFACE]
        address = str(props.get("Address") or "")
        raw_name = str(props.get("Name") or "")
        alias = str(props.get("Alias") or raw_name or address)
        paired = bool(props.get("Paired", False))
        trusted = bool(props.get("Trusted", False))
        connected = bool(props.get("Connected", False))
        rssi = props.get("RSSI")
        rssi_val = int(rssi) if isinstance(rssi, (int, float)) else -999

        # Hide noisy MAC-only unnamed BLE beacons unless paired/connected or explicitly requested
        is_unnamed = (not raw_name) and bool(_MAC_LIKE_RE.match(alias.replace("-", ":")))
        if is_unnamed and not paired and not connected and not show_unnamed:
            continue

        battery_pct: int | None = None
        if BATTERY_IFACE in ifaces:
            bat_val = ifaces[BATTERY_IFACE].get("Percentage")
            if isinstance(bat_val, (int, float)):
                battery_pct = int(bat_val)

        devices.append({
            "path": obj_path,
            "address": address,
            "name": alias,
            "icon": device_icon_name(str(props.get("Icon") or ""), alias),
            "paired": paired,
            "trusted": trusted,
            "connected": connected,
            "rssi": rssi_val,
            "battery": battery_pct,
        })

    devices.sort(key=lambda d: (not d["connected"], not d["paired"], -d["rssi"], d["name"].lower()))
    base["devices"] = devices
    return base


def set_powered(adapter_path: str, powered: bool) -> tuple[bool, str]:
    return _set_dbus_prop(adapter_path, ADAPTER_IFACE, "Powered", GLib.Variant("b", powered))


def set_discoverable(adapter_path: str, discoverable: bool) -> tuple[bool, str]:
    return _set_dbus_prop(adapter_path, ADAPTER_IFACE, "Discoverable", GLib.Variant("b", discoverable))


def start_discovery(adapter_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(adapter_path, ADAPTER_IFACE, "StartDiscovery", None, timeout_ms=5000)
    if not ok and "in progress" in err.lower():
        return True, ""
    return ok, err


def stop_discovery(adapter_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(adapter_path, ADAPTER_IFACE, "StopDiscovery", None, timeout_ms=5000)
    if not ok and ("no discovery" in err.lower() or "not ready" in err.lower()):
        return True, ""
    return ok, err


def connect_device(device_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(device_path, DEVICE_IFACE, "Connect", None, timeout_ms=25000)
    return ok, err


def disconnect_device(device_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(device_path, DEVICE_IFACE, "Disconnect", None, timeout_ms=10000)
    return ok, err


def pair_and_connect_device(device_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(device_path, DEVICE_IFACE, "Pair", None, timeout_ms=45000)
    if not ok and "already exists" not in err.lower():
        return False, err
    _set_dbus_prop(device_path, DEVICE_IFACE, "Trusted", GLib.Variant("b", True))
    ok_c, _, err_c = _call_dbus(device_path, DEVICE_IFACE, "Connect", None, timeout_ms=25000)
    if not ok_c:
        return True, f"Paired (connect failed: {err_c})"
    return True, ""


def remove_device(adapter_path: str, device_path: str) -> tuple[bool, str]:
    ok, _, err = _call_dbus(
        adapter_path,
        ADAPTER_IFACE,
        "RemoveDevice",
        GLib.Variant("(o)", (device_path,)),
        timeout_ms=10000,
    )
    return ok, err


class BluetoothMonitor:
    """Subscribes to BlueZ D-Bus signals and exports a lightweight pairing Agent1."""

    def __init__(
        self,
        on_change: Callable[[], None],
        on_confirm_passkey: Callable[[str, int, Callable[[bool], None]], None] | None = None,
        on_request_pin: Callable[[str, Callable[[str | None], None]], None] | None = None,
        on_display_code: Callable[[str, str], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
        debounce_sec: float = 0.12,
    ):
        self._on_change = on_change
        self._on_confirm_passkey = on_confirm_passkey
        self._on_request_pin = on_request_pin
        self._on_display_code = on_display_code
        self._on_cancel = on_cancel
        self._debounce_ms = max(1, int(round(debounce_sec * 1000)))

        self._bus: Gio.DBusConnection | None = None
        self._sub_ids: list[int] = []
        self._agent_reg_id: int = 0
        self._agent_registered: bool = False
        self._debounce_source_id: int | None = None
        self._stopped = False
        self._agent_registering = False

    def start(self) -> None:
        if self._bus is not None:
            return
        self._stopped = False
        self._agent_registering = False
        bus = _get_system_bus()
        if not bus:
            return
        self._bus = bus

        for iface, member in (
            (OBJ_MANAGER_IFACE, "InterfacesAdded"),
            (OBJ_MANAGER_IFACE, "InterfacesRemoved"),
            (PROPS_IFACE, "PropertiesChanged"),
        ):
            sid = bus.signal_subscribe(
                BLUEZ_BUS,
                iface,
                member,
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_dbus_signal,
            )
            self._sub_ids.append(sid)

        self._register_agent()

    def stop(self) -> None:
        self._stopped = True
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
            self._debounce_source_id = None

        if self._bus:
            self._unregister_agent()
            for sid in self._sub_ids:
                try:
                    self._bus.signal_unsubscribe(sid)
                except Exception:
                    pass
            self._sub_ids.clear()
            self._bus = None

    def _on_dbus_signal(self, _conn, _sender, _path, _iface, _signal, _params) -> None:
        if self._stopped:
            return
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
        self._debounce_source_id = GLib.timeout_add(self._debounce_ms, self._fire_notify)

    def _fire_notify(self) -> bool:
        self._debounce_source_id = None
        if not self._stopped:
            self._on_change()
        return False

    def ensure_agent_registered(self) -> None:
        """Re-register the BlueZ pairing agent if bluetooth.service started late or restarted."""
        if not self._bus or self._agent_registered or self._agent_registering:
            return
        self._register_agent()

    def _register_agent(self) -> None:
        if not self._bus or self._agent_registering:
            return
        try:
            if not self._agent_reg_id:
                node_info = Gio.DBusNodeInfo.new_for_xml(_AGENT_XML)
                self._agent_reg_id = self._bus.register_object(
                    AGENT_PATH,
                    node_info.interfaces[0],
                    self._handle_agent_call,
                    None,
                    None,
                )
            self._agent_registering = True
            self._bus.call(
                BLUEZ_BUS,
                "/org/bluez",
                AGENT_MGR_IFACE,
                "RegisterAgent",
                GLib.Variant("(os)", (AGENT_PATH, "DisplayYesNo")),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
                self._on_register_agent_done,
            )
        except Exception as e:
            self._agent_registering = False
            log.debug("Bluetooth agent registration skipped: %s", e)

    def _on_register_agent_done(self, bus: Gio.DBusConnection, res: Gio.AsyncResult) -> None:
        self._agent_registering = False
        try:
            bus.call_finish(res)
            self._agent_registered = True
        except GLib.Error as e:
            if "already exists" in (e.message or "").lower():
                self._agent_registered = True
            else:
                log.debug("Bluetooth agent registration skipped: %s", e.message)
        except Exception as e:
            log.debug("Bluetooth agent registration skipped: %s", e)

    def _unregister_agent(self) -> None:
        if not self._bus:
            return
        if self._agent_registered:
            _call_dbus(
                "/org/bluez",
                AGENT_MGR_IFACE,
                "UnregisterAgent",
                GLib.Variant("(o)", (AGENT_PATH,)),
                timeout_ms=2000,
            )
            self._agent_registered = False
        if self._agent_reg_id:
            try:
                self._bus.unregister_object(self._agent_reg_id)
            except Exception:
                pass
            self._agent_reg_id = 0

    def _device_label(self, device_path: str) -> str:
        ok, res, _ = _call_dbus(
            device_path,
            PROPS_IFACE,
            "Get",
            GLib.Variant("(ss)", (DEVICE_IFACE, "Alias")),
            timeout_ms=2000,
        )
        if ok and res is not None:
            try:
                return str(res.unpack()[0])
            except Exception:
                pass
        return device_path.rsplit("/", 1)[-1]

    def _handle_agent_call(self, _conn, _sender, _path, _iface, method, params, invocation) -> None:
        args = params.unpack() if params else ()

        if method == "Release":
            self._agent_registered = False
            invocation.return_value(None)
            return

        if method == "Cancel":
            if self._on_cancel:
                GLib.idle_add(self._on_cancel)
            invocation.return_value(None)
            return

        if method in ("RequestAuthorization", "AuthorizeService") and len(args) >= 1:
            dev_name = self._device_label(args[0])
            if self._on_confirm_passkey:
                def done_auth(accepted: bool):
                    if accepted:
                        invocation.return_value(None)
                    else:
                        invocation.return_dbus_error("org.bluez.Error.Rejected", "Authorization rejected")
                GLib.idle_add(self._on_confirm_passkey, dev_name, -1, done_auth)
            else:
                invocation.return_dbus_error("org.bluez.Error.Rejected", "No UI handler")
            return

        if method == "RequestConfirmation" and len(args) >= 2:
            dev_name = self._device_label(args[0])
            passkey = int(args[1])
            if self._on_confirm_passkey:
                def done(accepted: bool):
                    if accepted:
                        invocation.return_value(None)
                    else:
                        invocation.return_dbus_error("org.bluez.Error.Rejected", "Passkey rejected")
                GLib.idle_add(self._on_confirm_passkey, dev_name, passkey, done)
            else:
                invocation.return_value(None)
            return

        if method == "RequestPinCode" and len(args) >= 1:
            dev_name = self._device_label(args[0])
            if self._on_request_pin:
                def done_pin(pin: str | None):
                    if pin:
                        invocation.return_value(GLib.Variant("(s)", (pin,)))
                    else:
                        invocation.return_dbus_error("org.bluez.Error.Canceled", "Canceled")
                GLib.idle_add(self._on_request_pin, dev_name, done_pin)
            else:
                invocation.return_dbus_error("org.bluez.Error.Canceled", "No UI handler")
            return

        if method == "RequestPasskey" and len(args) >= 1:
            dev_name = self._device_label(args[0])
            if self._on_request_pin:
                def done_pk(pin: str | None):
                    if pin and pin.isascii() and pin.isdigit():
                        val = int(pin)
                        if 0 <= val <= 999999:
                            invocation.return_value(GLib.Variant("(u)", (val,)))
                            return
                    invocation.return_dbus_error("org.bluez.Error.Canceled", "Canceled")
                GLib.idle_add(self._on_request_pin, dev_name, done_pk)
            else:
                invocation.return_dbus_error("org.bluez.Error.Canceled", "No UI handler")
            return

        if method in ("DisplayPasskey", "DisplayPinCode") and len(args) >= 2:
            dev_name = self._device_label(args[0])
            code = f"{int(args[1]):06d}" if method == "DisplayPasskey" else str(args[1])
            if self._on_display_code:
                GLib.idle_add(self._on_display_code, dev_name, code)
            invocation.return_value(None)
            return

        invocation.return_value(None)
