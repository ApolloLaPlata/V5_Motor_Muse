# Renovar todos os 24 proxies? — investigação 2026-12-12

Sem alteração: nenhum proxy trocado, nenhuma compra, nenhum login.
Preços públicos consultados em 2026-12-12; preço de replacement extra
e de on-demand refresh só aparece no painel da conta (não é público).

## Situação atual

Plano Webshare shared: 24 proxies BR, 250 GB, US$ 1,60/mês,
10 replacements manuais/mês incluídos (0 usados).
8 incoerentes (ASN 965, bloco 23.129.*), 16 coerentes medidos
em 4 fontes (ASNs 262287, 263812, 203020).

## Caminhos para trocar os 24

1. **Só os 8 incoerentes (recomendado): US$ 0 extra.**
   Cabem nos 10 replacements incluídos, sobram 2 retentativas.
   Mantém a identidade/histórico dos 16 coerentes.
2. **Os 24 via replacements:** faltam 14 créditos além dos 10
   incluídos. Replacement extra é comprável no painel, mas o preço
   não é público — só no Plans & Pricing logado. Alternativa sem
   custo: 10 este mês + 10 no próximo + 4 no seguinte (3 ciclos),
   ou seja, renovar todos leva ~3 meses pelo saldo incluído.
3. **On-demand refresh (lista inteira de uma vez):** add-on pago do
   Webshare que troca a lista toda instantaneamente. Preço varia
   com tipo de plano e nº de proxies, só no painel. Troca tudo de
   uma vez, sem escolher ASN de destino — pode cair de novo no
   bloco ruim e exige medir os 24 depois.
4. **Assinar pacote novo de 100 proxies BR: US$ 2,99/mês**
   (preço público, 250 GB). Vem 100 IPs; medimos todos nas
   4 fontes, escolhemos os 24 coerentes melhores, o resto vira
   reserva. Depois cancela o plano atual de US$ 1,60.
   Custo líquido: +US$ 1,39/mês sobre o atual, com 76 IPs de
   reserva e replacements novos. É o caminho mais barato para
   "renovar tudo" com controle de qualidade.
5. **Upgrade para private/dedicated:** private a partir de
   ~US$ 0,43/IP e dedicated ~US$ 0,83/IP (24 IPs ≈ US$ 10–20/mês).
   Menos compartilhamento, mas não resolve geo sozinho: continua
   precisando medir. Não compensa agora.

## Escolher ASN

Sim, na troca: a API de replacement aceita `replace_with` por
**ASN** (além de país e faixa de IP), e `to_replace` por ASN/IP.
Ou seja, dá para pedir destino nos ASNs coerentes provados
(262287/263812/203020) e fugir do 965, sujeito a estoque.
Na compra nova, a escolha é só país (BR); ASN se acerta depois
via replacement/medida. Cidade não é escolhível no plano shared:
garante-se medindo nas 4 fontes.

## Alternativas datacenter BR (24 IPs/mês, preços públicos)

- **Webshare shared (atual): US$ 1,60** — imbatível em preço.
- Webshare 100 IPs: US$ 2,99.
- IPRoyal datacenter dedicado: ~US$ 1,57/IP → ~US$ 37,68/mês,
  com escolha de cidade em vários países.
- Proxy-Seller IPv4 dedicado BR: ~US$ 1,57–2,25/IP →
  ~US$ 38–54/mês.
- Proxy-Cheap datacenter BR: ~US$ 1,99/IP → ~US$ 47,76/mês.
- Webshare static ISP: US$ 0,30/IP (20 = US$ 6), mas o pool é
  de ISPs dos EUA (AT&T, Cox etc.); Brasil não confirmado —
  não serve para identidade BR sem confirmar estoque.

Alternativa dedicada custa 20–30x o Webshare shared. Geo
consistente nenhum garante no papel: todos exigem a mesma
medição em 4 fontes antes de logar.

## Riscos de trocar todos de uma vez

- **Identidade nova em todas as contas ao mesmo tempo:** Google
  pode pedir confirmação/checkpoint em cada primeiro login;
  24 confirmações para o Apollo aprovar, canais com histórico
  podem estranhar mudança simultânea de IP+rede.
- Perde-se o histórico bom dos 16 coerentes sem ganho: eles já
  medem BR consistente nas 4 fontes.
- IP novo não é garantia: sem medir, pode vir outro bloco
  divergente; com 24 trocas de uma vez, o saldo de retentativa
  (2) não cobre falhas em massa.
- Anti-rotação: troca em massa quebra o princípio 1 conta =
  1 proxy fixo com histórico; se for renovar, migrar um slot
  por vez, medindo e salvando sessão, slots 1/2/15 por último.

## Recomendação

Trocar só os 8 incoerentes agora (custo zero, piloto primeiro,
destino por ASN coerente, medir antes de logar). Se o Apollo
quiser renovar tudo mesmo assim, o caminho é o pacote de
100 IPs por US$ 2,99/mês: medir, escolher os 24 melhores,
migrar um por um e cancelar o plano de US$ 1,60 depois.
Custo total recomendado: US$ 1,60/mês (só os 8) ou
US$ 2,99/mês (renovação total com reserva).
