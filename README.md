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
- **Fingerprint nativo coerente (padrão v1.4.0):** `profiles/slot_<id>/`
  guarda `fingerprint.json` + `chrome_data/` isolado por conta (sessão,
  cookies e login sobrevivem a reinícios). UA nativo do Chrome, sem spoof
  de platform/WebGL/canvas; locale `pt-BR`, timezone do proxy via CDP,
  WebRTC/QUIC/DNS prefetch sem vazamento. `game_spoof` só explícito.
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
- `fingerprint.py` — fingerprint por slot (nativo coerente; game_spoof opt-in).
- `regras_proxy.py` — anti-rotação, freio 403/429/checkpoint, quarentena, jitter.
- `quarentena_proxies.json` — proxies queimados (nunca em social).
- `test_regras_proxy.py` — testes sem rede das regras (unittest).
- `test_motor_cli_set_proxy.py` — trava anti-rotação do `set-proxy` (CLI isolado).
- `test_start_espera.sh` — espera de subida com polling/timeout honesto.
- `motor_cli.py` — CLI (`status, set-proxy, verify-proxy, open, navigate,
  click, type, key, scroll, resize, upload, eval, screenshot, cookies, close`).
- `slots.json` — configuracao dos slots (gitignore; copiar de
  `slots.example.json`). `proxy_url` aponta para a cadeia local
  (`127.0.0.1:19000+slot`); o upstream vem do `.env`.
- `profiles/slot_<id>/` — fingerprint + sessao do navegador (gitignore).

## Endpoints HTTP (`http://127.0.0.1:5055`)

- `GET  /api/status` — ONLINE, slots ativos/configurados.
- `GET  /api/agent/fleet` — slots ativos (config sem credencial).
- `POST /api/agent/verify_proxy?accountId=1` — pré-voo assertivo de IP.
- `GET  /api/agent/freio?accountId=1` — estado do freio do slot.
- `POST /api/agent/freio/liberar` `{"accountId":1,"motivo":"..."}` — liberação manual.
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

## Regras de proxy v1.4.0 (grau do PC do Apollo)

Desenho: **1 conta = 1 proxy fixo = 1 fingerprint = 1 perfil persistente**,
fail-closed, timezone casando com a cidade do proxy. Implementado em
`regras_proxy.py` + `proxy_guard.py` + `fingerprint.py` (testes:
`.venv/bin/python -m unittest test_regras_proxy`).

- **Pré-voo assertivo:** antes de abrir, o Motor mede o IP de saída pelo
  proxy e exige igualdade com o IP esperado real (`expected_ip` do slot ou
  `contas[].ip_saida` do MAPA-CONTAS, path em `V5_MAPA_CONTAS`). Divergiu:
  `FAIL_CLOSED_EXIT_IP_MISMATCH` e não abre. Sem proxy/proxy morto:
  fail-closed, nunca navega direto (kill-switch).
- **Geo multi-fonte fail-closed (2026-12-12):** o IP de saída medido pelo
  proxy é geolocalizado em 4 fontes (ip-api.com, ipwho.is, ipinfo.io,
  db-ip.com). Divergência de país/fuso entre fontes — ou menos de 2 fontes
  respondendo — é `FAIL_CLOSED_GEO_INCOERENTE` e o slot não abre/loga
  (fonte única dizia São Paulo e o Google localizou Hale Center, TX, EUA).
  Coerente: timezone/locale derivados do consenso das fontes. Desligar só
  explícito: `MOTOR_V5_GEO_CHECK=off` (setup/diagnóstico, não produção).
- **Fechamento manual é definitivo no processo:** slot fechado via stop
  não reabre por navigate/import (`SLOT_FECHADO_MANUALMENTE`); só start
  explícito ou autostart de boot reabre. Start devolve `started_now` /
  `already_running` explícitos.
