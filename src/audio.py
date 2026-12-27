"""PipeWire / PulseAudio control backend via pactl JSON and subscribe events."""
import array
import io
import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from typing import Any, Callable

from gi.repository import GLib

log = logging.getLogger(__name__)
_C_ENV = {**os.environ, "LC_ALL": "C"}

MAX_VOLUME_STANDARD = 100
MAX_VOLUME_OVERAMP = 150

_WATCHED_EVENTS = ("sink", "source", "sink-input", "source-output", "card", "server")


def is_pactl_available() -> bool:
    return shutil.which("pactl") is not None


def _run_pactl(*args: str, timeout: float = 2.0) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["pactl", *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=_C_ENV,
        )
        if res.returncode == 0:
            return True, res.stdout
        return False, (res.stderr or res.stdout).strip()
    except FileNotFoundError:
        return False, "pactl not found"
    except subprocess.TimeoutExpired:
        return False, "pactl timed out"
    except Exception as e:
        return False, str(e)


def _run_pactl_json(*args: str, timeout: float = 2.0) -> Any | None:
    ok, out = _run_pactl("-f", "json", *args, timeout=timeout)
    if not ok or not out.strip():
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        log.debug("Failed to parse pactl JSON for %s: %s", args, e)
        return None


def _parse_volume_percent(vol_map: Any) -> int:
    if not isinstance(vol_map, dict) or not vol_map:
        return 0
    vals = []
    for ch in vol_map.values():
        if not isinstance(ch, dict):
            continue
        pct_str = ch.get("value_percent")
        if isinstance(pct_str, str) and pct_str.endswith("%"):
            try:
                vals.append(int(pct_str[:-1].strip()))
                continue
            except ValueError:
                pass
        raw_val = ch.get("value")
        if isinstance(raw_val, (int, float)):
            vals.append(round((raw_val / 65536.0) * 100.0))
    if not vals:
        return 0
    return max(0, round(sum(vals) / len(vals)))


