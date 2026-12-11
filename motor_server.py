#!/usr/bin/env python3
"""Motor V5 Linux Server (:5055) v1.4.0 — proxy fail-closed assertivo, anti-rotacao, freio 403/429/checkpoint, fingerprint nativo coerente."""

import asyncio
import base64
import functools
import hashlib
import html as _html
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright, BrowserContext, Page, Playwright
from playwright_stealth import Stealth
from pydantic import BaseModel

# undetected-chromedriver: lança o Chrome real com patches anti-detecção
# (o Google bloqueia o Chromium/Playwright com "navegador não seguro").
# O Motor V5 conecta o Playwright a esse Chrome via CDP e mantém a API
# existente (navigate/click/type/eval/screenshot) sem mudança.
_UC_CDP_PORT_BASE = int(os.environ.get("MOTOR_V5_UC_CDP_PORT_BASE", "9220"))


def _sanitize_bloated_preferences(chrome_dir: Path) -> None:
    """Remove manifesto de extensão inchado que trava a abertura do Chrome.

    Caso real (slot 1, 2026-12-11): Preferences com 1,2 GB, quase tudo no
    manifesto da extensão Google Docs off-line; o Chrome não criava sessão
    (renderer disconnected) e a VM pesava. A extensão padrão é recriada
    pelo Chrome; cookies/sessão ficam em arquivos próprios e não são
    tocados. Só age acima de 20 MB e só remove entradas de extensão cujo
    manifesto serializado passa de 1 MB.
    """
    prefs = chrome_dir / "Default" / "Preferences"
    try:
        if not prefs.exists() or prefs.stat().st_size < 20 * 1024 * 1024:
            return
        data = json.loads(prefs.read_text(encoding="utf-8", errors="replace"))
        settings = ((data.get("extensions") or {}).get("settings") or {})
        removed = []
        for ext_id, entry in list(settings.items()):
            manifest = entry.get("manifest") if isinstance(entry, dict) else None
            if manifest is not None and len(json.dumps(manifest)) > 1024 * 1024:
                removed.append(ext_id)
                del settings[ext_id]
        if not removed:
            return
        tmp = prefs.with_suffix(".tmp-motor-v5")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(prefs)
        print(
            f"[motor-v5] Preferences inchado saneado: removidas {len(removed)} "
            "extensões com manifesto gigante (Chrome recria as padrão).",
            flush=True,
        )
    except Exception as exc:
        print(f"[motor-v5] saneamento de Preferences falhou: {exc}", flush=True)


_XVFB_PROC: Optional[subprocess.Popen] = None


