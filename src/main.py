"""Main application coordinator and state manager for arch-gtk."""
import json
import logging
import os
import socket
import threading
import time

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk

import appearance
import audio
import backend
import bluetooth
import styles
import tray
import ui as ui_module
import wifi
from constants import (
    APP_ID,
    APP_NAME,
    APP_VER,
    DEFAULT_TRAY_ITEMS,
    ISSUE_URL,
    OVERVIEW_FIELDS,
    REPO_URL,
    THEME_PALETTES,
    atomic_write,
    make_default_ui_settings,
)
from pages import _make_card_grid, update_overview_logo

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


class ArchGtkApp(Adw.Application):
    def __init__(self, start_minimized: bool = False):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._start_minimized = start_minimized
        self.win: Adw.ApplicationWindow | None = None
        self.tray_manager = tray.TrayManager(self)
        self.css_provider = Gtk.CssProvider()
        self.theme_css_provider = Gtk.CssProvider()

        self.current_stats: dict = {}
        self._refreshing = False
        self._telemetry_busy = False
        self._resetting = False
        self._timer_id: int | None = None
        self._current_toast: Adw.Toast | None = None

        # Live CPU and network baselines
        self.prev_idle = 0.0
        self.prev_total = 0.0
        self._prev_net_iface: str | None = None
        self._prev_net_rx: int | None = None
        self._prev_net_tx: int | None = None
        self._prev_net_time: float = 0.0

        # Subsystem page controllers & live monitors
        self.audio_controller = None
        self.audio_monitor: audio.AudioMonitor | None = None
        self.wifi_controller = None
        self.wifi_monitor: wifi.WifiMonitor | None = None
        self.bluetooth_controller = None
        self.bluetooth_monitor: bluetooth.BluetoothMonitor | None = None
        self.displays_controller = None
        self.wallpaper_controller = None
        self.appearance_controller = None
        self.input_controller = None
        self.storage_controller = None
        self.power_controller = None
        self.users_controller = None
        self.apps_controller = None
        self.datetime_controller = None
        self.firewall_controller = None
        self.services_controller = None
        self.arch_controller = None

        self.ui_settings = make_default_ui_settings()
        self._load_ui_settings()

    def _load_ui_settings(self) -> None:
        cfg_root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        self.ui_config_path = os.path.join(cfg_root, "arch-gtk", "ui.json")

        if os.path.exists(self.ui_config_path):
            try:
                with open(self.ui_config_path, "r") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults = make_default_ui_settings()
                    for k, v in loaded.items():
                        if k == "show_items":
                            if isinstance(v, dict):
                                for sk, sv in v.items():
                                    if isinstance(sv, bool):
                                        self.ui_settings["show_items"][sk] = sv
                        elif k == "tray_items":
                            if isinstance(v, dict):
                                for tk, tv in v.items():
                                    if isinstance(tv, str) and tv in ("menu", "solo", "off"):
                                        self.ui_settings.setdefault("tray_items", {})[tk] = tv
                        elif k == "refresh_interval":
                            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                                self.ui_settings[k] = v
                        elif k == "sidebar_expanded":
                            if isinstance(v, list):
                                self.ui_settings[k] = [x for x in v if isinstance(x, str)]
                        elif k in defaults:
                            if type(v) is type(defaults[k]):
                                self.ui_settings[k] = v
            except Exception as e:
                log.warning("Failed to load UI settings: %s", e)

    def _save_ui_settings(self) -> None:
        try:
            atomic_write(self.ui_config_path, json.dumps(self.ui_settings, indent=2))
        except Exception as e:
            log.error("Failed to save UI settings: %s", e)

    # ── Application Lifecycle ──────────────────────────────────────────────────

    def do_activate(self) -> None:
        if self.win is not None:
            self.win.present()
            return

        sm = Adw.StyleManager.get_default()
        scheme = appearance.get_preferred_color_scheme()
        if scheme == "prefer-light":
            sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        elif scheme == "prefer-dark":
            sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        elif scheme == "default":
            sm.set_color_scheme(Adw.ColorScheme.DEFAULT)
        else:
            sm.set_color_scheme(Adw.ColorScheme.PREFER_DARK)

        display = Gdk.Display.get_default()
        if display:
            self.css_provider.load_from_string(styles.CSS)
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
            Gtk.StyleContext.add_provider_for_display(
                display,
                self.theme_css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_USER,
            )

            # Register local assets so the app icon resolves when running from source
            try:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                curr_dir = os.path.dirname(os.path.abspath(__file__))
                icon_theme.add_search_path(os.path.join(curr_dir, "assets"))
            except Exception as e:
                log.debug("Failed to register local icon path: %s", e)

        self._load_default_stats()
        self._register_actions()

        self.win = ui_module.build_main_window(self)
        self.win.set_icon_name(APP_ID)

        GLib.set_prgname(APP_ID)
        GLib.set_application_name(APP_NAME)

        self.tray_manager.sync_from_settings()
        if not (self._start_minimized and self.ui_settings.get("tray_enabled", False)):
            self.win.present()
        self._start_minimized = False

        # Start async hardware load and live subsystem monitors
        self._do_initial_load_async()
        self._start_audio_monitor()
        self._start_wifi_monitor()
        self._start_bluetooth_monitor()
        if self.displays_controller:
            self.displays_controller.refresh_async()

    def do_shutdown(self) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        if self.audio_monitor is not None:
            self.audio_monitor.stop()
            self.audio_monitor = None
        if self.audio_controller is not None:
            self.audio_controller.cleanup()
        if self.wifi_monitor is not None:
            self.wifi_monitor.stop()
            self.wifi_monitor = None
        if self.bluetooth_controller is not None:
            self.bluetooth_controller.cleanup()
        if self.bluetooth_monitor is not None:
            self.bluetooth_monitor.stop()
            self.bluetooth_monitor = None
        if self.displays_controller is not None:
            self.displays_controller.cleanup()
        if self.datetime_controller is not None:
            self.datetime_controller.cleanup()
        if self.tray_manager is not None:
            self.tray_manager.stop()
        Adw.Application.do_shutdown(self)

    def _start_audio_monitor(self) -> None:
        if not self.audio_controller:
            return
        self.audio_controller.refresh_async()
        if self.audio_monitor is None:
            self.audio_monitor = audio.AudioMonitor(self._on_audio_event)
            self.audio_monitor.start()

    def _on_audio_event(self) -> bool:
        win_visible = bool(self.win is not None and self.win.get_visible())
        if (
            win_visible
            and self.audio_controller
            and hasattr(self, "view_stack")
            and self.view_stack.get_visible_child_name() == "audio"
        ):
            self.audio_controller.refresh_async()
        if self.tray_manager is not None:
            self.tray_manager.on_audio_event()
        return False

    def _start_wifi_monitor(self) -> None:
        if not self.wifi_controller:
            return
        self.wifi_controller.refresh_async(rescan=False)
        if self.wifi_monitor is None:
            self.wifi_monitor = wifi.WifiMonitor(self._on_wifi_event)
            self.wifi_monitor.start()

    def _on_wifi_event(self) -> bool:
        win_visible = bool(self.win is not None and self.win.get_visible())
        if (
            win_visible
            and self.wifi_controller
            and hasattr(self, "view_stack")
            and self.view_stack.get_visible_child_name() == "wifi"
        ):
            self.wifi_controller.refresh_async(rescan=False)
        return False

    def _start_bluetooth_monitor(self) -> None:
        if not self.bluetooth_controller:
            return
        self.bluetooth_controller.refresh_async()
        if self.bluetooth_monitor is None:
            self.bluetooth_monitor = bluetooth.BluetoothMonitor(
                on_change=self._on_bluetooth_event,
                on_confirm_passkey=self.bluetooth_controller.prompt_confirm_passkey,
                on_request_pin=self.bluetooth_controller.prompt_request_pin,
                on_display_code=self.bluetooth_controller.show_display_code,
                on_cancel=self.bluetooth_controller.dismiss_pairing_dialog,
            )
            self.bluetooth_monitor.start()

    def _on_bluetooth_event(self) -> bool:
        win_visible = bool(self.win is not None and self.win.get_visible())
        if (
            win_visible
            and self.bluetooth_controller
            and hasattr(self, "view_stack")
            and self.view_stack.get_visible_child_name() == "bluetooth"
        ):
            self.bluetooth_controller.refresh_async()
        return False

    def _load_default_stats(self) -> None:
        self.current_stats = {
            "username": os.environ.get("USER", "user"),
            "hostname": socket.gethostname(),
            "os_pretty": "Linux",
            "os_id": "linux",
            "os_id_like": "",
            "os_logo": "linux",
            "host": "Loading…",
            "kernel": "Loading…",
            "arch": "x86_64",
            "uptime": "Loading…",
            "packages": "Loading…",
            "shell": "Loading…",
            "de": "Loading…",
            "wm": "Loading…",
            "terminal": "Loading…",
            "cpu_model": "Loading CPU…",
            "cpu_cores_logical": 4,
            "cpu_cores_physical": 2,
            "gpus": ["Loading GPU…"],
            "mem_used": 0.0,
            "mem_total": 16.0,
            "mem_pct": 0.0,
            "disk_used": 0.0,
            "disk_total": 256.0,
            "disk_pct": 0.0,
            "battery_pct": None,
            "battery_status": "No Battery",
            "local_ip": "127.0.0.1",
            "swap_used": 0.0,
            "swap_total": 0.0,
            "swap_pct": 0.0,
            "cpu_governor": "Unknown",
            "cpu_driver": "Unknown",
            "disks": ["Loading…"],
            "net_interface": "None",
            "net_rx": 0,
            "net_tx": 0,
            "process_count": 0,
            "load_avg": "—",
        }

    def _do_initial_load_async(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True

        # Seed CPU baseline before the worker thread starts so the first tick has a real delta
        if self.prev_total == 0.0:
            idle, total = backend.get_live_cpu_utilization()
            self.prev_idle = idle
            self.prev_total = total

        def fetch():
            try:
                stats = backend.get_all_system_stats()
                GLib.idle_add(self._on_initial_load_done, stats)
            except Exception as e:
                log.error("Failed to load telemetry stats: %s", e)
                GLib.idle_add(self._on_initial_load_error)

        threading.Thread(target=fetch, daemon=True).start()

    def _on_initial_load_error(self) -> bool:
        self._refreshing = False
        return False

    def _on_initial_load_done(self, stats: dict) -> bool:
        self.current_stats.update(stats)
        self._refreshing = False

        self._update_ui_values()
        update_overview_logo(self)

        # Seed CPU baseline if this is the first load
        if self.prev_total == 0.0:
            idle, total = backend.get_live_cpu_utilization()
            self.prev_idle = idle
            self.prev_total = total

        # Run an immediate tick so cards populate right away (and in Manual Only mode)
        self._on_telemetry_tick(force=True)
        self._start_telemetry_loop()
        return False

    def get_formatted_stat(self, key: str) -> str:
        if key == "mem_str":
            used = self.current_stats.get("mem_used", 0.0)
            total = self.current_stats.get("mem_total", 0.0)
            pct = self.current_stats.get("mem_pct", 0.0)
            return f"{used:.1f} GiB / {total:.1f} GiB ({int(pct)}%)"
        if key == "disk_str":
            used = self.current_stats.get("disk_used", 0.0)
            total = self.current_stats.get("disk_total", 0.0)
            pct = self.current_stats.get("disk_pct", 0.0)
            return f"{used:.1f} GiB / {total:.1f} GiB ({int(pct)}%)"
        if key == "battery_str":
            pct = self.current_stats.get("battery_pct")
            status = self.current_stats.get("battery_status", "No Battery")
            return f"{pct}% ({status})" if pct is not None else status
        if key == "gpus":
            gpus = self.current_stats.get("gpus", [])
            return ", ".join(gpus) if gpus else "Unknown GPU"
        if key == "cpu_cores":
            phys = self.current_stats.get("cpu_cores_physical", 1)
            logi = self.current_stats.get("cpu_cores_logical", 1)
            return f"{phys} Cores / {logi} Threads"
        if key == "swap_str":
            used = self.current_stats.get("swap_used", 0.0)
            total = self.current_stats.get("swap_total", 0.0)
            pct = self.current_stats.get("swap_pct", 0.0)
            if total <= 0.0:
                return "Disabled"
            return f"{used:.1f} GiB / {total:.1f} GiB ({int(pct)}%)"
        return str(self.current_stats.get(key, "Unknown"))

    def _update_ui_values(self) -> None:
        usr = self.ui_settings.get("custom_username") or self.current_stats.get("username", "user")
        host = self.ui_settings.get("custom_hostname") or self.current_stats.get("hostname", "host")

        if hasattr(self, "fetch_title") and self.fetch_title:
            self.fetch_title.set_label(f"{usr}@{host}")
        if hasattr(self, "window_title") and self.window_title:
            self.window_title.set_subtitle(f"{usr}@{host}")

        if hasattr(self, "fetch_rows"):
            for stat_key, _, _, _ in OVERVIEW_FIELDS:
                row_widget = self.fetch_rows.get(stat_key)
                if row_widget:
                    row_widget._val_lbl.set_label(self.get_formatted_stat(stat_key))

        if hasattr(self, "hero_subtitle") and self.hero_subtitle:
            self.hero_subtitle.set_text(self.current_stats.get("cpu_model", "CPU"))

        if hasattr(self, "card_ram") and self.card_ram:
            self.card_ram._max_limit = self.current_stats.get("mem_total", 16.0)
        if hasattr(self, "card_disk") and self.card_disk:
            self.card_disk._max_limit = self.current_stats.get("disk_total", 256.0)
        if hasattr(self, "card_swap") and self.card_swap:
            self.card_swap._max_limit = self.current_stats.get("swap_total", 0.0)

        if hasattr(self, "card_disk_models") and self.card_disk_models:
            disks = self.current_stats.get("disks", [])
            self.card_disk_models._val_lbl.set_text(disks[0] if disks else "Unknown Storage")

        if hasattr(self, "card_cpu_gov") and self.card_cpu_gov:
            gov = self.current_stats.get("cpu_governor", "Unknown")
            driver = self.current_stats.get("cpu_driver", "Unknown")
            self.card_cpu_gov._val_lbl.set_text(f"{driver} ({gov})")

    # ── Telemetry Refresh Loop ─────────────────────────────────────────────────

    def _start_telemetry_loop(self) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None

        interval = self.ui_settings.get("refresh_interval", 2000)
        if not isinstance(interval, int) or isinstance(interval, bool):
            interval = 2000
        if interval > 0:
            self._timer_id = GLib.timeout_add(interval, self._on_telemetry_tick)

        live_badge = getattr(self, "live_badge", None)
        if live_badge is not None:
            if interval > 0:
                live_badge.set_label("● Live")
                live_badge.remove_css_class("off")
            else:
                live_badge.set_label("● Manual")
                live_badge.add_css_class("off")

    def _on_telemetry_tick(self, force: bool = False) -> bool:
        if not force and self.win is not None and not self.win.get_visible():
            return True
        if not force and hasattr(self, "view_stack") and self.view_stack:
            visible = self.view_stack.get_visible_child_name()
            if visible not in ("dashboard", "overview"):
                return True
        if self._telemetry_busy:
            return True
        self._telemetry_busy = True

        def worker():
            try:
                clocks = backend.get_live_cpu_clocks()
                idle, total = backend.get_live_cpu_utilization()
                temp = backend.get_cpu_temp()
                mem_info, swap_info = backend.get_memory_and_swap_info()
                disk_info = backend.get_disk_info()
                bat_info = backend.get_battery_info()
                uptime_str = backend.get_uptime_str()
                net_io = backend.get_network_io()
                load_avg = backend.get_load_average()
                proc_count = backend.get_process_count()
                gov_drv = backend.get_cpu_governor_driver()
                gpu_info = backend.get_gpu_telemetry()
                npu_info = backend.get_npu_telemetry(consumer="dashboard")
                reboot_info = backend.get_reboot_required()
                snap = {
                    "clocks": clocks,
                    "idle": idle,
                    "total": total,
                    "temp": temp,
                    "mem_info": mem_info,
                    "swap_info": swap_info,
                    "disk_info": disk_info,
                    "bat_info": bat_info,
                    "uptime_str": uptime_str,
                    "net_io": net_io,
                    "load_avg": load_avg,
                    "proc_count": proc_count,
                    "gov_drv": gov_drv,
                    "gpu_info": gpu_info,
                    "npu_info": npu_info,
                    "reboot_info": reboot_info,
                    "now": time.monotonic(),
                }
            except Exception as e:
                log.warning("Telemetry tick collection failed: %s", e)
                snap = None
            GLib.idle_add(self._apply_telemetry_snapshot, snap)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _apply_telemetry_snapshot(self, snap: dict | None) -> bool:
        self._telemetry_busy = False
        if snap is None or self.win is None:
            return False
        try:
            clocks = snap["clocks"]
            avg_clock = sum(clocks) / len(clocks) / 1000.0 if clocks else None

            idle = snap["idle"]
            total = snap["total"]
            cpu_util: float | None = None
            diff_total = total - self.prev_total
            if diff_total > 0.0:
                diff_idle = idle - self.prev_idle
                cpu_util = max(0.0, min(100.0, (1.0 - (diff_idle / diff_total)) * 100.0))
            self.prev_idle = idle
            self.prev_total = total

            temp = snap["temp"]
            used_mem, total_mem, mem_pct = snap["mem_info"]
            swap_used, swap_total, swap_pct = snap["swap_info"]
            used_disk, total_disk, disk_pct = snap["disk_info"]
            bat_pct, bat_status = snap["bat_info"]
            uptime_str = snap["uptime_str"]
            net_iface, net_rx, net_tx = snap["net_io"]
            load_avg = snap["load_avg"]
            proc_count = snap["proc_count"]
            gov, driver = snap["gov_drv"]

            now = snap["now"]
            net_rate_str = ""
            if (
                self._prev_net_rx is not None
                and self._prev_net_iface == net_iface
                and net_iface != "None"
                and now > self._prev_net_time
            ):
                dt = now - self._prev_net_time
                rx_rate = max(0.0, (net_rx - self._prev_net_rx) / dt)
                tx_rate = max(0.0, (net_tx - self._prev_net_tx) / dt)
                net_rate_str = f"Live: {backend.format_bytes_short(rx_rate)}/s ↓  {backend.format_bytes_short(tx_rate)}/s ↑"
            self._prev_net_iface = net_iface
            self._prev_net_rx = net_rx
            self._prev_net_tx = net_tx
            self._prev_net_time = now

            self.current_stats.update({
                "mem_used": used_mem,
                "mem_total": total_mem,
                "mem_pct": mem_pct,
                "disk_used": used_disk,
                "disk_total": total_disk,
                "disk_pct": disk_pct,
                "battery_pct": bat_pct,
                "battery_status": bat_status,
                "uptime": uptime_str,
                "swap_used": swap_used,
                "swap_total": swap_total,
                "swap_pct": swap_pct,
                "net_interface": net_iface,
                "net_rx": net_rx,
                "net_tx": net_tx,
                "load_avg": load_avg,
                "process_count": proc_count,
                "cpu_governor": gov,
                "cpu_driver": driver,
            })

            # Keep live System Info rows fresh
            if hasattr(self, "fetch_rows"):
                for key in (
                    "uptime",
                    "battery_str",
                    "mem_str",
                    "swap_str",
                    "disk_str",
                    "process_count",
                    "load_avg",
                    "cpu_governor",
                    "cpu_driver",
                ):
                    row = self.fetch_rows.get(key)
                    if row:
                        row._val_lbl.set_label(self.get_formatted_stat(key))

            if hasattr(self, "card_cpu_clock") and self.card_cpu_clock:
                self.card_cpu_clock._val_lbl.set_text(f"{avg_clock:.2f}" if avg_clock is not None else "—")
            if hasattr(self, "card_cpu_temp") and self.card_cpu_temp:
                self.card_cpu_temp._val_lbl.set_text(f"{temp:.1f}" if temp is not None else "—")
            if hasattr(self, "card_cpu_load") and self.card_cpu_load and cpu_util is not None:
                self.card_cpu_load.update_val(cpu_util)
            if hasattr(self, "card_cpu_gov") and self.card_cpu_gov:
                self.card_cpu_gov._val_lbl.set_text(f"{driver} ({gov})")

            # Reboot required banner
            reboot_info = snap.get("reboot_info")
            if reboot_info and getattr(self, "dashboard_reboot_banner", None):
                self.dashboard_reboot_banner.update_reboot_state(*reboot_info)

            # GPU & NPU Telemetry
            gpu_info = snap.get("gpu_info")
            npu_info = snap.get("npu_info")
            if getattr(self, "accel_section_box", None) and getattr(self, "accel_grid_container", None):
                show_gpu_load = bool(gpu_info and gpu_info.get("usage_pct") is not None)
                show_gpu_temp = bool(gpu_info and gpu_info.get("temp_c") is not None)
                show_gpu_vram = bool(
                    gpu_info
                    and gpu_info.get("vram_used_gb") is not None
                    and gpu_info.get("vram_total_gb") is not None
                )
                show_npu = bool(npu_info)
                layout_key = (show_gpu_load, show_gpu_temp, show_gpu_vram, show_npu)

                if layout_key != getattr(self, "_accel_layout_key", None):
                    self._accel_layout_key = layout_key
                    # Detach cards from any previous grid before re-attaching
                    for c in (self.card_gpu_load, self.card_gpu_temp, self.card_gpu_vram, self.card_npu_load):
                        parent = c.get_parent()
                        if parent is not None:
                            parent.remove(c)
                    while child := self.accel_grid_container.get_first_child():
                        self.accel_grid_container.remove(child)

                    active_cards: list[Gtk.Widget] = []
                    if show_gpu_load:
                        active_cards.append(self.card_gpu_load)
                    if show_gpu_temp:
                        active_cards.append(self.card_gpu_temp)
                    if show_gpu_vram:
                        active_cards.append(self.card_gpu_vram)
                    if show_npu:
                        active_cards.append(self.card_npu_load)

                    if active_cards:
                        self.accel_grid_container.append(_make_card_grid(active_cards))
                        self.accel_section_box.set_visible(True)
                    else:
                        self.accel_section_box.set_visible(False)

                if show_gpu_load:
                    self.card_gpu_load.update_val(gpu_info["usage_pct"])
                    gpu_tip = f"{gpu_info.get('name', 'GPU')} ({gpu_info.get('driver', '')})"
                    if gpu_info.get("power_w") is not None:
                        gpu_tip += f"\nPower: {gpu_info['power_w']:.1f} W"
                    self.card_gpu_load.set_tooltip_text(gpu_tip)
                if show_gpu_temp:
                    self.card_gpu_temp._val_lbl.set_text(f"{gpu_info['temp_c']:.1f}")
                    if gpu_info.get("power_w") is not None:
                        self.card_gpu_temp.set_tooltip_text(f"GPU Power: {gpu_info['power_w']:.1f} W")
                if show_gpu_vram:
                    self.card_gpu_vram._max_limit = gpu_info["vram_total_gb"]
                    self.card_gpu_vram.update_val(gpu_info["vram_used_gb"])
                    self.card_gpu_vram.set_tooltip_text(
                        f"{gpu_info['vram_used_gb']:.2f} / {gpu_info['vram_total_gb']:.2f} GiB"
                    )
                if show_npu:
                    self.card_npu_load.update_val(npu_info["usage_pct"])
                    npu_tip = f"{npu_info.get('name', 'NPU')} ({npu_info.get('driver', '')})"
                    if npu_info.get("freq_mhz"):
                        npu_tip += f"\nClock: {npu_info['freq_mhz']} MHz"
                    if npu_info.get("power_w") is not None:
                        npu_tip += f"\nPower: {npu_info['power_w']:.2f} W"
                    self.card_npu_load.set_tooltip_text(npu_tip)

            if hasattr(self, "card_ram") and self.card_ram:
                self.card_ram._max_limit = total_mem
                self.card_ram.update_val(used_mem)
            if hasattr(self, "card_swap") and self.card_swap:
                self.card_swap._max_limit = swap_total
                if swap_total > 0.0:
                    self.card_swap.update_val(swap_used)
                    if getattr(self.card_swap, "_unit_lbl", None):
                        self.card_swap._unit_lbl.set_visible(True)
                else:
                    self.card_swap.update_val(None)
                    self.card_swap._val_lbl.set_text("Off")
                    if getattr(self.card_swap, "_unit_lbl", None):
                        self.card_swap._unit_lbl.set_visible(False)
            if hasattr(self, "card_disk") and self.card_disk:
                self.card_disk._max_limit = total_disk
                self.card_disk.update_val(used_disk)

            if hasattr(self, "card_net_io") and self.card_net_io:
                if net_iface != "None":
                    rx_s = backend.format_bytes_short(net_rx)
                    tx_s = backend.format_bytes_short(net_tx)
                    self.card_net_io._val_lbl.set_text(f"{rx_s} ↓ / {tx_s} ↑")
                    tip = f"Interface: {net_iface}"
                    if net_rate_str:
                        tip += f"\n{net_rate_str}"
                    self.card_net_io.set_tooltip_text(tip)
                else:
                    self.card_net_io._val_lbl.set_text("Offline")
                    self.card_net_io.set_tooltip_text("No active network interface")

            if hasattr(self, "card_processes") and self.card_processes:
                self.card_processes._val_lbl.set_text(str(proc_count))
            if hasattr(self, "card_load_avg") and self.card_load_avg:
                self.card_load_avg._val_lbl.set_text(load_avg)

            if hasattr(self, "card_battery") and self.card_battery:
                if bat_pct is not None:
                    self.card_battery.update_val(float(bat_pct))
                    self.card_battery._val_lbl.set_text(f"{bat_pct}% ({bat_status})")
                else:
                    self.card_battery.update_val(None)
                    self.card_battery._val_lbl.set_text("No Battery")
        except Exception as e:
            log.warning("Telemetry tick update failed: %s", e)

        return False

    # ── Actions & Theme Switching ──────────────────────────────────────────────

    def _register_actions(self) -> None:
        action_reload = Gio.SimpleAction.new("reload", None)
        action_reload.connect("activate", lambda _a, _p: self.on_refresh_clicked(None))
        self.add_action(action_reload)
        self.set_accels_for_action("app.reload", ["F5"])

        action_search = Gio.SimpleAction.new("search", None)
        action_search.connect("activate", self._on_focus_search)
        self.add_action(action_search)
        self.set_accels_for_action("app.search", ["<Control>f", "<Control>k"])

        action_about = Gio.SimpleAction.new("about", None)
        action_about.connect("activate", self.on_about_activated)
        self.add_action(action_about)

        initial_theme = self.ui_settings.get("theme", "default")
        action_theme = Gio.SimpleAction.new_stateful(
            "theme-color",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(initial_theme),
        )
        action_theme.connect("change-state", self.on_theme_color_changed)
        self.add_action(action_theme)

        self._applying_initial_theme = True
        try:
            self.on_theme_color_changed(action_theme, GLib.Variant.new_string(initial_theme))
        finally:
            self._applying_initial_theme = False

    def on_theme_color_changed(self, action, state) -> None:
        action.set_state(state)
        color = state.get_string()

        self.ui_settings["theme"] = color
        if not self._resetting and not getattr(self, "_applying_initial_theme", False):
            self._save_ui_settings()

        palette = THEME_PALETTES.get(color, THEME_PALETTES["default"])
        accent = palette["accent"]

        root_vars = [
            f"--cpu-badge-fg: {palette['cpu_fg']};",
            f"--cpu-badge-bg: {palette['cpu_bg']};",
            f"--gpu-badge-fg: {palette['gpu_fg']};",
            f"--gpu-badge-bg: {palette['gpu_bg']};",
            f"--thermal-badge-fg: {palette['thermal_fg']};",
            f"--thermal-badge-bg: {palette['thermal_bg']};",
            f"--voltage-badge-fg: {palette['voltage_fg']};",
            f"--voltage-badge-bg: {palette['voltage_bg']};",
            f"--live-badge-fg: {palette['live_fg']};",
            f"--live-badge-bg: {palette['live_bg']};",
            f"--memory-badge-fg: {palette['memory_fg']};",
            f"--memory-badge-bg: {palette['memory_bg']};",
        ]

        extra_rules = []
        if color != "default" and accent:
            accent_fg = palette.get("accent_fg", "#ffffff")
            accent_text = palette.get("accent_text") or accent
            root_vars.extend([
                f"--accent-bg-color: {accent};",
                f"--accent-fg-color: {accent_fg};",
                f"--accent-color: {accent_text};",
            ])
            extra_rules.extend([
                ".suggested-action { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }",
                "selection { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }",
            ])

        css = ":root {\n    " + "\n    ".join(root_vars) + "\n}\n" + "\n".join(extra_rules)
        self.theme_css_provider.load_from_string(css)

    # ── User Interaction Handlers ──────────────────────────────────────────────

    def _on_focus_search(self, _action, _param) -> None:
        if hasattr(self, "btn_sidebar") and self.btn_sidebar and not self.btn_sidebar.get_active():
            self.btn_sidebar.set_active(True)
        if hasattr(self, "sidebar_search") and self.sidebar_search:
            self.sidebar_search.grab_focus()
            self.sidebar_search.select_region(0, -1)

    def on_refresh_clicked(self, _button) -> None:
        page = self.view_stack.get_visible_child_name() if hasattr(self, "view_stack") else None
        if page == "audio" and self.audio_controller:
            self._show_toast("Refreshing audio devices…")
            self.audio_controller.refresh_async(force_peripherals=True)
            return
        if page == "wifi" and self.wifi_controller:
            self._show_toast("Refreshing network connections…")
            self.wifi_controller.refresh_async(rescan=True)
            return
        if page == "bluetooth" and self.bluetooth_controller:
            self._show_toast("Refreshing Bluetooth devices…")
            self.bluetooth_controller.refresh_async(auto_discover=True)
            return
        if page == "displays" and self.displays_controller:
            self._show_toast("Refreshing displays…")
            self.displays_controller.refresh_async()
            return
        if page == "wallpaper" and self.wallpaper_controller:
            self._show_toast("Scanning wallpapers…")
            self.wallpaper_controller.refresh_async()
            return
        if page == "appearance" and self.appearance_controller:
            self._show_toast("Scanning themes, icons, and cursors…")
            self.appearance_controller.refresh_async()
            return
        if page == "input" and self.input_controller:
            self._show_toast("Refreshing input settings…")
            self.input_controller.refresh_async()
            return
        if page == "storage" and self.storage_controller:
            self._show_toast("Scanning drives and storage…")
            self.storage_controller.refresh_async()
            return
        if page == "power" and self.power_controller:
            self._show_toast("Refreshing power state…")
            self.power_controller.refresh_async()
            return
        if page == "users" and self.users_controller:
            self._show_toast("Refreshing user & host info…")
            self.users_controller.refresh_async()
            return
        if page == "apps" and self.apps_controller:
            self._show_toast("Reloading default & startup apps…")
            self.apps_controller.refresh_async()
            return
        if page == "datetime" and self.datetime_controller:
            self._show_toast("Refreshing date & time…")
            self.datetime_controller.refresh_async()
            return
        if page == "firewall" and self.firewall_controller:
            self._show_toast("Refreshing firewall rules…")
            self.firewall_controller.refresh_async()
            return
        if page == "services" and self.services_controller:
            self._show_toast("Reloading systemd services…")
            self.services_controller.refresh_async()
            return
        if page == "arch" and self.arch_controller:
            self._show_toast("Checking Arch packages and updates…")
            self.arch_controller.refresh_async(check_updates=True)
            return
        self._show_toast("Refreshing system statistics…")
        self._do_initial_load_async()

    def on_refresh_interval_changed(self, combo_row, _spec) -> None:
        if self._resetting:
            return
        idx = combo_row.get_selected()
        values = getattr(combo_row, "_interval_values", [1000, 2000, 5000, 0])
        if idx < len(values):
            val = values[idx]
            self.ui_settings["refresh_interval"] = val
            self._save_ui_settings()
            self._start_telemetry_loop()
            if val > 0:
                self._show_toast(f"Refresh rate set to {val / 1000.0:.0f}s")
            else:
                self._show_toast("Live telemetry paused (manual refresh)")

    def _show_toast(self, message: str) -> bool:
        if self._current_toast is not None:
            try:
                self._current_toast.dismiss()
            except Exception:
                pass
        if hasattr(self, "toast_overlay") and self.toast_overlay:
            toast = Adw.Toast.new(message)
            toast.set_use_markup(False)
            toast.set_timeout(2)
            self._current_toast = toast
            self.toast_overlay.add_toast(toast)
        return False

    def on_about_activated(self, _action, _param) -> None:
        about = Adw.AboutDialog()
        about.set_application_name(APP_NAME)
        about.set_application_icon(APP_ID)
        about.set_version(APP_VER)
        about.set_developer_name("Marley")
        about.set_website(REPO_URL)
        about.set_issue_url(ISSUE_URL)
        about.set_license_type(Gtk.License.GPL_3_0)
        about.set_comments(
            "A clean GTK4/Libadwaita system settings and telemetry app for Arch Linux."
        )
        about.set_developers(["Marley <warburtonmarley@proton.me>"])
        about.present(self.win)

    def on_factory_reset_clicked(self, _btn) -> None:
        dialog = Adw.AlertDialog.new(
            "Factory Reset?",
            "This will reset all saved settings, layout toggles, audio over-amplification, and accent color back to defaults.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("reset", "Reset Everything")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "reset":
                self._execute_factory_reset()

        dialog.connect("response", on_response)
        dialog.present(self.win)

    def _execute_factory_reset(self) -> None:
        self._resetting = True
        try:
            if os.path.exists(self.ui_config_path):
                os.remove(self.ui_config_path)

            self.ui_settings = make_default_ui_settings()

            if hasattr(self, "setting_interval_row") and self.setting_interval_row:
                self.setting_interval_row.set_selected(1)
            if hasattr(self, "setting_entry_user") and self.setting_entry_user:
                self.setting_entry_user.set_text("")
            if hasattr(self, "setting_entry_host") and self.setting_entry_host:
                self.setting_entry_host.set_text("")
            if hasattr(self, "setting_switch_logo") and self.setting_switch_logo:
                self.setting_switch_logo.set_active(True)
            if hasattr(self, "setting_switch_palette") and self.setting_switch_palette:
                self.setting_switch_palette.set_active(True)

            defaults = self.ui_settings["show_items"]
            if hasattr(self, "setting_switches") and self.setting_switches:
                for key, switch in self.setting_switches.items():
                    switch.set_active(defaults.get(key, True))

            if hasattr(self, "logo_container") and self.logo_container:
                self.logo_container.set_visible(True)
            if hasattr(self, "palette_row") and self.palette_row:
                self.palette_row.set_visible(True)
            if hasattr(self, "fetch_rows") and self.fetch_rows:
                for key, row in self.fetch_rows.items():
                    row.set_visible(defaults.get(key, True))

            if self.audio_controller:
                self.audio_controller.sync_overamp_switch(False)
            if self.datetime_controller and hasattr(self.datetime_controller, "row_24h"):
                self.datetime_controller.row_24h.set_active(True)
            if self.wallpaper_controller:
                self.wallpaper_controller._folder = ""
            if hasattr(self, "reset_sidebar_expanded"):
                self.reset_sidebar_expanded()

            if hasattr(self, "setting_switch_tray") and self.setting_switch_tray:
                self.setting_switch_tray.set_active(False)
            if hasattr(self, "setting_tray_style_row") and self.setting_tray_style_row:
                self.setting_tray_style_row.set_selected(0)
                self.setting_tray_style_row.set_sensitive(False)
            if hasattr(self, "setting_tray_click_row") and self.setting_tray_click_row:
                self.setting_tray_click_row.set_selected(0)
                self.setting_tray_click_row.set_sensitive(False)
            if hasattr(self, "setting_tray_lowbat_row") and self.setting_tray_lowbat_row:
                self.setting_tray_lowbat_row.set_active(True)
                self.setting_tray_lowbat_row.set_sensitive(False)
            if hasattr(self, "setting_tray_bulk_row") and self.setting_tray_bulk_row:
                self.setting_tray_bulk_row.set_sensitive(False)
            if hasattr(self, "setting_tray_rows") and self.setting_tray_rows:
                mode_idx = {"menu": 0, "solo": 1, "off": 2}
                for key, row in self.setting_tray_rows.items():
                    row.set_selected(mode_idx.get(DEFAULT_TRAY_ITEMS.get(key, "off"), 2))
                    row.set_sensitive(False)
            if self.tray_manager:
                self.tray_manager.sync_from_settings()

            action_theme = self.lookup_action("theme-color")
            if action_theme:
                self.on_theme_color_changed(action_theme, GLib.Variant.new_string("default"))

            self._start_telemetry_loop()
            self._update_ui_values()
            self._show_toast("Settings reset to defaults")
        except Exception as e:
            log.error("Factory reset failed: %s", e)
            self._show_toast(f"Failed to reset: {e}")
        finally:
            self._resetting = False

    def on_copy_fetch_clicked(self, _button) -> None:
        os_id = self.current_stats.get("os_id", "linux")
        ascii_arts = {
            "arch": [
                "      /\\       ",
                "     /  \\      ",
                "    /\\   \\     ",
                "   /      \\    ",
                "  /   ,,   \\   ",
                " /   |  |   \\  ",
                "/_-''    ''-_\\ ",
            ],
            "debian": [
                "  _____     ",
                " /  __ \\    ",
                "|  /    |   ",
                "|  \\___/    ",
                " \\          ",
                "  \\____/    ",
                "            ",
            ],
            "fedora": [
                "      ______   ",
                "     /  __  \\  ",
                "    /  /  \\  \\ ",
                " ==/  /_  /_ / ",
                "  /  ___/      ",
                " /  /          ",
                "/__/           ",
            ],
            "ubuntu": [
                "       _       ",
                "   _  ( )  _   ",
                "  (_\\  |  /_)  ",
                "    \\  |  /    ",
                "  _--`---`---_ ",
                " (_          _)",
                "   --_---_--   ",
            ],
            "linux": [
                "   .--.    ",
                "  |o_o |   ",
                "  |:_/ |   ",
                " //   \\ \\  ",
                "(|     | ) ",
                "/'\\_   _/`\\",
                "\\___)=(___)",
            ],
        }

        art = ascii_arts.get(os_id)
        if art is None:
            for parent_id in str(self.current_stats.get("os_id_like", "")).split():
                if parent_id in ascii_arts:
                    art = ascii_arts[parent_id]
                    break
        if art is None:
            art = ascii_arts["linux"]
        art_width = max(len(line) for line in art)

        usr = self.ui_settings.get("custom_username") or self.current_stats.get("username", "user")
        host = self.ui_settings.get("custom_hostname") or self.current_stats.get("hostname", "host")
        title_line = f"{usr}@{host}"
        details = [title_line, "-" * len(title_line)]

        for stat_key, label, _, default_vis in OVERVIEW_FIELDS:
            if self.ui_settings.get("show_items", {}).get(stat_key, default_vis):
                details.append(f"{label}: {self.get_formatted_stat(stat_key)}")

        merged_lines = []
        for i in range(max(len(art), len(details))):
            art_part = (art[i] if i < len(art) else "").ljust(art_width)
            detail_part = details[i] if i < len(details) else ""
            merged_lines.append(f"{art_part}  {detail_part}".rstrip())

        fetch_txt = "\n".join(merged_lines)
        display = Gdk.Display.get_default()
        if display:
            clipboard = display.get_clipboard()
            clipboard.set(GObject.Value(str, fetch_txt))
            self._show_toast("Fetch text copied to clipboard")

    def on_screenshot_clicked(self, _btn) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Save System Info Screenshot")
        dialog.set_initial_name("arch-gtk-overview.png")

        filter_png = Gtk.FileFilter()
        filter_png.set_name("PNG Images")
        filter_png.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_png)
        dialog.set_filters(filters)

        dialog.save(self.win, None, self.on_screenshot_save_done)

    def on_screenshot_save_done(self, dialog, result) -> None:
        try:
            gfile = dialog.save_finish(result)
            if gfile:
                path = gfile.get_path()
                if path:
                    if not path.lower().endswith(".png"):
                        path += ".png"
                    self.take_overview_screenshot(path)
        except GLib.Error as e:
            if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                log.error("Screenshot file save error: %s", e)
                self._show_toast(f"Screenshot failed: {e.message}")
        except Exception as e:
            log.error("Screenshot file save error: %s", e)

    def take_overview_screenshot(self, path: str) -> None:
        try:
            widget = getattr(self, "fetch_box", None)
            if not widget:
                self._show_toast("Overview widget not found")
                return

            native = widget.get_native()
            if not native:
                self._show_toast("Open the System Info tab first")
                return

            width = widget.get_width()
            height = widget.get_height()
            if width <= 0 or height <= 0:
                self._show_toast("Open the System Info tab first")
                return

            scale = max(1, widget.get_scale_factor())
            px_w = width * scale
            px_h = height * scale

            bounds = Graphene.Rect.alloc()
            bounds.init(0, 0, px_w, px_h)

            snapshot = Gtk.Snapshot()

            bg_color = Gdk.RGBA()
            is_dark = Adw.StyleManager.get_default().get_dark()
            bg_color.parse("#242424" if is_dark else "#fafafa")
            snapshot.append_color(bg_color, bounds)

            # WidgetPaintable renders the full widget including its own CSS background and border
            paintable = Gtk.WidgetPaintable.new(widget)
            snapshot.save()
            snapshot.scale(scale, scale)
            paintable.snapshot(snapshot, width, height)
            snapshot.restore()

            node = snapshot.to_node()
            if not node:
                self._show_toast("Failed to capture screenshot")
                return

            renderer = native.get_renderer()
            if not renderer:
                self._show_toast("Failed to get renderer")
                return

            texture = renderer.render_texture(node, bounds)
            if not texture:
                self._show_toast("Failed to render screenshot texture")
                return

            if not texture.save_to_png(path):
                self._show_toast("Screenshot failed: could not write PNG file")
                return
            self._show_toast(f"Saved screenshot: {os.path.basename(path)}")
        except Exception as e:
            log.error("Failed to save screenshot: %s", e)
            self._show_toast(f"Screenshot failed: {e}")
