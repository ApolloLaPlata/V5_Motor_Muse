#!/usr/bin/env bash
# install.sh — instala o Motor V5 Linux do zero numa VM Linux (Muse).
# Depois de rodar, o servidor sobe sozinho no boot (systemd) e o navegador
# do slot 1 abre sozinho. Para outra conta: so clonar, preencher o .env
# com o proxy proprio dela e rodar este script.
#
# Opcoes por ambiente (reinstalacao/teste, sem mudar o padrao):
#   MOTOR_V5_SKIP_DEPS=1     pula pip/Playwright (deps ja instaladas)
#   MOTOR_V5_SKIP_SYSTEMD=1  nao instala/habilita a unidade (Motor sob demanda)
#   MOTOR_V5_INSTALL_TIMEOUT=<s>  espera final pelo /api/status (padrao 180)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== [1/6] Verificando Python 3 ==="
python3 --version

echo "=== [2/6] Criando ambiente virtual .venv ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
if [ "${MOTOR_V5_SKIP_DEPS:-}" = "1" ]; then
  echo "MOTOR_V5_SKIP_DEPS=1: pulando pip install (dependencias ja instaladas)."
else
  .venv/bin/python -m pip install --upgrade pip -q
  .venv/bin/pip install -r requirements.txt -q
fi

echo "=== [3/6] Instalando Chromium + dependencias de sistema (Playwright) ==="
if [ "${MOTOR_V5_SKIP_DEPS:-}" = "1" ]; then
  echo "MOTOR_V5_SKIP_DEPS=1: pulando Playwright/Chromium (ja instalados)."
else
  .venv/bin/playwright install chromium
  if command -v sudo >/dev/null 2>&1; then
    sudo .venv/bin/playwright install-deps chromium || true
  else
    .venv/bin/playwright install-deps chromium || true
  fi
fi

# Chromedriver do undetected-chromedriver: provisionar AQUI, via curl
# (respeita o proxy de saida da VM). Sem o binario em
# ~/.local/share/undetected_chromedriver/, o UC tenta baixar via urllib
# a cada start e morre nesta rede: HTTP 403 (slot 28, 2026-12-17) ou
# SSL WRONG_VERSION_NUMBER (slot 24, urllib fora do proxy de saida).
# Versao = versao do Chrome do Playwright (driver e Chrome casados).
UC_DRIVER="${MOTOR_V5_UC_DRIVER:-$HOME/.local/share/undetected_chromedriver/undetected_chromedriver}"
if [ -x "$UC_DRIVER" ]; then
  echo "Chromedriver UC ja presente: $UC_DRIVER"
else
  CHROME_BIN="$(ls "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | sort | tail -n 1)"
  CHROME_VER=""
  if [ -n "$CHROME_BIN" ]; then
    CHROME_VER="$("$CHROME_BIN" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -n 1)"
  fi
  if [ -n "$CHROME_VER" ] && command -v curl >/dev/null 2>&1; then
    echo "Baixando chromedriver $CHROME_VER (Chrome for Testing, via curl)..."
    TMP_DRIVER="$(mktemp -d)"
    if curl -fsSL -m 180 -o "$TMP_DRIVER/driver.zip" \
        "https://storage.googleapis.com/chrome-for-testing-public/${CHROME_VER}/linux64/chromedriver-linux64.zip" \
      && python3 - "$TMP_DRIVER/driver.zip" "$UC_DRIVER" <<'PY'
import os, sys, zipfile
zip_path, destino = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(zip_path) as z:
    nome = [n for n in z.namelist() if n.endswith("/chromedriver") or n == "chromedriver"][0]
    dados = z.read(nome)
os.makedirs(os.path.dirname(destino), exist_ok=True)
with open(destino, "wb") as f:
    f.write(dados)
os.chmod(destino, 0o755)
PY
    then
      echo "Chromedriver UC instalado: $UC_DRIVER ($("$UC_DRIVER" --version 2>/dev/null | head -n 1))"
    else
      echo "AVISO: nao baixou o chromedriver $CHROME_VER. O slot pode falhar"
      echo "no download do driver (403/SSL). Reinstale com rede ou copie o"
      echo "binario para $UC_DRIVER."
    fi
    rm -rf "$TMP_DRIVER"
  else
    echo "AVISO: sem Chrome do Playwright ou sem curl; chromedriver UC nao"
    echo "provisionado. O slot pode falhar no download do driver (403/SSL)."
  fi
fi

