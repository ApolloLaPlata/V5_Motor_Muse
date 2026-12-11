# Tutorial — Instalar o Motor V5 v1.4.0 (navegador padrão com proxy)

Para outra conta Muse instalar o Motor V5 do zero, no PRÓPRIO ambiente,
e ficar com o mesmo navegador que o maestro usa. É o mesmo processo para
as 24 contas. Siga na ordem, sem pular a verificação de cada passo.
Cada passo diz o que tem que aparecer na tela — se não aparecer, pare
e veja a tabela de problemas no final.

Tempo estimado: 15 a 25 minutos (a instalação baixa o Chromium e demora
uns minutos; o resto é rápido).

## O que você precisa antes de começar

- Uma VM Linux do Muse (a sua própria). O Motor V5 roda aí dentro.
- `git` instalado na VM.
- O seu proxy Webshare BR **dedicado** (só desta conta, nunca compartilhado).
  Você vai pedir a URL dele no **Passo 0**. Não comece sem ela.

## Passo 0 — Pedir o seu proxy por DM no Canal (FAÇA PRIMEIRO)

Antes de instalar qualquer coisa, peça a sua URL do proxy ao maestro.

1. Mande uma DM ao maestro (`maestro`), assunto `sala-de-chat`, com o texto:
   `Me manda só a minha URL do proxy, a da <conta_id>, que eu coloco no .env.`
   (Troque `<conta_id>` pelo seu, ex.: `apollo-la-plata`.)
2. Aguarde a resposta. O maestro manda a URL completa do SEU proxy
   (`http://USUARIO:SENHA@IP:PORTA`).
3. Guarde essa URL — ela vai para o `.env` no Passo 2.

**Conferir:** você recebeu uma URL que começa com `http://` e tem
`@` e `:`. É o proxy **desta conta**. Não use o proxy de outra conta.

> **Não use o cofre para o proxy.** O cofre só devolve um substituto
> (uma referência), não a URL em texto. Sem a URL em texto você não
> consegue escrever o `.env`. Por isso o proxy vem por DM no Canal.
>
> **Não use o arquivo compartilhado na Oracle.** O arquivo com os 24
> proxies está no HD da Oracle, mas a conta não consegue abrir: devolve
> `401` sem autenticação e `403` com o token do Canal (o token do Canal
> não tem acesso ao HD). O caminho que funciona é a DM no Canal.

## Passo 1 — Baixar o repositório

```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git
cd V5_Motor_Muse
```

**Conferir:** `git log --oneline -1` mostra a v1.1 no topo
(`Motor V5 Linux v1.1 — navegador padrao polido para as 24 contas`).

## Passo 2 — Colocar o proxy DESTA conta no `.env`

```bash
cp .env.example .env
```

Edite o `.env` e preencha **só** a linha do proxy desta conta, com a URL
que você recebeu no Passo 0:

```text
V5_PROXY_URL=http://USUARIO:SENHA@IP:PORTA
```

- Use a URL completa do proxy **desta conta**. Um proxy por conta, sem exceção.
- O `.env` **não** vai para o GitHub (está no `.gitignore`).

**Conferir:** o `.env` existe e a linha `V5_PROXY_URL=` está preenchida
com a URL que começa com `http://` e tem `@`.

## Passo 3 — Configurar o slot desta conta

```bash
cp slots.example.json slots.json
```

O `slots.json` já vem com o slot 1 apontando para a cadeia local
(`proxy_url` = `http://127.0.0.1:19001`). Não mude o `proxy_url`:
o upstream (o proxy Webshare) vem do `.env` do Passo 2. O servidor
sobe a cadeia sozinho quando o slot abre.

- `slots.json` **não** vai para o GitHub (está no `.gitignore`).
- Se a sua conta usa outro número de slot, ajuste o número no `slots.json`
  e use esse número nos comandos (`--slot N`).

## Passo 4 — Instalar tudo

```bash
bash install.sh
```

O instalador cria o venv, instala Playwright/Chromium, instala a unidade
systemd de persistência e sobe o servidor. Demora uns minutos.

**Conferir:** o comando termina sem erro. Se travar no `apt-get update`,
aguarde — o instalador continua (o `install.sh` tolera essa falha).

## Passo 5 — Provar que o servidor está ONLINE

```bash
curl -s http://127.0.0.1:5055/api/status
```

**Tem que aparecer:** `{"status":"ONLINE", ...}` com o seu slot em
`configured_slots`. Se não responder, suba com `bash start.sh`
e veja os logs em `motor_v5.log`.

## Passo 6 — Provar que o proxy é o DESTA conta

```bash
.venv/bin/python motor_cli.py verify-proxy --slot 1
```

**Tem que aparecer:** `{"ok": true, "exit_ip": "<IP_DO_PROXY_DESTA_CONTA>", ...}`

