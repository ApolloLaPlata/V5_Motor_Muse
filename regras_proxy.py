#!/usr/bin/env python3
"""Regras de proxy do Motor V5 cloud — grau de tecnologia do PC do Apollo.

Base: analise-infra-proxy-pc-apollo-2026-12-11 (§1.1 desenho C#, §2 lições
do RMT/Huntera, §3 divergências, §4 recomendações). Regras escritas:

1. **Anti-rotação (inviolável):** 1 conta = 1 proxy fixo = 1 fingerprint =
   1 perfil persistente. Conta existente NÃO muda de rede. Proxy com
   erro/morto -> a conta PARA e gera ticket humano; nunca rotaciona para
   outro proxy do pool (foi a quebra nº 1 do worker do farm: trocar de IP
   no meio da vida, justamente em estado anômalo, é o pior momento).
   Proxy reserva só nasce com conta NOVA. Nunca trocar de IP para
   contornar bloqueio, 403/429 ou captcha.
2. **Freio em bloqueio:** 403/checkpoint/captcha -> conta congelada até
   liberação MANUAL (humano no loop, na janela com o proxy da conta).
   429 -> backoff de horas (padrão 4h). A resposta a bloqueio nunca é
   relogar nem rotacionar — isso confirma automação.
3. **Quarentena:** proxy ligado a conta banida/restringida está queimado
   para qualquer uso futuro, inclusive social. Pool social é exclusivo:
   proxy que serviu farm/scraping/notebook banido nunca vai para conta
   social (ver quarentena_proxies.json).
4. **Anti-sincronia de postagem:** horários com jitter determinístico por
   conta+dia e minutos distintos entre canais — nunca vários canais no
   mesmo minuto, nunca horário cravado igual todo dia (equivalente social
   das rotinas de 12-15s do farm).

Sem nenhum valor de credencial neste módulo: só host:porta/IP e regras.
"""

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
PROFILES_DIR = BASE_DIR / "profiles"
QUARENTENA_FILE = BASE_DIR / "quarentena_proxies.json"

# Tipos de sinal de bloqueio reconhecidos.
TIPOS_CONGELAM = ("http_403", "checkpoint", "captcha")  # só liberação manual
TIPO_BACKOFF = "http_429"  # backoff de horas


class FreioAtivoError(RuntimeError):
    """Navegação recusada: freio de bloqueio ativo neste slot."""


class AntiRotacaoError(RuntimeError):
    """Tentativa de trocar o proxy de um slot já configurado."""


# ---------------------------------------------------------------- anti-rotação

def _host_porta(valor: Any) -> str:
    """Normaliza URL de proxy, dict parseado ou 'host:porta' para 'host:porta'."""
    if not valor:
        return ""
    if isinstance(valor, dict):
        host = str(valor.get("host") or "").strip().lower()
        port = valor.get("port") or ""
        return f"{host}:{port}" if host and port else host
    texto = str(valor).strip()
    if "://" in texto:
        u = urlparse(texto)
        host = (u.hostname or "").lower()
        return f"{host}:{u.port}" if host and u.port else host
    # host:porta puro (sem credencial — credencial nunca entra aqui)
    return texto.lower()


def validar_sem_rotacao(slot: int, configurado: Any, tentado: Any) -> None:
    """Levanta AntiRotacaoError se tentarem trocar o proxy de slot configurado.

    Slot sem proxy configurado (conta nova) pode receber o primeiro proxy.
    Mesmo host:porta (ex.: credencial atualizada) não é rotação.
    """
    atual = _host_porta(configurado)
    novo = _host_porta(tentado)
    if not atual or not novo or atual == novo:
        return
    raise AntiRotacaoError(
        f"ANTI_ROTACAO_PROXY: slot #{slot} ja tem proxy fixo ({atual}) e "
        f"tentaram trocar para ({novo}). Conta existente nao muda de rede: "
        "proxy com erro/morto = conta para e ticket humano, nunca rotaciona. "
        "Reserva so nasce com conta nova. Setup de conta nova: "
        "MOTOR_V5_PERMITIR_TROCA_PROXY=1 (uso unico, documentado)."
    )


# ---------------------------------------------------------------- freio

def _freio_file(slot: int) -> Path:
    return PROFILES_DIR / f"slot_{int(slot)}" / "freio.json"


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _ler_freio(slot: int) -> Dict[str, Any]:
    f = _freio_file(slot)
    if f.exists():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _gravar_freio(slot: int, estado: Dict[str, Any]) -> Dict[str, Any]:
    f = _freio_file(slot)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")
    return estado


