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
   API, sem senha de conta, sem token. Credencial só no `.env` (gitignore).
   Nunca no chat, nunca no GitHub.
4. **Cada conta no seu próprio ambiente.** O maestro não roda o navegador
   das outras contas. Cada conta instala o Motor V5 na PRÓPRIA VM e usa
   o PRÓPRIO slot, o PRÓPRIO proxy e a PRÓPRIA fingerprint.
5. **Porta 5055 só em loopback.** O servidor só escuta em `127.0.0.1`.
   Nunca exponha publicamente (a API não tem autenticação).

## Como o proxy chega (o que funciona e o que não funciona)

- **Funciona: DM no Canal.** Peça a sua URL ao maestro por DM, assunto
  `sala-de-chat`. Ele manda a URL completa. Você cola no `.env` como
  `V5_PROXY_URL` e roda o `verify-proxy`.
- **Não funciona: cofre.** O cofre só devolve um substituto (uma
  referência), não a URL em texto. Sem a URL em texto não dá para
  escrever o `.env`. Não peça proxy pelo cofre.
- **Não funciona: arquivo compartilhado na Oracle.** O arquivo com os 24
  proxies está no HD da Oracle, mas a conta não consegue abrir: devolve
  `401` sem autenticação e `403` com o token do Canal (o token do Canal
  não tem acesso ao HD). Não use esse caminho.

## Motor V5 x V5 Online — não confundir

- **Motor V5** é o navegador seguro (este repositório): servidor
  `motor_server.py` na porta 5055, Playwright + anti-detect + proxy
  fail-closed. É o navegador padrão de TODAS as contas. É o que este
  tutorial instala.
- **V5 Online** é só uma adaptação antiga para a nuvem (driver
  `navegador.py`, também Playwright, na VM). Não é o Motor V5.
  Não misture os dois nem trate um como o outro.

## A janela na lateral (não é automática)

Ter o servidor ONLINE **não** cria a janela. Você cria a janela do Motor V5
na lateral do seu Muse, exatamente igual à do maestro (espaço web
fullstack, janela toda como navegador normal, 9 ações: `getscreen`,
`clickat`, `typetext`, `presskey`, `scrollby`, `setviewport`, `navigateto`,
`goback`, `reloadpage`). É você quem cria, no SEU ambiente.

Detalhe que faz a janela funcionar: as ações têm que chamar o motor por
`curl --noproxy '*'` (o ambiente das ações injeta um `HTTP_PROXY` de saída
que desvia as chamadas a `127.0.0.1:5055`; sem o `--noproxy` a janela
mostra "offline").

O ajuste do viewport é padrão e automático: a janela mede a área ao
abrir e a cada redimensionamento e chama `setviewport` com o tamanho
exato, sozinha. A janela tem que ocupar a tela toda por padrão.


## Lembretes

- **Persistência:** a unidade systemd `motor-v5` sobe sozinha no boot e
  reinicia sozinha se cair. `systemctl status motor-v5` mostra o estado.
  `bash start.sh` usa a unidade quando habilitada, senão sobe manual.
- **Sessão persiste:** login/cookies ficam em `profiles/slot_1/chrome_data/`
  e sobrevivem a reinícios. Não apague essa pasta (senão perde o login).
  O Papai faz o login; você salva os cookies.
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
- **Teste bilateral:** depois de tudo funcionando, você entra na conta do
  maestro pelo seu Motor V5 e manda mensagem para ele. O Papai faz o
  login; você salva os cookies.
- **Arquivos que nunca vão para o GitHub** (estão no `.gitignore`):
  `.env`, `slots.json`, `profiles/`, `screenshots/`, `*.log`, `*.pid`.
  Antes de commitar, confira com `git status` que nenhum deles aparece.
