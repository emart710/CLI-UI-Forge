#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/cli-ui-forge"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_DIR="${XDG_DESKTOP_DIR:-$HOME/Desktop}"

command -v python3 >/dev/null || { echo "Python 3 is required." >&2; exit 1; }
mkdir -p "$INSTALL_DIR" "$APP_DIR"

remove_stale_install_artifacts() {
  local rel
  for rel in .git .venv __pycache__ .pytest_cache .mypy_cache .ruff_cache htmlcov dist tests logs; do
    rm -rf "$INSTALL_DIR/$rel"
  done
  for rel in .coverage coverage.xml .DS_Store; do
    rm -f "$INSTALL_DIR/$rel"
  done
  find "$INSTALL_DIR" \
    \( -path "$INSTALL_DIR/generated" -o -path "$INSTALL_DIR/generated/*" \) -prune -o \
    \( -type d \( -name __pycache__ -o -name .pytest_cache -o -name .mypy_cache -o -name .ruff_cache -o -name htmlcov -o -name dist -o -name logs \) -prune -exec rm -rf {} + \)
  find "$INSTALL_DIR" \
    \( -path "$INSTALL_DIR/generated" -o -path "$INSTALL_DIR/generated/*" \) -prune -o \
    \( -type f \( -name "*.pyc" -o -name "*.pyo" -o -name ".coverage" -o -name "coverage.xml" -o -name ".DS_Store" -o -name "*.tmp" -o -name "*.swp" -o -name "*~" \) -exec rm -f {} + \)
  find "$INSTALL_DIR" \
    \( -path "$INSTALL_DIR/generated" -o -path "$INSTALL_DIR/generated/*" \) -prune -o \
    \( -type f \( -name "*.sqlite" -o -name "*.sqlite3" \) ! -name "state.sqlite3" -exec rm -f {} + \)
}

copy_file() {
  local mode="$1"
  local rel="$2"
  install -m "$mode" "$SOURCE_DIR/$rel" "$INSTALL_DIR/$rel"
}

copy_tree() {
  local rel="$1"
  rm -rf "$INSTALL_DIR/$rel"
  mkdir -p "$INSTALL_DIR/$rel"
  while IFS= read -r -d '' item; do
    local sub="${item#$SOURCE_DIR/}"
    case "$sub" in
      *__pycache__*|*.pyc|*.pyo|*.sqlite|*.sqlite3|*.tmp|*.swp|*~|*.DS_Store|*/logs/*|logs/*)
        continue
        ;;
    esac
    if [[ -d "$item" ]]; then
      mkdir -p "$INSTALL_DIR/$sub"
    elif [[ -f "$item" ]]; then
      mkdir -p "$(dirname "$INSTALL_DIR/$sub")"
      cp -p "$item" "$INSTALL_DIR/$sub"
    fi
  done < <(find "$SOURCE_DIR/$rel" -mindepth 1 -print0)
}

remove_stale_install_artifacts
copy_tree "cli_ui_forge"
copy_tree "docs"
copy_tree "skills"

for file in README.md LICENSE THIRD_PARTY_NOTICES.md SECURITY.md CONTRIBUTING.md CHANGELOG.md pyproject.toml; do
  copy_file 0644 "$file"
done

for file in run.py run.sh install.sh uninstall.sh doctor.sh portable.sh; do
  copy_file 0755 "$file"
done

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
