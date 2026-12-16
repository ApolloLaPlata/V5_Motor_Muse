# Geo que o Google enxerga — investigação 2026-12-12

Sem login em conta, sem compra, sem troca, sem credencial exposta.
Pergunta do Apollo: toda autorização de login batia nos EUA — mesmo
proxy "coerente" nas 4 fontes pode ser EUA na base do Google?

## Resposta curta

**Sim, pode. Apollo tem razão em desconfiar.** As 4 fontes da medição
(ip-api, ipwho, ipinfo, db-ip) não incluem a base do Google, que é
própria e não é consultável por API. E os blocos "coerentes" são
datacenter remarcado: registro RDAP de vários deles é de outro país
(92.112.* = LT, 85.198.* = GB, 91.123.* = AU, 108.165.* e 45.39.* =
ARIN/EUA), todos com `hosting=true` no ip-api. Só o bloco 185.72.*
(HostRoyale/Profisol) tem registro BR. IP datacenter remarcado para
BR via geofeed é exatamente o tipo que bases divergentes — e o
Google — podem continuar localizando no país de origem.

## 1. Como verificar o que o Google enxerga, sem login

Método principal (grátis, direto da fonte): pelo próprio proxy, em
perfil limpo, sem logar e sem permissão de localização do aparelho,
abrir uma busca no Google e ler o rodapé da página de resultados:
ele imprime o lugar que o Google usou e a fonte ("Do seu endereço
de internet" = estimativa pelo IP). Se disser cidade dos EUA, o
Google localiza aquele IP nos EUA, não importa o que as 4 fontes
digam. Complementos sem login: país exibido no YouTube deslogado,
Google Maps deslogado (área inicial), e a página de consentimento/
região do Google. Cuidados: sem cookies antigos (cookie de
localização dura ~6h), sem `gl=`/`hl=` forçando país na URL, sem
localização do aparelho — senão o teste mede outra coisa.

Fontes indiretas (proxy da base do Google, não são ela): MaxMind
GeoIP demo (aceita até 25 IPs), IP2Location, IPQualityScore,
iplocation.net (várias bases lado a lado), RDAP/WHOIS do bloco
(país de registro e dono), reverse DNS (aqui: nenhum PTR nos 7 IPs
amostrados) e ASN (hosting vs ISP residencial brasileiro).
Correção de geo no Google existe ("Report IP problems"), mas é
para o dono do bloco; quem pode corrigir de verdade é o provedor
via geofeed RFC 8805 — e mesmo geofeed é "dica", não garantia.

Protocolo recomendado antes de qualquer login: (a) IP de saída pelo
próprio proxy; (b) 4 fontes + MaxMind; (c) rodapé da busca do
Google deslogado pelo proxy; (d) só logar se (b) e (c) disserem BR.
O item (c) é o que faltava e valida a queixa do Apollo.

## 2. Webshare Static Residential (INACTIVE na conta)

Preço oficial: compartilhado US$ 0,30/IP (mínimo 20 = US$ 6/mês;
50 = US$ 15/mês), 250 GB. Private a partir de US$ 23,16/mês (25
IPs), dedicated US$ 42/mês (20 IPs). Ressalva grave: a página
oficial lista ISPs dos EUA (AT&T, Sprint, Cox, Comcast) e 15+
países; fonte terceira diz que Brasil entrou recentemente no
static residential, mas a página oficial do Brasil não confirma
estoque static BR — só datacenter e rotating residential. Ou seja:
barato, mas **BR não confirmado**; confirmar no painel/suporte
antes de contar com ele. Se existir BR de verdade a US$ 0,30/IP,
24 contas cabem no plano de 50 por US$ 15/mês — mas IP
compartilhado a esse preço provavelmente é remarcado igual.

## 3. Alternativas static residential/ISP BR (24 IPs)

Preços públicos consultados em 2026-12-12:

| Provedor | US$/IP/mês | 24 IPs/mês | Obs. |
|---|---|---|---|
| Webshare static compartilhado | 0,30 | 15 (plano 50) | BR não confirmado |
| Decodo ISP compartilhado | 0,27 | ~6,50 | compartilhado, estoque varia |
| Decodo ISP dedicado BR | 2,80 (20 IPs) | ~67 | cidade/ASN, BR listado |
| IPRoyal static ISP | 2,70 | 64,80 | 31+ países, BR incluído |
| QuanticData ISP BR | 3,20 (21–50) | 76,80 | cidade SP US$ 4/IP = 96 |
| ProxyPortal SP standard | 4,04 | 96,96 | cidade São Paulo |
| ProxyJam BR | 5,89 | 141,36 | cidade não garantida |

Static residencial "de verdade" (ISP brasileiro, dedicado) custa
**US$ 65–97/mês para 24**, contra US$ 1,60 atuais. Nenhum garante
geo no Google no papel: todos exigem o teste do rodapé antes de
logar. Piloto de 1 IP por 1 dia/mês (IPRoyal US$ 1,80/dia,
QuanticData US$ 2/dia) valida antes de comprometer os 24.

## 4. Datacenter shared BR algum dia é confiável no Google?

Não de forma garantida. O pool shared é bloco datacenter remarcado
via geofeed; bases atualizam em ritmos diferentes, o Google usa
base própria + sinais de uso, e bloco pode "voltar" para o país de
origem sem aviso. Trocar os 8 incoerentes por outros do mesmo pool
**sem o teste do rodapé do Google é enxugar gelo**: troca um bloco
sabidamente divergente por outro que pode divergir só no Google.
Com o teste do rodapé como gate fail-closed, a troca dos 8 volta a
fazer sentido como passo barato — cada IP novo só recebe login se
o próprio Google disser BR deslogado. Se vários IPs novos falharem
no teste, aí sim o pool inteiro está condenado e o caminho é
static residencial BR dedicado, começando por piloto de 1 IP.

## Veredito

1. Apollo está certo: "coerente nas 4 fontes" não prova BR no
   Google. Adicionar o teste do rodapé da busca deslogada como
   gate obrigatório pré-login, Motor e Android.
2. Não logar nos 16 "coerentes" sem esse teste — principalmente
   blocos com registro fora do BR (92.112, 85.198, 91.123,
   108.165, 45.39). O bloco 185.72 (registro BR) é o menos
   suspeito, mas também testa.
3. Troca dos 8 (custo zero) só vale com gate do Google em cada IP
   novo; sem gate, é enxugar gelo.
4. Se o pool falhar no gate, static residencial BR dedicado custa
   US$ 65–97/mês/24 IPs; piloto de 1 IP antes, medindo no Google.
5. Webshare Static Residential é barato (US$ 6–15/mês), mas BR
   não está confirmado na página oficial — não contar com ele sem
   confirmação no painel.
