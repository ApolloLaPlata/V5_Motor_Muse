#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

if [ -f "motor_v5.pid" ]; then
  OLD_PID="$(cat motor_v5.pid 2>/dev/null || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    kill "$OLD_PID" || true
    sleep 1
  fi
fi

nohup "$DIR/.venv/bin/python" -u "$DIR/motor_server.py" > "$DIR/motor_v5.log" 2>&1 &
echo $! > "$DIR/motor_v5.pid"

for i in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:${MOTOR_V5_PORT:-5055}/api/status" >/dev/null 2>&1; then
    echo "Motor V5 Linux ONLINE em http://127.0.0.1:${MOTOR_V5_PORT:-5055}"
    curl -fsS "http://127.0.0.1:${MOTOR_V5_PORT:-5055}/api/status"
    echo ""
    exit 0
  fi
  sleep 1
done

echo "ERRO: Motor V5 nao respondeu em :${MOTOR_V5_PORT:-5055}. Logs:"
tail -n 30 "$DIR/motor_v5.log" || true
exit 1
