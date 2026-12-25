#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

STORE_DIR="${STORE_DIR:-$HOME/vela_systems_store/systems}"
DEST_DIR="${DEST_DIR:-$HOME/vela_factory_core/workspace}"

mkdir -p "$DEST_DIR"
if [ -d "$STORE_DIR" ]; then
  cp -r "$STORE_DIR/." "$DEST_DIR/"
fi
echo "Synced systems from $STORE_DIR -> $DEST_DIR"

