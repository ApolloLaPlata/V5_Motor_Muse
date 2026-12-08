# V5 Motor Muse — Motor V5 para VMs Linux (`muse.ai`)

Motor de automação de navegador focado exclusivamente em ambientes Linux/containers (como os chats do **Muse**), com:
- **Proxy 1-a-1 Fail-Closed:** túnel loopback autenticado (`127.0.0.1:18000+slot`) com bloqueio automático (`FAIL_CLOSED_NO_PROXY`) se não houver proxy configurado ou se o teste em `api.ipify.org` falhar.
- **Fingerprint Determinístico Persistente:** `profiles/slot_<id>/fingerprint.json` + `chrome_data/` isolado por conta, WebRTC UDP bloqueado, locale `pt-BR`, timezone `America/Sao_Paulo`, WebGL/Canvas spoofed e `navigator.webdriver` removido.
- **API REST `:5055` + CLI (`motor_cli.py`):** compatível com os comandos do Motor V5 (`open`, `navigate`, `click`, `type`, `upload`, `eval`, `screenshot`, `cookies`, `verify-proxy`).

## Instalação Rápida (Muse Linux VM)
```bash
git clone https://github.com/ApolloLaPlata/V5_Motor_Muse.git && cd V5_Motor_Muse && bash install.sh
```

Leia [MUSE_INSTRUCTIONS.md](MUSE_INSTRUCTIONS.md) para o passo a passo completo de uso.
