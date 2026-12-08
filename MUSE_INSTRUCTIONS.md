# INSTRUÇÕES OBRIGATÓRIAS PARA CHATS MUSE (LEIA ANTES DE FAZER QUALQUER COISA)

Se você é um agente rodando dentro do **Muse (`muse.ai`)** em uma VM Linux,
este é o seu navegador. Siga exatamente os passos abaixo — outra conta Muse
que baixar este repositório tem que conseguir fazer o mesmo, sozinha.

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
   token vão só no `.env` (gitignore) ou no cofre seguro.
5. **NUNCA exponha a porta 5055.** O servidor só escuta em `127.0.0.1`.

---

## ⚡ INSTALAÇÃO DO ZERO (DENTRO DA VM LINUX DO MUSE)

```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git
cd V5_Motor_Muse

# 1. Configurar o proxy DEDICADO desta conta (recebido pelo cofre seguro)
cp .env.example .env
#   Edite o .env e preencha:
#   V5_PROXY_URL=http://USUARIO:SENHA@IP:PORTA

# 2. Instalar tudo (venv + Chromium + systemd + sobe o servidor)
bash install.sh

# 3. Provar que esta ONLINE
.venv/bin/python motor_cli.py status
#   esperado: {"status": "ONLINE", ..., "active_slots": [1], ...}

# 4. Provar que o proxy e o DESTA conta (IP de saida = IP do proxy dela)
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

## 🛠️ ENDPOINTS HTTP (`http://127.0.0.1:5055`)
- `GET  /api/status` — ONLINE, slots ativos/configurados.
- `GET  /api/agent/fleet` — slots ativos (config sem credencial).
- `POST /api/agent/verify_proxy?accountId=1`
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

## 🔁 PERSISTÊNCIA
- Unidade systemd `motor-v5`: `systemctl status motor-v5` / `restart motor-v5`.
  Sobe sozinha no boot e reinicia sozinha se cair. `bash start.sh` usa a
  unidade quando ela está habilitada, senão sobe manual (nohup).
- Na inicialização, o slot 1 abre sozinho no `muse.ai`
  (`MOTOR_V5_AUTOSTART_SLOTS=1` no `.env`; vazio desliga).
- Logs: `motor_v5.log` na raiz do repositório.
