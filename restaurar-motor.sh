#!/usr/bin/env bash
# restaurar-motor.sh — reconciliador do SERVIDOR Motor V5 (:5055).
#
# Problema (provado em 2026-12-12 ~03:43 -05): troca de VM mata o
# processo e apaga a unidade em /etc/systemd/system (só ~ persiste).
# O Motor morreu em silêncio, porta recusando, sem nada religar.
# Habblaud/Android têm o mesmo problema e sobrevivem porque um hook
# do runtime (habblaud-saude/android-v5-saude, definição em ~, poll
# 60 s) roda o reconciliador deles. Este script é o par do Motor:
# quem chama a cada 60 s é o hook motor-v5-saude.
#
# Regras invioláveis:
# - Religa só o SERVIDOR. Slot só abre sob demanda explícita:
#   autostart forçado vazio na subida (MOTOR_V5_AUTOSTART_SLOTS=),
#   mesmo com =1 no .env. Nunca loga, nunca libera freio, nunca
#   abre slot geo-incoerente (o gate do servidor continua valendo).
# - SOB DEMANDA (Apollo): nada de servidor sempre ligado. start.sh
#   abre janela de demanda "ligado <expira_epoch>" (30 min, renovada
#   por uso via motor_cli e por slot ativo); stop.sh grava
#   "desligado". Hook só religa queda DENTRO da janela; fora dela,
#   desligado é desligado e servidor ocioso é desligado limpo.
# - Status honesto: morto declara morto (degradado/ERRO), nunca finge.
#
# Uso: bash restaurar-motor.sh [--status]
#   --status: só lê a saúde, não restaura nada (dry-run do hook).
# Saída final:
#   RESULTADO: saudavel            (exit 0)
#   RESULTADO: restaurado: <lista> (exit 0)
#   RESULTADO: degradado: <lista>  (exit 2)
#   RESULTADO: ERRO: <detalhe>     (exit 1)
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG="$DIR/restaurar-motor.log"
ESTADO="$DIR/motor_estado_desejado"
UNIT_DST="/etc/systemd/system/motor-v5.service"
MODO_STATUS=0
[ "${1:-}" = "--status" ] && MODO_STATUS=1
RESTAURADO=""
DEGRADADO=""

PORT="${MOTOR_V5_PORT:-}"
if [ -z "$PORT" ] && [ -f "$DIR/.env" ]; then
  PORT="$(grep -E '^MOTOR_V5_PORT=' "$DIR/.env" | tail -n 1 | cut -d= -f2 | tr -d '[:space:]')"
fi
PORT="${PORT:-5055}"

rlog() { echo "[$(date '+%Y-%m-%d %H:%M:%S %z')] $*" >> "$LOG"; }
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt 5000000 ]; then
  tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi
marcar() { if [ -z "$RESTAURADO" ]; then RESTAURADO="$1"; else RESTAURADO="$RESTAURADO, $1"; fi; }
degradar() { if [ -z "$DEGRADADO" ]; then DEGRADADO="$1"; else DEGRADADO="$DEGRADADO, $1"; fi; }

online() {
  curl --noproxy '*' -fsS --max-time 3 \
    "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1
}
desejado() { awk '{print $1}' "$ESTADO" 2>/dev/null; }
demanda_expira() { awk '{print $2}' "$ESTADO" 2>/dev/null; }
demanda_ativa() { # ligado e dentro da janela (sem epoch = legado, trata como expirada)
  [ "$(desejado)" = "ligado" ] || return 1
  local exp; exp="$(demanda_expira)"
  case "$exp" in ''|*[!0-9]*) return 1 ;; esac
  [ "$(date +%s)" -lt "$exp" ]
}
slots_ativos() {
  curl --noproxy '*' -fsS --max-time 3 "http://127.0.0.1:${PORT}/api/status" 2>/dev/null \
    | python3 -c 'import json,sys; print(len(json.load(sys.stdin).get("active_slots") or []))' 2>/dev/null || echo 0
}
tem_systemctl() { command -v systemctl >/dev/null 2>&1 && systemctl --version >/dev/null 2>&1; }

# Trava: hook (60 s) e chamada manual não restauram ao mesmo tempo.
exec 9>"$DIR/.restaurar-motor.lock"
if ! flock -n 9; then
  echo "RESULTADO: degradado: outra restauracao em curso (lock)"
  exit 2
fi