def _is_available(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    return s not in ("false", "no", "not available", "unavailable")


def _parse_ports(raw_ports: Any, active_port: str | None) -> list[dict]:
    ports: list[dict] = []
    if isinstance(raw_ports, list):
        for p in raw_ports:
            if not isinstance(p, dict):
                continue
            name = p.get("name", "")
            if not name:
                continue
            avail = _is_available(p.get("availability"))
            if not avail and name != active_port:
                continue
            ports.append({
                "name": name,
                "description": p.get("description") or name,
                "available": avail,
            })
    elif isinstance(raw_ports, dict):
        for name, p in raw_ports.items():
            if not isinstance(p, dict):
                continue
            avail = _is_available(p.get("availability"))
            if not avail and name != active_port:
                continue
            ports.append({
                "name": name,
                "description": p.get("description") or name,
                "available": avail,
            })
    return ports


def _pick_device_icon(props: dict, active_port: str, description: str, is_input: bool) -> str:
    blob = " ".join([
        str(props.get("device.icon_name", "")),
        str(props.get("device.form_factor", "")),
        str(props.get("device.bus", "")),
        active_port or "",
        description or "",
    ]).lower()

    if is_input:
        if "headset" in blob or "handsfree" in blob:
            return "audio-headset-symbolic"
        return "audio-input-microphone-symbolic"

    if "headset" in blob or "handsfree" in blob:
        return "audio-headset-symbolic"
    if "headphone" in blob:
        return "audio-headphones-symbolic"
    if "bluez" in blob or "bluetooth" in blob or "a2dp" in active_port.lower():
        return "bluetooth-symbolic"
    if "hdmi" in blob or "displayport" in blob or re.search(r"(^|[^a-z0-9])dp([^a-z0-9]|$)", active_port.lower()):
        return "video-display-symbolic"
    return "audio-speakers-symbolic"


def volume_icon_name(percent: int, muted: bool, is_input: bool = False) -> str:
    if is_input:
        if muted or percent <= 0:
            return "microphone-sensitivity-muted-symbolic"
        return "microphone-sensitivity-high-symbolic"
    if muted or percent <= 0:
        return "audio-volume-muted-symbolic"
    if percent < 34:
        return "audio-volume-low-symbolic"
    if percent < 67:
        return "audio-volume-medium-symbolic"
    return "audio-volume-high-symbolic"


def get_audio_state() -> dict:
    """Query PipeWire/PulseAudio state in one structured snapshot."""
    if not is_pactl_available():
        return {
            "available": False,
            "error": "pactl is not installed (install libpulse).",
            "server_name": "",
            "default_sink": "",
            "default_source": "",
            "sinks": [],
            "sources": [],
            "sink_inputs": [],
            "source_outputs": [],
            "cards": [],
        }

    info = _run_pactl_json("info")
    if not isinstance(info, dict):
        return {
            "available": False,
            "error": "Could not connect to PipeWire / PulseAudio server.",
            "server_name": "",
            "default_sink": "",
            "default_source": "",
            "sinks": [],
            "sources": [],
            "sink_inputs": [],
            "source_outputs": [],
            "cards": [],
        }

    raw_server = str(info.get("server_name") or "Audio Server")
    if "pipewire" in raw_server.lower():
        server_label = "PipeWire"
    elif "pulseaudio" in raw_server.lower():
        server_label = "PulseAudio"
    else:
        server_label = raw_server

    default_sink = str(info.get("default_sink_name") or "")
    default_source = str(info.get("default_source_name") or "")

    raw_sinks = _run_pactl_json("list", "sinks") or []
    raw_sources = _run_pactl_json("list", "sources") or []
    raw_sink_inputs = _run_pactl_json("list", "sink-inputs") or []
    raw_source_outputs = _run_pactl_json("list", "source-outputs") or []
    raw_cards = _run_pactl_json("list", "cards") or []

    sinks: list[dict] = []
    for s in raw_sinks:
        if not isinstance(s, dict):
            continue
        props = s.get("properties") or {}
        name = str(s.get("name") or "")
        desc = str(s.get("description") or props.get("device.description") or name)
        active_port = str(s.get("active_port") or "")
        sinks.append({
            "index": int(s.get("index", -1)),
            "name": name,
            "description": desc,
            "volume": _parse_volume_percent(s.get("volume")),
            "mute": bool(s.get("mute", False)),
            "active_port": active_port,
            "ports": _parse_ports(s.get("ports"), active_port),
            "icon": _pick_device_icon(props, active_port, desc, is_input=False),
            "is_default": name == default_sink,
        })

    sources: list[dict] = []
    for src in raw_sources:
        if not isinstance(src, dict):
            continue
        props = src.get("properties") or {}
        name = str(src.get("name") or "")
        # Skip monitor sources so the mic picker stays clean like GNOME
        if (
            src.get("monitor_of_sink") not in (None, "", "n/a")
            or name.endswith(".monitor")
            or props.get("device.class") == "monitor"
        ):
            continue
        desc = str(src.get("description") or props.get("device.description") or name)
        active_port = str(src.get("active_port") or "")
        sources.append({
            "index": int(src.get("index", -1)),
            "name": name,
            "description": desc,
            "volume": _parse_volume_percent(src.get("volume")),
            "mute": bool(src.get("mute", False)),
            "active_port": active_port,
            "ports": _parse_ports(src.get("ports"), active_port),
            "icon": _pick_device_icon(props, active_port, desc, is_input=True),
            "is_default": name == default_source,
        })

    sink_inputs: list[dict] = []
    for si in raw_sink_inputs:
        if not isinstance(si, dict):
            continue
        props = si.get("properties") or {}
        if str(props.get("application.name") or "").strip().lower() == "arch-gtk":
            continue
        app_name = str(
            props.get("application.name")
            or props.get("media.name")
            or props.get("node.name")
            or "Application"
        )
        media_name = str(props.get("media.name") or "")
        if media_name.lower() == app_name.lower():
            media_name = ""
        sink_inputs.append({
            "index": int(si.get("index", -1)),
            "app_name": app_name,
            "media_name": media_name,
            "icon_name": str(props.get("application.icon_name") or ""),
            "sink_index": int(si.get("sink", -1)),
            "volume": _parse_volume_percent(si.get("volume")),
            "mute": bool(si.get("mute", False)),
            "corked": bool(si.get("corked", False)),
        })

    source_outputs: list[dict] = []
    for so in raw_source_outputs:
        if not isinstance(so, dict):
            continue
        props = so.get("properties") or {}
        if str(props.get("application.name") or "").strip().lower() == "arch-gtk":
            continue
        media_name = str(props.get("media.name") or "")
        app_id = str(props.get("application.id") or "").lower()
        # Hide internal volume meter / peak detect streams
        if media_name.lower() == "peak detect" or "pavucontrol" in app_id:
            continue
        app_name = str(
            props.get("application.name")
            or media_name
            or props.get("node.name")
            or "Recording App"
        )
        if media_name.lower() == app_name.lower():
            media_name = ""
        source_outputs.append({
            "index": int(so.get("index", -1)),
            "app_name": app_name,
            "media_name": media_name,
            "icon_name": str(props.get("application.icon_name") or ""),
            "source_index": int(so.get("source", -1)),
            "volume": _parse_volume_percent(so.get("volume")),
            "mute": bool(so.get("mute", False)),
            "corked": bool(so.get("corked", False)),
        })

    cards: list[dict] = []
    for c in raw_cards:
        if not isinstance(c, dict):
            continue
        props = c.get("properties") or {}
        name = str(c.get("name") or "")
        desc = str(
            props.get("device.description")
            or props.get("device.nick")
            or props.get("alsa.card_name")
            or name
        )
        active_profile = str(c.get("active_profile") or "")
        raw_profiles = c.get("profiles") or {}
        profiles: list[dict] = []
        if isinstance(raw_profiles, dict):
            for pname, pinfo in raw_profiles.items():
                if not isinstance(pinfo, dict):
                    continue
                avail = _is_available(pinfo.get("available"))
                if not avail and pname != active_profile:
                    continue
                profiles.append({
                    "name": pname,
                    "description": str(pinfo.get("description") or pname),
                    "priority": int(pinfo.get("priority", 0)),
                })
        elif isinstance(raw_profiles, list):
            for pinfo in raw_profiles:
                if not isinstance(pinfo, dict):
                    continue
                pname = str(pinfo.get("name") or "")
                if not pname:
                    continue
                avail = _is_available(pinfo.get("available"))
                if not avail and pname != active_profile:
                    continue
                profiles.append({
                    "name": pname,
                    "description": str(pinfo.get("description") or pname),
                    "priority": int(pinfo.get("priority", 0)),
                })

        # Keep "Off" at the bottom, higher priority profiles on top
        profiles.sort(key=lambda x: (x["name"] == "off", -x["priority"]))
        if profiles:
            cards.append({
                "index": int(c.get("index", -1)),
                "name": name,
                "description": desc,
                "active_profile": active_profile,
                "profiles": profiles,
                "icon": _pick_device_icon(props, "", desc, is_input=False),
            })

    return {
        "available": True,
        "error": None,
        "server_name": server_label,
        "default_sink": default_sink,
        "default_source": default_source,
        "sinks": sinks,
        "sources": sources,
        "sink_inputs": sink_inputs,
        "source_outputs": source_outputs,
        "cards": cards,
    }


def _clamp_vol(pct: int, allow_overamp: bool = True) -> int:
    upper = MAX_VOLUME_OVERAMP if allow_overamp else MAX_VOLUME_STANDARD
    return max(0, min(upper, int(round(pct))))


def set_default_sink(sink_name: str) -> bool:
    ok, _ = _run_pactl("set-default-sink", sink_name)
    return ok


def set_default_source(source_name: str) -> bool:
    ok, _ = _run_pactl("set-default-source", source_name)
    return ok


def set_sink_port(sink_name: str, port_name: str) -> bool:
    ok, _ = _run_pactl("set-sink-port", sink_name, port_name)
    return ok


def set_source_port(source_name: str, port_name: str) -> bool:
    ok, _ = _run_pactl("set-source-port", source_name, port_name)
    return ok


def set_sink_volume(sink_name: str, pct: int, allow_overamp: bool = True) -> bool:
    ok, _ = _run_pactl("set-sink-volume", sink_name, f"{_clamp_vol(pct, allow_overamp)}%")
    return ok


def set_source_volume(source_name: str, pct: int) -> bool:
    ok, _ = _run_pactl("set-source-volume", source_name, f"{_clamp_vol(pct, False)}%")
    return ok


def set_sink_mute(sink_name: str, muted: bool) -> bool:
    ok, _ = _run_pactl("set-sink-mute", sink_name, "1" if muted else "0")
    return ok


def set_source_mute(source_name: str, muted: bool) -> bool:
    ok, _ = _run_pactl("set-source-mute", source_name, "1" if muted else "0")
    return ok


def set_sink_input_volume(index: int, pct: int, allow_overamp: bool = True) -> bool:
    ok, _ = _run_pactl("set-sink-input-volume", str(index), f"{_clamp_vol(pct, allow_overamp)}%")
    return ok


def set_sink_input_mute(index: int, muted: bool) -> bool:
    ok, _ = _run_pactl("set-sink-input-mute", str(index), "1" if muted else "0")
    return ok


def move_sink_input(index: int, sink_name: str) -> bool:
    ok, _ = _run_pactl("move-sink-input", str(index), sink_name)
    return ok


def set_source_output_volume(index: int, pct: int) -> bool:
    ok, _ = _run_pactl("set-source-output-volume", str(index), f"{_clamp_vol(pct, False)}%")
    return ok


def set_source_output_mute(index: int, muted: bool) -> bool:
    ok, _ = _run_pactl("set-source-output-mute", str(index), "1" if muted else "0")
    return ok


def move_source_output(index: int, source_name: str) -> bool:
    ok, _ = _run_pactl("move-source-output", str(index), source_name)
    return ok


def set_card_profile(card_name: str, profile_name: str) -> bool:
    ok, _ = _run_pactl("set-card-profile", card_name, profile_name)
    return ok


def _generate_chime_wav() -> bytes:
    """Synthesize a soft two-note harmonic chime in memory (zero external audio files needed)."""
    sample_rate = 44100
    duration = 0.45
    total = int(sample_rate * duration)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(total):
            t = i / sample_rate
            s = 0.0
            env1 = min(1.0, t / 0.015) * math.exp(-t * 8.5)
            s += env1 * (0.45 * math.sin(2.0 * math.pi * 523.25 * t) + 0.25 * math.sin(2.0 * math.pi * 783.99 * t))
            if t >= 0.12:
                t2 = t - 0.12
                env2 = min(1.0, t2 / 0.015) * math.exp(-t2 * 8.0)
                s += env2 * (0.45 * math.sin(2.0 * math.pi * 659.25 * t2) + 0.25 * math.sin(2.0 * math.pi * 1046.5 * t2))
            val = max(-32767, min(32767, int(s * 14000)))
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def play_test_chime(sink_name: str = "") -> tuple[bool, str]:
    """Play a gentle chime on the active output sink via paplay."""
    if not shutil.which("paplay"):
        return False, "paplay (libpulse) is not installed"
    wav_bytes = _generate_chime_wav()
    cmd = ["paplay", "--client-name=arch-gtk", "--stream-name=Test Chime"]
    if sink_name:
        cmd.extend(["--device", sink_name])
    try:
        res = subprocess.run(cmd, input=wav_bytes, capture_output=True, timeout=4.0)
        if res.returncode == 0:
            return True, ""
        return False, (res.stderr.decode(errors="replace") or "paplay failed").strip()
    except Exception as e:
        return False, str(e)


class AudioMonitor:
    """Watches `pactl subscribe` in a background thread and triggers debounced UI refreshes."""

    def __init__(self, on_change: Callable[[], None], debounce_sec: float = 0.12):
        self._on_change = on_change
        self._debounce_ms = max(1, int(round(debounce_sec * 1000)))
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._debounce_source_id: int | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if not is_pactl_available():
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="audio-monitor")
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
        reconnecting = False
        while not self._stop_event.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["pactl", "subscribe"],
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

                if reconnecting:
                    self._schedule_notify()
                reconnecting = True

                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop_event.is_set():
                        break
                    low = line.lower()
                    if any(f" on {ev} " in low or f" on {ev}#" in low for ev in _WATCHED_EVENTS):
                        self._schedule_notify()
            except Exception as e:
                log.debug("pactl subscribe loop error: %s", e)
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
                self._stop_event.wait(2.0)


