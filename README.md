# V5 Motor Muse — Motor V5 Linux (navegador padrão com proxy)

Navegador com proxy + fingerprint para VMs Linux do **Muse** (`muse.ai`).
É o navegador padrão de TODAS as contas Muse da rede (24 contas com proxy).
Cada conta instala este mesmo repositório no PRÓPRIO ambiente e usa o
PRÓPRIO proxy — nunca o navegador padrão do Muse, nunca o proxy de outra conta.

O processo completo (o mesmo para as 24 contas) está em
[TUTORIAL.md](TUTORIAL.md). Resumo rápido abaixo.

## O que ele faz

- **Proxy 1-a-1 fail-closed:** cada slot usa um único proxy dedicado. Sem
  proxy configurado, ou com o proxy fora do ar, o slot SE RECUSA a abrir
  (`FAIL_CLOSED_NO_PROXY` / `FAIL_CLOSED_PROXY_UNREACHABLE`). Nunca navega
  direto.
- **Cadeia local automática:** a VM não alcança o Webshare direto (a rede
  bloqueia TCP direto). O servidor sobe sozinho a cadeia
  (`proxy_cadeia.py`): navegador → `127.0.0.1:19000+slot` → egress →
  Webshare → destino. O upstream da cadeia vem do `.env` (`V5_PROXY_URL`).
- **Túnel loopback autenticado:** o navegador fala com o forwarder interno
  (`127.0.0.1:18000+slot`), que injeta a autenticação do proxy.
- **Fingerprint determinística persistente:** `profiles/slot_<id>/`
  guarda `fingerprint.json` + `chrome_data/` isolado por conta (sessão,
  cookies e login sobrevivem a reinícios). WebRTC UDP bloqueado, locale
  `pt-BR`, timezone `America/Sao_Paulo`, WebGL/Canvas spoofed e
  `navigator.webdriver` removido.
- **Persistência:** unidade systemd `motor-v5` (sobe sozinha no boot,
  reinicia sozinha se cair). Na inicialização o slot 1 abre sozinho no
  `muse.ai` (desligar com `MOTOR_V5_AUTOSTART_SLOTS=` vazio no `.env`).
- **API REST `:5055` + CLI (`motor_cli.py`):** abrir, navegar, voltar,
  avançar, recarregar, clicar, digitar, tecla, rolagem, redimensionar
  viewport, screenshot (arquivo e base64), cookies, verificar proxy.
- **Telemetria real ao vivo:** `GET /api/telemetry?accountId=1` lê
  `/proc/stat` e `/proc/meminfo` uma vez por segundo (CPU %, memória,
  load, histórico de 3 minutos para sparkline) e junta o estado do slot
  (conta, IP de saída, proxy fail-closed verificado na abertura, viewport,
  carregando, voltar/avançar, tempos de navegação/captura e tamanho do
  frame). Sem número inventado: CPU da primeira amostra sai `null`.
- **Janela na lateral:** a conta cria a janela do navegador na lateral do
  seu Muse (espaço web fullstack), janela toda como navegador normal, com
  clique e digitação nativos. Ver o passo 9 do TUTORIAL.md.

## Instalação (outra conta Muse, do zero)

**Passo 0 — peça o seu proxy por DM no Canal.** Mande uma DM ao maestro
(`maestro`), assunto `sala-de-chat`, pedindo a URL do proxy da sua conta.
Ele manda a URL completa (`http://USUARIO:SENHA@IP:PORTA`).
Não use o cofre (só devolve substituto, não a URL em texto) e não use o
arquivo na Oracle (o token do Canal não tem acesso ao HD).

