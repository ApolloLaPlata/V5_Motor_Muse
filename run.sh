#!/usr/bin/env bash
# run.sh — atualiza o Motor (se houver versão nova no GitHub) e sobe o servidor.
# Usado pela unidade systemd (ExecStart). A atualização é best-effort: se
# falhar, o servidor sobe com a versão atual. O servidor é o processo final
# (exec), para o systemd continuar gerenciando ele.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

bash "$DIR/update.sh" || true

# Ambiente exportado (systemd: autostart de slot vazio) vence o .env.
_AUTOSTART_EXPORTADO="${MOTOR_V5_AUTOSTART_SLOTS-__NAO_DEFINIDO__}"
if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi
if [ "$_AUTOSTART_EXPORTADO" != "__NAO_DEFINIDO__" ]; then
  export MOTOR_V5_AUTOSTART_SLOTS="$_AUTOSTART_EXPORTADO"
fi

# Sem .venv (troca de VM/clone novo) o exec morria opaco e o systemd
# entrava em loop de restart sem dizer o remedio.
if [ ! -x "$DIR/.venv/bin/python" ]; then
  echo "ERRO: $DIR/.venv/bin/python nao existe. Rode: bash install.sh" >&2
  exit 1
fi
XVFB_RUN="$(command -v xvfb-run || true)"
if [ -z "$XVFB_RUN" ]; then
  echo "ERRO: xvfb-run nao encontrado. Instale o xvfb (sudo apt-get install -y xvfb)." >&2
  exit 1
fi

exec "$XVFB_RUN" -a -s "-screen 0 1440x900x24" "$DIR/.venv/bin/python" -u "$DIR/motor_server.py"
