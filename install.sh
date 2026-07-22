#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/cli-ui-forge"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"

command -v python3 >/dev/null || { echo "Python 3 is required." >&2; exit 1; }
mkdir -p "$INSTALL_DIR" "$APP_DIR"
cp -a "$SOURCE_DIR/." "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/run.py" "$INSTALL_DIR/install.sh" "$INSTALL_DIR/uninstall.sh"

cat > "$APP_DIR/cli-ui-forge.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=CLI UI Forge
Comment=Turn terminal tools into reviewable desktop apps
Exec=python3 $INSTALL_DIR/run.py
Terminal=false
Icon=utilities-terminal
Categories=Development;Utility;
StartupNotify=true
DESKTOP
chmod +x "$APP_DIR/cli-ui-forge.desktop"

if [[ -d "$DESKTOP_DIR" ]]; then
  cp "$APP_DIR/cli-ui-forge.desktop" "$DESKTOP_DIR/CLI-UI-Forge.desktop"
  chmod +x "$DESKTOP_DIR/CLI-UI-Forge.desktop"
fi

echo "Installed CLI UI Forge."
echo "Launch from your application menu, desktop icon, or: python3 '$INSTALL_DIR/run.py'"
echo "Optional local AI: install Ollama, then run: ollama pull qwen2.5-coder:1.5b"
