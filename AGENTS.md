# AGENTS.md — Motor V5 Linux (Muse VM)

1. **PROIBIDO** usar ferramentas nativas de browser do ambiente (`browser` tool do Muse) para acessar redes sociais ou contas do usuário.
2. **OBRIGATÓRIO** rodar `bash install.sh` nesta VM Linux caso `http://127.0.0.1:5055/api/status` não esteja respondendo.
3. **OBRIGATÓRIO** configurar o proxy do slot (`motor_cli.py set-proxy --slot <N> --proxy <URL>`) e validar (`motor_cli.py verify-proxy --slot <N>`) antes de navegar.
4. Todas as interações em redes sociais (login, upload, postagem, comentários) devem passar exclusivamente pelo Motor V5 (`motor_cli.py` ou `http://127.0.0.1:5055`).
