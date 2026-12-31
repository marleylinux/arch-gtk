#!/bin/bash
# arch-gtk installer
# run with: sudo ./install.sh

set -e
cd "$(dirname "$0")"

if [ "$EUID" -ne 0 ]; then
  echo "Please run as root (sudo ./install.sh)"
  exit 1
fi

if ! command -v python3 &> /dev/null; then
  echo "Error: python3 is not installed. Please install Python 3.11 or newer." >&2
  exit 1
fi

if ! python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" &> /dev/null; then
  echo "Error: Python 3.11+ is required." >&2
  exit 1
fi

if ! python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" &> /dev/null; then
  echo "Warning: GTK4 and Libadwaita Python bindings (python-gobject, gtk4, libadwaita) were not found." >&2
fi

if ! command -v pactl &> /dev/null; then
  echo "Warning: pactl (libpulse) is not installed. Audio controls require pactl." >&2
fi

echo "==> Installing arch-gtk..."

INSTALL_DIR="/usr/share/arch-gtk"
BIN_DIR="/usr/bin"
APP_DIR="/usr/share/applications"

mkdir -p "$INSTALL_DIR"
mkdir -p "$APP_DIR"

echo "  -> Copying Python files and assets..."
rm -rf "$INSTALL_DIR/__pycache__" "$INSTALL_DIR/assets"
rm -f "$INSTALL_DIR"/*.py
mkdir -p "$INSTALL_DIR/assets"
cp src/*.py "$INSTALL_DIR/"
cp -R src/assets/. "$INSTALL_DIR/assets/"
chmod 644 "$INSTALL_DIR"/*.py
chmod 755 "$INSTALL_DIR/app.py"
python3 -m compileall -q -f -d "$INSTALL_DIR" "$INSTALL_DIR"
find "$INSTALL_DIR/assets" -type d -exec chmod 755 {} +
find "$INSTALL_DIR/assets" -type f -exec chmod 644 {} +

for size in 16 24 32 48 64 128 256 512; do
    ICON_DIR="/usr/share/icons/hicolor/${size}x${size}/apps"
    mkdir -p "$ICON_DIR"
    if [ -f "src/assets/icons/${size}x${size}/com.marley.arch-gtk.png" ]; then
        cp "src/assets/icons/${size}x${size}/com.marley.arch-gtk.png" "$ICON_DIR/com.marley.arch-gtk.png"
        chmod 644 "$ICON_DIR/com.marley.arch-gtk.png"
    fi
done

echo "  -> Installing .desktop file..."
cp com.marley.arch-gtk.desktop "$APP_DIR/com.marley.arch-gtk.desktop"
chmod 644 "$APP_DIR/com.marley.arch-gtk.desktop"

echo "  -> Creating launcher..."
cat > "$BIN_DIR/arch-gtk" << EOF
#!/bin/sh
export PYTHONPATH="$INSTALL_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 "$INSTALL_DIR/app.py" "\$@"
EOF
chmod 755 "$BIN_DIR/arch-gtk"

update-desktop-database -q 2>/dev/null || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true

echo ""
echo "==> Installation complete!"
echo "    Launch 'arch-gtk' from your application menu, or run: arch-gtk"
echo ""

if [ -t 0 ]; then
    read -p "Press Enter to exit..."
fi
