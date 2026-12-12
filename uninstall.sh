#!/bin/bash
# arch-gtk uninstaller
# run with: sudo ./uninstall.sh

set -e

if [ "$EUID" -ne 0 ]; then
  echo "Please run as root (sudo ./uninstall.sh)"
  exit 1
fi

echo "==> Removing arch-gtk..."

rm -rf /usr/share/arch-gtk
rm -f  /usr/bin/arch-gtk
rm -f  /usr/share/applications/com.marley.arch-gtk.desktop
for size in 16 24 32 48 64 128 256 512; do
    rm -f "/usr/share/icons/hicolor/${size}x${size}/apps/com.marley.arch-gtk.png"
done

update-desktop-database -q 2>/dev/null || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true

echo "==> Uninstall complete."
