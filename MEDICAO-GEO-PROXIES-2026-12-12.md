# Medição de geo dos proxies — 2026-12-12 ~03:10–03:17 -05

Método (ordem do Apollo): IP de saída medido **através do próprio proxy**
(cadeia local `proxy_cadeia.py` -> proxy do slot -> api.ipify.org), sem
logar em conta nenhuma e sem ligar celular. Geolocalização do IP medido
em 4 fontes: ip-api.com, ipwho.is, ipinfo.io, db-ip.com. Divergência de
país/fuso entre fontes = **incoerente fail-closed, não logar**
(`geo_proxy.py` no Motor, `emuly_geo.py` no Android). Nenhuma credencial
de proxy neste relatório.

Resultado: **24/24 IPs de saída medidos iguais ao esperado do mapa.**
**8 incoerentes** (todos do bloco 23.129.*: 3 fontes dizem São Paulo/BR
com fuso America/Sao_Paulo, db-ip.com diz New York/US — e o Google
localizou o slot 1 em Hale Center, TX, EUA). **16 coerentes**, timezone
resultante America/Sao_Paulo, locale pt-BR.

| Slot | IP de saída medido | Esperado (mapa) | Veredito geo | Timezone resultante |
|---|---|---|---|---|
| 1 | 23.129.252.59 | 23.129.252.59 | **incoerente** (BR x US) | — não logar |
| 2 | 23.129.252.44 | 23.129.252.44 | **incoerente** (BR x US) | — não logar |
| 3 | 185.72.240.93 | 185.72.240.93 | coerente | America/Sao_Paulo |
| 4 | 185.72.242.205 | 185.72.242.205 | coerente | America/Sao_Paulo |
| 7 | 23.129.253.112 | 23.129.253.112 | **incoerente** (BR x US) | — não logar |
| 8 | 23.129.253.93 | 23.129.253.93 | **incoerente** (BR x US) | — não logar |
| 9 | 185.72.242.26 | 185.72.242.26 | coerente | America/Sao_Paulo |
| 10 | 23.129.252.196 | 23.129.252.196 | **incoerente** (BR x US) | — não logar |
| 11 | 108.165.205.207 | 108.165.205.207 | coerente | America/Sao_Paulo |
| 12 | 108.165.205.2 | 108.165.205.2 | coerente | America/Sao_Paulo |
| 13 | 108.165.205.253 | 108.165.205.253 | coerente | America/Sao_Paulo |
| 14 | 185.72.242.57 | 185.72.242.57 | coerente | America/Sao_Paulo |
| 15 | 23.129.254.35 | 23.129.254.35 | **incoerente** (BR x US) | — não logar |
| 16 | 108.165.205.190 | 108.165.205.190 | coerente | America/Sao_Paulo |
| 17 | 108.165.205.17 | 108.165.205.17 | coerente | America/Sao_Paulo |
| 18 | 92.112.175.56 | 92.112.175.56 | coerente | America/Sao_Paulo |
| 19 | 23.129.252.141 | 23.129.252.141 | **incoerente** (BR x US) | — não logar |
| 20 | 92.112.171.111 | 92.112.171.111 | coerente | America/Sao_Paulo |
| 21 | 85.198.45.178 | 85.198.45.178 | coerente | America/Sao_Paulo |
| 22 | 91.123.11.203 | 91.123.11.203 | coerente | America/Sao_Paulo |
| 23 | 92.112.172.146 | 92.112.172.146 | coerente | America/Sao_Paulo |
| 24 | 85.198.45.121 | 85.198.45.121 | coerente | America/Sao_Paulo |
| 25 | 45.39.25.111 | 45.39.25.111 | coerente | America/Sao_Paulo |
| 26 | 23.129.254.225 | 23.129.254.225 | **incoerente** (BR x US) | — não logar |

Detalhe dos incoerentes (8/8 idêntico): ip-api.com=São Paulo/BR,
ipwho.is=Sao Paulo/BR, ipinfo.io=São Paulo/BR (fuso America/Sao_Paulo
nas três), db-ip.com=New York/US (sem fuso). O Google, no prompt de
login do slot 1, localizou Hale Center, TX, EUA — ou seja, a base da
plataforma discorda das três que dizem BR. Não é erro de medição: é
divergência real de bases para o bloco 23.129.*.

Consequência prática: slots 1, 2, 7, 8, 10, 15, 19, 26 ficam
**fail-closed** no Motor (`FAIL_CLOSED_GEO_INCOERENTE` na abertura) e
no Android (`proxy_geo_incoerente`, nem liga o celular) até decisão
humana trocar esses proxies (anti-rotação: troca é decisão do Apollo,
nunca automática). Os 16 coerentes seguem com timezone
America/Sao_Paulo e locale pt-BR derivados do consenso, fingerprint
individual por slot como já era.
