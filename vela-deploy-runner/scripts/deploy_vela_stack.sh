#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

FACTORY_DIR="${FACTORY_DIR:-$HOME/vela_factory_core}"
BRIDGE_DIR="${BRIDGE_DIR:-$HOME/vela_gemini_bridge}"
STORE_DIR="${STORE_DIR:-$HOME/vela_systems_store}"
RUNNER_DIR="${RUNNER_DIR:-$HOME/vela_deploy_runner}"

declare -A PREV_SHAS

for name in factory bridge store runner; do
  case "$name" in
    factory) dir="$FACTORY_DIR" ;;
    bridge) dir="$BRIDGE_DIR" ;;
    store) dir="$STORE_DIR" ;;
    runner) dir="$RUNNER_DIR" ;;
  esac
  if [ -d "$dir/.git" ]; then
    PREV_SHAS["$name"]="$(git -C "$dir" rev-parse HEAD)"
    git -C "$dir" fetch --all --prune
    git -C "$dir" reset --hard origin/main
  fi
done

bash "$RUNNER_DIR/scripts/sync_systems.sh"

# รีสตาร์ท 8097 และ 8098 แบบเบื้องหลัง
pkill -f "uvicorn vela_factory_api:app" || true
pkill -f "uvicorn gateway_builder_bridge:app" || true
sleep 1

PYTHONPATH="$FACTORY_DIR/app" nohup python -m uvicorn vela_factory_api:app \
  --host 127.0.0.1 --port 8097 > "$HOME/vela_factory_8097.log" 2>&1 &

PYTHONPATH="$BRIDGE_DIR/app" nohup python -m uvicorn gateway_builder_bridge:app \
  --host 127.0.0.1 --port 8098 > "$HOME/vela_bridge_8098.log" 2>&1 &

sleep 2

# Health gate + rollback อัตโนมัติถ้าพอร์ตใดไม่ตอบ
if ! curl -sf http://127.0.0.1:8097/health >/dev/null || ! curl -sf http://127.0.0.1:8098/health >/dev/null; then
  echo "Health check failed; rolling back git SHAs..."
  [ -n "${PREV_SHAS[factory]:-}" ] && git -C "$FACTORY_DIR" reset --hard "${PREV_SHAS[factory]}" || true
  [ -n "${PREV_SHAS[bridge]:-}" ] && git -C "$BRIDGE_DIR" reset --hard "${PREV_SHAS[bridge]}" || true
  [ -n "${PREV_SHAS[store]:-}" ] && git -C "$STORE_DIR" reset --hard "${PREV_SHAS[store]}" || true
  [ -n "${PREV_SHAS[runner]:-}" ] && git -C "$RUNNER_DIR" reset --hard "${PREV_SHAS[runner]}" || true
  exit 1
fi

echo "Vela factory (8097) and bridge (8098) deployed and healthy"

