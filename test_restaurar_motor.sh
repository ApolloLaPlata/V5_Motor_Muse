#!/usr/bin/env bash
# Testes do reconciliador restaurar-motor.sh sem tocar no servidor
# real: usa porta morta e estado desejado temporário via cópia do
# script num diretório isolado.
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp "$DIR/restaurar-motor.sh" "$TMP/"
FALHAS=0
checar() { # $1=rotulo $2=esperado_substring $3=saida $4=rc_esperado $5=rc
  if printf '%s' "$3" | grep -qF "$2" && [ "$4" = "$5" ]; then
    echo "ok - $1"
  else
    echo "FALHA - $1: esperado '$2' rc=$4, veio rc=$5: $3"
    FALHAS=$((FALHAS+1))
  fi
}

# Porta morta (nada escuta) + desejado=desligado: saudável, não religa.
echo "desligado" > "$TMP/motor_estado_desejado"
SAIDA="$(MOTOR_V5_PORT=59998 bash "$TMP/restaurar-motor.sh" 2>&1)"; RC=$?
checar "desligado intencional nao ressuscita" "saudavel (desligado, fora de demanda" "$SAIDA" 0 "$RC"

# Sem estado + morto: saudável (sob demanda, nunca ligou).
rm -f "$TMP/motor_estado_desejado"
SAIDA="$(MOTOR_V5_PORT=59998 bash "$TMP/restaurar-motor.sh" --status 2>&1)"; RC=$?
checar "sem estado e morto = saudavel" "saudavel (desligado, fora de demanda" "$SAIDA" 0 "$RC"

# Desejado=ligado + morto + --status: declara morto, degradado rc=2.
echo "ligado $(( $(date +%s) + 1800 ))" > "$TMP/motor_estado_desejado"
SAIDA="$(MOTOR_V5_PORT=59998 bash "$TMP/restaurar-motor.sh" --status 2>&1)"; RC=$?
checar "morto com desejado ligado declara degradado" "degradado: servidor Motor morto" "$SAIDA" 2 "$RC"

# Demanda expirada + morto: nao religa fora de demanda.
echo "ligado 1" > "$TMP/motor_estado_desejado"
SAIDA="$(MOTOR_V5_PORT=59998 bash "$TMP/restaurar-motor.sh" 2>&1)"; RC=$?
checar "demanda expirada nao religa" "saudavel (desligado, fora de demanda" "$SAIDA" 0 "$RC"

# Autostart de slot forçado vazio nos caminhos de subida.
grep -q 'MOTOR_V5_AUTOSTART_SLOTS= MOTOR_V5_SEM_SYSTEMD=1' "$DIR/restaurar-motor.sh" \
  && echo "ok - subida manual sem autostart de slot" \
  || { echo "FALHA - subida manual sem autostart"; FALHAS=$((FALHAS+1)); }
grep -q '^Environment=MOTOR_V5_AUTOSTART_SLOTS=$' "$DIR/motor-v5.service.template" \
  && echo "ok - unidade systemd sem autostart de slot" \
  || { echo "FALHA - template sem autostart vazio"; FALHAS=$((FALHAS+1)); }
grep -q 'motor_estado_desejado' "$DIR/start.sh" && grep -q 'motor_estado_desejado' "$DIR/stop.sh" \
  && echo "ok - start/stop gravam estado desejado" \
  || { echo "FALHA - start/stop sem estado desejado"; FALHAS=$((FALHAS+1)); }

[ "$FALHAS" = "0" ] && echo "TODOS OS TESTES PASSARAM" || echo "$FALHAS FALHA(S)"
exit "$FALHAS"