- **Anti-rotação (inviolável):** conta existente não muda de rede. Proxy
  com erro/morto = conta para e ticket humano; nunca rotaciona para outro
  proxy, nunca troca de IP para contornar bloqueio/captcha. Override com
  host:porta diferente do configurado é recusado (`ANTI_ROTACAO_PROXY`);
  `MOTOR_V5_PERMITIR_TROCA_PROXY=1` é só para setup de conta nova.
  Proxy reserva só nasce com conta nova. A mesma trava vale no CLI:
  `motor_cli.py set-proxy` em slot já configurado com host:porta diferente
  é erro (`ANTI_ROTACAO_PROXY`, exit 2, nada alterado); liberação só
  explícita com `--forcar-troca --motivo "..."` + confirmação digitada
  `TROCAR-<slot>`, registrada em `trocas_proxy.log` (host:porta apenas,
  sem credencial). Proxy de outro slot ou em quarentena é recusado sempre,
  nem forçando. Mesmo host:porta (credencial atualizada) é permitido.
- **Freio em bloqueio:** HTTP 403, checkpoint ou captcha congelam o slot
  até liberação manual; HTTP 429 = backoff de horas (padrão 4h,
  `MOTOR_V5_FREIO_429_HORAS`). Estado persistido em
  `profiles/slot_<id>/freio.json`, exposto na telemetria (`freio`).
  Navegar com freio ativo: erro `FREIO_ATIVO` (about:blank é liberado).
  Consultar: `GET /api/agent/freio?accountId=1`. Liberar (decisão humana,
  depois de resolver na janela com o proxy da conta):
  `POST /api/agent/freio/liberar` `{"accountId":1,"motivo":"..."}`.
  Nunca relogar nem rotacionar em resposta a bloqueio.
- **Quarentena:** proxy ligado a conta banida/restringida está queimado
  para sempre, inclusive social (`quarentena_proxies.json`; os 4 proxies
  do notebook do farm estão registrados com `ip_porta: null` até os IPs
  serem identificados). Pool social é exclusivo. Proxy/IP esperado em
  quarentena: `FAIL_CLOSED_PROXY_QUARENTENA`.
- **Fingerprint nativo coerente (padrão):** `identity_mode` do slot,
  padrão `native_coherent` — UA nativo do Chrome real, sem UA de lista,
  sem spoof de platform/WebGL/canvas/hardware, script injetado vazio;
  locale pt-BR e timezone do proxy via CDP; WebRTC sem vazamento, QUIC e
  DNS prefetch desligados. `game_spoof` (spoof determinístico do farm) é
  opção desligada: só com `"identity_mode": "game_spoof"` explícito no
  slot, nunca em canal social sem decisão explícita. Fingerprint antigo
  com spoof é migrado para nativo preservando viewport/timezone/locale.
- **Anti-sincronia de postagem:** `jitter_postagem(conta_id, dia_iso)`
  dá offset determinístico por conta+dia e
  `horarios_dessincronizados(conta_ids, base_minutos, janela_min)`
  garante minutos distintos entre canais. Nunca vários canais no mesmo
  minuto nem horário cravado igual todo dia.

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
8. **Anti-rotação + freio:** proxy morto/bloqueio = conta para; nunca
   trocar de IP, nunca relogar em 403/429/checkpoint (ver seção v1.4.0).

## Problemas comuns

- `FAIL_CLOSED_NO_PROXY` — faltou `V5_PROXY_URL` no `.env` ou o slot não
  tem `proxy_url` em `slots.json`. Preencha e reinicie (`bash start.sh`).
- `FAIL_CLOSED_EXIT_IP_MISMATCH` — IP de saída medido ≠ esperado (mapa).
  Proxy trocado/remanejado: não contorne, avise o maestro.
- `FREIO_ATIVO` — slot freado por 403/429/checkpoint/captcha. Humano
  resolve e libera via `POST /api/agent/freio/liberar`.
- `FAIL_CLOSED_PROXY_UNREACHABLE` — o proxy não respondeu (cadeia fora
  do ar ou proxy inválido). Confira `curl -s http://127.0.0.1:19001/saude`
  e o `verify-proxy`.