def compute_pcm_level(raw_s16le: bytes) -> float:
    """Compute perceptual 0.0..1.0 microphone level from s16le mono PCM bytes."""
    n_bytes = len(raw_s16le) - (len(raw_s16le) % 2)
    if n_bytes < 2:
        return 0.0
    samples = array.array("h")
    samples.frombytes(raw_s16le[:n_bytes])
    if sys.byteorder == "big":
        samples.byteswap()
    n = len(samples)
    if n == 0:
        return 0.0
    rms = math.sqrt(sum(s * s for s in samples) / n) / 32768.0
    if rms < 0.002:
        return 0.0
    db = 20.0 * math.log10(rms)
    return max(0.0, min(1.0, (db + 50.0) / 46.0))


class MicLevelMonitor:
    """Visual-only microphone input level monitor via parec (never plays audio back)."""

    def __init__(self, on_level: Callable[[float], bool]):
        self._on_level = on_level
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._source: str = ""

    def start(self, source_name: str) -> None:
        if not shutil.which("parec") or not source_name:
            return
        with self._lock:
            if self._source == source_name and self._thread and self._thread.is_alive():
                return
        self.stop()
        with self._lock:
            self._source = source_name
            self._stop_event = threading.Event()
            ev = self._stop_event
            t = threading.Thread(
                target=self._loop,
                args=(source_name, ev),
                daemon=True,
                name="mic-level-monitor",
            )
            self._thread = t
            t.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            self._source = ""
            proc = self._proc
            self._proc = None
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=0.35)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.35)
                except Exception:
                    pass

    def _loop(self, source_name: str, stop_ev: threading.Event) -> None:
        cmd = [
            "parec",
            "--raw",
            "--format=s16le",
            "--channels=1",
            "--rate=8000",
            "--latency-msec=40",
            "--client-name=arch-gtk",
            "--stream-name=Mic Level",
            "--property=media.role=test",
            "-d",
            source_name,
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=-1,
            )
            with self._lock:
                if stop_ev.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.35)
                    except Exception:
                        proc.kill()
                        proc.wait(timeout=0.35)
                    return
                self._proc = proc

            assert proc.stdout is not None
            smoothed = 0.0
            last_sent = -1.0
            chunk_size = 640  # 320 samples @ 8 kHz = ~40 ms (~25 FPS)

            while not stop_ev.is_set():
                buf = proc.stdout.read(chunk_size)
                if not buf:
                    break
                raw_lvl = compute_pcm_level(buf)
                smoothed = max(raw_lvl, smoothed * 0.72)
                if smoothed < 0.008:
                    smoothed = 0.0
                if abs(smoothed - last_sent) >= 0.008 or (smoothed == 0.0 and last_sent != 0.0):
                    last_sent = smoothed
                    if not stop_ev.is_set():
                        GLib.idle_add(self._on_level, smoothed)

            proc.wait()
        except Exception as e:
            log.debug("MicLevelMonitor error: %s", e)
        finally:
            with self._lock:
                if self._proc and self._proc.poll() is not None:
                    self._proc = None
            if not stop_ev.is_set():
                GLib.idle_add(self._on_level, 0.0)


