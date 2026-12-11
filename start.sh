#!/usr/bin/env bash
# start.sh — sobe o Motor V5 Linux (servidor :5055).
# Se a unidade systemd motor-v5 estiver habilitada, usa ela (evita dois
# servidores na mesma porta). Senao, sobe manual com nohup + pid.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# Atualização automática: antes de subir, baixa a versão nova do GitHub
# se houver (não depende de aviso no mural; best-effort, não bloqueia).
bash "$DIR/update.sh" || true

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

PORT="${MOTOR_V5_PORT:-5055}"

# -- caminho systemd (preferido quando instalado) -------------------------
if command -v systemctl >/dev/null 2>&1 && systemctl is-enabled motor-v5 >/dev/null 2>&1; then
  systemctl restart motor-v5 || systemctl start motor-v5
  for i in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
      echo "Motor V5 Linux ONLINE em http://127.0.0.1:${PORT} (systemd motor-v5)"
      curl -fsS "http://127.0.0.1:${PORT}/api/status"
      echo ""
      exit 0
    fi
    sleep 1
  done
  echo "ERRO: motor-v5 (systemd) nao respondeu em :${PORT}. Logs:"
  systemctl status motor-v5 --no-pager -l 2>/dev/null | tail -n 20 || true
  tail -n 30 "$DIR/motor_v5.log" || true
  exit 1
fi

# -- caminho manual (sem systemd) -----------------------------------------
if [ -f "motor_v5.pid" ]; then
  OLD_PID="$(cat motor_v5.pid 2>/dev/null || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    # Mata tambem os Chromium filhos do servidor (evita profile travado).
    pkill -P "$OLD_PID" 2>/dev/null || true
    kill "$OLD_PID" || true
    sleep 1
  fi
fi

nohup "$DIR/.venv/bin/python" -u "$DIR/motor_server.py" > "$DIR/motor_v5.log" 2>&1 &
echo $! > "$DIR/motor_v5.pid"

for i in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
    echo "Motor V5 Linux ONLINE em http://127.0.0.1:${PORT}"
    curl -fsS "http://127.0.0.1:${PORT}/api/status"
    echo ""
    exit 0
  fi
  sleep 1
done

echo "ERRO: Motor V5 nao respondeu em :${PORT}. Logs:"
tail -n 30 "$DIR/motor_v5.log" || true
exit 1
