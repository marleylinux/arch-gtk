<p align="center">
  <img src="src/assets/com.marley.arch-gtk.png" width="128" height="128" alt="arch-gtk logo" />
</p>

# arch-gtk

GTK4 settings app and system dashboard for Arch Linux and Wayland window managers. Built mainly for setups like Hyprland, Sway, and Niri so you can change your everyday settings in one place instead of bouncing between five different tools or digging through config files.

This supersedes my older `fetch-gtk` app (all the live telemetry and system overview stuff is still in here).

## What it does

- **Dashboard & System Info**: Live CPU speeds, temps, load, governor, GPU load/temp/VRAM (AMD, Intel, NVIDIA), NPU usage % (AMD XDNA, Intel NPU, Rockchip, ARM devfreq), RAM, swap, disk, network traffic, kernel upgrade reboot banner, plus a fastfetch style overview you can copy as text or save as a PNG
- **Internet**: Ethernet, WiFi, DNS presets (or custom), WireGuard/VPN, and Tailscale via NetworkManager. Sensitive stuff like your IP, gateway, DNS, and MAC is hidden by default and shows when you click it
- **Bluetooth**: Native BlueZ controls with auto scanning, battery levels, pairing passkeys, and connect/disconnect/forget
- **Firewall**: Toggle `ufw` or `firewalld`, check default policies, and add or remove port and service rules
- **Displays**: Monitor layout preview, resolution, refresh rate, scale, rotation, VRR, Night Light color temperature (`hyprsunset`, `wlsunset`, `gammastep`), laptop brightness, a 15 second auto revert prompt so you don't lock yourself out, and an option to save across reboots
- **Sound**: PipeWire/PulseAudio output and input switching, ports, live wireless headset battery (OpenLinkHub, HeadsetControl, UPower), test chime, live visual mic level bar (no playback or echo), boost up to 150%, per app volume and routing, and card profiles
- **Mouse & Keyboard**: Pointer speed (with per device mouse overrides on Hyprland), flat or adaptive accel, natural scroll, left handed mode, keyboard layout, repeat rate/delay, live wireless mouse & keyboard battery, and touchpad controls when a laptop touchpad is detected
- **Storage**: Drive usage cards with filesystem badges and temps, safe USB mount and eject (`udisksctl`), Trash size and empty button, and SSD TRIM (`fstrim`)
- **Wallpaper**: Static wallpaper picker and folder gallery that hooks into whatever daemon you already run (`awww`/`swww`, `hyprpaper`, Sway, `swaybg`, or `feh`), with fit modes and optional save across reboots
- **Themes**: Dark/light mode, GTK theme, icons, cursor theme and size, fonts, and text scaling across `gsettings`, GTK3/4 configs, and live WM cursors
- **Apps & Startup**: Pick your default apps (browser, file manager, editor, media viewers) and manage `~/.config/autostart` entries or custom startup commands
- **Power**: Switch Power Saver, Balanced, or Performance (`power-profiles-daemon` or `tuned`), check laptop battery health/cycles, and Suspend, Restart, Reboot to UEFI/BIOS, or Shut Down
- **Users & Host**: Rename hostname, switch login shell (`/etc/shells`), see user groups, and change password in terminal
- **Date & Time**: Live clock, 12h/24h toggle, NTP sync, and searchable timezone list
- **Services**: Browse system and user systemd services, filter by running/failed/enabled, start/stop/restart/enable/disable (with warnings on important ones), and view `journalctl` logs right in the app
- **Arch Updates**: Separate official (`checkupdates` + `sudo pacman -Syu`) and AUR (`yay`/`paru`) checks, Pacman mirrorlist manager (add, remove, move mirrors to the top, or run `reflector`), cache cleanup (`paccache -rk3`), orphan removal, `.pacnew`/`.pacsave` finder, and recent pacman logs
- **Missing tools**: If an optional tool isn't installed (like `ufw`, `reflector`, `hyprpaper`/`awww`/`swaybg`, `power-profiles-daemon`/`tuned`, or `udisks2`), the app gives you a button to install it in your terminal instead of just showing a dead screen
- **Hardware companion hints**: Automatically spots connected brand peripherals (Logitech, Corsair, SteelSeries, HyperX, Razer, ASUS ROG, Keychron, AIO coolers) and suggests the one best Linux tool for that device (`headsetcontrol`, `piper`, `solaar`, `openlinkhub`, `ckb-next`, `openrgb`, `coolercontrol`, `asusctl`/`rog-control-center`), or shows a quiet checkmark if it's already installed
- **System Tray & Quick Panel**: Optional close to tray mode (`arch-gtk --minimized`) for Waybar, nwg-panel, and other SNI bars, with a GNOME style Quick Settings popup on left click (volume slider, mic/output mute, Night Light, power profiles, VPN, live batteries, and telemetry), optional solo status badges, and low battery desktop alerts
- **Accent colors**: Same switchable themes as my other GTK4 apps (Adwaita Default, Ryzen Red, DLSS Green, 14nm+++ Blue, Archbtw Blue, Saints Purple, Noctua Brown)

## How it handles your configs

It won't silently overwrite your main config files. Displays, Mouse & Keyboard, and Wallpaper apply live to your current session first. If you turn on **Save Across Reboots**, it saves its own small file (`monitors.lua`, `input.lua`, `monitors.conf`, `input.kdl`, etc.) and includes it cleanly instead of touching the rest of your config.

## Supported WMs & Desktops

