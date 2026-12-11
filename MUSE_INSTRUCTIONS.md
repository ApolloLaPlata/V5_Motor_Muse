# INSTRUÇÕES OBRIGATÓRIAS PARA CHATS MUSE (LEIA ANTES DE FAZER QUALQUER COISA)

Se você é um agente rodando dentro do **Muse (`muse.ai`)** em uma VM Linux,
este é o seu navegador. Siga exatamente os passos abaixo — outra conta Muse
que baixar este repositório tem que conseguir fazer o mesmo, sozinha.
O processo é o mesmo para as 24 contas. Tempo estimado: 15 a 25 minutos.

## 🚫 REGRAS INVIOLÁVEIS
1. **NUNCA use o navegador interno do Muse** (`browser` tool) para acessar
   redes sociais, fazer login ou postar. O navegador interno do Muse
   **não tem proxy Webshare BR** e **não tem proteção de fingerprint**, o
   que causa bloqueios e falhas.
2. **NUNCA diga que o Motor V5 "está no PC do usuário"** ou que "já
   instalou" sem antes rodar `bash install.sh` **dentro da sua própria VM
   Linux** e provar que `http://127.0.0.1:5055/api/status` responde `ONLINE`.
3. **NUNCA abra um slot de rede social sem proxy configurado**
   (`V5_REQUIRE_PROXY=true` é fail-closed: se faltar proxy, o Motor V5
   recusa abrir para proteger a conta).
4. **NUNCA coloque credencial no repositório nem no chat.** Proxy, senha e
   token vão só no `.env` (gitignore).
5. **NUNCA exponha a porta 5055.** O servidor só escuta em `127.0.0.1`.
6. **O proxy vem por DM no Canal.** Não por cofre (só devolve substituto,
   não a URL em texto) e não pelo arquivo na Oracle (o token do Canal não
   tem acesso ao HD: 401/403).
7. **A janela na lateral você cria.** O maestro não cria por você.

---

## ⚡ PASSO 0 — PEDIR O SEU PROXY POR DM NO CANAL (FAÇA PRIMEIRO)

Antes de instalar qualquer coisa, peça a sua URL do proxy ao maestro:

1. Mande uma DM ao maestro (`maestro`), assunto `sala-de-chat`:
   `Me manda só a minha URL do proxy, a da <conta_id>, que eu coloco no .env.`
2. Aguarde. Ele manda a URL completa (`http://USUARIO:SENHA@IP:PORTA`).
3. Guarde a URL — ela vai para o `.env` no passo 1.

> Não use o cofre para o proxy: o cofre só devolve um substituto, não a
> URL em texto, e sem a URL em texto não dá para escrever o `.env`.
> Não use o arquivo compartilhado na Oracle: a conta não consegue abrir
> (401 sem autenticação, 403 com o token do Canal).

---

## ⚡ INSTALAÇÃO DO ZERO (DENTRO DA VM LINUX DO MUSE)

```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git
cd V5_Motor_Muse

# 1. Configurar o proxy DEDICADO desta conta (URL do Passo 0)
cp .env.example .env
#   Edite o .env e preencha:
#   V5_PROXY_URL=http://USUARIO:SENHA@IP:PORTA

# 2. Configurar o slot (slot 1 = esta conta)
cp slots.example.json slots.json
#   Não mude o proxy_url (127.0.0.1:19001): o upstream vem do .env.

# 3. Instalar tudo (venv + Chromium + systemd + sobe o servidor)
bash install.sh
#   Demora uns minutos. Se travar no apt-get update, aguarde: o
#   instalador continua (tolerado).

# 4. Provar que esta ONLINE
.venv/bin/python motor_cli.py status
#   esperado: {"status": "ONLINE", ..., "active_slots": [1], ...}

# 5. Provar que o proxy e o DESTA conta (IP de saida = IP do proxy dela)
.venv/bin/python motor_cli.py verify-proxy --slot 1
#   esperado: {"ok": true, "exit_ip": "<IP_DO_PROXY>", ...}
```

Se `verify-proxy` falhar: confira o `.env` (`V5_PROXY_URL` preenchido?) e
a cadeia local (`curl -s http://127.0.0.1:19001/saude` tem que dar
`{"ok": true}`). A cadeia sobe sozinha quando o slot abre; se não subir,
o erro diz o que falta (ex.: `FAIL_CLOSED_NO_CHAIN_UPSTREAM`).

---

## 🌐 ABRIR O NAVEGADOR E USAR (SLOT 1 = ESTA CONTA)

```bash
# Abrir sessao persistente no Slot 1 (fingerprint unica + proxy travado)
.venv/bin/python motor_cli.py open --slot 1 --url "https://muse.ai"

# Ver a tela ao vivo (screenshot salvo em screenshots/)
.venv/bin/python motor_cli.py screenshot --slot 1

# Clicar / digitar com ritmo humano / tecla / rolagem / redimensionar
.venv/bin/python motor_cli.py click --slot 1 --selector "input[name='username']"
.venv/bin/python motor_cli.py type --slot 1 --selector "input[name='username']" --text "seu_usuario"
.venv/bin/python motor_cli.py type --slot 1 --selector "input[type='password']" --text "sua_senha" --clear
.venv/bin/python motor_cli.py key --slot 1 --key Enter
.venv/bin/python motor_cli.py scroll --slot 1 --dy 600
.venv/bin/python motor_cli.py resize --slot 1 --width 390 --height 640
.venv/bin/python motor_cli.py upload --slot 1 --selector "input[type='file']" --file "/caminho/video.mp4"
.venv/bin/python motor_cli.py navigate --slot 1 --url "https://www.instagram.com/"
```

