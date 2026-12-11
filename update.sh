#!/usr/bin/env bash
# update.sh — atualiza o Motor V5 a partir do GitHub, se houver versão nova.
# É a base da atualização automática: quando a ferramenta liga/reinicia, ela
# mesma baixa a atualização antes de começar. Não depende de aviso no mural.
# Seguro: só faz fast-forward quando a árvore está limpa; nunca sobrescreve
# configuração local (.env, slots.json, profiles/) — esses estão no .gitignore.
# Best-effort: qualquer falha só registra e segue (não bloqueia a subida).
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
LOG="$DIR/update.log"
# Rotacao simples: update roda a cada subida e o log so crescia.
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 524288 ]; then
  mv -f "$LOG" "$LOG.1"
fi

log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }

# Sem o proxy de saída da VM, o git fetch morre com erro TLS
# (gnutls_handshake) quando o update roda fora de uma shell interativa
# (systemd/cron). Carrega o ambiente do sistema se o proxy não veio.
if [ -z "${https_proxy:-}" ] && [ -f /etc/environment ]; then
  set -a; . /etc/environment; set +a
fi

if ! command -v git >/dev/null 2>&1; then log "git ausente — pulando atualização."; exit 0; fi
if [ ! -d ".git" ]; then log "não é repo git — pulando atualização."; exit 0; fi
if ! git remote get-url origin >/dev/null 2>&1; then log "sem remote origin — pulando atualização."; exit 0; fi

BEFORE="$(git rev-parse HEAD 2>/dev/null || echo none)"
if ! git fetch origin -q 2>>"$LOG"; then log "fetch falhou (sem rede?) — seguindo com a versão atual."; exit 0; fi

BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
REMOTE="origin/$BRANCH"
if ! git rev-parse --verify "$REMOTE" >/dev/null 2>&1; then log "branch remota $REMOTE não encontrada — pulando."; exit 0; fi

# Já atualizado?
if git merge-base --is-ancestor "$REMOTE" HEAD 2>/dev/null; then
  log "já atualizado ($BEFORE)."
  exit 0
fi

# Remoto à frente. Só puxa se a árvore estiver limpa (não sobrescreve trabalho local).
if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
  log "há mudanças locais não commitadas — NÃO puxando para não sobrescrever. Faça commit/push manual."
  exit 0
fi
if ! git merge-base --is-ancestor HEAD "$REMOTE" 2>/dev/null; then
  log "histórico divergiu (não é fast-forward) — pulando. Resolver manualmente."
  exit 0
fi

REQ_BEFORE="$(git rev-parse HEAD:requirements.txt 2>/dev/null || echo none)"
if git pull --ff-only origin "$BRANCH" >>"$LOG" 2>&1; then
  AFTER="$(git rev-parse HEAD)"
  log "atualizado: $BEFORE -> $AFTER"
  REQ_AFTER="$(git rev-parse HEAD:requirements.txt 2>/dev/null || echo none)"
  if [ "$REQ_BEFORE" != "$REQ_AFTER" ] && [ -f ".venv/bin/pip" ]; then
    log "requirements.txt mudou — reinstalando dependências..."
    .venv/bin/pip install -r requirements.txt -q >>"$LOG" 2>&1 || log "pip install falhou — seguindo com a versão atual."
  fi
else
  log "git pull falhou — seguindo com a versão atual."
fi
exit 0
