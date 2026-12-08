# INSTRUÇÕES OBRIGATÓRIAS PARA CHATS MUSE (LEIA ANTES DE FAZER QUALQUER COISA)

Se você é um agente rodando dentro do **Muse (`muse.ai`)** em uma VM Linux:

## 🚫 REGRAS INVIOLÁVEIS
1. **NUNCA use o navegador interno do Muse** (`browser` tool) para acessar redes sociais, fazer login ou postar. O navegador interno do Muse **não tem proxy Webshare BR** e **não tem proteção de fingerprint**, o que causa bloqueios e falhas.
2. **NUNCA diga que o Motor V5 "está no PC do usuário"** ou que "já instalou" sem antes rodar `bash install.sh` **dentro da sua própria VM Linux** e provar que `http://127.0.0.1:5055/api/status` responde `ONLINE`.
3. **NUNCA abra um slot de rede social sem proxy configurado** (`V5_REQUIRE_PROXY=true` é fail-closed: se faltar proxy, o Motor V5 recusa abrir para proteger a conta).

---

## ⚡ INSTALAÇÃO EM 1 COMANDO (DENTRO DA VM LINUX DO MUSE)

```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git && cd V5_Motor_Muse && bash install.sh
```

---

## 🔐 CONFIGURAR O PROXY DO SLOT E TESTAR O IP REAL

Substitua pela URL do proxy dedicado desta conta (fornecida pelo Comandante ou pelo `.env` / Cofre V5):

```bash
.venv/bin/python motor_cli.py set-proxy --slot 1 --name "Conta_Social_01" --proxy "http://USUARIO:SENHA@IP:PORTA"
.venv/bin/python motor_cli.py verify-proxy --slot 1
```

Saída esperada: `{"ok": true, "exit_ip": "IP_DO_PROXY", ...}`.

---

## 🌐 ABRIR NAVEGADOR COM FINGERPRINT + PROXY E POSTAR

```bash
# 1. Abrir sessao persistente no Slot 1 com fingerprint unico e proxy travado
.venv/bin/python motor_cli.py open --slot 1 --url "https://www.instagram.com/"

# 2. Tirar screenshot para inspecionar a tela
.venv/bin/python motor_cli.py screenshot --slot 1

# 3. Clicar, digitar com ritmo humano, fazer upload de midia e navegar
.venv/bin/python motor_cli.py click --slot 1 --selector "input[name='username']"
.venv/bin/python motor_cli.py type --slot 1 --selector "input[name='username']" --text "seu_usuario"
.venv/bin/python motor_cli.py upload --slot 1 --selector "input[type='file']" --file "/caminho/video.mp4"
```

---

## 🛠️ ENDPOINTS HTTP (:5055)
- `GET http://127.0.0.1:5055/api/status`
- `POST http://127.0.0.1:5055/api/agent/verify_proxy?accountId=1`
- `POST http://127.0.0.1:5055/api/command/start` (`{"accountId": 1, "url": "..."}`)
- `POST http://127.0.0.1:5055/api/agent/navigate`
- `POST http://127.0.0.1:5055/api/agent/click`
- `POST http://127.0.0.1:5055/api/agent/type`
- `POST http://127.0.0.1:5055/api/agent/upload`
- `POST http://127.0.0.1:5055/api/agent/screenshot?accountId=1`
- `GET http://127.0.0.1:5055/api/agent/cookies?accountId=1`