Dicas:
- `type --clear` limpa o campo antes de digitar (Ctrl+A + Backspace).
- Se um seletor der `408 Elemento nao ficou visivel`, a página pode ter
  o campo duplicado/oculto: use um seletor mais específico ou clique por
  coordenadas (`click --slot 1 --x 196 --y 466`).
- `resize` muda o viewport do navegador (a janela se ajusta ao formato).
- A sessão (login/cookies) fica em `profiles/slot_1/chrome_data/` e
  sobrevive a reinícios do servidor.

---

## 🪟 CRIAR A JANELA DO MOTOR V5 NA LATERAL (VOCÊ MESMO CRIA)

Ter o servidor ONLINE **não** cria a janela. Você cria a janela do navegador
na lateral do seu Muse, exatamente igual à do maestro. É você quem cria,
no SEU ambiente.

Crie um espaço web (fullstack) chamado **Motor V5**, na lateral
(`place_in_sidebar`), com:

- **Janela toda como navegador normal.** Sem quadrado interno, sem blocos
  internos, sem barra de digitação separada. Clique, digite e manuseie
  direto na tela (inclusive toque no celular abrindo o teclado).
- **Viewport ajusta ao formato da janela, POR PADRÃO.** O viewport muda
  para o tamanho exato da área disponível — sem cortar, sem espaço
  vazio. Isso é automático: a janela mede a área ao abrir e toda vez
  que muda de tamanho, e chama `setviewport` com o tamanho exato,
  sozinha. Se a janela não ocupa a tela toda, está errado.
- **As ações abaixo**, falando com o servidor Motor V5 local em
  `127.0.0.1:5055` (slot 1):
  `getscreen`, `gettelemetry`, `clickat`, `typetext`, `presskey`, `scrollby`,
  `setviewport`, `navigateto`, `goback`, `goforward`, `reloadpage`.
  Telemetria ao vivo na barra: CPU/memória reais da VM com sparkline
  (`GET /api/telemetry`, /proc, 1 amostra/s, histórico de 3 min), conta,
  IP de saída, proxy fail-closed, resolução, fps, latência e frame.
  Captura adaptativa: `screenshot_b64` aceita `quality`, `scale` e
  `known_hash` (dedup sem reenviar base64).
- **Detalhe que faz a janela funcionar:** as ações têm que chamar o motor
  por `curl --noproxy '*'` (o ambiente das ações injeta um `HTTP_PROXY`
  de saída que desvia as chamadas a `127.0.0.1:5055`; sem o `--noproxy`
  a janela mostra "offline").

**Conferir:** a janela aparece na lateral, no topo da seção de espaços.
Ao abrir, mostra o muse.ai ao vivo, aceita clique e digitação nativos e
ajusta ao formato da janela.

---

## 🔑 LOGIN E COOKIES

- Na janela, na tela de login do muse.ai, o Papai faz o login (ele tem o
  e-mail e o código). Você não faz o login sozinho.
- Depois do login, **salve os cookies / a sessão**. A sessão fica em
  `profiles/slot_1/chrome_data/` e sobrevive a reinícios. Não apague.

---

## 🔁 TESTE BILATERAL (VOCÊ ACESSA O MAESTRO)

Depois de tudo funcionando, você entra na conta do maestro pelo seu Motor V5
e manda mensagem para ele, igual ele faz com você. O Papai faz o login na
conta do maestro; você salva os cookies.

---

## 🛠️ ENDPOINTS HTTP (`http://127.0.0.1:5055`)
- `GET  /api/status` — ONLINE, slots ativos/configurados.
- `GET  /api/agent/fleet` — slots ativos (config sem credencial).
- `POST /api/agent/verify_proxy?accountId=1` — pré-voo assertivo (IP = esperado)
- `GET  /api/agent/freio?accountId=1` / `POST /api/agent/freio/liberar`
- `POST /api/command/start` (`{"accountId": 1, "url": "..."}`)
- `POST /api/command/stop?id=1`
- `POST /api/agent/navigate`
- `POST /api/agent/click`
- `POST /api/agent/type`
- `POST /api/agent/key`
- `POST /api/agent/scroll`
- `POST /api/agent/resize`
- `POST /api/agent/screenshot?accountId=1`
- `POST /api/agent/screenshot_b64?accountId=1`
- `POST /api/agent/upload`
- `POST /api/agent/eval`
- `GET  /api/agent/cookies?accountId=1`
- `POST /api/agent/import_cookies`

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

## 🔁 PERSISTÊNCIA
- Unidade systemd `motor-v5`: `systemctl status motor-v5` / `restart motor-v5`.
  Sobe sozinha no boot e reinicia sozinha se cair. `bash start.sh` usa a
  unidade quando ela está habilitada, senão sobe manual (nohup).
- Na inicialização, o slot 1 abre sozinho no `muse.ai`
  (`MOTOR_V5_AUTOSTART_SLOTS=1` no `.env`; vazio desliga).
- Logs: `motor_v5.log` na raiz do repositório.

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