- `Elemento nao ficou visivel em 10s (408)` — o seletor não bateu em
  elemento visível (a página pode ter duplicata oculta). Use um seletor
  mais específico ou coordenadas (`click --x --y`).
- Servidor não responde — `bash start.sh` (sobe via systemd se instalado,
  senão manual). Logs em `motor_v5.log`. A subida pode demorar: o autostart
  do slot roda no startup e o `/api/status` só responde depois dele, então
  `start.sh`/`install.sh` esperam com polling (`MOTOR_V5_START_TIMEOUT` /
  `MOTOR_V5_INSTALL_TIMEOUT`, padrão 180s cada) e só declaram falha com o
  tempo esperado dito na mensagem. Reinstalação/teste sem mexer em deps nem
  systemd: `MOTOR_V5_SKIP_DEPS=1 MOTOR_V5_SKIP_SYSTEMD=1 bash install.sh`.
- Janela mostra offline — as ações precisam usar `curl --noproxy '*'`
  para falar com `127.0.0.1:5055`. Confira o servidor (`/api/status`).
- `systemctl status motor-v5` — estado da unidade de persistência.

Leia [MUSE_INSTRUCTIONS.md](MUSE_INSTRUCTIONS.md) para o passo a passo
de uso por um agente Muse.

## Auditoria 2026-12-11 (bugs corrigidos, provados ao vivo)

- **Chrome headed sem DISPLAY** (start manual): sobe sob `xvfb-run` no
  `start.sh` e o servidor tem fallback de Xvfb próprio. Antes: slot não
  abria e só falhava ~60s depois com erro opaco do selenium.
- **Env exportado vence o `.env`** (todas `MOTOR_V5_*`/`V5_*`);
  `MOTOR_V5_AUTOSTART_SLOTS=` vazio desliga o autostart de verdade.
  `start.sh` com motor já online não reinicia (`MOTOR_V5_RESTART=1` força).
  Desligar: `bash stop.sh` (fecha slots, para o servidor, libera a porta).
- **Viewport 0×0** na telemetria após navegar: corrigido (innerWidth real
  vence o `viewport_size` zerado do CDP). Resize celular em página sem
  meta viewport não cai mais no layout 980px; divergência de tamanho vai
  explícita (`viewport_ok`/`aviso`).
- **Lease de viewport**: `resize` com `client_id` segura o tamanho por
  15s; outro `client_id` pedindo tamanho diferente recebe `409
  VIEWPORT_EM_USO`. Sem `client_id`, comportamento legado. Operações de
  página são serializadas por slot (dois clientes não intercalam).
- **Slot zumbi** (Chrome morto): telemetria marca `running:false,
  dead:true, stale:true`, `/api/status` separa `dead_slots`, e
  `start`/`navigate` reabrem sozinhos. Desligar o servidor fecha
  slots e cadeia local (sem órfãos).
- **Freio**: voltar/avançar/recarregar também são recusados com freio
  ativo (`409 FREIO_ATIVO`); só `about:blank` estaciona.
- **Pré-voo frio**: `verify_proxy` sobe a cadeia local igual ao `open`.
  Sem IP esperado real, a resposta diz `assertivo:false` (não finge
  conferência). Slot ≠ 1 não herda mais o proxy do slot 1.
- **Erros sempre JSON curto** (sem stacktrace nem credencial): freio e
  slot morto = 409, erro de página = 502. Telemetria traz
  `sample_age_sec`/`stale`; FPS de captura velho volta `null`.
- Testes: `.venv/bin/python -m unittest test_auditoria_motor
  test_regras_proxy test_motor_cli_set_proxy` (39 testes).

## Auditoria 2026-12-11 — 2ª rodada (backend/servidor/CLI, fixture local)