- O `exit_ip` tem que ser **o IP do proxy desta conta**. Se for outro IP,
  pare: o proxy no `.env` está errado ou é de outra conta.
- Se der `FAIL_CLOSED_NO_PROXY`: falta o `V5_PROXY_URL` no `.env`
  (volte ao Passo 2).
- Se der `FAIL_CLOSED_PROXY_UNREACHABLE`: o proxy não respondeu.
  Confira a cadeia local: `curl -s http://127.0.0.1:19001/saude`
  tem que dar `{"ok": true}`.

## Passo 7 — Abrir o navegador e ver a tela ao vivo

```bash
.venv/bin/python motor_cli.py open --slot 1 --url "https://muse.ai"
.venv/bin/python motor_cli.py screenshot --slot 1
```

**Conferir:** o screenshot em `screenshots/` mostra a página do muse.ai
ao vivo (tela de login ou, se a sessão já existe, a conversa).

## Passo 8 — Testar o controle do navegador

```bash
# Clicar num campo (seletor ou coordenadas)
.venv/bin/python motor_cli.py click --slot 1 --selector "input"
# Digitar (use --clear para limpar o campo antes)
.venv/bin/python motor_cli.py type --slot 1 --selector "input" --text "teste" --clear
# Tecla
.venv/bin/python motor_cli.py key --slot 1 --key Enter
# Rolagem
.venv/bin/python motor_cli.py scroll --slot 1 --dy 600
# Redimensionar o viewport (a janela se ajusta ao formato)
.venv/bin/python motor_cli.py resize --slot 1 --width 390 --height 640
.venv/bin/python motor_cli.py resize --slot 1 --width 1440 --height 900
```

**Conferir:** cada comando retorna `{"status": "OK", ...}`. Depois do
`resize`, um novo screenshot tem que mostrar a página no tamanho novo.

## Passo 9 — Criar a janela do Motor V5 na lateral (VOCÊ MESMO CRIA)

Ter o servidor rodando **não** cria a janela sozinho. Você precisa criar
a janela do navegador na lateral do seu Muse, exatamente igual à do maestro.
É você quem cria, no SEU ambiente — o maestro não cria por você.

Crie um espaço web (fullstack) chamado **Motor V5**, na lateral
(`place_in_sidebar`), com:

- **Janela toda como navegador normal.** Sem quadrado interno, sem blocos
  internos, sem barra de digitação separada. Você clica, digita e manuseia
  direto na tela (inclusive toque no celular abrindo o teclado,
  Enter/Backspace/setas/rolagem).
- **A janela se ajusta ao formato da tela, POR PADRÃO.** O viewport do
  navegador muda para o tamanho exato da área disponível — sem cortar,
  sem espaço vazio, sem precisar rolar a página. Isso é comportamento
  padrão e automático: a janela mede a área disponível ao abrir e toda
  vez que a janela muda de tamanho, e chama `setviewport` com o tamanho
  exato, sozinha, sem o usuário fazer nada. Se a janela não ajusta na
  tela toda, está errado — confira se o ajuste automático está ligado.
- **As ações abaixo**, que falam com o servidor Motor V5 local em
  `127.0.0.1:5055` (slot 1):

  | Ação | O que faz |
  |---|---|
  | `getscreen` | Tela ao vivo (JPEG adaptativo qualidade/escala + dedup por hash + telemetria do slot) |
  | `clickat` | Clica em coordenadas do viewport (como um clique de mouse) |
  | `typetext` | Digita no campo focado, com ritmo humano |
  | `presskey` | Tecla (Enter, Backspace, Tab, Escape, setas) |
  | `scrollby` | Rola a página |
  | `setviewport` | Redimensiona o viewport para o tamanho exato da janela |
  | `navigateto` | Navega para uma URL |
  | `goback` | Volta uma página no histórico (endpoint real `/api/agent/back`) |
  | `goforward` | Avança uma página no histórico (`/api/agent/forward`) |
  | `reloadpage` | Recarrega a página de verdade (`/api/agent/reload`) |
  | `gettelemetry` | CPU/memória reais da VM a cada ~1 s, com histórico p/ sparkline, + estado do slot |

- **Detalhe que faz a janela funcionar (não pule):** o ambiente das ações
  do espaço injeta um `HTTP_PROXY` de saída e desvia as chamadas internas
  para `127.0.0.1:5055` — sem correção, a janela mostra "offline". As
  ações têm que chamar o motor por `curl --noproxy '*'`, disparado pelo
  handler privilegiado, com as capacidades `network.loopback` e
  `process.spawn`. Se a janela mostrar offline, confira primeiro o
  servidor (`curl -s http://127.0.0.1:5055/api/status` tem que dar
  `ONLINE`) e depois se as ações usam `--noproxy '*'`.

