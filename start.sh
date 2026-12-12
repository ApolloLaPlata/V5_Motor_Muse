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

# Variaveis ja exportadas no ambiente vencem o .env — TODAS as
# MOTOR_V5_*/V5_* (ex.: MOTOR_V5_AUTOSTART_SLOTS= vazio nao abre slot
# nenhum; MOTOR_V5_AUTOSTART_URL=about:blank nao navega). Bug corrigido:
# so slots/porta eram preservados e o :-1 desfazia o vazio, entao o
# autostart rodava mesmo desligado pelo ambiente.
declare -A _ENV_EXPORTADAS=()
while IFS='=' read -r _nome _valor; do
  case "$_nome" in MOTOR_V5_*|V5_*) _ENV_EXPORTADAS["$_nome"]="$_valor" ;; esac
done < <(env)
if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi
for _nome in "${!_ENV_EXPORTADAS[@]}"; do
  export "$_nome=${_ENV_EXPORTADAS[$_nome]}"
done
# Padrao 1 so se ninguem definiu (vazio explicito = desligado).
export MOTOR_V5_AUTOSTART_SLOTS="${MOTOR_V5_AUTOSTART_SLOTS-1}"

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
# Demanda sob demanda (Apollo): start explicito abre janela de uso
# (padrao 30 min, renovada por uso/slot ativo); so dentro dela o
# reconciliador religa se cair. Fora da demanda, desligado e desligado.
echo "ligado $(( $(date +%s) + ${MOTOR_V5_DEMANDA_MIN:-30} * 60 ))" > "$DIR/motor_estado_desejado"
if [ "${MOTOR_V5_SEM_SYSTEMD:-}" != "1" ] && command -v systemctl >/dev/null 2>&1 && [ -f /etc/systemd/system/motor-v5.service ]; then
  systemctl restart motor-v5 || systemctl start motor-v5
  esperar_online "systemd motor-v5"
  exit $?
fi

# PID do arquivo pode ser de OUTRO processo: apos troca de VM/reboot o
# numero e reusado, e matar o grupo dele derrubaria processo alheio.
# So mata se a linha de comando provar que e o Motor (ou o xvfb-run dele).
pid_e_motor() {
  local cmd
  cmd="$(tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null || true)"
  case "$cmd" in *motor_server.py*|*xvfb-run*motor*) return 0 ;; *) return 1 ;; esac
}

# -- caminho manual (sem systemd) -----------------------------------------
# Ja online? Nao reinicia em silencio (outro cliente pode estar usando a
# janela; reiniciar derrubava o slot dele). MOTOR_V5_RESTART=1 forca.
if [ "${MOTOR_V5_RESTART:-}" != "1" ] && curl --noproxy '*' -fsS --max-time 2 \
    "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
  echo "Motor V5 ja ONLINE em http://127.0.0.1:${PORT} (nao reiniciei; MOTOR_V5_RESTART=1 forca)."
  curl --noproxy '*' -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/status" || true
  echo ""
  exit 0
fi
# Sem .venv nao adianta matar o servidor velho para depois nao subir:
# avisa antes, com o remedio, e preserva quem esta no ar.
if [ ! -x "$DIR/.venv/bin/python" ]; then
  echo "ERRO: $DIR/.venv/bin/python nao existe (troca de VM/clone novo?)."
  echo "Rode: bash install.sh"
  exit 1
fi
if [ -f "motor_v5.pid" ]; then
  OLD_PID="$(cat motor_v5.pid 2>/dev/null || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null && ! pid_e_motor "$OLD_PID"; then
    echo "AVISO: motor_v5.pid aponta para pid ${OLD_PID}, que nao e o Motor (pid reusado apos reboot/troca de VM); nao vou mata-lo."
    OLD_PID=""
  fi
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    # TERM no grupo inteiro (pid pode ser o wrapper xvfb-run; o servidor
    # e filho e precisa do sinal p/ fechar slots/cadeia no shutdown).
    kill -TERM -- "-$OLD_PID" 2>/dev/null || kill "$OLD_PID" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$OLD_PID" 2>/dev/null || break
      sleep 1
    done
    kill -9 -- "-$OLD_PID" 2>/dev/null || true
  fi
fi

# Preserva o log da execucao anterior: o ">" abaixo truncava e o crash
# que derrubou o Motor sumia justamente na subida seguinte.
if [ -s "$DIR/motor_v5.log" ]; then
  mv -f "$DIR/motor_v5.log" "$DIR/motor_v5.log.1"
fi

# Chrome headed (MOTOR_V5_HEADLESS=false) sem DISPLAY morre na largada:
# sobe sob xvfb-run igual ao run.sh do systemd (o servidor tambem tem
# fallback proprio de Xvfb se rodar direto).
if [ "${MOTOR_V5_HEADLESS:-true}" = "false" ] && [ -z "${DISPLAY:-}" ] \
   && command -v xvfb-run >/dev/null 2>&1; then
  setsid nohup xvfb-run -a -s "-screen 0 1920x1200x24" \
    "$DIR/.venv/bin/python" -u "$DIR/motor_server.py" > "$DIR/motor_v5.log" 2>&1 &
else
  setsid nohup "$DIR/.venv/bin/python" -u "$DIR/motor_server.py" > "$DIR/motor_v5.log" 2>&1 &
fi
NOVO_PID=$!
echo "$NOVO_PID" > "$DIR/motor_v5.pid"

esperar_online "manual" "$NOVO_PID"
