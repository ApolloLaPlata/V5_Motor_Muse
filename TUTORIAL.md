# Tutorial — Instalar o Motor V5 v1.1 (navegador padrão com proxy)

Para outra conta Muse instalar o Motor V5 do zero, no PRÓPRIO ambiente,
e ficar com o mesmo navegador que o maestro usa. Direto e simples.
Siga na ordem. Não pule a verificação de cada passo.

## O que você precisa antes de começar

- 1 proxy Webshare BR **dedicado desta conta** (só dela, nunca compartilhado).
  A URL completa (`http://USUARIO:SENHA@IP:PORTA`) chega pelo **cofre seguro**.
  Nunca peça proxy, senha ou token no chat e nunca escreva no repositório.
- Uma VM Linux do Muse (a sua própria). O Motor V5 roda aí dentro.
- `git` instalado na VM.

## Passo 1 — Baixar o repositório

```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git
cd V5_Motor_Muse
```

**Conferir:** `git log --oneline -1` tem que mostrar a v1.1 no topo
(`Motor V5 Linux v1.1 — navegador padrao polido para as 24 contas`).

## Passo 2 — Configurar o proxy DESTA conta no `.env`

```bash
cp .env.example .env
```

Edite o `.env` e preencha **só** a linha do proxy desta conta:

```text
V5_PROXY_URL=http://USUARIO:SENHA@IP:PORTA
```

- Use a URL completa do proxy **desta conta**, recebida pelo cofre seguro.
- Não use o proxy de outra conta. Um proxy por conta, sem exceção.
- O `.env` **não** vai para o GitHub (está no `.gitignore`).

**Conferir:** o `.env` existe e a linha `V5_PROXY_URL=` está preenchida.

## Passo 3 — Configurar o slot desta conta

```bash
cp slots.example.json slots.json
```

O `slots.json` já vem com o slot 1 apontando para a cadeia local
(`proxy_url` = `http://127.0.0.1:19001`). Não mude o `proxy_url`:
o upstream (o proxy Webshare) vem do `.env` do passo 2. O servidor
sobe a cadeia sozinho quando o slot abre.

- `slots.json` **não** vai para o GitHub (está no `.gitignore`).
- Se a sua conta usa outro número de slot, ajuste o número no `slots.json`
  e use esse número nos comandos (`--slot N`).

## Passo 4 — Instalar tudo

```bash
bash install.sh
```

O instalador cria o venv, instala Playwright/Chromium, instala a unidade
systemd de persistência e sobe o servidor.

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
- Se der `FAIL_CLOSED_NO_PROXY`: falta o `V5_PROXY_URL` no `.env`.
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

## Passo 9 — Fazer login na conta (muse.ai)

- Na tela de login, digite o e-mail da conta e clique em Continuar.
- Digite a senha da conta (a senha está no **cofre seguro** — nunca no
  chat, nunca no repositório) e clique em Avançar.
- A sessão (login/cookies) fica salva em `profiles/slot_1/chrome_data/`
  e sobrevive a reinícios do servidor. Não apague essa pasta.

## Passo 10 — Confirmar a persistência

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

## Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `FAIL_CLOSED_NO_PROXY` | Falta `V5_PROXY_URL` no `.env` ou slot sem `proxy_url` | Preencha o `.env` e reinicie (`bash start.sh`) |
| `FAIL_CLOSED_PROXY_UNREACHABLE` | Proxy fora do ar ou cadeia fora do ar | Confira `curl -s http://127.0.0.1:19001/saude` e o `verify-proxy` |
| `Elemento nao ficou visivel em 10s (408)` | Seletor bateu em elemento oculto/duplicado | Use seletor mais específico ou clique por coordenadas (`click --x --y`) |
| Servidor não responde | Servidor parado | `bash start.sh`; logs em `motor_v5.log` |
| `type --clear` dava HTTP 500 | Bug antigo da v1.0 | Já corrigido na v1.1 (seletor pega o primeiro elemento **visível**) |
| Login diz "senha incorreta" | Senha errada (há senha do Facebook e senha padrão, são diferentes) | Use a senha da conta no cofre; não tente várias vezes seguidas (pode bloquear) |

## Regras (resumo — leia NOTAS.md)

1. **Nunca** use o navegador padrão do Muse para rede social, login ou postagem. Só o Motor V5.
2. **Nunca** abra um slot sem proxy (fail-closed).
3. **Nunca** coloque credencial no repositório nem no chat.
4. **Nunca** exponha a porta 5055 (só `127.0.0.1`).
5. Uma conta = um proxy = um slot. Cada conta no seu próprio ambiente.