def _ensure_display() -> None:
    """Garante DISPLAY para o Chrome headed (MOTOR_V5_HEADLESS=false).

    Bug real (2026-12-11): start.sh manual não tinha display (só o run.sh
    do systemd usa xvfb-run); o Chrome headed morria na largada e o
    selenium só desistia ~60s depois com 'cannot connect to chrome'.
    Sem DISPLAY, sobe um Xvfb próprio (primeiro display livre 99-120) e
    aponta o processo para ele. Sem Xvfb instalado, erro claro e rápido
    em vez de 60s de timeout opaco.
    """
    global _XVFB_PROC
    if os.environ.get("DISPLAY"):
        return
    if _XVFB_PROC is not None and _XVFB_PROC.poll() is None:
        return
    xvfb = shutil.which("Xvfb")
    if not xvfb:
        raise RuntimeError(
            "SEM_DISPLAY: MOTOR_V5_HEADLESS=false mas nao ha DISPLAY nem Xvfb "
            "instalado. Instale o xvfb ou use MOTOR_V5_HEADLESS=true."
        )
    for num in range(99, 121):
        if Path(f"/tmp/.X11-unix/X{num}").exists() or Path(f"/tmp/.X{num}-lock").exists():
            continue
        proc = subprocess.Popen(
            [xvfb, f":{num}", "-screen", "0", "1920x1200x24"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(50):
            if Path(f"/tmp/.X11-unix/X{num}").exists():
                os.environ["DISPLAY"] = f":{num}"
                _XVFB_PROC = proc
                print(f"[motor-v5] Xvfb proprio em DISPLAY=:{num} (Chrome headed sem display)", flush=True)
                return
            if proc.poll() is not None:
                break
            time.sleep(0.1)
    raise RuntimeError("SEM_DISPLAY: Xvfb nao subiu em nenhum display 99-120.")


def _launch_uc_chrome(slot_id: int, chrome_dir: Path, fp: Dict[str, Any], fwd_url: str, headless: bool):
    """Lança o Chrome real via undetected-chromedriver (síncrono; rodar em thread).
    Retorna (driver, cdp_port). O driver precisa ser guardado para fechar depois."""
    import undetected_chromedriver as uc

    if not headless:
        _ensure_display()
    _sanitize_bloated_preferences(chrome_dir)
    cdp_port = _UC_CDP_PORT_BASE + slot_id
    opts = uc.ChromeOptions()
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    opts.add_argument("--enforce-webrtc-ip-permission-check")
    # Desenho C# do PC: QUIC e DNS prefetch desligados (sem vazamento
    # fora do proxy).
    opts.add_argument("--disable-quic")
    opts.add_argument("--dns-prefetch-disable")
    locale = fp.get('locale') or 'pt-BR'
    opts.add_argument(f"--lang={locale}")
    # Coerencia nativa: navigator.languages/Accept-Language no locale do
    # proxy (sem isto o Chrome da VM expoe en-US com timezone de SP).
    opts.add_argument(f"--accept-lang={locale},{locale.split('-')[0]},en-US,en")
    opts.add_argument(f"--window-size={fp['viewport']['width']},{fp['viewport']['height']}")
    # native_coherent (padrao): UA NATIVO do Chrome real, sem --user-agent,
    # para UA/Sec-CH-UA/userAgentData/TLS baterem. --user-agent de lista
    # so em game_spoof explicito (opcao desligada p/ canais).
    if fp.get("identity_mode") == "game_spoof" and fp.get("user_agent"):
        opts.add_argument(f"--user-agent={fp['user_agent']}")
    if fwd_url:
        opts.add_argument(f"--proxy-server={fwd_url}")
        opts.add_argument("--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1")
    chrome_bin = os.environ.get("MOTOR_V5_CHROME_BIN", "/usr/bin/google-chrome")
    # driver_executable_path aponta para o chromedriver já baixado e
    # patchado: sem ele, o undetected-chromedriver baixa o driver via
    # urllib a cada start e o download falha nesta rede (incompleto).
    uc_driver_path = os.environ.get(
        "MOTOR_V5_UC_DRIVER",
        os.path.expanduser("~/.local/share/undetected_chromedriver/undetected_chromedriver"),
    )
    driver = uc.Chrome(
        options=opts,
        user_data_dir=str(chrome_dir),
        browser_executable_path=chrome_bin if os.path.exists(chrome_bin) else None,
        driver_executable_path=uc_driver_path if os.path.exists(uc_driver_path) else None,
        port=cdp_port,
        headless=headless,
        use_subprocess=True,
    )
    return driver, cdp_port

from fingerprint import build_stealth_init_script, get_slot_profile_dir, load_or_create_fingerprint
from proxy_guard import ensure_local_forwarder, load_slots, parse_proxy_url, resolve_slot_proxy, save_slot_config, verify_proxy_exit
from regras_proxy import (
    FreioAtivoError,
    detectar_sinal_bloqueio,
    estado_freio,
    liberar_freio,
    registrar_freio,
    verificar_liberado,
)

BASE_DIR = Path(__file__).resolve().parent
SCREENSHOTS_DIR = BASE_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Motor V5 Linux (Muse VM)", version="1.4.0")

_PW: Optional[Playwright] = None
_SLOTS: Dict[int, Dict[str, Any]] = {}
_LOCK = asyncio.Lock()
# Lock por slot: serializa as operacoes que mexem na pagina (navegar,
# clicar, digitar, resize, captura). Sem ele, dois clientes (janela +
# agente) intercalam comandos no meio um do outro e disputam o viewport
# em silencio; a criacao da sessao CDP tambem corria em dobro.
_OP_LOCKS: Dict[int, asyncio.Lock] = {}


def _op_lock(slot_id: int) -> asyncio.Lock:
    lock = _OP_LOCKS.get(int(slot_id))
    if lock is None:
        lock = asyncio.Lock()
        _OP_LOCKS[int(slot_id)] = lock
    return lock


def _serialized(fn):
    """Serializa operacoes de pagina por slot (dois clientes nao intercalam)."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        slot_id = kwargs.get("accountId")
        if slot_id is None and args:
            slot_id = getattr(args[0], "accountId", 1)
        async with _op_lock(int(slot_id or 1)):
            return await fn(*args, **kwargs)

    return wrapper


class SlotMortoError(RuntimeError):
    """Slot registrado mas Chrome/contexto morreu (zumbi). Reabrir resolve."""


def _sanitize_error(exc: Any, limite: int = 300) -> str:
    """Mensagem de erro curta e sem credencial/stacktrace para a API.

    O selenium devolve stacktrace com enderecos hex; o httpx pode ecoar a
    URL do proxy com usuario:senha. Nada disso vai para o cliente/log.
    """
    texto = str(exc or "").strip()
    texto = re.sub(r"(://)[^/@\s]+@", r"\1***@", texto)
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    uteis = [l for l in linhas if not l.startswith("#") and "Stacktrace" not in l]
    return (" ".join(uteis) if uteis else texto)[:limite]


def _viewport_real(*candidatos: Any) -> Dict[str, int]:
    """Primeiro viewport com dimensoes > 0; {0,0} se nenhum presta.

    Bug do 0x0: page.viewport_size de contexto via CDP volta {0,0} depois
    de navegar e vencia o viewport real guardado na telemetria.
    """
    for cand in candidatos:
        if isinstance(cand, dict):
            w = int(cand.get("width") or 0)
            h = int(cand.get("height") or 0)
            if w > 0 and h > 0:
                return {"width": w, "height": h}
    return {"width": 0, "height": 0}


def _slot_alive(info: Optional[Dict[str, Any]]) -> bool:
    """True se o slot tem aba aberta de verdade (nao e zumbi)."""
    if not info:
        return False
    try:
        browser = info.get("browser")
        if browser is not None and not browser.is_connected():
            return False
        return any(not p.is_closed() for p in info["context"].pages)
    except Exception:
        return False

# Telemetria real da VM. O amostrador lê /proc uma vez por segundo e guarda
# três minutos de histórico para os sparklines da janela. CPU é calculada
# pelo delta dos contadores de /proc/stat; a primeira amostra, sem delta,
# sai como null (nunca um número inventado).
_MACHINE_HISTORY: deque = deque(maxlen=180)
_MACHINE_PREV_CPU: Optional[Dict[str, int]] = None
_MACHINE_LATEST: Optional[Dict[str, Any]] = None
_TELEMETRY_TASK: Optional[asyncio.Task] = None


class NavigateReq(BaseModel):
    accountId: int = 1
    url: str


class NavActionReq(BaseModel):
    accountId: int = 1


class EvalReq(BaseModel):
    accountId: int = 1
    script: str


class EvalFrameReq(BaseModel):
    accountId: int = 1
    frame_url_contains: str
    script: str


class ClickReq(BaseModel):
    accountId: int = 1
    x: float = 0
    y: float = 0
    selector: Optional[str] = None
    human: bool = True
    button: str = "left"
    click_count: int = 1


class TypeReq(BaseModel):
    accountId: int = 1
    text: str
    selector: Optional[str] = None
    human: bool = True
    clear_first: bool = False


class KeyReq(BaseModel):
    accountId: int = 1
    key: str


class ScrollReq(BaseModel):
    accountId: int = 1
    delta_x: float = 0
    delta_y: float = 0
    # Posicao (pixels do viewport) onde a rolagem acontece: a roda do mouse
    # e aplicada nesse ponto, para rolar a pagina — ou a area rolavel sob o
    # dedo — onde o usuario esta arrastando. Sem posicao, mantem o
    # comportamento antigo (roda onde o mouse estiver).
    x: Optional[float] = None
    y: Optional[float] = None


class ResizeReq(BaseModel):
    accountId: int = 1
    width: int = 1440
    height: int = 900
    # Identidade do cliente (janela/agente) para o lease de viewport:
    # quem redimensiona com client_id segura o viewport por 15s; outro
    # client_id pedindo tamanho diferente recebe 409 em vez de disputar
    # em silencio. Sem client_id = comportamento legado (sempre aplica).
    client_id: Optional[str] = None


class UploadReq(BaseModel):
    accountId: int = 1
    selector: str = "input[type='file']"
    file_paths: List[str]


class StartReq(BaseModel):
    accountId: int = 1
    url: str = "about:blank"
    proxy_url: str = ""
    proxy_mode: Optional[str] = None


class FreioLiberarReq(BaseModel):
    accountId: int = 1
    motivo: str = ""


class ImportCookiesReq(BaseModel):
    accountId: int = 1
    cookies: List[Dict[str, Any]]


async def _ensure_pw() -> Playwright:
    global _PW
    if _PW is None:
        _PW = await async_playwright().start()
    return _PW


def _pick_page(ctx: BrowserContext) -> Page:
    for p in reversed(ctx.pages):
        if not p.is_closed():
            return p
    raise SlotMortoError(
        "SLOT_MORTO: nenhuma aba aberta neste slot (Chrome caiu ou foi "
        "fechado). Reabra com POST /api/command/start."
    )


def _visible_locator(page: Page, selector: str):
    """Primeiro elemento VISIVEL do seletor.

    Por que: `locator(sel).first` pega o primeiro no DOM, que pode ser um
    duplicado oculto (ex.: campo de senha escondido em formulario duplo).
    Esperar esse oculto ficar visivel trava ate o timeout (era o HTTP 500
    do `type --clear`). O filtro `>> visible=true` resolve o primeiro
    elemento de fato visivel na tela.
    """
    return page.locator(f"{selector} >> visible=true").first


def _sanitize_slot_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Copia da configuracao do slot sem credencial (para respostas da API).

    Remove usuario/senha de qualquer proxy_url antes de expor via /api.
    """
    out = dict(cfg or {})
    url = str(out.get("proxy_url") or "")
    if url:
        try:
            p = urlparse(url)
            hostport = f"{p.hostname}:{p.port}" if p.port else (p.hostname or "")
            out["proxy_url"] = f"{p.scheme}://{hostport}" if hostport else ""
        except Exception:
            out["proxy_url"] = ""
    return out


def _read_cpu_counters() -> Optional[Dict[str, int]]:
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            first = fh.readline().split()
        if not first or first[0] != "cpu" or len(first) < 5:
            return None
        values = [int(v) for v in first[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        return {"idle": idle, "total": sum(values)}
    except Exception:
        return None


def _read_memory() -> Dict[str, Optional[float]]:
    data: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                parts = rest.strip().split()
                if parts and parts[0].isdigit():
                    data[key] = int(parts[0])  # KiB
    except Exception:
        pass
    total_kib = data.get("MemTotal")
    available_kib = data.get("MemAvailable", data.get("MemFree"))
    if not total_kib or available_kib is None:
        return {
            "memory_percent": None,
            "memory_used_mb": None,
            "memory_total_mb": None,
            "memory_available_mb": None,
        }
    used_kib = max(0, total_kib - available_kib)
    return {
        "memory_percent": round(used_kib * 100.0 / total_kib, 1),
        "memory_used_mb": round(used_kib / 1024.0, 1),
        "memory_total_mb": round(total_kib / 1024.0, 1),
        "memory_available_mb": round(available_kib / 1024.0, 1),
    }


def _sample_machine() -> Dict[str, Any]:
    global _MACHINE_PREV_CPU, _MACHINE_LATEST
    counters = _read_cpu_counters()
    cpu_percent: Optional[float] = None
    if counters is not None:
        if _MACHINE_PREV_CPU is not None:
            total_delta = counters["total"] - _MACHINE_PREV_CPU["total"]
            idle_delta = counters["idle"] - _MACHINE_PREV_CPU["idle"]
            if total_delta > 0:
                cpu_percent = round(
                    max(0.0, min(100.0, (total_delta - idle_delta) * 100.0 / total_delta)), 1
                )
        _MACHINE_PREV_CPU = counters
    load1: Optional[float] = None
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as fh:
            load1 = round(float(fh.read().split()[0]), 2)
    except Exception:
        pass
    sample = {
        "t": round(time.time(), 3),
        "cpu_percent": cpu_percent,
        **_read_memory(),
        "load1": load1,
        "cpu_count": os.cpu_count(),
    }
    _MACHINE_LATEST = sample
    _MACHINE_HISTORY.append(sample)
    return sample


async def _telemetry_sampler() -> None:
    while True:
        try:
            _sample_machine()
        except Exception:
            pass
        await asyncio.sleep(1.0)


def _ensure_telemetry_sampler() -> None:
    global _TELEMETRY_TASK
    if _TELEMETRY_TASK is None or _TELEMETRY_TASK.done():
        if _MACHINE_LATEST is None:
            _sample_machine()
        _TELEMETRY_TASK = asyncio.create_task(_telemetry_sampler())


def _slot_telemetry(slot_id: int) -> Dict[str, Any]:
    info = _SLOTS.get(slot_id)
    cfg = load_slots().get(str(slot_id)) or {}
    try:
        freio = estado_freio(slot_id)
    except Exception:
        freio = {"ativo": False}
    if not info:
        return {
            "accountId": slot_id,
            "account_name": cfg.get("name"),
            "running": False,
            "loading": False,
            "can_go_back": False,
            "can_go_forward": False,
            "freio": freio,
        }
    tel = info.get("telemetry") or {}
    vivo = _slot_alive(info)
    try:
        page = _pick_page(info["context"])
        url = page.url
        # Telemetria (innerWidth conferido) vence; viewport_size do CDP
        # volta {0,0} apos navegar e nao pode apagar o tamanho real.
        viewport = _viewport_real(tel.get("viewport"), page.viewport_size)
    except Exception:
        url = tel.get("url") or ""
        viewport = _viewport_real(tel.get("viewport"))
    shot_times = list(tel.get("screenshot_times") or [])
    capture_fps: Optional[float] = None
    # FPS velho nao finge vivo: sem captura nos ultimos 10s, volta null.
    if (
        len(shot_times) >= 2
        and shot_times[-1] > shot_times[0]
        and time.time() - shot_times[-1] <= 10
    ):
        capture_fps = round((len(shot_times) - 1) / (shot_times[-1] - shot_times[0]), 2)
    history = tel.get("history") or []
    history_index = int(tel.get("history_index") or 0)
    return {
        "accountId": slot_id,
        "account_name": cfg.get("name"),
        # Zumbi nao finge vivo: Chrome morto = running False + dead True
        # (os ultimos valores conhecidos vao marcados como stale).
        "running": vivo,
        "dead": not vivo,
        "stale": not vivo,
        "url": url,
        "title": tel.get("title"),
        "exit_ip": info.get("exit_ip"),
        "proxy_host": info.get("proxy_host"),
        "proxy_mode": info.get("proxy_mode"),
        "proxy_state": info.get("proxy_state"),
        "proxy_verified_at": info.get("proxy_verified_at"),
        "fail_closed": info.get("proxy_mode") == "proxy",
        "loading": bool(tel.get("loading")),
        "can_go_back": history_index > 0,
        "can_go_forward": history_index < len(history) - 1,
        "viewport": viewport,
        "viewport_owner": info.get("viewport_owner"),
        "viewport_generation": int(info.get("viewport_generation") or 0),
        "uptime_sec": round(time.time() - info["started_at"], 1),
        "last_navigation_ms": tel.get("last_navigation_ms"),
        "last_navigation_at": tel.get("last_navigation_at"),
        "page_response_ms": tel.get("page_response_ms"),
        "page_load_ms": tel.get("page_load_ms"),
        "last_error": tel.get("last_error"),
        "capture_fps": capture_fps,
        "last_capture_ms": tel.get("last_capture_ms"),
        "last_frame_bytes": tel.get("last_frame_bytes"),
        "last_frame_quality": tel.get("last_frame_quality"),
        "last_frame_scale": tel.get("last_frame_scale"),
        "last_frame_at": tel.get("last_frame_at"),
        "last_interaction_at": tel.get("last_interaction_at"),
        "freio": freio,
    }


def _telemetry_payload(slot_id: int = 1, include_history: bool = True, since: float = 0) -> Dict[str, Any]:
    _ensure_telemetry_sampler()
    sampled_at = (_MACHINE_LATEST or {}).get("t")
    sample_age = round(time.time() - sampled_at, 2) if sampled_at else None
    payload: Dict[str, Any] = {
        "status": "OK",
        "online": True,
        "sampled_at": sampled_at,
        # Numero velho nao finge vivo: idade da amostra + flag de stale
        # (amostrador e de 1s; >3s = algo travou).
        "sample_age_sec": sample_age,
        "stale": sample_age is None or sample_age > 3,
        "machine": _MACHINE_LATEST,
        "slot": _slot_telemetry(slot_id),
    }
    if include_history:
        payload["history"] = [h for h in _MACHINE_HISTORY if h["t"] > since]
    return payload


def _new_slot_telemetry(url: str = "", viewport: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "url": url,
        "title": None,
        "loading": False,
        "history": [url] if url else [],
        "history_index": 0,
        "last_navigation_ms": None,
        "last_navigation_at": None,
        "page_response_ms": None,
        "page_load_ms": None,
        "last_error": None,
        "screenshot_times": deque(maxlen=30),
        "last_capture_ms": None,
        "last_frame_bytes": None,
        "last_frame_quality": None,
        "last_frame_scale": None,
        "last_frame_at": None,
        "last_frame_hash": None,
        "last_interaction_at": None,
        "viewport": _viewport_real(viewport),
    }


def _record_history(slot_id: int, url: str) -> None:
    info = _SLOTS.get(slot_id)
    if not info or not url:
        return
    tel = info.setdefault("telemetry", _new_slot_telemetry())
    tel["url"] = url
    history = tel.setdefault("history", [])
    index = int(tel.get("history_index") or 0)
    if history and index < len(history) and history[index] == url:
        return
    if index > 0 and history[index - 1] == url:
        tel["history_index"] = index - 1
        return
    if index + 1 < len(history) and history[index + 1] == url:
        tel["history_index"] = index + 1
        return
    del history[index + 1 :]
    history.append(url)
    tel["history_index"] = len(history) - 1


def _mark_interaction(slot_id: int) -> None:
    info = _SLOTS.get(slot_id)
    if info:
        info.setdefault("telemetry", _new_slot_telemetry())["last_interaction_at"] = round(
            time.time(), 3
        )


def _registrar_sinal_bloqueio(slot_id: int, tipo: str, detalhe: str, url: str) -> None:
    """Freio + telemetria ao detectar 403/429/checkpoint/captcha.

    Regra do PC: 403/checkpoint/captcha congela ate liberacao manual;
    429 backoff de horas. Nunca relogar nem rotacionar proxy.
    """
    try:
        host = urlparse(url or "").hostname or ""
        estado = registrar_freio(slot_id, tipo, detalhe=detalhe, host=host)
    except Exception:
        return
    info = _SLOTS.get(slot_id)
    if info:
        tel = info.setdefault("telemetry", _new_slot_telemetry())
        tel["freio"] = estado
        tel["last_error"] = f"FREIO {tipo} em {host or url}"[:300]
    print(f"[motor-v5] FREIO slot #{slot_id}: {tipo} em {host or url}", flush=True)


def _attach_page_telemetry(slot_id: int, page: Page) -> None:
    def on_navigated(frame) -> None:
        try:
            if frame == page.main_frame:
                info = _SLOTS.get(slot_id)
                if info:
                    info.setdefault("telemetry", _new_slot_telemetry())["loading"] = True
                _record_history(slot_id, frame.url)
                tipo = detectar_sinal_bloqueio(None, frame.url, "")
                if tipo in ("checkpoint", "captcha"):
                    _registrar_sinal_bloqueio(
                        slot_id, tipo, f"navegou para {frame.url}", frame.url)
        except Exception:
            pass

    def on_response(response) -> None:
        try:
            if response.frame != page.main_frame:
                return
            if response.request.resource_type != "document":
                return
            tipo = detectar_sinal_bloqueio(response.status, response.url, "")
            if tipo in ("http_403", "http_429"):
                _registrar_sinal_bloqueio(
                    slot_id, tipo, f"HTTP {response.status} {response.url}",
                    response.url)
        except Exception:
            pass

    def on_loaded(_page=None) -> None:
        info = _SLOTS.get(slot_id)
        if info:
            info.setdefault("telemetry", _new_slot_telemetry())["loading"] = False

    page.on("framenavigated", on_navigated)
    page.on("response", on_response)
    page.on("domcontentloaded", on_loaded)
    page.on("load", on_loaded)


async def _record_page_timing(slot_id: int, page: Page) -> None:
    info = _SLOTS.get(slot_id)
    if not info:
        return
    tel = info.setdefault("telemetry", _new_slot_telemetry())
    # Coleta de timing com teto: em pagina pesada o evaluate ja segurou a
    # resposta da navegacao por ~1,7s alem do tempo de navegar.
    try:
        timing = await asyncio.wait_for(
            page.evaluate(
                """() => {
                  const nav = performance.getEntriesByType('navigation')[0];
                  if (!nav) return null;
                  return {
                    response_ms: nav.responseStart > 0 ? Math.round(nav.responseStart) : null,
                    load_ms: nav.domContentLoadedEventEnd > 0
                      ? Math.round(nav.domContentLoadedEventEnd) : null,
                    iw: innerWidth, ih: innerHeight
                  };
                }"""
            ),
            timeout=2.0,
        )
        if isinstance(timing, dict):
            tel["page_response_ms"] = timing.get("response_ms")
            tel["page_load_ms"] = timing.get("load_ms")
            vp = _viewport_real({"width": timing.get("iw"), "height": timing.get("ih")})
            if vp["width"] > 0:
                tel["viewport"] = vp
    except Exception:
        tel["page_response_ms"] = None
        tel["page_load_ms"] = None
    try:
        tel["title"] = await asyncio.wait_for(page.title(), timeout=2.0)
    except Exception:
        pass
    tel["url"] = page.url
    # Nunca sobrescrever o viewport real com o {0,0} do viewport_size CDP.
    tel["viewport"] = _viewport_real(tel.get("viewport"), page.viewport_size)
    _record_history(slot_id, page.url)


async def _refresh_slot_state(slot_id: int) -> None:
    """Confere readyState/URL/título reais antes de servir telemetria.

    Páginas SPA disparam framenavigated em pushState sem um novo evento
    load; sem esta conferência o indicador ficaria 'carregando' para sempre.
    """
    info = _SLOTS.get(slot_id)
    if not info:
        return
    tel = info.setdefault("telemetry", _new_slot_telemetry())
    try:
        page = _pick_page(info["context"])
        state = await page.evaluate(
            "() => ({readyState: document.readyState, url: location.href, "
            "title: document.title, innerWidth, innerHeight})"
        )
        if isinstance(state, dict):
            tel["loading"] = state.get("readyState") != "complete"
            tel["url"] = state.get("url") or page.url
            tel["title"] = state.get("title")
            if state.get("innerWidth") and state.get("innerHeight"):
                tel["viewport"] = {
                    "width": int(state["innerWidth"]),
                    "height": int(state["innerHeight"]),
                }
            _record_history(slot_id, tel["url"])
    except Exception:
        pass


async def _navigate_timed(slot_id: int, page: Page, action: str, url: str = "") -> Dict[str, Any]:
    info = _SLOTS.get(slot_id)
    tel = info.setdefault("telemetry", _new_slot_telemetry()) if info else _new_slot_telemetry()
    if not (action == "goto" and url == "about:blank"):
        # Freio ativo recusa navegar — inclusive voltar/avancar/recarregar
        # (recarregar batia de novo no host bloqueado e furava o freio;
        # provado em simulacao local 403). about:blank sempre liberado p/
        # estacionar a janela. Erro claro: FREIO_ATIVO.
        verificar_liberado(slot_id)
    tel["loading"] = True
    tel["last_error"] = None
    started = time.perf_counter()
    moved = True
    before_url = page.url
    try:
        if action == "goto":
            await _goto_verified(page, url)
        elif action == "back":
            moved = await page.go_back(wait_until="commit", timeout=15000) is not None
            if moved:
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
        elif action == "forward":
            moved = await page.go_forward(wait_until="commit", timeout=15000) is not None
            if moved:
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
        elif action == "reload":
            await page.reload(wait_until="commit", timeout=15000)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass
        else:
            raise ValueError(f"acao de navegacao desconhecida: {action}")
    except Exception as exc:
        tel["last_error"] = str(exc)[:300]
        raise
    finally:
        tel["last_navigation_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
        tel["last_navigation_at"] = round(time.time(), 3)
        tel["loading"] = False
    await _record_page_timing(slot_id, page)
    sinal_bloqueio = None
    if action == "goto" and url and url != "about:blank":
        sinal_bloqueio = detectar_sinal_bloqueio(
            None, page.url, tel.get("title") or "")
        if sinal_bloqueio in ("checkpoint", "captcha"):
            _registrar_sinal_bloqueio(
                slot_id, sinal_bloqueio,
                f"pos-navegacao {page.url} titulo={tel.get('title')!r}",
                page.url)
    if action in ("back", "forward"):
        # go_back/go_forward com wait_until=commit podem devolver None em
        # navegação same-document mesmo tendo mudado a URL.
        moved = moved or page.url != before_url
    return {
        "status": "OK",
        "accountId": slot_id,
        "action": action,
        "moved": moved,
        "url": page.url,
        "title": tel.get("title"),
        "navigation_ms": tel.get("last_navigation_ms"),
        "sinal_bloqueio": sinal_bloqueio,
        "freio": estado_freio(slot_id),
        "telemetry": _telemetry_payload(slot_id, include_history=False),
    }


_CHAINS: Dict[int, subprocess.Popen] = {}


def _port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=1.5):
            return True
    except OSError:
        return False


def _chain_saude(port: int, timeout: float = 15.0) -> bool:
    """Aguarda GET /saude da cadeia local responder 200."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/saude", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _ensure_chain(slot_id: int, proxy_url: str) -> None:
    """Garante a cadeia local de encadeamento (proxy_cadeia.py) quando o
    proxy do slot aponta para um endereco de loopback sem ninguem ouvindo.

    A cadeia faz: navegador -> 127.0.0.1:PORTA -> proxy de saida (egress)
    -> proxy Webshare -> destino. Sem ela, a VM nao alcanca o Webshare
    direto (a rede bloqueia TCP direto para o proxy de saida).

    O upstream (Webshare) vem SOMENTE de variavel de ambiente:
    V5_PROXY_URL (slot 1) ou V5_PROXY_URL_<N> (demais slots). As
    credenciais vao por ambiente (WEBSHARE_PROXY_USER/PASS), NUNCA na
    linha de comando nem em arquivo. Se a porta ja tem ouvinte, nao faz
    nada (respeita cadeia externa ja em execucao).
    """
    u = urlparse(proxy_url or "")
    host = (u.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost") or not u.port:
        return
    port = int(u.port)
    if _port_listening(port):
        return
    prev = _CHAINS.get(slot_id)
    if prev is not None and prev.poll() is None:
        return
    upstream = (
        os.environ.get(f"V5_PROXY_URL_{slot_id}")
        or (os.environ.get("V5_PROXY_URL") if int(slot_id) == 1 else "")
        or ""
    ).strip()
    if not upstream or "USUARIO:SENHA" in upstream or "IP_PROXY" in upstream:
        raise RuntimeError(
            f"FAIL_CLOSED_NO_CHAIN_UPSTREAM: Slot #{slot_id} aponta para cadeia local "
            f"127.0.0.1:{port} sem ninguem ouvindo e sem upstream configurado. "
            f"Configure V5_PROXY_URL_{slot_id} ou V5_PROXY_URL no .env."
        )
    parsed = parse_proxy_url(upstream)
    env = dict(os.environ)
    env["WEBSHARE_PROXY_USER"] = parsed["username"]
    env["WEBSHARE_PROXY_PASS"] = parsed["password"]
    upstream_hostport = f"{parsed['host']}:{parsed['port']}"
    proc = subprocess.Popen(
        [sys.executable, str(BASE_DIR / "proxy_cadeia.py"), "--port", str(port), "--upstream", upstream_hostport],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _CHAINS[slot_id] = proc
    if not _chain_saude(port, timeout=15.0):
        raise RuntimeError(
            f"FAIL_CLOSED_CHAIN_DOWN: cadeia local 127.0.0.1:{port} nao subiu para o slot #{slot_id}"
        )


async def _goto_verified(page, url: str) -> None:
    """Navega e garante que a página saiu do about:blank. Se a navegação
    não pegar (ex.: Chrome recém-lançado), tenta de novo uma vez."""
    await page.goto(url, wait_until="domcontentloaded", timeout=35000)
    try:
        if page.url in ("about:blank", ""):
            await page.goto(url, wait_until="domcontentloaded", timeout=35000)
    except Exception:
        pass


async def _apply_viewport(slot_id: int, page: Page, width: int, height: int,
                          client_id: Optional[str] = None) -> Dict[str, int]:
    """Aplica o viewport via CDP e confere o innerWidth real.

    page.set_viewport_size() NÃO muda o innerWidth de uma página vinda do
    Chrome via CDP (undetected-chromedriver): ele só guarda o valor, e a
    captura sai cortada/desproporcional (caso real 2026-12-11: resize para
    390x718, innerWidth continuava 1440x792). Emulation.setDeviceMetrics
    Override muda de verdade; conferimos e devolvemos o tamanho real.
    """
    info = _SLOTS.get(slot_id) or {}
    cdp = info.get("cdp_session")
    if cdp is None:
        cdp = await info["context"].new_cdp_session(page)
        info["cdp_session"] = cdp
    actual = {"width": width, "height": height}
    # mobile=true em pagina SEM meta viewport (new-tab, paginas simples)
    # cai no layout padrao de 980px (390x718 -> 980x1805 provado): se o
    # tamanho nao pegar, tenta de novo com mobile=false antes de desistir.
    tentativas = [int(width) <= 600, False] if int(width) <= 600 else [False, False]
    for mobile in tentativas:
        await cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": int(width),
                "height": int(height),
                "deviceScaleFactor": 1,
                "mobile": mobile,
            },
        )
        await asyncio.sleep(0.05)
        try:
            state = await page.evaluate("() => ({w: innerWidth, h: innerHeight})")
            actual = {"width": int(state["w"]), "height": int(state["h"])}
        except Exception:
            break
        if actual["width"] == int(width) and actual["height"] == int(height):
            break
    tel = info.setdefault("telemetry", _new_slot_telemetry(page.url))
    tel["viewport"] = actual
    # Lease/geracao: cliente detecta que outro assumiu o viewport.
    info["viewport_generation"] = int(info.get("viewport_generation") or 0) + 1
    if client_id:
        info["viewport_owner"] = client_id
        info["viewport_lease_until"] = time.time() + 15
    return actual


async def _cleanup_slot(item: Dict[str, Any]) -> None:
    """Fecha CDP/contexto/browser/driver de um slot, tolerando morto."""
    try:
        cdp = item.get("cdp_session")
        if cdp:
            await asyncio.wait_for(cdp.detach(), timeout=5)
    except Exception:
        pass
    try:
        await asyncio.wait_for(item["context"].close(), timeout=10)
    except Exception:
        pass
    try:
        browser = item.get("browser")
        if browser:
            await asyncio.wait_for(browser.close(), timeout=10)
    except Exception:
        pass
    try:
        uc_driver = item.get("uc_driver")
        if uc_driver:
            await asyncio.wait_for(asyncio.to_thread(uc_driver.quit), timeout=15)
    except Exception:
        pass


async def _start_slot(slot_id: int, url: str = "about:blank", proxy_url: str = "", proxy_mode: Optional[str] = None) -> Dict[str, Any]:
    async with _LOCK:
        existing = _SLOTS.get(slot_id)
        if existing and not _slot_alive(existing):
            # Auto-cura do zumbi: Chrome morreu mas o slot ficou registrado
            # (start devolvia 'nenhuma aba' para sempre). Limpa e reabre.
            print(f"[motor-v5] slot #{slot_id} zumbi detectado no start; limpando e reabrindo", flush=True)
            _SLOTS.pop(slot_id, None)
            await _cleanup_slot(existing)
            existing = None
        if existing:
            page = _pick_page(existing["context"])
            existing.setdefault("telemetry", _new_slot_telemetry(page.url))
            if not existing.get("telemetry_attached"):
                _attach_page_telemetry(slot_id, page)
                existing["telemetry_attached"] = True
            if url and url != "about:blank":
                await _navigate_timed(slot_id, page, "goto", url)
            return {
                "status": "OK",
                "accountId": slot_id,
                "already_running": True,
                "url": page.url,
                "exit_ip": existing["exit_ip"],
                "fingerprint": existing["fingerprint"],
                "telemetry": _telemetry_payload(slot_id, include_history=False),
            }

        if url and url != "about:blank":
            verificar_liberado(slot_id)
        proxy_info = resolve_slot_proxy(slot_id, override_proxy_url=proxy_url, proxy_mode=proxy_mode)
        # Se o proxy do slot e uma cadeia local sem ouvinte, sobe a cadeia
        # do proprio repo (proxy_cadeia.py) antes de verificar o IP.
        _ensure_chain(slot_id, proxy_info["url"])
        exit_ip = "DIRECT"
        fwd_url = ""
        proxy_state = "direct"
        proxy_verified_at = None
        if proxy_info["proxy_mode"] == "proxy":
            chk = await asyncio.to_thread(verify_proxy_exit, proxy_info["url"], proxy_info["expected_ip"], 12.0)
            exit_ip = chk["exit_ip"]
            proxy_state = "verified_on_open"
            proxy_verified_at = round(time.time(), 3)
            _, fwd_url = ensure_local_forwarder(slot_id, proxy_info)

        slots_cfg = load_slots()
        slot_cfg = dict(slots_cfg.get(str(slot_id)) or {})
        # Timezone/locale da geolocalizacao do proxy (cfg ou MAPA-CONTAS).
        slot_cfg.setdefault("timezone", proxy_info.get("timezone") or "America/Sao_Paulo")
        slot_cfg.setdefault("locale", proxy_info.get("locale") or "pt-BR")
        fp = load_or_create_fingerprint(slot_id, slot_cfg)
        pdir = get_slot_profile_dir(slot_id)
        chrome_dir = pdir / "chrome_data"
        chrome_dir.mkdir(parents=True, exist_ok=True)

        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--enforce-webrtc-ip-permission-check",
        ]
        if fwd_url:
            args.append(f"--proxy-server={fwd_url}")
            args.append("--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1")

        pw = await _ensure_pw()
        headless = os.environ.get("MOTOR_V5_HEADLESS", "true").strip().lower() != "false"
        # Lança o Chrome real via undetected-chromedriver (patches
        # anti-detecção) e conecta o Playwright via CDP. O Chrome do
        # Playwright/Chromium é detectado pelo Google ("navegador não
        # seguro") mesmo com stealth e com tela; o undetected-chromedriver
        # passa (testado: chega ao "Verify it's you"/CAPTCHA em vez de
        # rejeitar). O perfil do slot (cookies) é o mesmo chrome_dir.
        uc_driver, cdp_port = await asyncio.to_thread(
            _launch_uc_chrome, slot_id, chrome_dir, fp, fwd_url, headless
        )
        try:
            browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
        except Exception:
            # Sem limpeza, o Chrome orfao segurava perfil+porta CDP e toda
            # reabertura seguinte falhava do mesmo jeito.
            try:
                await asyncio.to_thread(uc_driver.quit)
            except Exception:
                pass
            raise
        if browser.contexts:
            ctx = browser.contexts[0]
        else:
            ctx_kwargs: Dict[str, Any] = {
                "locale": fp["locale"],
                "timezone_id": fp["timezone"],
                "viewport": fp["viewport"],
            }
            if fp.get("identity_mode") == "game_spoof":
                # Spoof explicito: UA de lista + geolocation permitida.
                ctx_kwargs["user_agent"] = fp["user_agent"]
                ctx_kwargs["geolocation"] = fp["geolocation"]
                ctx_kwargs["permissions"] = ["geolocation"]
            ctx = await browser.new_context(**ctx_kwargs)
        # native_coherent: script vazio, nada injetado (UC trata automacao).
        # game_spoof: injeta platform/WebGL/canvas/hardware do slot.
        stealth_script = build_stealth_init_script(fp)
        if stealth_script:
            await ctx.add_init_script(stealth_script)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        _SLOTS[slot_id] = {
            "accountId": slot_id,
            "context": ctx,
            "browser": browser,
            "uc_driver": uc_driver,
            "exit_ip": exit_ip,
            "proxy_host": f"{proxy_info['host']}:{proxy_info['port']}" if proxy_info.get("host") else "DIRECT",
            "proxy_mode": proxy_info["proxy_mode"],
            "proxy_state": proxy_state,
            "proxy_verified_at": proxy_verified_at,
            "fingerprint": fp,
            "started_at": time.time(),
            "telemetry": _new_slot_telemetry(page.url, viewport=fp.get("viewport")),
            "telemetry_attached": True,
            "cdp_session": None,
        }
        _attach_page_telemetry(slot_id, page)
        # O contexto vindo do CDP pode nao trazer viewport_size; aplica o
        # viewport da fingerprint para a captura e o mapeamento de clique
        # terem dimensoes reais desde a abertura.
        try:
            await _apply_viewport(slot_id, page, fp["viewport"]["width"], fp["viewport"]["height"])
        except Exception:
            pass
        # Timezone/locale do proxy via CDP (desenho C#: Emulation overrides).
        try:
            info = _SLOTS[slot_id]
            cdp = info.get("cdp_session")
            if cdp is None:
                cdp = await ctx.new_cdp_session(page)
                info["cdp_session"] = cdp
            await cdp.send("Emulation.setTimezoneOverride",
                           {"timezoneId": fp["timezone"]})
            await cdp.send("Emulation.setLocaleOverride",
                           {"locale": fp["locale"]})
        except Exception as exc:
            print(f"[motor-v5] override timezone/locale slot #{slot_id} falhou: {exc}",
                  flush=True)
        if url and url != "about:blank":
            await _navigate_timed(slot_id, page, "goto", url)
        return {
            "status": "OK",
            "accountId": slot_id,
            "url": page.url,
            "exit_ip": exit_ip,
            "proxy_host": _SLOTS[slot_id]["proxy_host"],
            "fingerprint": fp,
            "telemetry": _telemetry_payload(slot_id, include_history=False),
        }


async def _stop_slot(slot_id: int) -> Dict[str, Any]:
    async with _LOCK:
        item = _SLOTS.pop(slot_id, None)
        if not item:
            return {"status": "OK", "accountId": slot_id, "was_running": False}
        await _cleanup_slot(item)
        return {"status": "OK", "accountId": slot_id, "stopped": True}


# Erros sempre JSON curto (nunca 500 texto puro com traceback no log):
# freio = 409, slot morto = 409, erro de pagina/Playwright = 502.
@app.exception_handler(FreioAtivoError)
async def _handler_freio(_req, exc: FreioAtivoError):
    return JSONResponse(status_code=409, content={"detail": _sanitize_error(exc, 500)})


@app.exception_handler(SlotMortoError)
async def _handler_slot_morto(_req, exc: SlotMortoError):
    return JSONResponse(status_code=409, content={"detail": _sanitize_error(exc, 500)})


@app.exception_handler(Exception)
async def _handler_generico(_req, exc: Exception):
    print(f"[motor-v5] erro nao tratado: {_sanitize_error(exc)}", flush=True)
    return JSONResponse(
        status_code=502,
        content={"detail": _sanitize_error(exc) or exc.__class__.__name__},
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    cards = []
    for sid, info in sorted(_SLOTS.items()):
        try:
            p = _pick_page(info["context"])
            cur_url = p.url
        except Exception:
            cur_url = "closed"
        cards.append(
            f"<div style='border:1px solid #334155;padding:12px;border-radius:10px;background:#0f172a;margin:8px 0'>"
            f"<b>Slot #{sid}</b> | Exit IP: <code>{_html.escape(str(info['exit_ip']))}</code> | Proxy: <code>{_html.escape(str(info['proxy_host']))}</code><br/>"
            f"URL: <code>{_html.escape(str(cur_url))}</code> | Identidade: <small>{_html.escape(str(info['fingerprint'].get('identity_mode', 'native_coherent')))}</small></div>"
        )
    body = "".join(cards) or "<p>Nenhum slot aberto no momento. Use <code>motor_cli.py open --slot 1</code>.</p>"
    return f"<html><body style='background:#020617;color:#e2e8f0;font-family:sans-serif;padding:24px'><h2>Motor V5 Linux (Muse VM :5055)</h2>{body}</body></html>"


@app.get("/api/status")
@app.get("/api/fleet/health")
async def api_status(accountId: int = Query(1)):
    return {
        "status": "ONLINE",
        "engine": "Motor V5 Linux (Playwright + Anti-Detect + Fail-Closed Proxy)",
        "version": app.version,
        "port": int(os.environ.get("MOTOR_V5_PORT", "5055")),
        # Zumbi fora dos ativos (numero velho nao finge vivo).
        "active_slots": sorted(s for s, i in _SLOTS.items() if _slot_alive(i)),
        "dead_slots": sorted(s for s, i in _SLOTS.items() if not _slot_alive(i)),
        "configured_slots": sorted(int(k) for k in load_slots().keys() if str(k).isdigit()),
        "telemetry": _telemetry_payload(accountId, include_history=False),
    }


@app.get("/api/telemetry")
async def api_telemetry(accountId: int = Query(1), since: float = Query(0)):
    """CPU/memória reais da VM (histórico de 3 min, 1 amostra/s) + slot.

    Com `since` (timestamp da última amostra que o cliente já tem), o
    histórico volta só com as amostras novas — a janela não baixa os
    180 pontos de novo a cada segundo.
    """
    await _refresh_slot_state(accountId)
    return _telemetry_payload(accountId, include_history=True, since=since)


@app.on_event("startup")
async def _autostart_slots():
    """Abre sozinho os slots de inicializacao (padrao: slot 1 no muse.ai).

    Garante que, apos um reboot, o navegador ja esteja aberto com proxy e
    fingerprint, sem ninguem precisar abrir a mao. Se o proxy nao estiver
    configurado, falha fechado (log) e o servidor continua no ar.
    Desligar: MOTOR_V5_AUTOSTART_SLOTS= (vazio) no .env.
    """
    _ensure_telemetry_sampler()
    raw = (os.environ.get("MOTOR_V5_AUTOSTART_SLOTS", "1") or "").strip()
    if not raw:
        return
    url = (os.environ.get("MOTOR_V5_AUTOSTART_URL", "https://muse.ai") or "").strip()
    for part in raw.split(","):
        part = part.strip()
        if not part.isdigit():
            continue
        sid = int(part)
        try:
            await _start_slot(sid, url=url or "about:blank")
        except Exception as exc:
            print(f"[motor-v5] autostart slot #{sid} falhou (fail-closed): {_sanitize_error(exc)}", flush=True)


@app.on_event("shutdown")
async def _shutdown_limpo():
    """Desligar o servidor nao deixa Chrome/cadeia orfaos segurando
    perfil, porta CDP e porta da cadeia (orfaos provados em auditoria)."""
    for sid, item in list(_SLOTS.items()):
        _SLOTS.pop(sid, None)
        await _cleanup_slot(item)
    for sid, proc in list(_CHAINS.items()):
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    _CHAINS.clear()


@app.get("/api/agent/fleet")
async def api_fleet():
    slots = []
    for sid, info in sorted(_SLOTS.items()):
        try:
            cur_url = _pick_page(info["context"]).url
        except Exception:
            cur_url = ""
        slots.append({
            "accountId": sid,
            "exit_ip": info["exit_ip"],
            "proxy_host": info["proxy_host"],
            "url": cur_url,
            "uptime_sec": round(time.time() - info["started_at"], 1),
            "telemetry": _slot_telemetry(sid),
        })
    return {"status": "OK", "slots": slots, "configured": {k: _sanitize_slot_config(v) for k, v in load_slots().items()}}


@app.get("/api/agent/freio")
async def api_freio_estado(accountId: int = Query(1)):
    return {"status": "OK", "accountId": accountId, "freio": estado_freio(accountId)}


@app.post("/api/agent/freio/liberar")
async def api_freio_liberar(req: FreioLiberarReq):
    """Liberacao MANUAL do freio (decisao humana, motivo registrado)."""
    estado = liberar_freio(req.accountId, req.motivo)
    return {"status": "OK", "accountId": req.accountId, "freio": estado}


@app.post("/api/agent/verify_proxy")
async def api_verify_proxy(accountId: int = Query(1), proxy_url: str = Query("")):
    try:
        p = resolve_slot_proxy(accountId, override_proxy_url=proxy_url)
        # Pre-voo frio: sobe a cadeia local igual ao start (antes, verify
        # com a cadeia desligada falhava embora o open funcionasse).
        await asyncio.to_thread(_ensure_chain, accountId, p["url"])
        res = await asyncio.to_thread(verify_proxy_exit, p["url"], p["expected_ip"], 12.0)
        return {"accountId": accountId, "proxy_host": f"{p['host']}:{p['port']}", **res}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_sanitize_error(exc))


@app.post("/api/command/start")
async def api_start(req: Optional[StartReq] = None, id: int = Query(1), url: str = Query("about:blank")):
    sid = req.accountId if req else id
    target = req.url if req else url
    prx = req.proxy_url if req else ""
    pmode = req.proxy_mode if req else None
    try:
        return await _start_slot(sid, url=target, proxy_url=prx, proxy_mode=pmode)
    except FreioAtivoError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_sanitize_error(exc))


@app.post("/api/command/stop")
async def api_stop(id: int = Query(1)):
    return await _stop_slot(id)


@app.post("/api/agent/navigate")
async def api_navigate(req: NavigateReq):
    if req.accountId not in _SLOTS or not _slot_alive(_SLOTS[req.accountId]):
        # Slot ausente ou zumbi: (re)abre ja navegando (auto-cura).
        started = await _start_slot(req.accountId, url=req.url)
        return {**started, "action": "goto", "moved": True}
    async with _op_lock(req.accountId):
        page = _pick_page(_SLOTS[req.accountId]["context"])
        return await _navigate_timed(req.accountId, page, "goto", req.url)


async def _nav_action(req: NavActionReq, action: str):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    async with _op_lock(req.accountId):
        page = _pick_page(_SLOTS[req.accountId]["context"])
        try:
            return await _navigate_timed(req.accountId, page, action)
        except (HTTPException, FreioAtivoError, SlotMortoError):
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_sanitize_error(exc))


@app.post("/api/agent/back")
async def api_back(req: NavActionReq):
    return await _nav_action(req, "back")


@app.post("/api/agent/forward")
async def api_forward(req: NavActionReq):
    return await _nav_action(req, "forward")


@app.post("/api/agent/reload")
async def api_reload(req: NavActionReq):
    return await _nav_action(req, "reload")


@app.post("/api/agent/eval")
async def api_eval(req: EvalReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    res = await page.evaluate(req.script)
    return {"status": "OK", "result": res}


@app.post("/api/agent/eval_frame")
async def api_eval_frame(req: EvalFrameReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    frame = None
    for f in page.frames:
        if req.frame_url_contains in (f.url or ""):
            frame = f
            break
    if frame is None:
        raise HTTPException(status_code=404, detail=f"Frame nao encontrado: {req.frame_url_contains}")
    res = await frame.evaluate(req.script)
    return {"status": "OK", "result": res}


@app.post("/api/agent/click")
@_serialized
async def api_click(req: ClickReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    tx, ty = req.x, req.y
    if req.selector:
        loc = _visible_locator(page, req.selector)
        try:
            await loc.wait_for(state="visible", timeout=10000)
        except PlaywrightTimeoutError:
            raise HTTPException(status_code=408, detail=f"Elemento nao ficou visivel em 10s: {req.selector}")
        box = await loc.bounding_box()
        if not box:
            raise HTTPException(status_code=400, detail=f"Elemento sem bounding box: {req.selector}")
        tx = box["x"] + (req.x if req.x else box["width"] / 2.0)
        ty = box["y"] + (req.y if req.y else box["height"] / 2.0)

    if req.human:
        await page.mouse.move(tx + random.uniform(-2, 2), ty + random.uniform(-2, 2), steps=random.randint(10, 20))
        await asyncio.sleep(random.uniform(0.05, 0.16))
    await page.mouse.click(tx, ty, button=req.button, click_count=req.click_count)
    _mark_interaction(req.accountId)
    return {"status": "OK", "x": tx, "y": ty}


@app.post("/api/agent/type")
@_serialized
async def api_type(req: TypeReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    if req.selector:
        loc = _visible_locator(page, req.selector)
        try:
            await loc.wait_for(state="visible", timeout=10000)
        except PlaywrightTimeoutError:
            raise HTTPException(status_code=408, detail=f"Elemento nao ficou visivel em 10s: {req.selector}")
        await loc.click()
    if req.clear_first:
        # Limpeza por teclado (Ctrl+A + Backspace): funciona em qualquer
        # tipo de input (text, password, search) sem depender de fill(),
        # que falha em alguns campos controlados por frameworks. Sem
        # seletor, limpa o campo focado (antes era ignorado em silencio).
        await page.keyboard.press("ControlOrMeta+a")
        await page.keyboard.press("Backspace")
    delay = random.randint(35, 95) if req.human else 0
    await page.keyboard.type(req.text, delay=delay)
    _mark_interaction(req.accountId)
    return {"status": "OK", "typed_chars": len(req.text)}


@app.post("/api/agent/upload")
@_serialized
async def api_upload(req: UploadReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    for fp in req.file_paths:
        if not os.path.exists(fp):
            raise HTTPException(status_code=400, detail=f"Arquivo nao encontrado: {fp}")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    await page.locator(req.selector).first.set_input_files(req.file_paths)
    return {"status": "OK", "uploaded": req.file_paths}


async def _screenshot_with_retry(page, **kwargs):
    """Screenshot com timeout curto e uma tentativa extra. Em página pesada
    (ex.: tela ao vivo do Emuly) o screenshot pode exceder o timeout do
    Playwright; em vez de estourar 500 com traceback, tenta de novo uma vez
    e, se persistir, devolve 503 claro para o chamador tentar de novo."""
    import asyncio as _asyncio

    last_exc = None
    for attempt in (1, 2):
        try:
            return await page.screenshot(timeout=15000, **kwargs)
        except PlaywrightTimeoutError as e:
            last_exc = e
            if attempt == 1:
                await _asyncio.sleep(1)
    raise HTTPException(
        status_code=503,
        detail="screenshot temporariamente indisponivel — pagina pesada; tente de novo em alguns segundos",
    )


@app.post("/api/agent/screenshot")
@_serialized
async def api_screenshot(accountId: int = Query(1), full_page: bool = Query(False)):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    page = _pick_page(_SLOTS[accountId]["context"])
    out = SCREENSHOTS_DIR / f"slot_{accountId}_{int(time.time())}.png"
    raw = await _screenshot_with_retry(page, path=str(out), full_page=full_page)
    return {
        "status": "OK",
        "path": str(out),
        "url": page.url,
        "base64_len": len(base64.b64encode(raw)),
    }


@app.post("/api/agent/key")
@_serialized
async def api_key(req: KeyReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    await page.keyboard.press(req.key)
    _mark_interaction(req.accountId)
    return {"status": "OK", "key": req.key}


# Assinatura das posicoes de rolagem (janela + areas rolaveis sob o ponto),
# usada para saber se a roda do mouse realmente rolou alguma coisa.
_SCROLL_SIG_SCRIPT = """(() => {
  const parts = [];
  const se = document.scrollingElement;
  if (se) parts.push(se.scrollTop, se.scrollLeft);
  let el = document.elementFromPoint(__X__, __Y__);
  let n = 0;
  while (el && n < 12) {
    if (el.scrollHeight > el.clientHeight || el.scrollWidth > el.clientWidth) {
      parts.push(el.scrollTop, el.scrollLeft);
    }
    el = el.parentElement;
    n++;
  }
  return parts.join(',');
})()"""

# Plano B da rolagem: rola direto a area rolavel sob o ponto (ou a janela),
# como a rolagem por toque faz — usado quando a pagina captura a roda do
# mouse (canvas, grafico, mapa com zoom) e nada se move.
_SCROLL_FALLBACK_SCRIPT = """(() => {
  const dx = __DX__;
  const dy = __DY__;
  let el = document.elementFromPoint(__X__, __Y__);
  while (el) {
    const st = getComputedStyle(el);
    const canY = dy !== 0 && el.scrollHeight > el.clientHeight &&
      (st.overflowY === 'auto' || st.overflowY === 'scroll');
    const canX = dx !== 0 && el.scrollWidth > el.clientWidth &&
      (st.overflowX === 'auto' || st.overflowX === 'scroll');
    if (canY || canX) {
      el.scrollBy({ left: dx, top: dy, behavior: 'auto' });
      return 'element';
    }
    el = el.parentElement;
  }
  window.scrollBy(dx, dy);
  return 'window';
})()"""


@app.post("/api/agent/scroll")
@_serialized
async def api_scroll(req: ScrollReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    if req.x is None or req.y is None:
        await page.mouse.wheel(req.delta_x, req.delta_y)
        _mark_interaction(req.accountId)
        return {"status": "OK", "delta_x": req.delta_x, "delta_y": req.delta_y}

    # Com posicao, a roda e aplicada onde o dedo/mouse esta: primeiro move o
    # mouse ate o ponto, depois roda — assim a rolagem cai na pagina ou na
    # area rolavel sob o ponto, igual a um navegador de celular.
    x = float(req.x)
    y = float(req.y)
    sig_script = _SCROLL_SIG_SCRIPT.replace("__X__", repr(x)).replace("__Y__", repr(y))
    before = None
    try:
        before = await page.evaluate(sig_script)
    except Exception:
        before = None
    await page.mouse.move(x, y)
    await page.mouse.wheel(req.delta_x, req.delta_y)
    moved = True
    if before is not None and (req.delta_x or req.delta_y):
        await asyncio.sleep(0.06)
        try:
            moved = (await page.evaluate(sig_script)) != before
        except Exception:
            moved = True
    if not moved:
        fb = (
            _SCROLL_FALLBACK_SCRIPT
            .replace("__X__", repr(x))
            .replace("__Y__", repr(y))
            .replace("__DX__", repr(float(req.delta_x)))
            .replace("__DY__", repr(float(req.delta_y)))
        )
        try:
            await page.evaluate(fb)
        except Exception:
            pass
    _mark_interaction(req.accountId)
    return {"status": "OK", "delta_x": req.delta_x, "delta_y": req.delta_y}


@app.post("/api/agent/resize")
@_serialized
async def api_resize(req: ResizeReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    info = _SLOTS[req.accountId]
    page = _pick_page(info["context"])
    w = max(240, min(2560, int(req.width)))
    h = max(240, min(1600, int(req.height)))
    # Lease de viewport: outro cliente segurando o tamanho = 409 claro,
    # nao disputa silenciosa (janela vs agente redimensionando juntos).
    owner = info.get("viewport_owner")
    if (
        req.client_id
        and owner
        and owner != req.client_id
        and time.time() < float(info.get("viewport_lease_until") or 0)
    ):
        atual = _viewport_real((info.get("telemetry") or {}).get("viewport"))
        if atual != {"width": w, "height": h}:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"VIEWPORT_EM_USO: viewport do slot #{req.accountId} "
                    f"segurado por outro cliente ({atual['width']}x{atual['height']}); "
                    "tente de novo em alguns segundos."
                ),
            )
    actual = await _apply_viewport(req.accountId, page, w, h, client_id=req.client_id)
    bateu = actual == {"width": w, "height": h}
    return {
        "status": "OK",
        "accountId": req.accountId,
        "width": actual["width"],
        "height": actual["height"],
        "requested_width": w,
        "requested_height": h,
        # Tamanhos pequenos demais nao pegam no Chrome (240 -> 960
        # provado): divergencia vai explicita, nao silenciosa.
        "viewport_ok": bateu,
        "aviso": None if bateu else (
            f"viewport pedido {w}x{h} nao pegou; real {actual['width']}x{actual['height']}"
        ),
        "viewport_owner": info.get("viewport_owner"),
        "viewport_generation": int(info.get("viewport_generation") or 0),
    }


def _jpeg_dimensions(raw: bytes) -> Dict[str, int]:
    """Lê largura/altura do cabeçalho JPEG (dimensão real do frame)."""
    i = 2
    while i + 9 < len(raw):
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            height = int.from_bytes(raw[i + 5 : i + 7], "big")
            width = int.from_bytes(raw[i + 7 : i + 9], "big")
            return {"width": width, "height": height}
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(raw[i + 2 : i + 4], "big")
        if length < 2:
            break
        i += 2 + length
    return {"width": 0, "height": 0}


async def _capture_jpeg(accountId: int, page: Page, quality: int, scale: float) -> bytes:
    info = _SLOTS[accountId]
    # Viewport real (innerWidth conferido), nunca o valor guardado pelo
    # Playwright — com clip errado a captura sai cortada.
    vp = (info.get("telemetry") or {}).get("viewport") or page.viewport_size or {}
    width = int(vp.get("width") or 0)
    height = int(vp.get("height") or 0)
    if width <= 0 or height <= 0:
        return await _screenshot_with_retry(page, type="jpeg", quality=quality)
    cdp = info.get("cdp_session")
    if cdp is None:
        cdp = await info["context"].new_cdp_session(page)
        info["cdp_session"] = cdp
    result = await cdp.send(
        "Page.captureScreenshot",
        {
            "format": "jpeg",
            "quality": quality,
            "captureBeyondViewport": False,
            "clip": {
                "x": 0,
                "y": 0,
                "width": width,
                "height": height,
                "scale": scale,
            },
        },
    )
    return base64.b64decode(result["data"])


@app.post("/api/agent/screenshot_b64")
@_serialized
async def api_screenshot_b64(
    accountId: int = Query(1),
    quality: int = Query(72),
    scale: float = Query(1.0),
    known_hash: str = Query(""),
):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    page = _pick_page(_SLOTS[accountId]["context"])
    quality = max(30, min(92, int(quality)))
    scale = max(0.5, min(2.0, float(scale)))
    # JPEG adaptativo: a janela pede qualidade/escala menores durante
    # interação e maiores parada. Se o frame for idêntico ao que o cliente
    # já tem (hash), devolve unchanged sem reenviar o base64 inteiro.
    await _refresh_slot_state(accountId)
    started = time.perf_counter()
    raw = await _capture_jpeg(accountId, page, quality, scale)
    capture_ms = round((time.perf_counter() - started) * 1000.0, 1)
    frame_hash = hashlib.sha256(raw).hexdigest()
    unchanged = bool(known_hash) and known_hash == frame_hash
    info = _SLOTS[accountId]
    tel = info.setdefault("telemetry", _new_slot_telemetry(page.url))
    now = time.time()
    tel["screenshot_times"].append(now)
    tel["last_capture_ms"] = capture_ms
    tel["last_frame_bytes"] = len(raw)
    tel["last_frame_quality"] = quality
    tel["last_frame_scale"] = scale
    tel["last_frame_at"] = round(now, 3)
    tel["last_frame_hash"] = frame_hash
    tel["url"] = page.url
    vp = tel.get("viewport") or {"width": 0, "height": 0}
    dims = _jpeg_dimensions(raw)
    return {
        "status": "OK",
        "url": page.url,
        "title": tel.get("title"),
        # width/height = viewport natural (coordenadas de clique);
        # image_width/image_height = pixels reais do JPEG entregue.
        "width": int(vp.get("width") or dims["width"]),
        "height": int(vp.get("height") or dims["height"]),
        "viewport_width": int(vp.get("width") or 0),
        "viewport_height": int(vp.get("height") or 0),
        "image_width": dims["width"],
        "image_height": dims["height"],
        "quality": quality,
        "scale": scale,
        "capture_ms": capture_ms,
        "frame_bytes": len(raw),
        "frame_hash": frame_hash,
        "unchanged": unchanged,
        "mime": "image/jpeg",
        "base64": "" if unchanged else base64.b64encode(raw).decode("ascii"),
        "telemetry": _telemetry_payload(accountId, include_history=False),
    }


@app.get("/api/agent/cookies")
async def api_get_cookies(accountId: int = Query(1)):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    cookies = await _SLOTS[accountId]["context"].cookies()
    return {"status": "OK", "accountId": accountId, "count": len(cookies), "cookies": cookies}


@app.post("/api/agent/import_cookies")
async def api_import_cookies(req: ImportCookiesReq):
    if req.accountId not in _SLOTS:
        await _start_slot(req.accountId)
    await _SLOTS[req.accountId]["context"].add_cookies(req.cookies)
    return {"status": "OK", "accountId": req.accountId, "imported": len(req.cookies)}


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("MOTOR_V5_HOST", "127.0.0.1")
    port = int(os.environ.get("MOTOR_V5_PORT", "5055"))
    # Fail-closed de exposicao: a API nao tem autenticacao, por isso so
    # aceita escutar fora do loopback com permissao explicita.
    if host not in ("127.0.0.1", "localhost", "::1") and os.environ.get(
        "MOTOR_V5_ALLOW_NON_LOOPBACK", ""
    ).strip().lower() != "true":
        raise SystemExit(
            "RECUSADO: MOTOR_V5_HOST fora do loopback sem MOTOR_V5_ALLOW_NON_LOOPBACK=true. "
            "A API do Motor V5 nao tem autenticacao; nao exponha a porta 5055 publicamente."
        )
    uvicorn.run(app, host=host, port=port, log_level="info")
