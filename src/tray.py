"""Pure Gio.DBus StatusNotifierItem (SNI) + DBusMenu system tray for arch-gtk.

Works across Waybar, nwg-panel, Swaybar, Ironbar, Polybar, KDE, XFCE, and GNOME
(with AppIndicator) without any external GTK3/AppIndicator dependencies.
"""
import logging
import math
import os
import threading
import time
from typing import Callable

try:
    import cairo
except ImportError:
    cairo = None
import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

import arch_maint
import audio
import backend
from constants import DEFAULT_TRAY_ITEMS
import displays
import peripherals
import power
import tray_popup
import wifi

log = logging.getLogger(__name__)

TRAY_ITEM_DEFS: list[tuple[str, str, str, str]] = [
    ("headset_battery", "Headset Battery", "Wireless headset charge level", "audio-headset-symbolic"),
    ("kbm_battery", "Mouse & Keyboard Battery", "Wireless mouse and keyboard charge levels", "input-mouse-symbolic"),
    ("cpu_telemetry", "CPU Load & Temp", "Processor temperature and usage", "system-run-symbolic"),
    ("gpu_telemetry", "GPU Load & Temp", "Graphics card temperature, usage, and VRAM", "video-display-symbolic"),
    ("npu_telemetry", "NPU Usage", "Neural Processing Unit utilization percentage", "applications-science-symbolic"),
    ("ram_telemetry", "RAM Usage", "System memory usage percentage and GiB", "drive-harddisk-symbolic"),
    ("disk_usage", "Disk Space (/)", "Root drive capacity percentage", "drive-harddisk-solidstate-symbolic"),
    ("power_profile", "Power Profile", "Current power profile with quick switching", "power-profile-balanced-symbolic"),
    ("night_light", "Night Light", "Blue light filter toggle and color temperature", "night-light-symbolic"),
    ("vpn_status", "VPN Status", "Active NetworkManager VPN connection and quick toggle", "network-vpn-symbolic"),
    ("audio_mute", "Audio & Mic Mute", "Quick mute controls for default output and microphone", "audio-volume-high-symbolic"),
    ("arch_updates", "Pending Arch Updates", "Official pacman updates count (checked every 30 min)", "software-update-available-symbolic"),
    ("reboot_updates", "Reboot Required Status", "Alert when a kernel upgrade needs a restart", "system-reboot-symbolic"),
]

_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="u" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

_MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
"""

_SNI_NODE_INFO = Gio.DBusNodeInfo.new_for_xml(_SNI_XML)
_MENU_NODE_INFO = Gio.DBusNodeInfo.new_for_xml(_MENU_XML)

_TRAY_PNG_CACHE: dict[tuple[str, int], tuple[int, int, bytes] | None] = {}


def _resolve_tray_asset(style: str) -> str | None:
    """Resolve arch-gtk custom tray PNG path (source tree or /usr/share/arch-gtk/assets)."""
    fname = "arch-gtk-systemtray-mono.png" if style == "mono" else "arch-gtk-systemtray.png"
    curr_dir = os.path.dirname(os.path.abspath(__file__))
    for candidate in (
        os.path.join(curr_dir, "assets", fname),
        os.path.join("/usr/share/arch-gtk/assets", fname),
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def _load_tray_png_pixmap(style: str = "color", size: int = 32) -> tuple[int, int, bytes] | None:
    """Load and scale custom tray PNG to ARGB32 big-endian bytes for SNI IconPixmap (cached)."""
    cache_key = (style, size)
    if cache_key in _TRAY_PNG_CACHE:
        return _TRAY_PNG_CACHE[cache_key]

    path = _resolve_tray_asset(style)
    if not path:
        _TRAY_PNG_CACHE[cache_key] = None
        return None
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
        if not pb.get_has_alpha():
            pb = pb.add_alpha(False, 0, 0, 0)
        w = pb.get_width()
        h = pb.get_height()
        stride = pb.get_rowstride()
        pixels = pb.get_pixels()
        out = bytearray(w * h * 4)
        for y in range(h):
            row = pixels[y * stride : y * stride + w * 4]
            dst = y * w * 4
            out[dst : dst + w * 4 : 4] = row[3::4]      # A
            out[dst + 1 : dst + w * 4 : 4] = row[0::4]  # R
            out[dst + 2 : dst + w * 4 : 4] = row[1::4]  # G
            out[dst + 3 : dst + w * 4 : 4] = row[2::4]  # B
        res = (w, h, bytes(out))
        _TRAY_PNG_CACHE[cache_key] = res
        return res
    except Exception as e:
        log.warning("Failed to load tray icon %s: %s", path, e)
        _TRAY_PNG_CACHE[cache_key] = None
        return None


def _render_badge_pixmap(
    text: str,
    accent_rgb: tuple[float, float, float],
    sub_text: str = "",
    size: int = 48,
    fill_pct: float | None = None,
) -> tuple[int, int, bytes] | None:
    """Render a crisp 48x48 SNI badge with a solid colored top label strip, bold value, and optional battery bar."""
    if cairo is None:
        return None
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surf)
    cr.set_antialias(cairo.ANTIALIAS_BEST)

    r, g, b = accent_rgb
    pad = 0.5
    w = size - 2.0 * pad
    h = size - 2.0 * pad
    rad = size * 0.16

    def _rounded_rect():
        cr.new_sub_path()
        cr.arc(pad + w - rad, pad + rad, rad, -math.pi / 2.0, 0.0)
        cr.arc(pad + w - rad, pad + h - rad, rad, 0.0, math.pi / 2.0)
        cr.arc(pad + rad, pad + h - rad, rad, math.pi / 2.0, math.pi)
        cr.arc(pad + rad, pad + rad, rad, math.pi, 3.0 * math.pi / 2.0)
        cr.close_path()

    # Dark base
    _rounded_rect()
    cr.set_source_rgba(0.06, 0.07, 0.10, 0.98)
    cr.fill()

    cx = size / 2.0
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)

    bar_h = 5.5 if fill_pct is not None else 0.0

    if sub_text:
        hdr_h = 16.0
        # Solid bright colored top header strip (clipped to rounded top corners)
        cr.save()
        _rounded_rect()
        cr.clip()
        cr.rectangle(pad, pad, w, hdr_h)
        cr.set_source_rgba(r, g, b, 1.0)
        cr.fill()
        cr.restore()

        # High-contrast label on colored header strip
        lbl_sz = 12.5 if len(sub_text) <= 2 else 11.0
        cr.set_font_size(lbl_sz)
        sext = cr.text_extents(sub_text)
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        if luma > 0.45:
            cr.set_source_rgba(0.05, 0.06, 0.08, 1.0)
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        hdr_cy = pad + hdr_h / 2.0
        cr.move_to(cx - sext.width / 2.0 - sext.x_bearing, hdr_cy - sext.height / 2.0 - sext.y_bearing)
        cr.show_text(sub_text)

        # Large bold white value filling middle area
        n = len(text)
        font_sz = 25.0 if n <= 2 else (18.5 if n == 3 else 14.5)
        cr.set_font_size(font_sz)
        ext = cr.text_extents(text)
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        body_h = h - hdr_h - bar_h
        body_cy = pad + hdr_h + body_h / 2.0
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, body_cy - ext.height / 2.0 - ext.y_bearing)
        cr.show_text(text)
    else:
        n = len(text)
        font_sz = 34.0 if n <= 1 else (29.0 if n == 2 else (22.0 if n == 3 else 17.0))
        cr.set_font_size(font_sz)
        ext = cr.text_extents(text)
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, (size - bar_h) / 2.0 - ext.height / 2.0 - ext.y_bearing)
        cr.show_text(text)

    # Optional bottom battery level fill bar
    if fill_pct is not None:
        frac = max(0.0, min(1.0, float(fill_pct) / 100.0))
        cr.save()
        _rounded_rect()
        cr.clip()
        # Subtle empty track
        cr.rectangle(pad, size - pad - bar_h, w, bar_h)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
        cr.fill()
        # Filled charge bar
        if frac > 0.0:
            cr.rectangle(pad, size - pad - bar_h, w * frac, bar_h)
            cr.set_source_rgba(r, g, b, 1.0)
            cr.fill()
        cr.restore()

    # Crisp thin outer border
    _rounded_rect()
    cr.set_line_width(1.5)
    cr.set_source_rgba(r, g, b, 0.85)
    cr.stroke()

    surf.flush()
    raw = surf.get_data()
    # Cairo ARGB32 on little-endian is BGRA in memory; SNI IconPixmap expects big-endian ARGB
    out = bytearray(len(raw))
    out[0::4] = raw[3::4]  # A
    out[1::4] = raw[2::4]  # R
    out[2::4] = raw[1::4]  # G
    out[3::4] = raw[0::4]  # B
    return size, size, bytes(out)


def _battery_color(level: int | None, charging: bool = False) -> tuple[float, float, float]:
    if charging:
        return (0.30, 0.79, 0.94)  # Cyan
    if level is None:
        return (0.60, 0.65, 0.72)
    if level <= 20:
        return (1.00, 0.27, 0.23)  # Red
    if level <= 45:
        return (1.00, 0.80, 0.04)  # Amber
    return (0.19, 0.82, 0.35)      # Green


class _SniIcon:
    """Single exported org.kde.StatusNotifierItem + optional com.canonical.dbusmenu object.

    Uses a dedicated D-Bus connection so closing it immediately triggers
    StatusNotifierWatcher NameOwnerChanged and removes the icon from Waybar/bars live.
    """

    def __init__(
        self,
        bus: Gio.DBusConnection,
        key: str,
        title: str,
        icon_name: str,
        on_activate: Callable[[], None] | None = None,
        menu_items: list[dict] | None = None,
        pixmap: tuple[int, int, bytes] | None = None,
        tooltip_title: str = "",
        tooltip_body: str = "",
    ):
        self._owns_bus = False
        try:
            addr = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            self._bus = Gio.DBusConnection.new_for_address_sync(
                addr,
                Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                None,
                None,
            )
            self._owns_bus = True
        except Exception as e:
            log.debug("Private SNI bus failed for %s, falling back to shared bus: %s", key, e)
            self._bus = bus

        self.key = key
        self.object_path = "/StatusNotifierItem" if self._owns_bus else f"/org/archgtk/StatusNotifierItem/{key}"
        self._has_menu = menu_items is not None
        self.menu_path = f"{self.object_path}/Menu" if self._has_menu else "/NO_DBUSMENU"
        self._title = title
        self._icon_name = icon_name
        self._pixmap = pixmap
        self._tooltip_title = tooltip_title or title
        self._tooltip_body = tooltip_body
        self._on_activate = on_activate
        self._menu_items: list[dict] = menu_items or []
        self._menu_revision = 1
        self._sni_reg_id = 0
        self._menu_reg_id = 0

        self._sni_reg_id = self._bus.register_object(
            self.object_path,
            _SNI_NODE_INFO.interfaces[0],
            self._handle_sni_call,
            self._handle_sni_get_prop,
            None,
        )
        if self._has_menu:
            self._menu_reg_id = self._bus.register_object(
                self.menu_path,
                _MENU_NODE_INFO.interfaces[0],
                self._handle_menu_call,
                self._handle_menu_get_prop,
                None,
            )
        self.register_with_watcher()

    def register_with_watcher(self) -> None:
        try:
            self._bus.call(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self.object_path,)),
                None,
                Gio.DBusCallFlags.NONE,
                2000,
                None,
                None,
            )
        except Exception as e:
            log.debug("SNI register failed for %s: %s", self.key, e)

    def update(
        self,
        *,
        icon_name: str | None = None,
        pixmap: tuple[int, int, bytes] | None = None,
        clear_pixmap: bool = False,
        tooltip_title: str | None = None,
        tooltip_body: str | None = None,
        menu_items: list[dict] | None = None,
    ) -> None:
        icon_changed = False
        tip_changed = False
        menu_changed = False

        if icon_name is not None and icon_name != self._icon_name:
            self._icon_name = icon_name
            icon_changed = True
        if clear_pixmap and self._pixmap is not None:
            self._pixmap = None
            icon_changed = True
        elif pixmap is not None and pixmap != self._pixmap:
            self._pixmap = pixmap
            icon_changed = True

        if tooltip_title is not None and tooltip_title != self._tooltip_title:
            self._tooltip_title = tooltip_title
            tip_changed = True
        if tooltip_body is not None and tooltip_body != self._tooltip_body:
            self._tooltip_body = tooltip_body
            tip_changed = True

        if menu_items is not None:
            old_sig = [(m.get("id"), m.get("label"), m.get("type"), m.get("enabled")) for m in self._menu_items]
            new_sig = [(m.get("id"), m.get("label"), m.get("type"), m.get("enabled")) for m in menu_items]
            self._menu_items = menu_items
            if old_sig != new_sig:
                self._menu_revision += 1
                menu_changed = True

        try:
            if icon_changed:
                self._bus.emit_signal(None, self.object_path, "org.kde.StatusNotifierItem", "NewIcon", None)
            if tip_changed:
                self._bus.emit_signal(None, self.object_path, "org.kde.StatusNotifierItem", "NewToolTip", None)
            if menu_changed and self._has_menu:
                self._bus.emit_signal(
                    None,
                    self.menu_path,
                    "com.canonical.dbusmenu",
                    "LayoutUpdated",
                    GLib.Variant("(ui)", (self._menu_revision, 0)),
                )
        except Exception as e:
            log.debug("SNI signal emit failed for %s: %s", self.key, e)

    def destroy(self) -> None:
        try:
            self._bus.emit_signal(
                None,
                self.object_path,
                "org.kde.StatusNotifierItem",
                "NewStatus",
                GLib.Variant("(s)", ("Passive",)),
            )
        except Exception:
            pass
        if self._sni_reg_id:
            try:
                self._bus.unregister_object(self._sni_reg_id)
            except Exception:
                pass
            self._sni_reg_id = 0
        if self._menu_reg_id:
            try:
                self._bus.unregister_object(self._menu_reg_id)
            except Exception:
                pass
            self._menu_reg_id = 0
        if self._owns_bus:
            try:
                self._bus.close_sync(None)
            except Exception:
                pass
            self._owns_bus = False

    # ── SNI D-Bus Handlers ─────────────────────────────────────────────────────

    def _handle_sni_get_prop(self, _conn, _sender, _path, _iface, prop: str):
        if prop == "Category":
            return GLib.Variant("s", "SystemServices")
        if prop == "Id":
            return GLib.Variant("s", f"arch-gtk-{self.key}")
        if prop == "Title":
            return GLib.Variant("s", self._title)
        if prop == "Status":
            return GLib.Variant("s", "Active")
        if prop == "WindowId":
            return GLib.Variant("u", 0)
        if prop == "IconName":
            return GLib.Variant("s", "" if self._pixmap else self._icon_name)
        if prop == "IconPixmap":
            if self._pixmap:
                w, h, data = self._pixmap
                return GLib.Variant("a(iiay)", [(w, h, data)])
            return GLib.Variant("a(iiay)", [])
        if prop in ("OverlayIconName", "AttentionIconName"):
            return GLib.Variant("s", "")
        if prop == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("", [], self._tooltip_title, self._tooltip_body))
        if prop == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop == "Menu":
            return GLib.Variant("o", self.menu_path)
        return None

    def _handle_sni_call(self, _conn, _sender, _path, _iface, method: str, _params, invocation):
        if method in ("Activate", "SecondaryActivate") and self._on_activate is not None:
            GLib.idle_add(self._invoke_activate)
        invocation.return_value(None)

    def _invoke_activate(self) -> bool:
        try:
            self._on_activate()
        except Exception as e:
            log.debug("SNI activate callback error: %s", e)
        return False

    # ── DBusMenu Handlers ──────────────────────────────────────────────────────

    def _item_props_dict(self, item: dict) -> dict[str, GLib.Variant]:
        if item.get("type") == "separator":
            return {"type": GLib.Variant("s", "separator")}
        props: dict[str, GLib.Variant] = {
            "label": GLib.Variant("s", str(item.get("label", ""))),
            "enabled": GLib.Variant("b", bool(item.get("enabled", True))),
            "visible": GLib.Variant("b", True),
        }
        if item.get("icon"):
            props["icon-name"] = GLib.Variant("s", str(item["icon"]))
        return props

    def _build_layout_tuple(self, parent_id: int) -> tuple:
        if parent_id != 0:
            for item in self._menu_items:
                if item.get("id") == parent_id:
                    return (parent_id, self._item_props_dict(item), [])
            return (parent_id, {}, [])

        children = [
            GLib.Variant("(ia{sv}av)", (int(item["id"]), self._item_props_dict(item), []))
            for item in self._menu_items
        ]
        root_props = {"children-display": GLib.Variant("s", "submenu")}
        return (0, root_props, children)

    def _handle_menu_get_prop(self, _conn, _sender, _path, _iface, prop: str):
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop == "Status":
            return GLib.Variant("s", "normal")
        if prop == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _handle_menu_call(self, _conn, _sender, _path, _iface, method: str, params, invocation):
        if method == "GetLayout":
            parent_id = int(params[0])
            layout = self._build_layout_tuple(parent_id)
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._menu_revision, layout)))
            return
        if method == "GetGroupProperties":
            ids = set(int(i) for i in params[0])
            out = []
            for item in self._menu_items:
                iid = int(item["id"])
                if iid in ids:
                    out.append((iid, self._item_props_dict(item)))
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
            return
        if method == "GetProperty":
            iid, name = int(params[0]), str(params[1])
            for item in self._menu_items:
                if int(item["id"]) == iid:
                    val = self._item_props_dict(item).get(name, GLib.Variant("s", ""))
                    invocation.return_value(GLib.Variant("(v)", (val,)))
                    return
            invocation.return_value(GLib.Variant("(v)", (GLib.Variant("s", ""),)))
            return
        if method == "Event":
            iid, ev_id = int(params[0]), str(params[1])
            if ev_id == "clicked":
                for item in self._menu_items:
                    if int(item["id"]) == iid and callable(item.get("callback")):
                        cb = item["callback"]
                        GLib.idle_add(lambda fn=cb: (fn(), False)[1])
                        break
            invocation.return_value(None)
            return
        if method == "EventGroup":
            for ev in params[0]:
                iid, ev_id = int(ev[0]), str(ev[1])
                if ev_id == "clicked":
                    for item in self._menu_items:
                        if int(item["id"]) == iid and callable(item.get("callback")):
                            cb = item["callback"]
                            GLib.idle_add(lambda fn=cb: (fn(), False)[1])
                            break
            invocation.return_value(GLib.Variant("(ai)", ([],)))
            return
        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return
        if method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            return
        invocation.return_value(None)


class TrayManager:
    """Manages the main arch-gtk SNI icon, right-click menu, and optional solo tray icons."""

    def __init__(self, app):
        self.app = app
        self._bus: Gio.DBusConnection | None = None
        self._watcher_id: int = 0
        self._poll_timer_id: int | None = None
        self._polling = False
        self._pending_poll = False
        self._audio_refreshing = False
        self._audio_refresh_pending = False
        self._active = False
        self._held = False

        self._main_icon: _SniIcon | None = None
        self._solo_icons: dict[str, _SniIcon] = {}
        self._quick_popup: tray_popup.QuickTrayPopup | None = None
        self._last_data: dict = {}
        self._prev_cpu_idle: float = 0.0
        self._prev_cpu_total: float = 0.0
        self._last_updates_ts: float = 0.0
        self._cached_updates_count: int | None = None
        self._low_bat_notified: set[str] = set()

    def _get_item_mode(self, key: str) -> str:
        items = self.app.ui_settings.get("tray_items") or {}
        mode = str(items.get(key, DEFAULT_TRAY_ITEMS.get(key, "off")))
        return mode if mode in ("menu", "solo", "off") else DEFAULT_TRAY_ITEMS.get(key, "off")

    def sync_from_settings(self) -> None:
        enabled = bool(self.app.ui_settings.get("tray_enabled", False))
        if enabled and not self._active:
            self.start()
        elif not enabled and self._active:
            self.stop()
        elif enabled and self._active:
            # Refresh immediately when user changes menu/solo/off choices
            self._apply_snapshot(self._last_data)
            self._trigger_poll()

    def start(self) -> None:
        if self._active:
            return
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception as e:
            log.warning("Could not connect to session D-Bus for system tray: %s", e)
            return

        self._active = True
        if not self._held:
            self.app.hold()
            self._held = True

        if getattr(self.app, "win", None):
            self.app.win.set_hide_on_close(True)

        icon_style = str(self.app.ui_settings.get("tray_icon_style", "color"))
        main_pixmap = _load_tray_png_pixmap(icon_style, size=32)

        self._main_icon = _SniIcon(
            bus=self._bus,
            key="main",
            title="arch-gtk",
            icon_name="com.marley.arch-gtk" if not main_pixmap else "",
            on_activate=self._on_main_activate,
            menu_items=self._build_main_menu(),
            pixmap=main_pixmap,
            tooltip_title="arch-gtk",
            tooltip_body="Left-click for Quick Panel • Right-click to Open / Quit",
        )

        # Re-register all icons if Waybar / SNI watcher restarts
        self._watcher_id = Gio.bus_watch_name_on_connection(
            self._bus,
            "org.kde.StatusNotifierWatcher",
            Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared,
            None,
        )

        self._trigger_poll()
        self._poll_timer_id = GLib.timeout_add_seconds(20, self._on_poll_tick)

    def stop(self) -> None:
        if not self._active:
            return
        self._active = False

        if self._poll_timer_id is not None:
            GLib.source_remove(self._poll_timer_id)
            self._poll_timer_id = None

        if self._watcher_id:
            Gio.bus_unwatch_name(self._watcher_id)
            self._watcher_id = 0

        if self._main_icon:
            self._main_icon.destroy()
            self._main_icon = None

        for icon in list(self._solo_icons.values()):
            icon.destroy()
        self._solo_icons.clear()

        if self._quick_popup is not None:
            self._quick_popup.destroy()
            self._quick_popup = None

        if getattr(self.app, "win", None):
            self.app.win.set_hide_on_close(False)

        if self._held:
            self._held = False
            self.app.release()

    def _on_watcher_appeared(self, _conn, _name, _owner) -> None:
        if not self._active:
            return
        if self._main_icon:
            self._main_icon.register_with_watcher()
        for icon in self._solo_icons.values():
            icon.register_with_watcher()

    def _on_poll_tick(self) -> bool:
        if not self._active:
            return False
        self._trigger_poll()
        return True

    @staticmethod
    def _collect_audio_snapshot() -> dict | None:
        ast = audio.get_audio_state()
        if not ast.get("available"):
            return None
        def_sink = next((s for s in (ast.get("sinks") or []) if s.get("name") == ast.get("default_sink")), None)
        def_src = next((s for s in (ast.get("sources") or []) if s.get("name") == ast.get("default_source")), None)
        return {
            "available": True,
            "sink_name": def_sink["name"] if def_sink else "",
            "sink_desc": def_sink.get("description", "Output") if def_sink else "Output",
            "sink_volume": int(def_sink.get("volume", 50)) if def_sink else 50,
            "sink_muted": bool(def_sink.get("mute", False)) if def_sink else False,
            "source_name": def_src["name"] if def_src else "",
            "source_muted": bool(def_src.get("mute", False)) if def_src else False,
        }

    def on_audio_event(self) -> None:
        """Lightweight audio refresh for an open Quick Panel or solo volume badge."""
        if not self._active:
            return
        popup_open = bool(self._quick_popup and self._quick_popup.win and self._quick_popup.win.get_visible())
        audio_mode = self._get_item_mode("audio_mute")
        if not ((popup_open and audio_mode == "menu") or audio_mode == "solo"):
            return
        if self._audio_refreshing:
            self._audio_refresh_pending = True
            return
        self._audio_refreshing = True
        self._audio_refresh_pending = False

        def worker():
            try:
                aud = self._collect_audio_snapshot()
            except Exception as e:
                log.debug("Tray quick audio refresh failed: %s", e)
                aud = None
            GLib.idle_add(self._on_audio_refresh_done, aud)

        threading.Thread(target=worker, daemon=True).start()

    def _on_audio_refresh_done(self, aud: dict | None) -> bool:
        self._audio_refreshing = False
        if not self._active:
            self._audio_refresh_pending = False
            return False
        if aud is not None:
            self._last_data["audio"] = aud
        else:
            self._last_data.pop("audio", None)
        self._apply_snapshot(self._last_data)
        if self._quick_popup and self._quick_popup.win and self._quick_popup.win.get_visible():
            self._quick_popup.update_data(self._last_data)
        if self._audio_refresh_pending:
            self._audio_refresh_pending = False
            self.on_audio_event()
        return False

    def _trigger_poll(self) -> None:
        if not self._active:
            return
        if self._polling:
            self._pending_poll = True
            return
        self._polling = True
        self._pending_poll = False

        modes = {k: self._get_item_mode(k) for k, _, _, _ in TRAY_ITEM_DEFS}
        popup_open = bool(self._quick_popup and self._quick_popup.win and self._quick_popup.win.get_visible())
        low_bat_alerts = bool(self.app.ui_settings.get("tray_low_battery_notify", True))

        def worker():
            data: dict = {}
            try:
                need_hs = modes["headset_battery"] != "off" or popup_open or low_bat_alerts
                need_kbm = modes["kbm_battery"] != "off" or popup_open or low_bat_alerts
                upower_dump = peripherals.read_upower_dump() if (need_hs and need_kbm) else None
                if need_hs:
                    data["headsets"] = audio.get_headset_battery(upower_output=upower_dump)
                if need_kbm:
                    data["kbm"] = peripherals.get_input_batteries(upower_output=upower_dump)
                if modes["cpu_telemetry"] != "off" or popup_open:
                    data["cpu_temp"] = backend.get_cpu_temp()
                    idle, total = backend.get_live_cpu_utilization()
                    diff_total = total - self._prev_cpu_total
                    cpu_pct = None
                    if self._prev_cpu_total > 0.0 and diff_total > 0.0:
                        cpu_pct = max(0.0, min(100.0, (1.0 - ((idle - self._prev_cpu_idle) / diff_total)) * 100.0))
                    self._prev_cpu_idle = idle
                    self._prev_cpu_total = total
                    data["cpu_pct"] = cpu_pct
                if modes["gpu_telemetry"] != "off" or popup_open:
                    data["gpu"] = backend.get_gpu_telemetry()
                if modes["npu_telemetry"] != "off" or popup_open:
                    data["npu"] = backend.get_npu_telemetry(consumer="tray")
                if modes["ram_telemetry"] != "off" or popup_open:
                    mem_info, _ = backend.get_memory_and_swap_info()
                    data["ram"] = mem_info  # (used_gb, total_gb, pct)
                if modes["disk_usage"] != "off" or popup_open:
                    data["disk"] = backend.get_disk_info()  # (used_gb, total_gb, pct)
                if modes["power_profile"] != "off" or popup_open:
                    ps = power.get_power_state()
                    data["power_profiles"] = ps.get("profiles") or {}
                if modes["vpn_status"] != "off" or popup_open:
                    ws = wifi.get_wifi_state(rescan=False)
                    data["vpns"] = ws.get("vpn_connections") or []
                if modes["audio_mute"] != "off" or popup_open:
                    aud = self._collect_audio_snapshot()
                    if aud is not None:
                        data["audio"] = aud
                if modes["arch_updates"] != "off":
                    now = time.monotonic()
                    if self._cached_updates_count is None or (now - self._last_updates_ts) >= 1800.0:
                        res_u = arch_maint.check_official_updates()
                        if res_u.get("checked"):
                            self._cached_updates_count = len(res_u.get("updates") or [])
                            self._last_updates_ts = now
                    data["arch_updates"] = self._cached_updates_count
                if modes["reboot_updates"] != "off" or popup_open:
                    data["reboot"] = backend.get_reboot_required()
                if modes["night_light"] != "off":
                    data["night_light"] = displays.get_night_light_info()
            except Exception as e:
                log.debug("Tray background poll failed: %s", e)
            GLib.idle_add(self._on_poll_done, data)

        threading.Thread(target=worker, daemon=True).start()

    def _on_poll_done(self, data: dict) -> bool:
        self._polling = False
        if not self._active:
            self._pending_poll = False
            return False
        self._last_data = data
        self._check_low_battery_notifications(data)
        self._apply_snapshot(data)
        if self._quick_popup and self._quick_popup.win and self._quick_popup.win.get_visible():
            self._quick_popup.update_data(data)
        if self._pending_poll:
            self._pending_poll = False
            self._trigger_poll()
        return False

    def _check_low_battery_notifications(self, data: dict) -> None:
        if not self.app.ui_settings.get("tray_low_battery_notify", True):
            return
        devices: list[tuple[str, int | None, bool]] = []
        for hs in (data.get("headsets") or []):
            devices.append((hs.get("device", "Headset"), hs.get("level"), hs.get("status") == "BATTERY_CHARGING"))
        for kb in (data.get("kbm") or []):
            devices.append((kb.get("device", "Peripheral"), kb.get("level"), bool(kb.get("charging"))))

        for name, level, charging in devices:
            if level is None:
                continue
            key = name.strip().lower()
            if charging or level > 25:
                self._low_bat_notified.discard(key)
            elif level <= 20 and key not in self._low_bat_notified:
                self._low_bat_notified.add(key)
                try:
                    notif = Gio.Notification.new(f"Low Battery: {name}")
                    notif.set_body(f"{name} is at {level}%. Plug it in soon.")
                    notif.set_priority(Gio.NotificationPriority.HIGH)
                    self.app.send_notification(f"low-bat-{key}", notif)
                except Exception as e:
                    log.debug("Low-battery notification failed: %s", e)

    # ── Actions ────────────────────────────────────────────────────────────────

    def _on_main_activate(self) -> None:
        win = getattr(self.app, "win", None)
        if win is not None and win.get_visible():
            win.present()
            return
        action = str(self.app.ui_settings.get("tray_click_action", "quick_panel"))
        if action == "window":
            self._open_tab(None)
        else:
            self._toggle_quick_popup()

    def _toggle_quick_popup(self) -> None:
        if self._quick_popup is None:
            self._quick_popup = tray_popup.QuickTrayPopup(self.app, self)
        self._quick_popup.toggle(self._last_data)

    def _open_tab(self, tab_name: str | None) -> None:
        win = getattr(self.app, "win", None)
        if win is None:
            return
        win.set_visible(True)
        win.present()
        if tab_name:
            if hasattr(self.app, "select_page") and callable(self.app.select_page):
                self.app.select_page(tab_name)
            elif hasattr(self.app, "view_stack") and self.app.view_stack:
                self.app.view_stack.set_visible_child_name(tab_name)

    def _toggle_night_light(self, target_state: bool | None = None) -> None:
        nl = self._last_data.get("night_light") or {}
        if not nl.get("available"):
            self._open_tab("displays")
            return
        new_state = (not bool(nl.get("active"))) if target_state is None else bool(target_state)
        nl["active"] = new_state  # Optimistic update to prevent double-click races
        temp = int(self.app.ui_settings.get("night_light_temp", 4500))
        backend_name = nl.get("backend")

        def worker():
            displays.set_night_light(new_state, temp, backend=backend_name)
            time.sleep(0.25)
            GLib.idle_add(self._trigger_poll)

        threading.Thread(target=worker, daemon=True).start()

    def quit_app(self) -> None:
        self.stop()
        self.app.quit()

    # ── Menu & Solo Icon Sync ──────────────────────────────────────────────────

    def _build_main_menu(self) -> list[dict]:
        """Minimal right-click menu: Open arch-gtk and Quit arch-gtk."""
        return [
            {
                "id": 1,
                "label": "Open arch-gtk",
                "callback": lambda: self._open_tab(None),
                "icon": "computer-symbolic",
                "enabled": True,
            },
            {"id": 2, "type": "separator"},
            {
                "id": 3,
                "label": "Quit arch-gtk",
                "callback": self.quit_app,
                "icon": "application-exit-symbolic",
                "enabled": True,
            },
        ]

    def _apply_snapshot(self, data: dict) -> None:
        if not self._active or self._bus is None or self._main_icon is None:
            return

        # 1. Update Main Icon tooltip & menu
        tip_lines: list[str] = []
        any_warn = False

        if self._get_item_mode("headset_battery") == "menu":
            for hs in (data.get("headsets") or []):
                lvl = hs.get("level")
                chg = hs.get("status") == "BATTERY_CHARGING"
                if lvl is not None and lvl <= 20 and not chg:
                    any_warn = True
                val = f"{lvl}% Charging" if (chg and lvl is not None) else ("Charging" if chg else f"{lvl}%")
                tip_lines.append(f"Headset: {hs.get('device', 'Headset')} · {val}")

        if self._get_item_mode("kbm_battery") == "menu":
            for kb in (data.get("kbm") or []):
                lvl = kb.get("level")
                chg = bool(kb.get("charging"))
                if lvl is not None and lvl <= 20 and not chg:
                    any_warn = True
                val = f"{lvl}% Charging" if (chg and lvl is not None) else ("Charging" if chg else f"{lvl}%")
                kind_lbl = "Mouse" if kb.get("kind") == "mouse" else "Keyboard"
                tip_lines.append(f"{kind_lbl}: {kb.get('device', kind_lbl)} · {val}")

        if self._get_item_mode("cpu_telemetry") == "menu":
            cpu_parts = []
            if data.get("cpu_pct") is not None:
                cpu_parts.append(f"{data['cpu_pct']:.0f}%")
            if data.get("cpu_temp") is not None:
                cpu_parts.append(f"{data['cpu_temp']:.0f}°C")
            if cpu_parts:
                tip_lines.append(f"CPU: {' · '.join(cpu_parts)}")

        if self._get_item_mode("gpu_telemetry") == "menu":
            gpu = data.get("gpu")
            if gpu:
                g_parts = []
                if gpu.get("usage_pct") is not None:
                    g_parts.append(f"{gpu['usage_pct']:.0f}%")
                if gpu.get("temp_c") is not None:
                    g_parts.append(f"{gpu['temp_c']:.0f}°C")
                if g_parts:
                    tip_lines.append(f"GPU: {' · '.join(g_parts)}")

        if self._get_item_mode("npu_telemetry") == "menu":
            npu = data.get("npu")
            if npu:
                tip_lines.append(f"NPU: {npu['usage_pct']:.0f}%")

        if self._get_item_mode("ram_telemetry") == "menu":
            ram = data.get("ram")
            if ram and ram[1] > 0:
                tip_lines.append(f"RAM: {ram[0]:.1f}/{ram[1]:.0f} GiB ({ram[2]:.0f}%)")

        if self._get_item_mode("night_light") == "menu":
            nl = data.get("night_light") or {}
            if nl.get("available") and nl.get("active"):
                tip_lines.append(f"Night Light: {nl.get('temperature', 4500)}K")

        if self._get_item_mode("reboot_updates") == "menu":
            reb = data.get("reboot")
            if reb and reb[0]:
                any_warn = True
                tip_lines.append("Reboot Required (kernel upgraded)")

        icon_style = str(self.app.ui_settings.get("tray_icon_style", "color"))
        main_pixmap = _load_tray_png_pixmap(icon_style, size=32)
        self._main_icon.update(
            icon_name=("dialog-warning-symbolic" if any_warn else "com.marley.arch-gtk") if not main_pixmap else "",
            pixmap=main_pixmap,
            clear_pixmap=(main_pixmap is None),
            tooltip_title="arch-gtk",
            tooltip_body="\n".join(tip_lines) if tip_lines else "Left-click for Quick Panel • Right-click to Open / Quit",
            menu_items=self._build_main_menu(),
        )

        # 2. Compute desired Solo Tray Icons
        desired_solo: dict[str, dict] = {}

        if self._get_item_mode("headset_battery") == "solo":
            hs_list = data.get("headsets") or []
            if hs_list:
                hs = hs_list[0]
                lvl = hs.get("level")
                chg = hs.get("status") == "BATTERY_CHARGING"
                txt = (f"{lvl}%" if not chg else f"{lvl}⚡") if lvl is not None else "⚡"
                desired_solo["headset"] = {
                    "title": hs.get("device", "Headset"),
                    "tab": "audio",
                    "icon": "audio-headset-symbolic",
                    "pixmap": _render_badge_pixmap(txt, _battery_color(lvl, chg), sub_text="HS", fill_pct=lvl),
                    "tip_title": hs.get("device", "Headset"),
                    "tip_body": f"Battery: {lvl}%" + (" (Charging)" if chg else "") if lvl is not None else "Charging",
                }

        if self._get_item_mode("kbm_battery") == "solo":
            for kb in (data.get("kbm") or []):
                kind = kb.get("kind", "mouse")
                skey = f"kbm_{kind}"
                if skey in desired_solo:
                    continue
                lvl = kb.get("level")
                chg = bool(kb.get("charging"))
                txt = (f"{lvl}%" if not chg else f"{lvl}⚡") if lvl is not None else "⚡"
                sub = "MS" if kind == "mouse" else "KB"
                desired_solo[skey] = {
                    "title": kb.get("device", kind.title()),
                    "tab": "input",
                    "icon": "input-mouse-symbolic" if kind == "mouse" else "input-keyboard-symbolic",
                    "pixmap": _render_badge_pixmap(txt, _battery_color(lvl, chg), sub_text=sub, fill_pct=lvl),
                    "tip_title": kb.get("device", kind.title()),
                    "tip_body": f"Battery: {lvl}%" + (" (Charging)" if chg else "") if lvl is not None else "Charging",
                }

        if self._get_item_mode("cpu_telemetry") == "solo":
            cpu_t = data.get("cpu_temp")
            cpu_p = data.get("cpu_pct")
            if cpu_t is not None or cpu_p is not None:
                val_txt = f"{cpu_t:.0f}°" if cpu_t is not None else f"{cpu_p:.0f}%"
                col = (1.00, 0.27, 0.23) if (cpu_t is not None and cpu_t >= 85) else (
                    (1.00, 0.80, 0.04) if (cpu_t is not None and cpu_t >= 70) else (0.30, 0.79, 0.94)
                )
                tip_parts = []
                if cpu_p is not None:
                    tip_parts.append(f"Load: {cpu_p:.1f}%")
                if cpu_t is not None:
                    tip_parts.append(f"Temp: {cpu_t:.1f}°C")
                desired_solo["cpu"] = {
                    "title": "CPU",
                    "tab": "dashboard",
                    "icon": "system-run-symbolic",
                    "pixmap": _render_badge_pixmap(val_txt, col, sub_text="CPU"),
                    "tip_title": "CPU Telemetry",
                    "tip_body": " · ".join(tip_parts),
                }

        if self._get_item_mode("gpu_telemetry") == "solo":
            gpu = data.get("gpu")
            if gpu and (gpu.get("temp_c") is not None or gpu.get("usage_pct") is not None):
                gt = gpu.get("temp_c")
                gp = gpu.get("usage_pct")
                val_txt = f"{gt:.0f}°" if gt is not None else f"{gp:.0f}%"
                col = (1.00, 0.27, 0.23) if (gt is not None and gt >= 85) else (
                    (1.00, 0.80, 0.04) if (gt is not None and gt >= 70) else (0.97, 0.15, 0.52)
                )
                tip_parts = []
                if gp is not None:
                    tip_parts.append(f"Load: {gp:.0f}%")
                if gt is not None:
                    tip_parts.append(f"Temp: {gt:.1f}°C")
                if gpu.get("vram_used_gb") is not None and gpu.get("vram_total_gb") is not None:
                    tip_parts.append(f"VRAM: {gpu['vram_used_gb']:.1f}/{gpu['vram_total_gb']:.1f} GiB")
                desired_solo["gpu"] = {
                    "title": "GPU",
                    "tab": "dashboard",
                    "icon": "video-display-symbolic",
                    "pixmap": _render_badge_pixmap(val_txt, col, sub_text="GPU"),
                    "tip_title": gpu.get("name", "GPU Telemetry"),
                    "tip_body": " · ".join(tip_parts),
                }

        if self._get_item_mode("npu_telemetry") == "solo":
            npu = data.get("npu")
            if npu:
                np = npu["usage_pct"]
                col = (0.69, 0.32, 0.87) if np < 80 else (1.00, 0.80, 0.04)
                desired_solo["npu"] = {
                    "title": "NPU",
                    "tab": "dashboard",
                    "icon": "applications-science-symbolic",
                    "pixmap": _render_badge_pixmap(f"{np:.0f}%", col, sub_text="NPU"),
                    "tip_title": npu.get("name", "NPU"),
                    "tip_body": f"Usage: {np:.1f}% ({npu.get('driver', '')})",
                }

        if self._get_item_mode("ram_telemetry") == "solo":
            ram = data.get("ram")
            if ram and ram[1] > 0:
                used_g, tot_g, rpct = ram
                col = (1.00, 0.27, 0.23) if rpct >= 85 else (
                    (1.00, 0.80, 0.04) if rpct >= 70 else (0.19, 0.82, 0.35)
                )
                desired_solo["ram"] = {
                    "title": "RAM",
                    "tab": "dashboard",
                    "icon": "drive-harddisk-symbolic",
                    "pixmap": _render_badge_pixmap(f"{rpct:.0f}%", col, sub_text="RAM"),
                    "tip_title": "Memory Usage",
                    "tip_body": f"{used_g:.1f} / {tot_g:.1f} GiB ({rpct:.0f}%)",
                }

        if self._get_item_mode("disk_usage") == "solo":
            disk = data.get("disk")
            if disk and disk[1] > 0:
                used_d, tot_d, dpct = disk
                col = (1.00, 0.27, 0.23) if dpct >= 90 else (
                    (1.00, 0.80, 0.04) if dpct >= 80 else (0.30, 0.79, 0.94)
                )
                desired_solo["disk"] = {
                    "title": "Disk (/)",
                    "tab": "storage",
                    "icon": "drive-harddisk-solidstate-symbolic",
                    "pixmap": _render_badge_pixmap(f"{dpct:.0f}%", col, sub_text="DSK"),
                    "tip_title": "Root Disk Space",
                    "tip_body": f"{used_d:.0f} / {tot_d:.0f} GiB ({dpct:.0f}%)",
                }

        if self._get_item_mode("power_profile") == "solo":
            pp = data.get("power_profiles") or {}
            if pp.get("supported") and pp.get("active"):
                act = pp["active"]
                short, col = {
                    "performance": ("PRF", (1.00, 0.35, 0.25)),
                    "balanced": ("BAL", (0.30, 0.79, 0.94)),
                    "power-saver": ("SAV", (0.19, 0.82, 0.35)),
                }.get(act, ("PWR", (0.60, 0.65, 0.72)))
                desired_solo["power"] = {
                    "title": "Power Profile",
                    "tab": "power",
                    "icon": "power-profile-balanced-symbolic",
                    "pixmap": _render_badge_pixmap(short, col, sub_text="PWR"),
                    "tip_title": "Power Profile",
                    "tip_body": f"Active: {act.replace('-', ' ').title()}",
                }

        if self._get_item_mode("night_light") == "solo":
            nl = data.get("night_light") or {}
            if nl.get("available"):
                nl_on = bool(nl.get("active"))
                temp = nl.get("temperature", 4500)
                col = (1.00, 0.72, 0.25) if nl_on else (0.55, 0.58, 0.64)
                desired_solo["night_light"] = {
                    "title": "Night Light",
                    "tab": "displays",
                    "icon": "night-light-symbolic",
                    "pixmap": _render_badge_pixmap("ON" if nl_on else "OFF", col, sub_text="NL"),
                    "tip_title": "Night Light",
                    "tip_body": f"Active ({temp}K)" if nl_on else "Off",
                }

        if self._get_item_mode("vpn_status") == "solo":
            vpns = data.get("vpns") or []
            if vpns:
                act_v = next((v for v in vpns if v.get("active")), None)
                col = (0.19, 0.82, 0.35) if act_v else (0.55, 0.58, 0.64)
                desired_solo["vpn"] = {
                    "title": "VPN",
                    "tab": "wifi",
                    "icon": "network-vpn-symbolic",
                    "pixmap": _render_badge_pixmap("ON" if act_v else "OFF", col, sub_text="VPN"),
                    "tip_title": "VPN Status",
                    "tip_body": f"Connected: {act_v['name']}" if act_v else "Disconnected",
                }

        if self._get_item_mode("audio_mute") == "solo":
            aud = data.get("audio") or {}
            if aud.get("available"):
                out_m = bool(aud.get("sink_muted"))
                mic_m = bool(aud.get("source_muted"))
                txt = "MUT" if out_m else ("MIC" if mic_m else f"{aud.get('sink_volume', 50)}%")
                col = (1.00, 0.27, 0.23) if (out_m or mic_m) else (0.30, 0.79, 0.94)
                desired_solo["audio"] = {
                    "title": "Audio",
                    "tab": "audio",
                    "icon": "audio-volume-muted-symbolic" if out_m else "audio-volume-high-symbolic",
                    "pixmap": _render_badge_pixmap(txt, col, sub_text="VOL"),
                    "tip_title": aud.get("sink_desc", "Audio"),
                    "tip_body": f"Output: {'Muted' if out_m else str(aud.get('sink_volume', 50)) + '%'} · Mic: {'Muted' if mic_m else 'On'}",
                }

        if self._get_item_mode("arch_updates") == "solo":
            upd_n = data.get("arch_updates")
            if isinstance(upd_n, int) and upd_n > 0:
                desired_solo["updates"] = {
                    "title": "Arch Updates",
                    "tab": "arch",
                    "icon": "software-update-available-symbolic",
                    "pixmap": _render_badge_pixmap(str(min(999, upd_n)), (1.00, 0.80, 0.04), sub_text="PKG"),
                    "tip_title": "Pending Arch Updates",
                    "tip_body": f"{upd_n} official pacman updates available",
                }

        if self._get_item_mode("reboot_updates") == "solo":
            reb = data.get("reboot")
            if reb and reb[0]:
                desired_solo["reboot"] = {
                    "title": "Reboot Required",
                    "tab": "arch",
                    "icon": "system-reboot-symbolic",
                    "pixmap": _render_badge_pixmap("!", (1.00, 0.27, 0.23), sub_text="RBT"),
                    "tip_title": "Reboot Required",
                    "tip_body": f"Kernel upgraded ({reb[1]} → {reb[2]})" if reb[2] else "Restart to load new kernel modules",
                }

        # Remove solo icons that are no longer desired
        for old_key in list(self._solo_icons.keys()):
            if old_key not in desired_solo:
                self._solo_icons.pop(old_key).destroy()

        # Create or update desired solo icons (pure status badges: hover tooltip only, no click/context menu)
        for skey, spec in desired_solo.items():
            fb_icon = spec.get("icon", "computer-symbolic")
            if skey in self._solo_icons:
                self._solo_icons[skey].update(
                    icon_name=fb_icon,
                    pixmap=spec["pixmap"],
                    tooltip_title=spec["tip_title"],
                    tooltip_body=spec["tip_body"],
                )
            else:
                self._solo_icons[skey] = _SniIcon(
                    bus=self._bus,
                    key=skey,
                    title=spec["title"],
                    icon_name=fb_icon,
                    on_activate=None,
                    menu_items=None,
                    pixmap=spec["pixmap"],
                    tooltip_title=spec["tip_title"],
                    tooltip_body=spec["tip_body"],
                )
