#!/usr/bin/env bash
# test_venv_ausente.sh — regressao: sem .venv (troca de VM/clone novo),
# start.sh/run.sh diziam nada util (nohup/exec opaco, systemd em loop).
# Agora: erro claro com o remedio (bash install.sh), sem matar servidor
# velho nem criar pid. Isolado em tmp, porta propria, systemctl fake.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
PORT="${MOTOR_V5_TEST_PORT:-15057}"
trap 'rm -rf "$TMP"' EXIT

cp "$DIR/start.sh" "$DIR/run.sh" "$TMP/"
printf '#!/usr/bin/env bash\nexit 0\n' > "$TMP/update.sh"
printf 'MOTOR_V5_PORT=%s\nMOTOR_V5_AUTOSTART_SLOTS=\n' "$PORT" > "$TMP/.env"
mkdir -p "$TMP/bin"
printf '#!/usr/bin/env bash\nexit 1\n' > "$TMP/bin/systemctl"
chmod +x "$TMP/update.sh" "$TMP/bin/systemctl"

echo "== caso 1: start.sh sem .venv =="
if PATH="$TMP/bin:$PATH" MOTOR_V5_PORT="$PORT" bash "$TMP/start.sh" >"$TMP/start.out" 2>&1; then
  echo "FALHOU: start.sh sem .venv devia sair com erro"; cat "$TMP/start.out"; exit 1
fi
grep -q "bash install.sh" "$TMP/start.out"
[ ! -f "$TMP/motor_v5.pid" ]
echo "erro claro, sem pid criado"

echo "== caso 2: run.sh sem .venv =="
if bash "$TMP/run.sh" >"$TMP/run.out" 2>&1; then
  echo "FALHOU: run.sh sem .venv devia sair com erro"; cat "$TMP/run.out"; exit 1
fi
grep -q "bash install.sh" "$TMP/run.out"
echo "erro claro"

echo "OK: .venv ausente avisa com remedio"
