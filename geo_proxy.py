#!/usr/bin/env python3
"""Geolocalização multi-fonte do IP de saída do proxy (fail-closed).

Lição de 2026-12-12: o IP de saída do slot 1 geolocalizava São Paulo
em ip-api.com/ipwho.is/ipinfo, mas o Google localizou Hale Center, TX,
EUA no prompt de login, e db-ip/ipapi.com dizem EUA. Fonte única mente
por omissão: bases de geolocalização de IP residencial discordam, e a
plataforma usa a base dela, não a nossa.

Regra: consultar >=3 fontes independentes; divergência de PAÍS ou de
FUSO entre fontes (ou contra o timezone configurado) = INCOERENTE
fail-closed, não logar. Menos de 2 fontes respondendo = INDETERMINADO,
também fail-closed. Coerente = timezone/locale derivados do consenso
das fontes, não do mapa.

Sem credencial aqui: só o IP de saída (público) vai nas consultas.
"""

import json
import urllib.request
from typing import Any, Callable, Dict, List, Optional

# Locale por país (só os prováveis; resto mantém o configurado).
_LOCALE_POR_PAIS = {
    "BR": "pt-BR", "US": "en-US", "PT": "pt-PT", "ES": "es-ES",
    "MX": "es-MX", "AR": "es-AR", "GB": "en-GB", "DE": "de-DE",
    "FR": "fr-FR", "IT": "it-IT", "NL": "nl-NL", "CA": "en-CA",
}


def _get_json(url: str, timeout: float = 8.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "V5-Motor-Muse/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _fonte_ip_api(ip: str) -> Dict[str, Any]:
    d = _get_json(f"http://ip-api.com/json/{ip}?fields=status,countryCode,regionName,city,timezone")
    if d.get("status") != "success":
        raise ValueError("ip-api sem sucesso")
    return {"fonte": "ip-api.com", "pais": d.get("countryCode"),
            "regiao": d.get("regionName"), "cidade": d.get("city"),
            "timezone": d.get("timezone")}


def _fonte_ipwho(ip: str) -> Dict[str, Any]:
    d = _get_json(f"https://ipwho.is/{ip}")
    if not d.get("success"):
        raise ValueError("ipwho.is sem sucesso")
    tz = d.get("timezone") or {}
    return {"fonte": "ipwho.is", "pais": d.get("country_code"),
            "regiao": d.get("region"), "cidade": d.get("city"),
            "timezone": tz.get("id") if isinstance(tz, dict) else None}


def _fonte_ipinfo(ip: str) -> Dict[str, Any]:
    d = _get_json(f"https://ipinfo.io/{ip}/json")
    if not d.get("country"):
        raise ValueError("ipinfo sem país")
    return {"fonte": "ipinfo.io", "pais": d.get("country"),
            "regiao": d.get("region"), "cidade": d.get("city"),
            "timezone": d.get("timezone")}


def _fonte_dbip(ip: str) -> Dict[str, Any]:
    d = _get_json(f"https://api.db-ip.com/v2/free/{ip}")
    if not d.get("countryCode"):
        raise ValueError("db-ip sem país")
    return {"fonte": "db-ip.com", "pais": d.get("countryCode"),
            "regiao": d.get("stateProv"), "cidade": d.get("city"),
            "timezone": None}  # db-ip free não dá timezone


FONTES_PADRAO: List[Callable[[str], Dict[str, Any]]] = [
    _fonte_ip_api, _fonte_ipwho, _fonte_ipinfo, _fonte_dbip,
]


def avaliar_geo(fontes: List[Dict[str, Any]],
                timezone_esperado: str = "") -> Dict[str, Any]:
    """Veredito puro a partir das respostas das fontes (testável sem rede).

    coerente: >=2 fontes, mesmo país, timezones (quando presentes)
    iguais entre si e com o esperado. timezone/locale derivados do
    consenso. Qualquer divergência de país/fuso = incoerente.
    """
    validas = [f for f in (fontes or []) if f and f.get("pais")]
    paises = sorted({str(f["pais"]).upper() for f in validas})
    fusos = sorted({str(f["timezone"]) for f in validas if f.get("timezone")})
    base = {"fontes": validas, "paises": paises, "fusos": fusos,
            "timezone_esperado": timezone_esperado or None}
    if len(validas) < 2:
        return {**base, "status": "indeterminado", "coerente": False,
                "timezone": None, "locale": None,
                "motivo": f"só {len(validas)} fonte(s) de geo responderam; "
                          "sem confirmação multi-fonte não loga (fail-closed)"}
    if len(paises) > 1:
        detalhe = "; ".join(
            f"{f['fonte']}={f.get('cidade') or '?'}/{f['pais']}" for f in validas)
        return {**base, "status": "incoerente", "coerente": False,
                "timezone": None, "locale": None,
                "motivo": f"fontes divergem de país ({', '.join(paises)}): {detalhe}"}
    if len(fusos) > 1:
        return {**base, "status": "incoerente", "coerente": False,
                "timezone": None, "locale": None,
                "motivo": f"fontes divergem de fuso ({', '.join(fusos)})"}
    fuso = fusos[0] if fusos else None
    if fuso and timezone_esperado and fuso != timezone_esperado:
        return {**base, "status": "incoerente", "coerente": False,
                "timezone": fuso, "locale": None,
                "motivo": f"fuso real das fontes {fuso} != configurado "
                          f"{timezone_esperado}; fingerprint incoerente"}
    if not fuso and timezone_esperado:
        # País bate mas nenhuma fonte deu fuso: não dá para derivar nem
        # confirmar o fuso configurado. Fail-closed.
        return {**base, "status": "indeterminado", "coerente": False,
                "timezone": None, "locale": None,
                "motivo": "nenhuma fonte retornou timezone; fuso não confirmado"}
    pais = paises[0]
    return {**base, "status": "coerente", "coerente": True,
            "timezone": fuso or timezone_esperado or None,
            "locale": _LOCALE_POR_PAIS.get(pais),
            "pais": pais,
            "motivo": f"{len(validas)} fontes concordam: {pais}"
                      + (f", {fuso}" if fuso else "")}


def verificar_geo_ip(ip: str, timezone_esperado: str = "",
                     fontes: Optional[List[Callable]] = None) -> Dict[str, Any]:
    """Consulta as fontes para o IP de saída e devolve o veredito.

    Fonte que falha (rede/rate-limit) sai da conta; o veredito exige
    >=2 respostas concordando (ver avaliar_geo)."""
    respostas = []
    erros = []
    for fn in (fontes if fontes is not None else FONTES_PADRAO):
        try:
            respostas.append(fn(ip))
        except Exception as exc:  # fonte fora não derruba as outras
            erros.append(f"{getattr(fn, '__name__', 'fonte')}: {type(exc).__name__}")
    veredito = avaliar_geo(respostas, timezone_esperado)
    veredito["ip"] = ip
    veredito["erros_fontes"] = erros
    return veredito