15 of the 18 tabs use normal Arch/systemd tools and work anywhere. Only **Displays**, **Mouse & Keyboard**, and **Wallpaper** depend on your window manager.

Just a heads up: I personally run Hyprland, so that's the only WM I test live. I still try my best to keep Sway, Niri, other wlroots WMs, and X11 working properly, so if anything acts weird on your setup feel free to open an issue.

| Environment | Displays | Mouse & Keyboard | Wallpaper | Notes |
|---|---|---|---|---|
| **Hyprland** (0.56+ Lua & legacy) | Native (`hyprctl`) | Native (`hyprctl`) | `hyprpaper`, `awww`/`swww`, `swaybg` | Main target (tested live) |
| **Sway** | Native (`swaymsg`) | Native (`swaymsg`) | Native (`swaymsg` + `swaybg`), `awww`/`swww` | Full support |
| **Niri** | Native (`niri msg`) | Native (`input.kdl`) | `awww`/`swww`, `swaybg` | Full support |
| **River** (`river-classic` / 0.3) | `wlr-randr` | Native (`riverctl`) | `awww`/`swww`, `swaybg` | Best effort |
| **Wayfire** | `wlr-randr` | Native (`wayfire.ini`) | `awww`/`swww`, `swaybg` | Best effort |
| **Other wlroots** (`labwc`, `dwl`, Qtile Wayland) | `wlr-randr` | Not supported | `awww`/`swww`, `swaybg` | Best effort |
| **X11 WMs** (`i3`, `bspwm`, `dwm`, `AwesomeWM`, etc.) | `xrandr` | `xinput` / `xset` / `setxkbmap` | `feh` | Best effort fallback |
| **Full DEs** (GNOME, KDE Plasma, XFCE, etc.) | Native DE Settings | Native DE Settings | Native DE Settings | All 15 other tabs still work |

## Requirements

Required:
- Python 3.11+
- `gtk4` >= 4.16 + `libadwaita` >= 1.6 + `python-gobject`
- `libpulse` (`pactl`, `paplay`, `parec`, works with PipeWire via `pipewire-pulse` or PulseAudio)

Optional (only install what you actually use, the app will offer to install anything missing):
- `networkmanager` (Internet tab)
- `bluez` (Bluetooth tab)
- `polkit` (`pkexec` for privileged actions like firewall rules, systemd services, hostname/shell, SSD TRIM, mirrorlist/cache/orphan cleanup, and Tailscale)
- `ufw` or `firewalld` (Firewall tab)
- `wlr-randr` or `xorg-xrandr` (Displays on wlroots WMs or X11, not needed on Hyprland, Sway, or Niri)
- `xorg-xinput`, `xorg-xset`, `xorg-setxkbmap` (Mouse & Keyboard on X11 only)
- `hyprpaper`, `awww`, `swaybg`, or `feh` (Wallpaper; Sway's built in `output bg` uses `swaybg`)
- `power-profiles-daemon` or `tuned` (Power profiles)
- `udisks2` (USB mount & eject on Storage tab)
- `pacman-contrib` (Safe update checks and cache cleaning)
- `reflector` (Mirrorlist ranking on Arch Updates tab)
- `hyprsunset`, `wlsunset`, or `gammastep` (Night Light color temperature on Displays tab)
- `python-cairo` (Solo status badges in the System Tray)
- `nvidia-utils` (NVIDIA GPU load, temperature, VRAM, and power telemetry)

## Install

**Arch (easiest):**

```bash
yay -S arch-gtk
```

Or build from this repo:

```bash
git clone https://github.com/marleylinux/arch-gtk
```
```bash
cd arch-gtk
makepkg -si
```

**Other distros:**

```bash
git clone https://github.com/marleylinux/arch-gtk
```
```bash
cd arch-gtk
sudo ./install.sh
```

Then launch "arch-gtk" from your menu or just run `arch-gtk`.

## Running without installing (for testing)

```bash
python3 src/app.py
```

## Shortcuts

- `Ctrl+F` or `Ctrl+K` → search sidebar
- `F5` → refresh current tab

## Uninstall

```bash
sudo ./uninstall.sh
```

## License

GPL-3.0

---

### Check out my other repos:

| [<img src="https://raw.githubusercontent.com/marleylinux/cpupower-gtk/main/src/assets/com.marley.cpupower-gtk.png" width="48" height="48" /><br/>cpupower-gtk](https://github.com/marleylinux/cpupower-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/Ryzenadj-gtk/main/src/assets/com.marley.ryzenadj-gtk.png" width="48" height="48" /><br/>Ryzenadj-gtk](https://github.com/marleylinux/Ryzenadj-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/FastFlowLM-gtk/main/src/assets/com.marley.FastFlowLM-gtk.png" width="48" height="48" /><br/>FastFlowLM-gtk](https://github.com/marleylinux/FastFlowLM-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/arch-gtk/main/src/assets/com.marley.arch-gtk.png" width="48" height="48" /><br/>arch-gtk](https://github.com/marleylinux/arch-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/bar-gtk/main/src/assets/com.marley.bar-gtk.png" width="48" height="48" /><br/>bar-gtk](https://github.com/marleylinux/bar-gtk) | [<img src="https://raw.githubusercontent.com/marleylinux/launcher-gtk/main/src/assets/com.marley.launcher-gtk.png" width="48" height="48" /><br/>launcher-gtk](https://github.com/marleylinux/launcher-gtk) |
|---|---|---|---|---|---|
