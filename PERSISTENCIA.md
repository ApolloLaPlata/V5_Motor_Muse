# PERSISTÊNCIA — Motor V5 (Maestro)

Última atualização: 2026-12-09. Servidor reativado e persistido após ficar fora do ar
(nada em :5055, nenhum processo — o start manual não sobreviveu a reinício/troca de VM).

## Como está rodando agora

- Unidade systemd de **sistema**: `/etc/systemd/system/motor-v5.service` (instalada e habilitada)
- `systemctl status motor-v5` / `restart` / `stop` / `start`
- Logs: `motor_v5.log` (neste diretório)
- `start.sh` usa a unidade automaticamente quando ela está habilitada
- `Restart=always` + `RestartSec=5`: se o processo morrer, o systemd religa sozinho
  (testado: MainPID morto à força → NRestarts=1 → ONLINE de novo com slot 1 no muse.ai)

## Por que unidade de sistema e não de usuário

- O barramento systemd de usuário **não existe nesta VM**: `systemctl --user` falha
  ("Failed to connect to bus"), `user@0.service` não sobe (dependência do logind,
  que está inativo) e não há usuário não-root — tudo roda como root com HOME=/home/hatch.
- Unidade de usuário em `~/.config/systemd/user/` não teria quem a iniciasse no boot.

## Atenção: troca de VM

- `/etc/systemd/system/` **não persiste** numa troca de VM — só `/home/hatch` persiste.
- Recuperação após troca de VM: `bash install.sh` neste diretório. O script reinstala
  a unidade (o template `motor-v5.service.template` já inclui o `xvfb-run`) e sobe o servidor.
- O que persiste em home: `.env`, `slots.json`, `profiles/` (cookies), `.venv`,
  `~/.local/share/undetected_chromedriver/` (driver patchado), o template e este arquivo.

## Detalhes de inicialização

- `MOTOR_V5_HEADLESS=false` no `.env` → o Chrome precisa de X; a unidade usa
  `xvfb-run -a -s "-screen 0 1440x900x24"` no ExecStart. Sem isso, o Chrome headed falha.
- O Chrome usado é o Chromium do Playwright (`~/.cache/ms-playwright/...`).
  Se esse cache sumir numa troca de VM, rodar `bash install.sh` (reinstala o Chromium).
- Autostart: slot 1 abre sozinho em https://muse.ai com proxy e fingerprint.
- Fail-closed: `V5_REQUIRE_PROXY=true`. Sem proxy/upstream, o slot NÃO abre
  (o servidor continua no ar, mas nenhum tráfego sai sem proxy). A cadeia local
  (`proxy_cadeia.py`, porta 19001) é criada pelo próprio servidor quando necessário.
- Subida completa leva ~15–25s (Chrome + verificação do proxy + navegação). Não
  considerar falha antes disso; `curl http://127.0.0.1:5055/api/status` deve
  retornar `{"status":"ONLINE",...,"active_slots":[1]}`.

## O que continua frágil

1. Troca de VM exige reinstalar a unidade (`bash install.sh`) — não é automático.
2. O Chromium do Playwright vive em `~/.cache` (fora do controle do repo).
3. Se o upstream do proxy ficar inalcançável, o slot 1 não abre (fail-closed, por desenho).
4. `start.sh` manual sem `DISPLAY` falha com HEADLESS=false — usar sempre a unidade.

## Atualização 2026-12-12 — sob demanda com hook (correção do Apollo)

Motor NÃO fica ligado direto. Mecanismo que sobrevive à troca de VM é
o hook do runtime `motor-v5-saude` (definição/script em `~/hooks/`,
poll 60 s, mesmo padrão comprovado do habblaud-saude/android-v5-saude),
rodando `restaurar-motor.sh`. `/etc/systemd/system` é apagado na troca
de VM; a unidade é reinstalada pelo reconciliador, desabilitada no
boot, só como Restart=always dentro da demanda.

- `start.sh` abre janela de demanda de 30 min
  (`motor_estado_desejado`: `ligado <expira_epoch>`), renovada por
  uso (`motor_cli.py`) e por slot ativo.
- Queda dentro da demanda: hook religa só o servidor, autostart de
  slot forçado vazio, log em `restaurar-motor.log`, aviso ao Maestro.
- `stop.sh` grava `desligado`: hook nunca religa fora de demanda.
  Servidor ocioso com demanda expirada é desligado limpo pelo
  reconciliador. Desligado é desligado, status declara o estado.
