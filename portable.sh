#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${CLI_UI_FORGE_DATA_DIR:-$ROOT_DIR/CLI-UI-Forge-Data}"
mkdir -p "$DATA_DIR"
cat > "$DATA_DIR/README.txt" <<'EOF'
Portable CLI UI Forge data directory.
Place generated apps and local state here when running from a USB drive.
EOF

echo "Portable data directory: $DATA_DIR"
echo "Run: bash run.sh"