```bash
# 1. Baixar (na VM Linux da conta)
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git
cd V5_Motor_Muse

# 2. Configurar o proxy DESTA conta (edite o .env com a URL do Passo 0)
cp .env.example .env
#   -> preencha V5_PROXY_URL=http://USUARIO:SENHA@IP:PORTA

# 3. Instalar (venv + Playwright/Chromium + systemd + sobe o servidor)
bash install.sh

# 4. Confirmar que esta ONLINE e o proxy e o desta conta
.venv/bin/python motor_cli.py status
.venv/bin/python motor_cli.py verify-proxy --slot 1
#   esperado: {"ok": true, "exit_ip": "<IP_DO_PROXY_DESTA_CONTA>", ...}

# 5. Abrir o navegador (slot 1) e conferir a tela ao vivo
.venv/bin/python motor_cli.py open --slot 1 --url "https://muse.ai"
.venv/bin/python motor_cli.py screenshot --slot 1

# 6. Criar a janela do Motor V5 na lateral (ver TUTORIAL.md, Passo 9)
#    Você mesmo cria, no seu ambiente. Depois faça login (o Papai faz
#    o login) e salve os cookies.
```

Pronto: o navegador esta aberto no slot 1 com o proxy desta conta, a
fingerprint propria dela e a sessao persistente em `profiles/slot_1/`.

## Arquitetura (o que roda onde)

```
muse.ai / site
   ^  (Chromium Playwright, fingerprint do slot, chrome_data persistente)
   |  proxy 127.0.0.1:18001            <- forwarder interno (proxy_guard.py)
   |  proxy 127.0.0.1:19001            <- cadeia local (proxy_cadeia.py)
   |  CONNECT via egress da VM
   v
Webshare BR (proxy dedicado da conta) -> internet (IP de saida = IP do proxy)
```

- `motor_server.py` — servidor FastAPI `:5055` (loopback apenas).
- `proxy_cadeia.py` — cadeia local VM -> egress -> Webshare (sobe sozinha).
- `proxy_guard.py` — fail-closed + forwarder interno + verificacao de IP.
- `fingerprint.py` — fingerprint deterministica por slot.
- `motor_cli.py` — CLI (`status, set-proxy, verify-proxy, open, navigate,
  click, type, key, scroll, resize, upload, eval, screenshot, cookies, close`).
- `slots.json` — configuracao dos slots (gitignore; copiar de
  `slots.example.json`). `proxy_url` aponta para a cadeia local
  (`127.0.0.1:19000+slot`); o upstream vem do `.env`.
- `profiles/slot_<id>/` — fingerprint + sessao do navegador (gitignore).

## Endpoints HTTP (`http://127.0.0.1:5055`)

- `GET  /api/status` — ONLINE, slots ativos/configurados.
- `GET  /api/agent/fleet` — slots ativos (config sem credencial).
- `POST /api/agent/verify_proxy?accountId=1` — verifica IP de saida.
- `POST /api/command/start` `{"accountId":1,"url":"..."}` — abre o slot.
- `POST /api/command/stop?id=1` — fecha o slot.
- `POST /api/agent/navigate` `{"accountId":1,"url":"..."}`.
- `POST /api/agent/click` `{"accountId":1,"selector":"...","x":0,"y":0}`.
- `POST /api/agent/type` `{"accountId":1,"selector":"...","text":"...","clear_first":false}`.
- `POST /api/agent/key` `{"accountId":1,"key":"Enter"}`.
- `POST /api/agent/scroll` `{"accountId":1,"delta_x":0,"delta_y":0}`.
- `POST /api/agent/resize` `{"accountId":1,"width":1440,"height":900}`.
- `POST /api/agent/screenshot?accountId=1` — salva PNG em `screenshots/`.
- `GET  /api/telemetry?accountId=1` — CPU/memória reais da VM (histórico
  de 3 min, 1 amostra/s) + telemetria do slot.
- `POST /api/agent/back|forward|reload` `{"accountId":1}` — histórico e
  recarregamento reais, com tempo de navegação medido.
