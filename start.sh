#!/usr/bin/env bash
# start.sh — sobe o Motor V5 Linux (servidor :5055).
# Se a unidade systemd motor-v5 estiver habilitada, usa ela (evita dois
# servidores na mesma porta). Senao, sobe manual com nohup + pid.
#
# Espera de subida (bug corrigido): o autostart do slot roda no startup do
# servidor e pode demorar bem mais que 30s (verificacao de proxy + Chromium
# + navegacao), e o /api/status so responde depois. Por isso a espera e
# polling com timeout honesto: padrao 180s, ajustavel com
# MOTOR_V5_START_TIMEOUT=<segundos>. Se estourar, diz isso claramente (o
# processo pode ainda estar subindo) em vez de declarar falha generica.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# Atualização automática: antes de subir, baixa a versão nova do GitHub
# se houver (não depende de aviso no mural; best-effort, não bloqueia).
bash "$DIR/update.sh" || true

# Variaveis ja exportadas no ambiente vencem o .env (ex.: teste com
# MOTOR_V5_AUTOSTART_SLOTS= vazio nao abre slot nenhum, sem editar o .env).
_ENV_AUTOSTART_SET="${MOTOR_V5_AUTOSTART_SLOTS+x}"
_ENV_AUTOSTART="${MOTOR_V5_AUTOSTART_SLOTS:-}"
_ENV_PORT_SET="${MOTOR_V5_PORT+x}"
_ENV_PORT="${MOTOR_V5_PORT:-}"
if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi
[ -n "$_ENV_AUTOSTART_SET" ] && MOTOR_V5_AUTOSTART_SLOTS="$_ENV_AUTOSTART"
[ -n "$_ENV_PORT_SET" ] && MOTOR_V5_PORT="$_ENV_PORT"
export MOTOR_V5_AUTOSTART_SLOTS="${MOTOR_V5_AUTOSTART_SLOTS:-1}"

PORT="${MOTOR_V5_PORT:-5055}"
START_TIMEOUT="${MOTOR_V5_START_TIMEOUT:-180}"
case "$START_TIMEOUT" in ''|*[!0-9]*) START_TIMEOUT=180 ;; esac

# Polling ate /api/status responder ou o timeout honesto estourar.
# $1 = rotulo (systemd/manual); $2 = pid manual (vazio no systemd).
esperar_online() {
  local rotulo="$1" pid="${2:-}"
  local inicio agora decorrido ultimo_aviso=0
  inicio="$(date +%s)"
  while :; do
    if curl --noproxy '*' -fsS --max-time 2 \
        "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
      decorrido=$(( $(date +%s) - inicio ))
      echo "Motor V5 Linux ONLINE em http://127.0.0.1:${PORT} (${rotulo}, respondeu em ${decorrido}s)"
      curl --noproxy '*' -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/status" || true
      echo ""
      return 0
    fi
    agora="$(date +%s)"
    decorrido=$(( agora - inicio ))
    # Processo manual morreu: nao adianta esperar o timeout inteiro.
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      echo "ERRO: o processo do Motor V5 (pid ${pid}) morreu apos ${decorrido}s sem responder em :${PORT}. Logs:"
      tail -n 30 "$DIR/motor_v5.log" || true
      return 1
    fi
    if [ "$decorrido" -ge "$START_TIMEOUT" ]; then
      echo "ERRO: Motor V5 nao respondeu em http://127.0.0.1:${PORT}/api/status apos ${START_TIMEOUT}s de espera (${rotulo})."
      echo "O autostart do slot pode demorar (proxy + Chromium + navegacao); o processo pode ainda estar subindo."
      echo "Confira de novo em instantes: curl -s http://127.0.0.1:${PORT}/api/status"
      echo "Para esperar mais na proxima: MOTOR_V5_START_TIMEOUT=300 bash start.sh"
      echo "Logs:"
      if [ "$rotulo" = "systemd motor-v5" ]; then
        systemctl status motor-v5 --no-pager -l 2>/dev/null | tail -n 20 || true
      fi
      tail -n 30 "$DIR/motor_v5.log" || true
      return 1
    fi
    if [ $(( decorrido - ultimo_aviso )) -ge 15 ]; then
      ultimo_aviso="$decorrido"
      echo "Aguardando Motor V5 responder em :${PORT}... ${decorrido}s/${START_TIMEOUT}s (autostart do slot pode demorar)"
    fi
    sleep 2
  done
}

# -- caminho systemd (preferido quando instalado) -------------------------
if command -v systemctl >/dev/null 2>&1 && systemctl is-enabled motor-v5 >/dev/null 2>&1; then
  systemctl restart motor-v5 || systemctl start motor-v5
  esperar_online "systemd motor-v5"
  exit $?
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
NOVO_PID=$!
echo "$NOVO_PID" > "$DIR/motor_v5.pid"

esperar_online "manual" "$NOVO_PID"
