#!/usr/bin/env bash
# install.sh — instala o Motor V5 Linux do zero numa VM Linux (Muse).
# Depois de rodar, o servidor sobe sozinho no boot (systemd) e o navegador
# do slot 1 abre sozinho. Para outra conta: so clonar, preencher o .env
# com o proxy proprio dela e rodar este script.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== [1/6] Verificando Python 3 ==="
python3 --version

echo "=== [2/6] Criando ambiente virtual .venv ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "=== [3/6] Instalando Chromium + dependencias de sistema (Playwright) ==="
.venv/bin/playwright install chromium
if command -v sudo >/dev/null 2>&1; then
  sudo .venv/bin/playwright install-deps chromium || true
else
  .venv/bin/playwright install-deps chromium || true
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
if command -v systemctl >/dev/null 2>&1 && [ -w /etc/systemd/system ]; then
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
bash "$DIR/start.sh"