- **Lease de viewport (contrato p/ a janela/space):** `POST
  /api/agent/resize {accountId, width, height, client_id}` — a janela
  manda um `client_id` estável por janela (ex.: `"janela"` ou UUID da
  aba; o CLI usa `"agente"`). Quem redimensiona segura o lease por 15s
  (renova a cada resize próprio; a janela deve renovar ao arrastar e a
  cada ~10s enquanto visível). Outro `client_id` com tamanho diferente
  recebe `409 {detail:{code:"VIEWPORT_EM_USO", viewport, viewport_owner,
  viewport_lease_until, retry_after_sec, viewport_generation}}` — esperar
  `retry_after_sec` ou aceitar o tamanho atual. Mesmo tamanho por outro
  cliente não rouba o lease (`lease_held_by_other:true`). Sem `client_id`
  (legado) aplica e limpa o dono. Telemetria expõe `viewport_owner`
  (só com lease vivo), `viewport_lease_until`,
  `viewport_lease_remaining_sec`, `viewport_generation` (sobe só quando
  tamanho/dono mudam; frame traz a geração p/ descartar frame velho).
- **Voltar/avançar autoritativos:** `can_go_back/can_go_forward` vêm do
  `Page.getNavigationHistory` do Chrome (URL repetida, SPA pushState e
  hash corretos), na telemetria e na resposta de navigate/back/forward/
  reload (+ `nav_index/nav_total`). Goto na mesma URL é reload (sem
  entrada nova). Slot recém-aberto tem a new-tab como entrada anterior.
- **Freio em sub-recurso sem falso positivo destrutivo:** iframe
  mesmo-host 403/429/checkpoint e XHR/fetch mesmo-host 429 repetido
  (2+/60s) freiam; img/script/cross-host/XHR 403 isolado só geram
  `sinal_subrecurso` na telemetria. Detalhe do freio sem query string.
- **Captura honesta:** lock próprio (frame não espera navigate), teto de
  5s + retry degradado + `503 CAPTURA_INDISPONIVEL`; RAM <500MB livres
  capa q55/escala 0,75 (<300MB: q40/0,5) com `degraded/degrade_reason/
  requested_quality/requested_scale` na resposta. Screenshot em arquivo:
  nome único em ms + poda (100 mais novos, máx. 7 dias).
- **Teclado/foco:** `type` sem foco editável = `409 SEM_FOCO_EDITAVEL`
  (com `foco:{tag,editable}`; `force:true` p/ canvas/terminal), delay
  humano com teto total ~15s, máx. 20k chars. `key` aceita minúsculas e
  aliases (`backspace`, `ctrl+a`, `esc`); tecla inválida = 400.
- **Concorrência/timeouts:** serialização por slot de verdade (o lock
  lia o slot errado via kwargs e tudo caía no slot 1); fila com teto
  (`503 SLOT_OCUPADO`); `eval` serializado com `timeout_sec` (padrão
  30, teto 120, `504 EVAL_TIMEOUT`); click/key com teto em página
  travada; telemetria com refresh de 1,5s (`refresh_stale`,
  `frame_age_sec`, `navigation_age_sec`, morto sem voltar/loading e
  uptime congelado).
- **Ciclos/órfãos:** fechar slot fecha forwarder (porta 18000+slot) e
  cadeia local; cleanup mata a árvore do Chrome do slot se sobrar
  (stop em página travada deixava órfãos). 10 ciclos abrir/fechar sem
  vazamento de processo/porta/perfil. `navigate` reabre slot morto no
  mesmo modo da abertura; start com modo/proxy diferente em slot aberto
  = erro explícito, nunca rotação silenciosa.
- **Segurança:** access log do uvicorn desligado e `verify_proxy` por
  corpo JSON (credencial na query ia parar no log — provado com fake);
  erro sem `Call log:` do Playwright e com token de query mascarado.
  Start sem `.env` descobre o Chromium do Playwright (antes: erro opaco
  `Binary Location Must be a String`).
- Testes: `.venv/bin/python -m unittest test_auditoria_motor
  test_auditoria2_motor test_regras_proxy test_motor_cli_set_proxy`
  (52 testes).
