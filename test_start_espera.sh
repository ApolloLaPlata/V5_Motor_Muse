#!/usr/bin/env bash
# test_start_espera.sh — regressao do bug "checagem final de subida falha
# porque o autostart demora mais que a janela de espera".
#
# Sobe um servidor FAKE que so responde /api/status depois de 35s (mais que
# a janela antiga de 30s do start.sh) e prova que o start.sh espera com
# polling e declara ONLINE. Depois prova o timeout honesto: com
# MOTOR_V5_START_TIMEOUT=3 e servidor lento, falha rapido dizendo o tempo.
#
# Isolado: copia start.sh para um tmp, porta propria, sem slot/perfil real.
# Uso: bash test_start_espera.sh   (demora ~40s por causa do atraso fake)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
PORT="${MOTOR_V5_TEST_PORT:-15055}"
cleanup() {
  if [ -f "$TMP/motor_v5.pid" ]; then
    kill "$(cat "$TMP/motor_v5.pid")" 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

cp "$DIR/start.sh" "$TMP/start.sh"
printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/update.sh"
printf 'MOTOR_V5_PORT=%s\nMOTOR_V5_AUTOSTART_SLOTS=\n' "$PORT" > "$TMP/.env"
mkdir -p "$TMP/.venv/bin"
cat > "$TMP/.venv/bin/python" <<'FAKE'
#!/usr/bin/env python3
# Servidor fake: dorme FAKE_DELAY segundos (autostart lento) e so entao
# responde /api/status, como o motor_server.py faz apos o autostart.
import os, time
from http.server import BaseHTTPRequestHandler, HTTPServer
time.sleep(float(os.environ.get("FAKE_DELAY", "35")))
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status": "ONLINE", "active_slots": []}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
HTTPServer(("127.0.0.1", int(os.environ["MOTOR_V5_PORT"])), H).serve_forever()
FAKE
chmod +x "$TMP/.venv/bin/python" "$TMP/update.sh"

echo "== caso 1: autostart de 35s (> janela antiga de 30s) tem que subir =="
INICIO="$(date +%s)"
FAKE_DELAY=35 MOTOR_V5_PORT="$PORT" bash "$TMP/start.sh"
DECORRIDO=$(( $(date +%s) - INICIO ))
echo "start.sh esperou ${DECORRIDO}s e declarou ONLINE"
[ "$DECORRIDO" -ge 35 ]
curl --noproxy '*' -fsS "http://127.0.0.1:${PORT}/api/status" >/dev/null
kill "$(cat "$TMP/motor_v5.pid")"
sleep 1

echo "== caso 2: timeout honesto (3s) com servidor lento =="
INICIO="$(date +%s)"
set +e
SAIDA="$(FAKE_DELAY=30 MOTOR_V5_PORT="$PORT" MOTOR_V5_START_TIMEOUT=3 bash "$TMP/start.sh" 2>&1)"
CODIGO=$?
set -e
DECORRIDO=$(( $(date +%s) - INICIO ))
echo "$SAIDA" | head -n 4
[ "$CODIGO" -ne 0 ]
[ "$DECORRIDO" -lt 15 ]
echo "$SAIDA" | grep -q "apos 3s de espera"
kill "$(cat "$TMP/motor_v5.pid")" 2>/dev/null || true

echo "OK: espera com polling e timeout honesto provados"
