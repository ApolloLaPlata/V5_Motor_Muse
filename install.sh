#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== [1/5] Verificando Python 3 ==="
python3 --version

echo "=== [2/5] Criando ambiente virtual .venv ==="
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "=== [3/5] Instalando Chromium + dependencias de sistema (Playwright) ==="
.venv/bin/playwright install chromium
if command -v sudo >/dev/null 2>&1; then
  sudo .venv/bin/playwright install-deps chromium || true
else
  .venv/bin/playwright install-deps chromium || true
fi

echo "=== [4/5] Preparando .env ==="
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
fi

echo "=== [5/5] Iniciando Motor V5 Linux na porta 5055 ==="
bash "$DIR/start.sh"