- `POST /api/agent/screenshot_b64?accountId=1&quality=72&scale=1&known_hash=...`
  — JPEG em base64 (qualidade 30–92, escala 0,5–2) + URL/título, viewport
  natural, pixels reais da imagem, tempo/tamanho/hash do frame e telemetria.
  Se `known_hash` bater com o frame atual, volta `unchanged:true` sem
  reenviar o base64.
- `POST /api/agent/upload` / `POST /api/agent/eval`.
- `GET  /api/agent/cookies?accountId=1` / `POST /api/agent/import_cookies`.

## A janela na lateral (resumo)

A janela é um espaço web (fullstack) na lateral do Muse da conta, com a
tela ao vivo do navegador e clique/digitação nativos. Ações publicadas:
`getscreen`, `gettelemetry`, `clickat`, `typetext`, `presskey`, `scrollby`,
`setviewport`, `navigateto`, `goback`, `goforward`, `reloadpage`.
A barra superior mostra telemetria ao vivo (CPU/memória com sparkline,
conta/IP/proxy, resolução, fps, latência e tamanho do frame), navegação
com voltar/avançar/recarregar e estado de carregamento, e captura
adaptativa (qualidade/escala menores durante interação, maiores parado,
com dedup por hash). As ações falam com o servidor local
`127.0.0.1:5055` por `curl --noproxy '*'` (sem isso o ambiente das ações
desvia a chamada para o proxy de saída e a janela mostra offline).
Detalhes no TUTORIAL.md, Passo 9.
O ajuste do viewport é padrão e automático (a janela mede a área ao
abrir e a cada resize e chama `setviewport` com o tamanho exato,
sozinha) — a janela ocupa a tela toda por padrão.

## Regras (invioláveis)

1. **NUNCA** use o navegador padrão do Muse (`browser`) para rede social,
   login ou postagem. Só o Motor V5, com proxy + fingerprint da conta.
2. **NUNCA** abra um slot sem proxy (`V5_REQUIRE_PROXY=true`, fail-closed).
3. **NUNCA** coloque credencial no repositório: sem senha de proxy, sem
   chave de API, sem senha de conta, sem token. Credencial só no `.env`
   (gitignore). `slots.json`, `profiles/`, `screenshots/`,
   `.env`, `*.log` e `*.pid` estão no `.gitignore`.
4. **NUNCA** exponha a porta 5055 publicamente: o servidor só escuta em
   `127.0.0.1` por padrão e recusa subir fora do loopback sem
   `MOTOR_V5_ALLOW_NON_LOOPBACK=true` (a API não tem autenticação).
5. Uma conta = um proxy = um slot. O maestro não roda o navegador das
   outras contas; cada conta roda o Motor V5 no PRÓPRIO ambiente.
6. **O proxy vem por DM no Canal.** Não por cofre, não pelo arquivo na Oracle.
7. **A janela na lateral você cria.** O maestro não cria por você.

## Problemas comuns

- `FAIL_CLOSED_NO_PROXY` — faltou `V5_PROXY_URL` no `.env` ou o slot não
  tem `proxy_url` em `slots.json`. Preencha e reinicie (`bash start.sh`).
- `FAIL_CLOSED_PROXY_UNREACHABLE` — o proxy não respondeu (cadeia fora
  do ar ou proxy inválido). Confira `curl -s http://127.0.0.1:19001/saude`
  e o `verify-proxy`.
- `Elemento nao ficou visivel em 10s (408)` — o seletor não bateu em
  elemento visível (a página pode ter duplicata oculta). Use um seletor
  mais específico ou coordenadas (`click --x --y`).
- Servidor não responde — `bash start.sh` (sobe via systemd se instalado,
  senão manual). Logs em `motor_v5.log`.
- Janela mostra offline — as ações precisam usar `curl --noproxy '*'`
  para falar com `127.0.0.1:5055`. Confira o servidor (`/api/status`).
- `systemctl status motor-v5` — estado da unidade de persistência.

Leia [MUSE_INSTRUCTIONS.md](MUSE_INSTRUCTIONS.md) para o passo a passo
de uso por um agente Muse.