# Chrome headed (MOTOR_V5_HEADLESS=false) precisa de display virtual:
# sem Xvfb o slot nao abre (start.sh/run.sh usam xvfb-run; o servidor
# sobe Xvfb proprio como fallback). Avisa cedo em vez de falhar no open.
if ! command -v Xvfb >/dev/null 2>&1; then
  echo "AVISO: Xvfb nao encontrado. Com MOTOR_V5_HEADLESS=false o slot nao abre"
  echo "sem display virtual. Instale: sudo apt-get install -y xvfb"
  echo "(ou use MOTOR_V5_HEADLESS=true no .env)."
fi

echo "=== [4/6] Preparando .env e slots.json (templates, sem credencial) ==="
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "Criado .env a partir de .env.example — PREENCHA V5_PROXY_URL com o proxy desta conta."
fi
if [ ! -f "slots.json" ] && [ -f "slots.example.json" ]; then
  cp slots.example.json slots.json
  echo "Criado slots.json a partir de slots.example.json — ajuste nome/locale se precisar."
fi

echo "=== [5/6] Instalando unidade systemd motor-v5 (persistencia no boot) ==="
if [ "${MOTOR_V5_SKIP_SYSTEMD:-}" = "1" ]; then
  echo "MOTOR_V5_SKIP_SYSTEMD=1: unidade nao instalada (Motor sob demanda, sobe manual com start.sh)."
elif command -v systemctl >/dev/null 2>&1 && [ -w /etc/systemd/system ]; then
  MOTOR_USER="$(id -un)"
  MOTOR_HOME="${HOME:-/home/${MOTOR_USER}}"
  sed -e "s|__MOTOR_DIR__|${DIR}|g" -e "s|__MOTOR_USER__|${MOTOR_USER}|g" -e "s|__MOTOR_HOME__|${MOTOR_HOME}|g" \
    "$DIR/motor-v5.service.template" > /etc/systemd/system/motor-v5.service
  systemctl daemon-reload
  systemctl enable motor-v5 >/dev/null 2>&1 || true
  echo "Unidade motor-v5 instalada e habilitada (sobe sozinha no boot)."
else
  echo "AVISO: systemd indisponivel ou sem escrita em /etc/systemd/system."
  echo "O servidor sobe manual com start.sh, mas NAO volta sozinho no boot."
fi

echo "=== [6/6] Iniciando Motor V5 Linux na porta 5055 ==="
# Checagem final com polling (bug corrigido): o autostart do slot roda no
# startup e pode passar da janela antiga de 30s, embora o servidor suba
# depois. O start.sh ja espera com polling (MOTOR_V5_START_TIMEOUT, padrao
# 180s); se mesmo assim ele desistir, o instalador continua sondando o
# /api/status ate MOTOR_V5_INSTALL_TIMEOUT (padrao 180s) antes de declarar
# falha — e a falha diz o tempo esperado, sem fingir que subiu.
PORT="${MOTOR_V5_PORT:-5055}"
if [ -z "${MOTOR_V5_PORT:-}" ] && [ -f ".env" ]; then
  PORT="$(grep -E '^MOTOR_V5_PORT=' .env | tail -n 1 | cut -d= -f2 | tr -d '[:space:]')"
  PORT="${PORT:-5055}"
fi
INSTALL_TIMEOUT="${MOTOR_V5_INSTALL_TIMEOUT:-180}"
case "$INSTALL_TIMEOUT" in ''|*[!0-9]*) INSTALL_TIMEOUT=180 ;; esac

if bash "$DIR/start.sh"; then
  echo "Instalacao concluida: Motor V5 ONLINE em http://127.0.0.1:${PORT}"
  exit 0
fi

echo "start.sh desistiu; sondando http://127.0.0.1:${PORT}/api/status por ate ${INSTALL_TIMEOUT}s (autostart pode demorar)..."
INICIO="$(date +%s)"
while :; do
  if curl --noproxy '*' -fsS --max-time 2 \
      "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
    echo "Motor V5 respondeu apos $(( $(date +%s) - INICIO ))s de sondagem extra."
    curl --noproxy '*' -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/status" || true
    echo ""
    echo "Instalacao concluida: Motor V5 ONLINE em http://127.0.0.1:${PORT}"
    exit 0
  fi
  if [ $(( $(date +%s) - INICIO )) -ge "$INSTALL_TIMEOUT" ]; then
    echo "ERRO: instalacao terminou, mas o Motor V5 nao respondeu em http://127.0.0.1:${PORT}/api/status"
    echo "nem apos a espera do start.sh + ${INSTALL_TIMEOUT}s de sondagem. Ele pode ainda estar subindo"
    echo "(autostart do slot) ou ter falhado. Confira: curl -s http://127.0.0.1:${PORT}/api/status"
    echo "e os logs em $DIR/motor_v5.log (ultimas linhas abaixo):"
    tail -n 30 "$DIR/motor_v5.log" || true
    exit 1
  fi
  sleep 2
done