def _normalizar_tipo(tipo: str) -> str:
    t = str(tipo or "").strip().lower()
    aliases = {
        "403": "http_403", "http403": "http_403",
        "429": "http_429", "http429": "http_429",
        "challenge": "checkpoint",
    }
    return aliases.get(t, t)


def _horas_backoff_429() -> float:
    try:
        return float(os.environ.get("MOTOR_V5_FREIO_429_HORAS", "4") or 4)
    except ValueError:
        return 4.0


def registrar_freio(slot: int, tipo: str, detalhe: str = "", host: str = "") -> Dict[str, Any]:
    """Registra sinal de bloqueio e ativa o freio do slot (persistido).

    http_403/checkpoint/captcha: congelado até liberação manual.
    http_429: backoff de MOTOR_V5_FREIO_429_HORAS horas (padrão 4h).
    Um freio congelado já ativo não é rebaixado por um 429 posterior.
    """
    tipo = _normalizar_tipo(tipo)
    anterior = estado_freio(slot)
    if anterior.get("ativo") and anterior.get("congelado") and tipo == TIPO_BACKOFF:
        return anterior
    agora = _agora()
    congelado = tipo in TIPOS_CONGELAM
    libera_em = None
    if tipo == TIPO_BACKOFF:
        libera_em = (agora + timedelta(hours=_horas_backoff_429())).isoformat()
    estado = {
        "slot": int(slot),
        "ativo": True,
        "congelado": congelado,
        "tipo": tipo,
        "detalhe": str(detalhe or "")[:300],
        "host": str(host or ""),
        "registrado_em": agora.isoformat(),
        "libera_em": libera_em,  # None = só liberação manual
        "liberado_em": None,
        "motivo_liberacao": None,
    }
    return _gravar_freio(slot, estado)


def estado_freio(slot: int) -> Dict[str, Any]:
    """Estado atual do freio. Backoff 429 vencido conta como inativo."""
    data = _ler_freio(slot)
    if not data:
        return {"slot": int(slot), "ativo": False, "congelado": False,
                "tipo": None, "detalhe": "", "host": "",
                "registrado_em": None, "libera_em": None,
                "liberado_em": None, "motivo_liberacao": None}
    estado = dict(data)
    estado.setdefault("slot", int(slot))
    if estado.get("ativo") and estado.get("libera_em"):
        try:
            vence = datetime.fromisoformat(str(estado["libera_em"]))
            if vence.tzinfo is None:
                vence = vence.replace(tzinfo=timezone.utc)
            if _agora() >= vence:
                estado["ativo"] = False
                estado["expirado"] = True
        except ValueError:
            pass
    return estado


def verificar_liberado(slot: int) -> Dict[str, Any]:
    """Levanta FreioAtivoError (FREIO_ATIVO) se o slot está freado."""
    estado = estado_freio(slot)
    if estado.get("ativo"):
        quando = estado.get("libera_em") or "liberacao manual"
        raise FreioAtivoError(
            f"FREIO_ATIVO: slot #{slot} freado por {estado.get('tipo')} "
            f"em {estado.get('host') or '?'} desde {estado.get('registrado_em')} "
            f"(libera: {quando}). Nao relogar, nao rotacionar proxy: "
            "humano resolve na janela com o proxy da conta e libera via "
            "POST /api/agent/freio/liberar."
        )
    return estado


def liberar_freio(slot: int, motivo: str = "") -> Dict[str, Any]:
    """Liberação MANUAL do freio (decisão humana, motivo registrado)."""
    estado = _ler_freio(slot) or {"slot": int(slot)}
    estado.update({
        "slot": int(slot),
        "ativo": False,
        "congelado": False,
        "liberado_em": _agora().isoformat(),
        "motivo_liberacao": str(motivo or "")[:300],
    })
    return _gravar_freio(slot, estado)


# ---------------------------------------------------------------- detecção

_SEGMENTOS_CHECKPOINT = {"checkpoint", "challenge"}
_SEGMENTOS_CAPTCHA = {"captcha", "recaptcha", "hcaptcha"}
_TITULOS_CHECKPOINT = (
    "security check", "verificação de segurança", "verificacao de seguranca",
    "confirm it's you", "confirm it’s you", "confirme sua identidade",
    "verify it's you", "verify it’s you", "verifique se é você",
    "checkpoint", "conta restrita", "account restricted",
)
_TITULOS_CAPTCHA = (
    "are you a robot", "você é um robô", "voce e um robo",
    "verifique se você é humano", "prove you're human", "i'm not a robot",
)


