"""Lightweight stdlib unittest suite for non-GTK parsers and core helpers."""
import os
import struct
import sys
import unittest
from unittest import mock

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import init_gi  # noqa: E402, F401
import arch_maint  # noqa: E402
import audio  # noqa: E402
import constants  # noqa: E402
import displays  # noqa: E402
import firewall  # noqa: E402
import input_backend  # noqa: E402
import peripherals  # noqa: E402
import storage  # noqa: E402
import tray  # noqa: E402
import wifi  # noqa: E402


class TestDisplaysParsers(unittest.TestCase):
    def test_sway_outputs(self):
        raw = [
            {
                "name": "DP-1",
                "make": "LG",
                "model": "UltraGear",
                "active": True,
                "scale": 1.25,
                "transform": "normal",
                "rect": {"x": 0, "y": 0, "width": 2560, "height": 1440},
                "current_mode": {"width": 2560, "height": 1440, "refresh": 143998},
                "modes": [
                    {"width": 2560, "height": 1440, "refresh": 143998},
                    {"width": 1920, "height": 1080, "refresh": 60000},
                ],
                "adaptive_sync_status": "enabled",
            }
        ]
        mons = displays._parse_sway_outputs(raw)
        self.assertEqual(len(mons), 1)
        m = mons[0]
        self.assertEqual(m["name"], "DP-1")
        self.assertEqual(m["description"], "LG UltraGear")
        self.assertEqual((m["width"], m["height"]), (2560, 1440))
        self.assertAlmostEqual(m["refresh_hz"], 143.998, places=2)
        self.assertAlmostEqual(m["scale"], 1.25)
        self.assertEqual(m["vrr"], 1)

    def test_niri_outputs(self):
        raw = {
            "HDMI-A-1": {
                "name": "HDMI-A-1",
                "make": "Dell",
                "model": "U2723QE",
                "modes": [
                    {"width": 3840, "height": 2160, "refresh_rate": 60000, "is_preferred": True},
                ],
                "current_mode": 0,
                "logical": {"x": 0, "y": 0, "scale": 1.5, "transform": "Normal"},
                "vrr_enabled": False,
            }
        }
        mons = displays._parse_niri_outputs(raw)
        self.assertEqual(len(mons), 1)
        m = mons[0]
        self.assertEqual(m["name"], "HDMI-A-1")
        self.assertEqual((m["width"], m["height"]), (3840, 2160))
        self.assertAlmostEqual(m["scale"], 1.5)
        self.assertTrue(m["enabled"])

    def test_wlr_randr_monitors(self):
        raw = [
            {
                "name": "eDP-1",
                "make": "BOE",
                "model": "0x0A1B",
                "enabled": True,
                "scale": 1.0,
                "transform": "normal",
                "position": {"x": 0, "y": 0},
                "modes": [
                    {"width": 1920, "height": 1200, "refresh": 60.002, "current": True, "preferred": True},
                ],
            }
        ]
        mons = displays._parse_wlr_randr_monitors(raw)
        self.assertEqual(len(mons), 1)
        self.assertEqual(mons[0]["name"], "eDP-1")
        self.assertEqual((mons[0]["width"], mons[0]["height"]), (1920, 1200))

    def test_xrandr_output(self):
        sample = (
            "Screen 0: minimum 320 x 200, current 4480 x 1440, maximum 16384 x 16384\n"
            "DP-1 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 597mm x 336mm\n"
            "   2560x1440    143.91*+  60.00\n"
            "   1920x1080     60.00\n"
            "HDMI-1 connected 1920x1080+2560+180 left (normal left inverted right x axis y axis) 527mm x 296mm\n"
            "   1920x1080     60.00*+\n"
            "DP-2 disconnected (normal left inverted right x axis y axis)\n"
        )
        mons = displays._parse_xrandr_output(sample)
        self.assertEqual(len(mons), 2)
        self.assertEqual(mons[0]["name"], "DP-1")
        self.assertEqual((mons[0]["width"], mons[0]["height"]), (2560, 1440))
        self.assertAlmostEqual(mons[0]["refresh_hz"], 143.91, places=2)
        self.assertEqual(mons[1]["name"], "HDMI-1")
        self.assertEqual((mons[1]["x"], mons[1]["y"]), (2560, 180))
        self.assertEqual(mons[1]["transform"], 1)

    def test_logical_size_and_reflow(self):
        m1 = {"name": "DP-1", "width": 2560, "height": 1440, "scale": 1.0, "transform": 0, "x": 0, "y": 0, "enabled": True}
        m2 = {"name": "DP-2", "width": 1920, "height": 1080, "scale": 1.0, "transform": 1, "x": 3000, "y": 100, "enabled": True}
        self.assertEqual(displays.logical_size(m1), (2560, 1440))
        self.assertEqual(displays.logical_size(m2), (1080, 1920))
        displays.reflow_contiguous_positions([m1, m2])
        self.assertEqual(m1["x"], 0)
        self.assertEqual(m2["x"], 2560)

    def test_hyprland_formatters_and_flag_int(self):
        mon = {
            "name": "DP-1",
            "width": 2560,
            "height": 1440,
            "refresh_hz": 144.0,
            "x": 0,
            "y": 0,
            "scale": 1.0,
            "transform": 0,
            "vrr": 1,
            "enabled": True,
        }
        self.assertIn("monitor=DP-1,2560x1440@144.00,0x0,1", displays.format_hyprland_line(mon))
        self.assertIn('output = "DP-1"', displays.format_hyprland_lua(mon))
        self.assertEqual(displays._parse_flag_int(["wlsunset", "-T", "6500", "-t", "4200"], "-t"), 4200)
        self.assertEqual(displays._parse_flag_int(["gammastep", "-O", "3800"], "-O"), 3800)

    def test_set_night_light_pkill_is_uid_scoped(self):
        uid = str(os.getuid())
        with mock.patch("displays.subprocess.run") as m_run:
            ok, _err = displays.set_night_light(False, 4500, backend="wlsunset")
        self.assertTrue(ok)
        m_run.assert_called_once()
        args = m_run.call_args[0][0]
        self.assertEqual(args, ["pkill", "-u", uid, "-x", "wlsunset"])


