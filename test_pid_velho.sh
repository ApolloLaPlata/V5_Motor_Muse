#!/usr/bin/env bash
# test_pid_velho.sh — regressao: motor_v5.pid de antes de reboot/troca de
# VM pode apontar para PID reusado por processo ALHEIO. start.sh/stop.sh
# nao podem matar esse processo (antes matavam o grupo inteiro sem
# conferir). Tambem prova que start.sh preserva o log anterior em
# motor_v5.log.1 em vez de truncar.
#
# Isolado: copia start.sh/stop.sh para tmp, servidor fake, porta propria.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
PORT="${MOTOR_V5_TEST_PORT:-15056}"
ALHEIO=""
cleanup() {
  [ -n "$ALHEIO" ] && kill "$ALHEIO" 2>/dev/null || true
  if [ -f "$TMP/motor_v5.pid" ]; then
    kill "$(cat "$TMP/motor_v5.pid")" 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

cp "$DIR/start.sh" "$DIR/stop.sh" "$TMP/"
printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/update.sh"
printf 'MOTOR_V5_PORT=%s\nMOTOR_V5_AUTOSTART_SLOTS=\n' "$PORT" > "$TMP/.env"
mkdir -p "$TMP/.venv/bin"
cat > "$TMP/.venv/bin/python" <<'FAKE'
#!/usr/bin/env python3
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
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

# Processo alheio ocupando o PID que o arquivo velho aponta.
sleep 60 &
ALHEIO=$!
echo "$ALHEIO" > "$TMP/motor_v5.pid"
echo "log-do-crash-anterior" > "$TMP/motor_v5.log"

echo "== caso 1: stop.sh nao mata pid reusado =="
MOTOR_V5_PORT="$PORT" bash "$TMP/stop.sh"
kill -0 "$ALHEIO"
[ ! -f "$TMP/motor_v5.pid" ]
echo "alheio vivo, pid velho removido"

echo "== caso 2: start.sh nao mata pid reusado e preserva log =="
echo "$ALHEIO" > "$TMP/motor_v5.pid"
MOTOR_V5_PORT="$PORT" bash "$TMP/start.sh" >/dev/null
kill -0 "$ALHEIO"
grep -q "log-do-crash-anterior" "$TMP/motor_v5.log.1"
curl --noproxy '*' -fsS "http://127.0.0.1:${PORT}/api/status" >/dev/null
echo "alheio vivo, log anterior em motor_v5.log.1, servidor fake ONLINE"

echo "OK: pid reusado protegido e log preservado"
