#!/usr/bin/env bash
# run.sh — atualiza o Motor (se houver versão nova no GitHub) e sobe o servidor.
# Usado pela unidade systemd (ExecStart). A atualização é best-effort: se
# falhar, o servidor sobe com a versão atual. O servidor é o processo final
# (exec), para o systemd continuar gerenciando ele.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

bash "$DIR/update.sh" || true

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

exec /usr/bin/xvfb-run -a -s "-screen 0 1440x900x24" "$DIR/.venv/bin/python" -u "$DIR/motor_server.py"