class TestInputParsers(unittest.TestCase):
    def test_sway_inputs(self):
        devices = [
            {
                "type": "pointer",
                "libinput": {
                    "accel_speed": -0.35,
                    "accel_profile": "flat",
                    "natural_scroll": "enabled",
                    "left_handed": "disabled",
                },
            },
            {
                "type": "keyboard",
                "xkb_active_layout_index": 0,
                "repeat_rate": 35,
                "repeat_delay": 300,
            },
        ]
        parsed = input_backend._parse_sway_inputs(devices)
        self.assertAlmostEqual(parsed["sensitivity"], -0.35)
        self.assertEqual(parsed["accel_profile"], "flat")
        self.assertTrue(parsed["natural_scroll"])
        self.assertEqual(parsed["repeat_rate"], 35)
        self.assertEqual(parsed["repeat_delay"], 300)

    def test_niri_kdl_roundtrip(self):
        cfg = {
            "sensitivity": -0.25,
            "accel_profile": "flat",
            "natural_scroll": True,
            "left_handed": False,
            "touchpad_natural_scroll": True,
            "touchpad_tap": True,
            "touchpad_dwt": True,
            "kb_layout": "us",
            "repeat_rate": 30,
            "repeat_delay": 400,
        }
        kdl = input_backend.build_niri_input_kdl(cfg)
        parsed = input_backend._parse_niri_kdl_text(kdl)
        self.assertAlmostEqual(parsed["sensitivity"], -0.25)
        self.assertEqual(parsed["accel_profile"], "flat")
        self.assertTrue(parsed["natural_scroll"])
        self.assertEqual(parsed["kb_layout"], "us")
        self.assertEqual(parsed["repeat_rate"], 30)
        self.assertEqual(parsed["repeat_delay"], 400)

    def test_river_parsers(self):
        list_out = (
            "pointer-1133-16505-Logitech_G_Pro\n"
            "  accel-profile: flat\n"
            "pointer-1267-12345-ELAN_Touchpad\n"
            "  tap: enabled\n"
        )
        mice, pads = input_backend._parse_river_list_inputs(list_out)
        self.assertEqual(mice, ["pointer-1133-16505-Logitech_G_Pro"])
        self.assertEqual(pads, ["pointer-1267-12345-ELAN_Touchpad"])

        script = (
            "#!/bin/sh\n"
            "riverctl set-repeat 40 250\n"
            "riverctl keyboard-layout us\n"
        )
        parsed = input_backend._parse_river_script(script)
        self.assertEqual(parsed["repeat_rate"], 40)
        self.assertEqual(parsed["repeat_delay"], 250)
        self.assertEqual(parsed["kb_layout"], "us")

    def test_wayfire_and_xinput_parsers(self):
        wf_ini = (
            "[input]\n"
            "mouse_cursor_speed = -0.4\n"
            "mouse_accel_profile = flat\n"
            "natural_scroll = true\n"
            "kb_repeat_rate = 32\n"
            "kb_repeat_delay = 350\n"
            "xkb_layout = gb\n"
        )
        parsed_wf = input_backend._parse_wayfire_input(wf_ini)
        self.assertAlmostEqual(parsed_wf["sensitivity"], -0.4)
        self.assertEqual(parsed_wf["accel_profile"], "flat")
        self.assertTrue(parsed_wf["natural_scroll"])
        self.assertEqual(parsed_wf["kb_layout"], "gb")

        xinput_txt = (
            "Device 'Logitech G Pro':\n"
            "\tlibinput Accel Speed (302): -0.500000\n"
            "\tlibinput Accel Profile Enabled (305): 0, 1\n"
            "\tlibinput Natural Scrolling Enabled (288): 1\n"
        )
        props = input_backend._parse_xinput_props(xinput_txt)
        self.assertEqual(props["libinput Accel Speed"], "-0.500000")
        self.assertEqual(props["libinput Natural Scrolling Enabled"], "1")


