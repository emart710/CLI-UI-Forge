#!/usr/bin/env bash
set -euo pipefail
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/cli-ui-forge"
APP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/cli-ui-forge.desktop"
DESKTOP_FILE="${XDG_DESKTOP_DIR:-$HOME/Desktop}/CLI-UI-Forge.desktop"
rm -f "$APP_FILE" "$DESKTOP_FILE"
rm -rf "$INSTALL_DIR"
echo "CLI UI Forge removed. Generated apps were left in place unless they were inside the install directory."
