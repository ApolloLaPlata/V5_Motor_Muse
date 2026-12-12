#!/usr/bin/env bash
# stop.sh — desliga o Motor V5 (sob demanda: ligar p/ usar, desligar ao fim).
# Fecha os slots pela API (Chrome sai limpo), para o servidor e espera a
# porta liberar. Nao deixa pid velho fingindo vivo.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# Desligamento intencional: reconciliador nao ressuscita servidor
# desligado na mao (sob demanda). So start.sh volta a "ligado".
echo "desligado" > "$DIR/motor_estado_desejado"
PORT="${MOTOR_V5_PORT:-5055}"
if [ -z "${MOTOR_V5_PORT:-}" ] && [ -f ".env" ]; then
  PORT="$(grep -E '^MOTOR_V5_PORT=' .env | tail -n 1 | cut -d= -f2 | tr -d '[:space:]')"
  PORT="${PORT:-5055}"
fi

# Fecha slots abertos (best-effort) para o Chrome nao ficar orfao.
if curl --noproxy '*' -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
  for slot in 1 2 3 4 5 6 7 8 9 10; do
    curl --noproxy '*' -fsS --max-time 15 -X POST \
      "http://127.0.0.1:${PORT}/api/command/stop?id=${slot}" >/dev/null 2>&1 || true
  done
fi

# Unidade pode estar desabilitada no boot (sob demanda) e mesmo
# assim ativa: para pelo systemd sempre que estiver ativa.
if command -v systemctl >/dev/null 2>&1 \
   && systemctl is-active motor-v5 >/dev/null 2>&1; then
  systemctl stop motor-v5 || true
fi

if [ -f "motor_v5.pid" ]; then
  PID="$(cat motor_v5.pid 2>/dev/null || true)"
  # PID reusado apos reboot/troca de VM pode ser processo alheio: so
  # mata se a linha de comando provar que e o Motor (ou o xvfb-run dele).
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    CMD="$(tr '\0' ' ' < "/proc/$PID/cmdline" 2>/dev/null || true)"
    case "$CMD" in
      *motor_server.py*|*xvfb-run*motor*) ;;
      *) echo "AVISO: motor_v5.pid aponta para pid ${PID}, que nao e o Motor (pid reusado); nao vou mata-lo."; PID="" ;;
    esac
  fi
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    # O pid e do grupo (setsid no start.sh; com xvfb-run o pid e o
    # wrapper e o python e filho): TERM no grupo inteiro para o
    # servidor receber o sinal e fechar slots/cadeia no shutdown.
    kill -TERM -- "-$PID" 2>/dev/null || kill "$PID" 2>/dev/null || true
    # Espera o PROCESSO morrer (a porta fecha no comeco do shutdown,
    # antes do handler fechar slots/cadeia; SIGKILL ali deixava orfaos).
    for _ in $(seq 1 20); do
      kill -0 "$PID" 2>/dev/null || break
      sleep 1
    done
    kill -9 -- "-$PID" 2>/dev/null || true
  fi
  rm -f "motor_v5.pid"
fi

for _ in $(seq 1 10); do
  if ! curl --noproxy '*' -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
    echo "Motor V5 desligado (porta ${PORT} livre)."
    exit 0
  fi
  sleep 1
done
echo "AVISO: Motor V5 ainda responde em :${PORT} apos o stop; confira o processo."
exit 1