class TestSystemParsers(unittest.TestCase):
    def test_firewall_parsers(self):
        ok, spec, err = firewall.validate_port_spec("8080", "tcp")
        self.assertTrue(ok)
        self.assertEqual(spec, "8080/tcp")
        self.assertEqual(err, "")

        ok_bad, _, _ = firewall.validate_port_spec("99999", "tcp")
        self.assertFalse(ok_bad)

        ufw_out = (
            "Status: active\n\n"
            "     To                         Action      From\n"
            "     --                         ------      ----\n"
            "[ 1] 22/tcp                     ALLOW IN    Anywhere\n"
            "[ 2] 22/tcp (v6)                ALLOW IN    Anywhere (v6)\n"
        )
        rules = firewall.parse_ufw_status_numbered(ufw_out)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["spec"], "22/tcp")
        self.assertEqual(rules[0]["rule_nums"], [1, 2])
        self.assertEqual(rules[0]["ip_version"], "IPv4 & IPv6")

        xml = '<zone target="DROP"><service name="ssh"/><port port="53317" protocol="tcp"/></zone>'
        fw_rules, target = firewall._parse_firewalld_zone_xml(xml)
        self.assertEqual(target, "DROP")
        self.assertEqual(len(fw_rules), 2)

    def test_arch_maint_parsers(self):
        updates = arch_maint.parse_update_lines("linux 6.12.1-1 -> 6.12.2-1\nmesa 24.2-1 -> 24.3-1\n", "official")
        self.assertEqual(len(updates), 2)
        self.assertEqual(updates[0]["name"], "linux")
        self.assertEqual(updates[0]["new"], "6.12.2-1")

        ml = (
            "# Server = https://disabled.example/$repo/os/$arch\n"
            "Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch\n"
        )
        mirrors = arch_maint.parse_mirrorlist_text(ml)
        self.assertEqual(len(mirrors), 1)
        self.assertEqual(mirrors[0]["url"], "https://geo.mirror.pkgbuild.com/$repo/os/$arch")

        ok_m, _ = arch_maint.validate_mirror_url("https://mirror.rackspace.com/archlinux/$repo/os/$arch")
        self.assertTrue(ok_m)
        bad_m, _ = arch_maint.validate_mirror_url("ftp://bad.example/foo")
        self.assertFalse(bad_m)

    def test_storage_lsblk_parser(self):
        raw = {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "kname": "nvme0n1",
                    "type": "disk",
                    "model": "Samsung 990 PRO",
                    "tran": "nvme",
                    "rm": False,
                    "size": 1000000000000,
                    "children": [
                        {
                            "name": "nvme0n1p2",
                            "kname": "nvme0n1p2",
                            "type": "part",
                            "fstype": "btrfs",
                            "mountpoints": ["/"],
                            "size": 999000000000,
                            "fssize": 999000000000,
                            "fsused": 250000000000,
                            "fsavail": 749000000000,
                        }
                    ],
                },
                {
                    "name": "sda",
                    "kname": "sda",
                    "type": "disk",
                    "model": "SanDisk Extreme",
                    "tran": "usb",
                    "rm": True,
                    "size": 64000000000,
                    "children": [
                        {
                            "name": "sda1",
                            "kname": "sda1",
                            "type": "part",
                            "fstype": "exfat",
                            "label": "BACKUP",
                            "mountpoints": [None],
                            "size": 63900000000,
                        }
                    ],
                },
            ]
        }
        mounted, unmounted = storage.parse_lsblk_devices(raw)
        self.assertEqual(len(mounted), 1)
        self.assertEqual(mounted[0]["mountpoint"], "/")
        self.assertEqual(len(unmounted), 1)
        self.assertEqual(unmounted[0]["label"], "BACKUP")

    def test_wifi_helpers(self):
        ok, clean = wifi.validate_dns_servers("1.1.1.1, 9.9.9.9")
        self.assertTrue(ok)
        self.assertEqual(clean, "1.1.1.1 9.9.9.9")
        ok_bad, _ = wifi.validate_dns_servers("not-an-ip")
        self.assertFalse(ok_bad)
        self.assertEqual(wifi.format_frequency_band("5180 MHz"), "5 GHz")
        self.assertEqual(wifi.format_frequency_band("2437 MHz"), "2.4 GHz")

    def test_audio_and_shared_upower_parsers(self):
        hs_json = '{"devices":[{"device":"SteelSeries Arctis","battery":{"status":"BATTERY_AVAILABLE","level":74}}]}'
        parsed_hs = audio.parse_headsetcontrol_json(hs_json)
        self.assertEqual(len(parsed_hs), 1)
        self.assertEqual(parsed_hs[0]["level"], 74)

        olh_json = '{"data":{"1":{"DeviceType":2,"Connected":true,"Device":"HS80 Max","Level":88,"Charging":0}}}'
        parsed_olh = audio.parse_openlinkhub_battery_json(olh_json)
        self.assertEqual(len(parsed_olh), 1)
        self.assertEqual(parsed_olh[0]["device"], "HS80 Max")

        # Silent PCM -> 0.0, loud PCM -> > 0.5
        self.assertEqual(audio.compute_pcm_level(b"\x00\x00" * 64), 0.0)
        loud = struct.pack("<64h", *([20000] * 64))
        self.assertGreater(audio.compute_pcm_level(loud), 0.5)

        upower_sample = (
            "Device: /org/freedesktop/UPower/devices/headset_dev_AA_BB\n"
            "  model: WH-1000XM5\n"
            "  state: discharging\n"
            "  percentage: 65%\n"
            "Device: /org/freedesktop/UPower/devices/mouse_hidpp_battery_0\n"
            "  model: G Pro X Superlight\n"
            "  state: discharging\n"
            "  percentage: 82%\n"
        )
        with mock.patch("audio.subprocess.run") as m_audio_run, mock.patch("peripherals.subprocess.run") as m_periph_run:
            hs_up = audio._get_upower_headset_batteries(upower_output=upower_sample)
            with mock.patch("peripherals.urllib.request.urlopen", side_effect=OSError), mock.patch(
                "peripherals.os.path.isdir", return_value=False
            ):
                kbm_up = peripherals.get_input_batteries(upower_output=upower_sample)
        m_audio_run.assert_not_called()
        m_periph_run.assert_not_called()
        self.assertEqual(hs_up[0]["device"], "WH-1000XM5")
        self.assertEqual(hs_up[0]["level"], 65)
        self.assertEqual(kbm_up[0]["device"], "G Pro X Superlight")
        self.assertEqual(kbm_up[0]["level"], 82)

    def test_night_light_tray_defaults(self):
        self.assertEqual(constants.DEFAULT_TRAY_ITEMS.get("night_light"), "menu")
        tray_keys = [k for k, _, _, _ in tray.TRAY_ITEM_DEFS]
        self.assertIn("night_light", tray_keys)


if __name__ == "__main__":
    unittest.main()