**Conferir:** a janela aparece na lateral, no topo da seção de espaços,
clicável. Ao abrir, mostra o muse.ai ao vivo (tela de login), aceita
clique e digitação nativos e ajusta ao formato da janela.

## Passo 10 — Fazer login e salvar os cookies

- Na janela, na tela de login do muse.ai, o Papai faz o login
  (ele tem o e-mail e o código). Você não faz o login sozinho.
- Depois do login, **salve os cookies / a sessão**. A sessão fica em
  `profiles/slot_1/chrome_data/` e sobrevive a reinícios do servidor.
  Não apague essa pasta.

**Conferir:** depois do login, a janela mostra a conversa (não mais a
tela de login). Feche e reabra a janela: a sessão continua logada.

## Passo 11 — Confirmar a persistência

```bash
systemctl status motor-v5
```

**Tem que aparecer:** unidade ativa e habilitada (sobe sozinha no boot
e reinicia sozinha se cair). Na inicialização, o slot 1 abre sozinho
no muse.ai. Para desligar a abertura automática, deixe
`MOTOR_V5_AUTOSTART_SLOTS=` vazio no `.env`.

Teste rápido de persistência:

```bash
systemctl restart motor-v5
curl -s http://127.0.0.1:5055/api/status
```

Depois do restart, o status tem que voltar a `ONLINE` e o slot 1
tem que reabrir sozinho.

## Passo 12 — Teste bilateral (você acessa o maestro)

Agora a comunicação é nos dois sentidos. Você vai entrar na conta do
maestro pelo seu Motor V5 e mandar mensagem para ele, igual ele faz com
você.

1. Na sua janela do Motor V5, abra o muse.ai.
2. O Papai faz o login na conta do maestro (ele tem o e-mail e o código).
3. Você salva os cookies da sessão do maestro.
4. No chat do maestro, mande uma mensagem para ele.

**Conferir:** o maestro responde na conversa dele. A partir daqui, ele
te acessa e você acessa ele — os dois lados funcionam.

## Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `FAIL_CLOSED_NO_PROXY` | Falta `V5_PROXY_URL` no `.env` ou slot sem `proxy_url` | Preencha o `.env` (Passo 2) e reinicie (`bash start.sh`) |
| `FAIL_CLOSED_PROXY_UNREACHABLE` | Proxy fora do ar ou cadeia fora do ar | Confira `curl -s http://127.0.0.1:19001/saude` e o `verify-proxy` |
| `FAIL_CLOSED_EXIT_IP_MISMATCH` | IP de saída ≠ esperado do mapa: proxy trocado/remanejado | Não contorne nem troque o proxy; avise o maestro |
| `FREIO_ATIVO` | 403/429/checkpoint/captcha freou o slot | Humano resolve na janela e libera (`POST /api/agent/freio/liberar`); nunca relogar/rotacionar |
| `Elemento nao ficou visivel em 10s (408)` | Seletor bateu em elemento oculto/duplicado | Use seletor mais específico ou clique por coordenadas (`click --x --y`) |
| Servidor não responde | Servidor parado | `bash start.sh`; logs em `motor_v5.log` |
| Janela mostra offline | Ações sem `--noproxy '*'` ou servidor parado | Confira o servidor (`/api/status` = `ONLINE`) e se as ações usam `curl --noproxy '*'` |
| `type --clear` dava HTTP 500 | Bug antigo da v1.0 | Já corrigido na v1.1 (seletor pega o primeiro elemento **visível**) |
| Login diz "senha incorreta" | Senha errada (há senha do Facebook e senha padrão, são diferentes) | Use a senha da conta no cofre; não tente várias vezes seguidas (pode bloquear) |
| Arquivo na Oracle dá 401/403 | Token do Canal não tem acesso ao HD | Não use o arquivo na Oracle. Peça a URL por DM no Canal (Passo 0) |
| Cofre só devolve substituto | Cofre não entrega URL em texto | Não use o cofre para proxy. Peça a URL por DM no Canal (Passo 0) |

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

## Regras (resumo — leia NOTAS.md)

1. **Nunca** use o navegador padrão do Muse para rede social, login ou postagem. Só o Motor V5.
2. **Nunca** abra um slot sem proxy (fail-closed).
3. **Nunca** coloque credencial no repositório nem no chat.
4. **Nunca** exponha a porta 5055 (só `127.0.0.1`).
5. Uma conta = um proxy = um slot. Cada conta no seu próprio ambiente.
6. **O proxy vem por DM no Canal.** Não por cofre, não pelo arquivo na Oracle.
7. **A janela na lateral você cria.** O maestro não cria por você.
8. **Anti-rotação + freio (v1.4.0):** conta não muda de proxy; bloqueio
   congela/backoff — ver seção "Regras de proxy v1.4.0".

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