def parse_headsetcontrol_json(raw: str) -> list[dict]:
    """Parse `headsetcontrol -b -o json` output into a list of headset battery dicts."""
    if not raw or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []

    devices = data.get("devices") if isinstance(data, dict) else None
    if not isinstance(devices, list):
        return []

    results: list[dict] = []
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        bat = dev.get("battery")
        if not isinstance(bat, dict):
            continue
        status = str(bat.get("status") or "").upper()
        if status not in ("BATTERY_AVAILABLE", "BATTERY_CHARGING"):
            continue
        raw_lvl = bat.get("level")
        level: int | None = None
        if isinstance(raw_lvl, (int, float)) and raw_lvl >= 0:
            level = max(0, min(100, int(round(raw_lvl))))
        results.append({
            "device": str(dev.get("device") or dev.get("product") or "Wireless Headset"),
            "status": status,
            "level": level,
        })
    return results


def _get_upower_headset_batteries(upower_output: str | None = None) -> list[dict]:
    """Read Bluetooth/HID headset & headphone batteries from UPower (D-Bus or upower CLI)."""
    raw = upower_output
    if raw is None:
        if not shutil.which("upower"):
            return []
        try:
            res = subprocess.run(
                ["upower", "-d"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            if res.returncode != 0 or not res.stdout:
                return []
            raw = res.stdout
        except Exception:
            return []
    if not raw:
        return []

    results: list[dict] = []
    blocks = ("\n" + raw).split("\nDevice: ")
    for blk in blocks[1:]:
        lines = blk.splitlines()
        dev_path = lines[0].strip().lower()
        # UPower paths for audio headsets/headphones contain headset_ or headphones_
        is_audio = any(k in dev_path for k in ("headset", "headphone", "earbud", "audio"))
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
            elif s.startswith("icon-name:") and any(k in s.lower() for k in ("headset", "headphone")):
                is_audio = True

        if not is_audio or pct is None:
            continue
        status = "BATTERY_CHARGING" if state == "charging" else "BATTERY_AVAILABLE"
        results.append({
            "device": model or "Wireless Headset",
            "status": status,
            "level": pct,
        })
    return results


def parse_openlinkhub_battery_json(raw: str) -> list[dict]:
    """Parse OpenLinkHub GET /api/batteryStats JSON for connected headsets (DeviceType == 2)."""
    if not raw or not raw.strip():
        return []
    try:
        payload = json.loads(raw)
    except Exception:
        return []
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return []

    results: list[dict] = []
    for item in data.values():
        if not isinstance(item, dict):
            continue
        if item.get("DeviceType") != 2:
            continue
        if item.get("Connected") is False:
            continue
        raw_lvl = item.get("Level")
        level: int | None = None
        if isinstance(raw_lvl, (int, float)) and raw_lvl >= 0:
            level = max(0, min(100, int(round(raw_lvl))))
        chg_lbl = str(item.get("ChargingLabel") or "").strip().lower()
        is_charging = chg_lbl == "charging" or item.get("Charging") == 1
        if level is None and not is_charging:
            continue
        results.append({
            "device": str(item.get("Device") or "Corsair Headset"),
            "status": "BATTERY_CHARGING" if is_charging else "BATTERY_AVAILABLE",
            "level": level,
        })
    return results


def _get_openlinkhub_headset_batteries() -> list[dict]:
    """Query local OpenLinkHub REST API for connected Corsair wireless headset battery."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:27003/api/batteryStats", timeout=0.6) as resp:
            if getattr(resp, "status", 200) != 200:
                return []
            raw = resp.read().decode("utf-8", errors="ignore")
        return parse_openlinkhub_battery_json(raw)
    except Exception:
        return []


def get_headset_battery(upower_output: str | None = None) -> list[dict]:
    """Query connected wireless headset battery via OpenLinkHub, headsetcontrol, or UPower."""
    olh = _get_openlinkhub_headset_batteries()
    if olh:
        return olh

    if shutil.which("headsetcontrol"):
        try:
            res = subprocess.run(
                ["headsetcontrol", "-b", "-o", "json"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            if res.returncode == 0:
                parsed = parse_headsetcontrol_json(res.stdout)
                if parsed:
                    return parsed
        except Exception:
            pass

    return _get_upower_headset_batteries(upower_output=upower_output)
