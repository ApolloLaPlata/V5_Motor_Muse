# Plano de troca dos 8 proxies incoerentes — Webshare (2026-12-12)

Investigação sem alteração: nenhum proxy trocado, nenhum login, nenhum
celular ligado. Chave Webshare lida do cofre só em temporário protegido,
apagado ao fim; nenhum valor de credencial neste documento.

## Plano atual (consultado na API do Webshare)

- Plano ativo id 14588789: **shared** (datacenter compartilhado),
  24 proxies, todos alocados **BR**, 250 GB de banda,
  US$ 1,60/mês, high concurrency + high priority + high quality IPs.
- **Replacements manuais: 10 no total, 0 usados, 10 disponíveis.**
  Os 8 incoerentes cabem no saldo incluído, sem custo extra — sobram 2.
- Auto-replace: só `auto_replace_invalid_proxies=true`.
  `auto_replace_low_country_confidence=false` (não ligar: trocaria IP
  sozinho, contra a anti-rotação).
- Estoque BR disponível na conta: 7.157 proxies.

## Causa localizada por ASN

Os 8 incoerentes são exatamente os 8 proxies do **ASN 965
(Webhosting Holdings LLC)**, bloco 23.129.*. Os 16 coerentes são dos
ASNs 262287 (Latitude.sh, 7), 263812 (Sondatech, 5) e 203020
(Hostroyale, 4). Ou seja: não é azar por IP, é o bloco/ASN inteiro com
geo divergente entre bases (3 dizem São Paulo/BR, db-ip diz New York/US,
Google localizou Texas).

## Como trocar (API oficial)

- Docs: https://apidocs.webshare.io/proxy-replacement/proxy_replacement
- Criar replacement com `to_replace` por **ASN 965, count 8** (ou por
  `ip_address` com os 8 IPs exatos, um slot por vez) e `replace_with`
  por **country BR, count 8** — melhor ainda, por ASN coerente
  (262287/263812) se houver estoque, para não cair de novo no 965.
- Suporta `dry_run=true`: valida quantos saem/entram sem alterar a lista.
  Fazer dry-run primeiro, sempre.
- Auth: header `Authorization: Token <chave>` (chave do cofre).
- Limite honesto: plano shared/static só permite escolher **país**,
  não cidade/estado. São Paulo consistente não é garantível na compra;
  garante-se medindo depois (4 fontes) e trocando de novo se divergir.
  Saldo de 10 cobre os 8 + 2 retentativas; além disso, replacement
  extra é comprável no painel (preço a confirmar na hora).

## Passo a passo (só com decisão do Apollo)

1. Apollo autoriza a troca, slot por slot ou os 8 de uma vez.
   Recomendado: começar por 1 slot piloto (ex.: slot 26, menor risco),
   medir, e só então os demais. Slots 1, 2 e 15 por último
   (Maestro, Apollo La Plata, V5 Infra).
2. Dry-run na API: `to_replace` ASN 965 count N, `replace_with`
   country BR (ou ASN coerente) count N. Conferir removed=added=N.
3. Executar a troca de verdade; aguardar estado `completed`.
4. Baixar a lista nova pela API e atualizar `proxies.json` e o mapa
   só nos slots trocados, sem exibir credenciais.
5. Medir cada IP novo **pelo próprio proxy** e geolocalizar nas
   4 fontes (ip-api, ipwho, ipinfo, db-ip). Só libera login se
   coerente BR + fuso America/Sao_Paulo. Divergiu: fail-closed,
   nova troca usando o saldo restante.
6. Atualizar timezone/fingerprint do slot conforme consenso medido;
   registrar no relatório de medição.
7. Primeiro login no IP novo: esperado o Google pedir confirmação
   (identidade nova). Apollo aprova no celular; salvar sessão e
   nunca deslogar. Um slot por vez, no navegador exclusivo dele.

## Riscos

- **IP novo = identidade nova** para a conta: pode disparar checkpoint/
  confirmação no primeiro login; por isso um slot por vez e piloto antes.
- Troca consome saldo de replacements (10/mês incluídos); retentativas
  além de 2 exigem compra extra ou esperar o mês virar.
- Sem garantia de cidade: IP novo pode vir Rio/outra cidade BR —
  aceitável se geo coerente nas 4 fontes e fuso casado; o que não
  pode é divergência de país.
- Nunca ligar auto-replace de country confidence: trocaria IP sem
  decisão humana, quebrando a anti-rotação.
- Chave Webshare antiga circulou embutida em arquivos do PC; rotação
  da chave segue pendente de decisão do Apollo (trocar a chave não
  muda os proxies, só o acesso à API).