def detectar_sinal_bloqueio(status: Optional[int] = None, url: str = "",
                            titulo: str = "") -> Optional[str]:
    """Classifica sinal de bloqueio: http_403|http_429|checkpoint|captcha|None.

    Conservador contra falso positivo: só segmentos de caminho exatos
    (/checkpoint, /challenge, /captcha...) e frases fortes de título —
    a palavra solta em título/URL de conteúdo não dispara.
    """
    if status == 403:
        return "http_403"
    if status == 429:
        return "http_429"
    if url:
        try:
            parsed = urlparse(str(url))
            path = parsed.path.lower()
            host = (parsed.hostname or "").lower()
        except Exception:
            path, host = "", ""
        # Fluxo normal de login do Google NÃO é checkpoint: a página de
        # senha esperada (/v3/signin/challenge/pwd) disparava o freio e
        # congelava o slot no meio do login autorizado (2026-12-12).
        # Só o caminho de autenticação do accounts.google.com é isento;
        # /checkpoint e challenge de qualquer outro host seguem freando.
        if host == "accounts.google.com" and (
                "/signin/" in path or path.endswith("/servicelogin")):
            return None
        segmentos = [s for s in path.split("/") if s]
        if any(s in _SEGMENTOS_CAPTCHA for s in segmentos):
            return "captcha"
        if any(s in _SEGMENTOS_CHECKPOINT for s in segmentos):
            return "checkpoint"
    t = str(titulo or "").strip().lower()
    if t:
        if any(frase in t for frase in _TITULOS_CAPTCHA):
            return "captcha"
        if any(frase in t for frase in _TITULOS_CHECKPOINT):
            return "checkpoint"
    return None


# ---------------------------------------------------------------- quarentena

def carregar_quarentena() -> List[Dict[str, Any]]:
    """Lê quarentena_proxies.json (entradas com ip_porta null não casam)."""
    try:
        data = json.loads(QUARENTENA_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    entradas = data.get("proxies") if isinstance(data, dict) else data
    return [e for e in (entradas or []) if isinstance(e, dict)]


def proxy_em_quarentena(ip_porta: Any) -> bool:
    """True se o IP (host) consta queimado na quarentena, em qualquer porta.

    Proxy queimado nunca vai para social; pool social é exclusivo.
    Entradas com ip_porta null (IP exato desconhecido) nunca casam.
    """
    alvo = _host_porta(ip_porta)
    if not alvo:
        return False
    alvo_host = alvo.split(":")[0]
    for entrada in carregar_quarentena():
        if str(entrada.get("status") or "").lower() not in ("queimado", "quarentena"):
            continue
        registrado = _host_porta(entrada.get("ip_porta") or "")
        if registrado and registrado.split(":")[0] == alvo_host:
            return True
    return False


# ---------------------------------------------------------------- jitter

def jitter_postagem(conta_id: Any, dia_iso: str, janela_min: int = 90) -> int:
    """Offset em minutos [0, janela_min], determinístico por conta+dia.

    Mesmo conta+dia = mesmo offset (reprodutível/auditável); dia ou conta
    diferentes = offset diferente. Nunca horário cravado igual todo dia.
    """
    janela = max(0, int(janela_min))
    digest = hashlib.sha256(f"jitter|{conta_id}|{dia_iso}".encode("utf-8")).hexdigest()
    return int(digest[:12], 16) % (janela + 1)


def horarios_dessincronizados(conta_ids: Iterable[Any], base_minutos: int,
                              janela_min: int = 90) -> Dict[Any, int]:
    """Horário (minutos) por conta, todos distintos dentro da janela.

    Offset desejado por hash da conta; colisão resolve por sondagem
    circular dentro da janela. Janela menor que nº de contas-1 é erro:
    dessincronizar de verdade exige janela suficiente.
    """
    ids = list(conta_ids)
    janela = int(janela_min)
    if janela < max(0, len(ids) - 1):
        raise ValueError(
            f"janela_min={janela} insuficiente para {len(ids)} canais "
            "com minutos distintos"
        )
    ocupados = set()
    resultado: Dict[Any, int] = {}
    for conta_id in sorted(ids, key=lambda c: str(c)):
        digest = hashlib.sha256(f"dessync|{conta_id}".encode("utf-8")).hexdigest()
        desejado = int(digest[:12], 16) % (janela + 1)
        offset = desejado
        while offset in ocupados:
            offset = (offset + 1) % (janela + 1)
        ocupados.add(offset)
        resultado[conta_id] = int(base_minutos) + offset
    return resultado