DESEJADO="$(desejado)"
if online; then
  ATIVOS="$(slots_ativos)"
  if [ "${ATIVOS:-0}" -gt 0 ] 2>/dev/null; then
    # Uso em curso renova a janela de demanda.
    [ "$MODO_STATUS" = "0" ] && echo "ligado $(( $(date +%s) + 1800 ))" > "$ESTADO"
    echo "RESULTADO: saudavel (em uso, ${ATIVOS} slot(s) ativo(s))"
    exit 0
  fi
  if demanda_ativa; then
    echo "RESULTADO: saudavel (demanda ativa, sem slot aberto)"
    exit 0
  fi
  # Fora de demanda e ocioso: desliga limpo (nada de sempre ligado).
  if [ "$MODO_STATUS" = "1" ]; then
    echo "RESULTADO: degradado: servidor ocioso fora de demanda (deve desligar)"
    exit 2
  fi
  rlog "demanda expirada/ausente e nenhum slot ativo; desligando servidor limpo"
  bash "$DIR/stop.sh" >>"$LOG" 2>&1 || true
  echo "RESULTADO: restaurado: servidor ocioso fora de demanda desligado limpo"
  exit 0
fi

# Servidor morto a partir daqui: declara, não finge.
if ! demanda_ativa; then
  echo "RESULTADO: saudavel (desligado, fora de demanda; estado=${DESEJADO:-ausente})"
  exit 0
fi

if [ "$MODO_STATUS" = "1" ]; then
  echo "RESULTADO: degradado: servidor Motor morto em :${PORT} durante demanda ativa"
  exit 2
fi

rlog "QUEDA em demanda ativa: servidor morto em :${PORT}; religando servidor (sem abrir slot)"

# 1. Unidade systemd: some na troca de VM; reinstala do template
#    versionado (servidor apenas, autostart de slot vazio no template).
if tem_systemctl && [ -w /etc/systemd/system ]; then
  if [ ! -f "$UNIT_DST" ]; then
    MOTOR_USER="$(id -un)"
    MOTOR_HOME="${HOME:-/home/${MOTOR_USER}}"
    if sed -e "s|__MOTOR_DIR__|${DIR}|g" -e "s|__MOTOR_USER__|${MOTOR_USER}|g" \
         -e "s|__MOTOR_HOME__|${MOTOR_HOME}|g" \
         "$DIR/motor-v5.service.template" > "$UNIT_DST" 2>>"$LOG"; then
      systemctl daemon-reload >>"$LOG" 2>&1 || true
      systemctl disable motor-v5 >>"$LOG" 2>&1 || true # sob demanda: nao sobe no boot
      marcar "unidade systemd reinstalada"
      rlog "unidade motor-v5 reinstalada (desabilitada no boot, sob demanda)"
    else
      degradar "falha ao reinstalar unidade systemd"
      rlog "ERRO ao reinstalar unidade systemd"
    fi
  fi
fi

# 2. Sobe o servidor. Via systemd quando a unidade existe (Restart=
#    always cobre morte de processo dentro da VM); senão manual.
#    Autostart de slot forçado vazio nos dois caminhos.
if tem_systemctl && [ -f "$UNIT_DST" ]; then
  systemctl reset-failed motor-v5 >>"$LOG" 2>&1 || true
  if systemctl start motor-v5 >>"$LOG" 2>&1; then
    marcar "servidor religado via systemd"
  else
    degradar "systemctl start motor-v5 falhou"
    rlog "ERRO: systemctl start motor-v5 falhou"
  fi
else
  if MOTOR_V5_AUTOSTART_SLOTS= MOTOR_V5_SEM_SYSTEMD=1 \
       MOTOR_V5_START_TIMEOUT="${MOTOR_V5_START_TIMEOUT:-120}" \
       bash "$DIR/start.sh" >>"$LOG" 2>&1; then
    marcar "servidor religado manual (sem systemd)"
  else
    degradar "start.sh manual falhou"
    rlog "ERRO: start.sh manual falhou"
  fi
fi

# 3. Prova: só declara restaurado se /api/status responder.
for _ in $(seq 1 30); do
  online && break
  sleep 2
done
if online; then
  ATIVOS="$(curl --noproxy '*' -fsS --max-time 3 "http://127.0.0.1:${PORT}/api/status" 2>/dev/null \
    | python3 -c 'import json,sys; print(json.load(sys.stdin).get("active_slots"))' 2>/dev/null || echo '?')"
  rlog "RELIGADO: /api/status responde em :${PORT}, active_slots=${ATIVOS} (nenhum slot aberto pelo reconciliador)"
  echo "RESULTADO: restaurado: ${RESTAURADO:-servidor religado}${DEGRADADO:+; degradado: $DEGRADADO}"
  exit 0
fi
rlog "ERRO: servidor continua morto em :${PORT} apos tentativa de religamento"
echo "RESULTADO: ERRO: servidor Motor continua morto em :${PORT} apos religamento (${DEGRADADO:-sem detalhe}); log em restaurar-motor.log"
exit 1
