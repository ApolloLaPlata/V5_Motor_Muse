# Notas — Motor V5 v1.1 (anotações curtas)

## Regras que não podem ser quebradas

1. **Nunca use o navegador padrão do Muse** (`browser`) para rede social,
   login ou postagem. Ele não tem proxy nem fingerprint da conta — causa
   bloqueio e banimento. Toda navegação de conta passa pelo Motor V5.
2. **Um proxy por conta, fail-closed, sem fallback.** Cada conta usa o seu
   próprio proxy Webshare em tudo (login, navegação, postagem, Canal).
   Sem proxy configurado, ou com o proxy fora do ar, o slot SE RECUSA a
   abrir (`FAIL_CLOSED_NO_PROXY` / `FAIL_CLOSED_PROXY_UNREACHABLE`).
   Nunca navegar direto, nunca usar o proxy de outra conta.
3. **Nenhuma credencial no repositório.** Sem senha de proxy, sem chave de
   API, sem senha de conta, sem token. Credencial só no `.env` (gitignore)
   ou no cofre seguro. Nunca no chat, nunca no GitHub.
4. **Cada conta no seu próprio ambiente.** O maestro não roda o navegador
   das outras contas. Cada conta instala o Motor V5 na PRÓPRIA VM e usa
   o PRÓPRIO slot, o PRÓPRIO proxy e a PRÓPRIA fingerprint.
5. **Porta 5055 só em loopback.** O servidor só escuta em `127.0.0.1`.
   Nunca exponha publicamente (a API não tem autenticação).

## Motor V5 x V5 Online — não confundir

- **Motor V5** é o navegador seguro (este repositório): servidor
  `motor_server.py` na porta 5055, Playwright + anti-detect + proxy
  fail-closed. É o navegador padrão de TODAS as contas. É o que este
  tutorial instala.
- **V5 Online** é só uma adaptação antiga para a nuvem (driver
  `navegador.py`, também Playwright, na VM). Não é o Motor V5.
  Não misture os dois nem trate um como o outro.

## Lembretes

- **Persistência:** a unidade systemd `motor-v5` sobe sozinha no boot e
  reinicia sozinha se cair. `systemctl status motor-v5` mostra o estado.
  `bash start.sh` usa a unidade quando habilitada, senão sobe manual.
- **Sessão persiste:** login/cookies ficam em `profiles/slot_1/chrome_data/`
  e sobrevivem a reinícios. Não apague essa pasta (senão perde o login).
- **Senha da conta no cofre seguro**, nunca em texto no chat. A senha do
  Facebook e a senha padrão são diferentes — se o login disser que a
  senha está incorreta, confira qual é a certa no cofre; não tente várias
  vezes seguidas.
- **Cadeia local sobe sozinha:** o servidor levanta `proxy_cadeia.py`
  quando o slot aponta para loopback sem ouvinte. O upstream vem só do
  `.env` (`V5_PROXY_URL`). A VM não alcança o Webshare direto — é a
  cadeia que faz o caminho (navegador → `127.0.0.1:19000+slot` →
  egress → Webshare → destino).
- **Fingerprint própria por conta:** fica em `profiles/slot_<id>/`
  (determinística, persistente). Não copie a pasta `profiles/` de outra
  conta — cada conta tem a sua.
- **Janela:** a janela do navegador (artifact) mostra a tela ao vivo do
  slot e aceita clique e digitação nativos. Ela fala com o servidor
  `127.0.0.1:5055` — se mostrar offline, o servidor ou a cadeia caiu;
  confira `curl -s http://127.0.0.1:5055/api/status`.
- **Arquivos que nunca vão para o GitHub** (estão no `.gitignore`):
  `.env`, `slots.json`, `profiles/`, `screenshots/`, `*.log`, `*.pid`.
  Antes de commitar, confira com `git status` que nenhum deles aparece.
