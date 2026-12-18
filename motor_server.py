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


def _display_livre(num: int, base: Path = Path("/tmp")) -> bool:
    """Display X livre; lock orfao (pid morto, ex.: troca de VM) e removido.

    Sem isto, cada Xvfb morto deixava /tmp/.X<num>-lock e o proximo boot
    pulava o display; 22 locks orfaos (99-120) = SEM_DISPLAY permanente.
    Lock com pid vivo ou ilegivel = ocupado (conservador, nao remove).
    """
    sock = base / ".X11-unix" / f"X{num}"
    lock = base / f".X{num}-lock"
    if not sock.exists() and not lock.exists():
        return True
    try:
        pid = int(lock.read_text(encoding="utf-8", errors="replace").strip())
        os.kill(pid, 0)
        return False  # dono vivo
    except (ValueError, FileNotFoundError):
        return False if sock.exists() else True
    except ProcessLookupError:
        pass  # dono morto: lock orfao
    except PermissionError:
        return False  # existe, de outro usuario
    for p in (lock, sock):
        try:
            p.unlink()
        except Exception:
            pass
    return not lock.exists()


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
        if not _display_livre(num):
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


def _limpar_locks_orfaos_perfil(slot_id: int, chrome_dir: Path) -> list:
    """Remove SingletonLock/Socket/Cookie orfaos do perfil (troca de VM).

    O SingletonLock e symlink 'hostname-pid' da VM antiga: com hostname
    diferente o Chrome trata o perfil como em uso por outra maquina e
    nao abre (headless morre opaco). So remove se NENHUM Chrome deste
    slot esta vivo nesta VM (_pids_do_slot vazio) — perfil em uso de
    verdade nunca e tocado. Cookies/sessao ficam intactos.
    """
    if _pids_do_slot(slot_id):
        return []
    removidos = []
    for nome in ("SingletonLock", "SingletonSocket", "SingletonCookie",
                 "DevToolsActivePort"):
        p = chrome_dir / nome
        try:
            if p.is_symlink() or p.exists():
                p.unlink()
                removidos.append(nome)
        except Exception:
            pass
    if removidos:
        print(f"[motor-v5] slot #{slot_id}: locks orfaos do perfil "
              f"removidos ({', '.join(removidos)}); nenhum Chrome do slot vivo",
              flush=True)
    return removidos


def _launch_uc_chrome(slot_id: int, chrome_dir: Path, fp: Dict[str, Any], fwd_url: str, headless: bool):
    """Lança o Chrome real via undetected-chromedriver (síncrono; rodar em thread).
    Retorna (driver, cdp_port). O driver precisa ser guardado para fechar depois."""
    if not headless:
        _ensure_display()
    _sanitize_bloated_preferences(chrome_dir)
    # Chrome deste slot vivo sem registro (orfao de servidor anterior ou
    # cleanup que nao matou): lancar outro no mesmo perfil cai no
    # singleton do Chrome e morre opaco. Slot aberto de verdade nem
    # chega aqui (_start_slot devolve already_running).
    orfaos = _pids_do_slot(slot_id)
    if orfaos:
        raise RuntimeError(
            f"FAIL_CLOSED_CHROME_ORFAO_SLOT: {len(orfaos)} processo(s) "
            f"Chrome do slot #{slot_id} vivos sem registro no servidor. "
            "Feche o orfao (stop do slot/servidor) e tente de novo."
        )
    _limpar_locks_orfaos_perfil(slot_id, chrome_dir)
    cdp_port = _UC_CDP_PORT_BASE + slot_id
    # Porta CDP ocupada (Chrome orfao do slot ou processo alheio): sem
    # esta trava o UC falhava opaco ou, pior, o connect_over_cdp podia
    # conectar num Chrome que nao e o deste slot/proxy. Fail-closed.
    if _port_listening(cdp_port):
        raise RuntimeError(
            f"FAIL_CLOSED_CDP_PORTA_OCUPADA: 127.0.0.1:{cdp_port} ja tem "
            f"ouvinte antes de abrir o slot #{slot_id} (Chrome orfao ou "
            "processo alheio). Feche o orfao e tente de novo; nao conecto "
            "em navegador que nao lancei."
        )
    import undetected_chromedriver as uc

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
    chrome_bin = _discover_chrome_bin()
    # driver_executable_path aponta para o chromedriver já baixado e
    # patchado: sem ele, o undetected-chromedriver baixa o driver via
    # urllib a cada start e o download falha nesta rede (incompleto).
    uc_driver_path = os.environ.get(
        "MOTOR_V5_UC_DRIVER",
        os.path.expanduser("~/.local/share/undetected_chromedriver/undetected_chromedriver"),
    )
    uc_kwargs: Dict[str, Any] = {
        "options": opts,
        "user_data_dir": str(chrome_dir),
        "browser_executable_path": chrome_bin,
        "port": cdp_port,
        "headless": headless,
        "use_subprocess": True,
    }
    # None aqui vira erro opaco do UC ("Binary Location Must be a String",
    # provado ao subir sem .env): so passa o driver se ele existe.
    if os.path.exists(uc_driver_path):
        uc_kwargs["driver_executable_path"] = uc_driver_path
    driver = uc.Chrome(**uc_kwargs)
    return driver, cdp_port


def _discover_chrome_bin() -> str:
    """Chrome/Chromium real: env explicita > sistema > cache do Playwright.

    Sem .env carregado, o default antigo /usr/bin/google-chrome nao existe
    nesta VM e o start morria com 'Binary Location Must be a String'.
    """
    candidatos = [
        os.environ.get("MOTOR_V5_CHROME_BIN", ""),
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
    ]
    cache = Path.home() / ".cache" / "ms-playwright"
    if cache.is_dir():
        candidatos += [str(p) for p in sorted(cache.glob("chromium-*/chrome-linux*/chrome"))]
    for cand in candidatos:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise RuntimeError(
        "SEM_CHROME: nenhum Chrome/Chromium executavel encontrado "
        "(MOTOR_V5_CHROME_BIN, /usr/bin/google-chrome, cache do Playwright). "
        "Defina MOTOR_V5_CHROME_BIN no .env."
    )

from fingerprint import build_stealth_init_script, get_slot_profile_dir, load_or_create_fingerprint
from geo_proxy import verificar_geo_ip
from proxy_guard import ensure_local_forwarder, load_slots, parse_proxy_url, resolve_slot_proxy, save_slot_config, stop_local_forwarder, verify_proxy_exit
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
# Captura tem lock proprio (uma por vez), FORA do lock de operacao: frame
# da janela nao pode esperar uma navegacao lenta de 35s atras do lock
# (provado: screenshot esperou 6,2s de um /slow e fingiu frame ao vivo).
_CAPTURE_LOCKS: Dict[int, asyncio.Lock] = {}
# Ultimo modo de abertura por slot (memoria do processo): navigate que
# reabre slot morto/fechado precisa lembrar proxy_mode=clean, senao a
# auto-cura morre em FAIL_CLOSED_NO_PROXY num slot que estava aberto.
_SLOT_RUNTIME: Dict[int, Dict[str, Any]] = {}
# Quem segura o lock de operacao de cada slot (nome + desde quando):
# SLOT_OCUPADO sem dono era fila cega repetida sem diagnostico.
_OP_HOLDERS: Dict[int, Dict[str, Any]] = {}
# Slots fechados MANUALMENTE neste processo: navigate/import nao
# reabrem sozinhos (auto-cura so para zumbi, nao para fechamento
# deliberado); so start explicito reabre. Autostart e so no boot.
_STOPPED_MANUALLY: set = set()


def _op_lock(slot_id: int) -> asyncio.Lock:
    lock = _OP_LOCKS.get(int(slot_id))
    if lock is None:
        lock = asyncio.Lock()
        _OP_LOCKS[int(slot_id)] = lock
    return lock


def _capture_lock(slot_id: int) -> asyncio.Lock:
    lock = _CAPTURE_LOCKS.get(int(slot_id))
    if lock is None:
        lock = asyncio.Lock()
        _CAPTURE_LOCKS[int(slot_id)] = lock
    return lock


class SlotOcupadoError(RuntimeError):
    """Fila do slot estourou o tempo de espera (outro comando em curso)."""


async def _acquire(lock: asyncio.Lock, slot_id: int, espera_sec: float, o_que: str) -> None:
    """Espera o lock com teto: fila infinita vira 503 honesto com retry,
    nao um HTTP pendurado ate o timeout do cliente. O erro nomeia quem
    segura o lock e ha quanto tempo (fila cega repetida, 2026-12-12)."""
    try:
        await asyncio.wait_for(lock.acquire(), timeout=espera_sec)
    except asyncio.TimeoutError:
        holder = _OP_HOLDERS.get(int(slot_id)) or {}
        desde = holder.get("desde")
        ha = f" ha {time.time() - desde:.0f}s" if desde else ""
        quem = holder.get("op") or "outro comando"
        raise SlotOcupadoError(
            f"SLOT_OCUPADO: slot #{slot_id} ocupado por {quem}{ha} "
            f"({o_que} esperou {espera_sec:.0f}s na fila). "
            "retry_after_sec=5; nao repita em loop apertado."
        )
    if lock is _OP_LOCKS.get(int(slot_id)):
        _OP_HOLDERS[int(slot_id)] = {"op": o_que, "desde": time.time()}


def _release_op(lock: asyncio.Lock, slot_id: int) -> None:
    _OP_HOLDERS.pop(int(slot_id), None)
    lock.release()


def _serialized(fn=None, *, espera_sec: float = 15.0):
    """Serializa operacoes de pagina por slot (dois clientes nao
    intercalam), com teto de espera na fila (503 SLOT_OCUPADO)."""

    def deco(f):
        @functools.wraps(f)
        async def wrapper(*args, **kwargs):
            # FastAPI chama o handler por keyword (req=...): procurar o
            # accountId em args E kwargs. Antes caia sempre no slot 1 e
            # eval do slot 90 corria junto do navigate dele (provado:
            # 'Execution context was destroyed' com lock supostamente ativo).
            slot_id = kwargs.get("accountId")
            if slot_id is None:
                for valor in list(args) + list(kwargs.values()):
                    slot_id = getattr(valor, "accountId", None)
                    if slot_id is not None:
                        break
            sid = int(slot_id or 1)
            lock = _op_lock(sid)
            await _acquire(lock, sid, espera_sec, f.__name__)
            try:
                return await f(*args, **kwargs)
            finally:
                _release_op(lock, sid)

        return wrapper

    return deco(fn) if fn is not None else deco


class SlotMortoError(RuntimeError):
    """Slot registrado mas Chrome/contexto morreu (zumbi). Reabrir resolve."""


def _sanitize_error(exc: Any, limite: int = 300) -> str:
    """Mensagem de erro curta e sem credencial/stacktrace para a API.

    O selenium devolve stacktrace com enderecos hex; o httpx pode ecoar a
    URL do proxy com usuario:senha. Nada disso vai para o cliente/log.
    """
    texto = str(exc or "").strip()
    # Playwright anexa "Call log:" multilinha (provado no stop durante
    # navigate: 502 com o log inteiro). Corta antes dele.
    texto = texto.split("Call log:")[0].strip()
    texto = re.sub(r"(://)[^/@\s]+@", r"\1***@", texto)
    # Segredo em query string (token/senha/chave) nunca ecoa em erro/log.
    texto = re.sub(
        r"([?&](?:token|access_token|senha|password|key|api_key|secret|auth)=)[^&\s\"']+",
        r"\1***", texto, flags=re.IGNORECASE,
    )
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    uteis = [l for l in linhas if not l.startswith("#") and "Stacktrace" not in l]
    return (" ".join(uteis) if uteis else texto)[:limite]


def _url_sem_query(url: str) -> str:
    """URL sem query/fragmento p/ persistir em freio/log (token fora)."""
    try:
        p = urlparse(str(url or ""))
        return f"{p.scheme}://{p.netloc}{p.path}" if p.netloc else (p.path or "")
    except Exception:
        return ""


def _normalizar_client_id(client_id: Optional[str]) -> Optional[str]:
    """client_id do lease: strip, teto 64, vazio/espacos = legado (None).

    Antes '' era legado mas '   ' virava dono do lease, e id gigante era
    ecoado na telemetria sem teto."""
    cid = str(client_id or "").strip()[:64]
    return cid or None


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
    # Teto de execucao: promise que nunca resolve pendurava a task do
    # servidor para sempre (provado). Padrao 30s, teto 120s.
    timeout_sec: float = 30.0


class EvalFrameReq(BaseModel):
    accountId: int = 1
    frame_url_contains: str
    script: str
    timeout_sec: float = 30.0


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
    # force=true digita mesmo sem foco editavel (canvas/terminal exotico).
    # Sem force, sem foco = 409 SEM_FOCO_EDITAVEL (antes: OK mentiroso
    # com os caracteres perdidos no BODY, provado).
    force: bool = False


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
    agora = time.time()
    shot_times = [t for t in (tel.get("screenshot_times") or []) if agora - t <= 10]
    capture_fps: Optional[float] = None
    # FPS so da janela de 10s: 2 capturas a 60s de distancia nao viram
    # "0,02 fps" fingindo medida atual.
    if len(shot_times) >= 2 and shot_times[-1] > shot_times[0]:
        capture_fps = round((len(shot_times) - 1) / (shot_times[-1] - shot_times[0]), 2)
    history = tel.get("history") or []
    history_index = int(tel.get("history_index") or 0)
    # Historico autoritativo do Chrome (CDP getNavigationHistory) vence a
    # heuristica por URL, que erra em URL repetida (A->B->A marcava
    # avancar inexistente, provado).
    if tel.get("nav_total") is not None:
        can_back = int(tel.get("nav_index") or 0) > 0
        can_fwd = int(tel.get("nav_index") or 0) < int(tel["nav_total"]) - 1
    else:
        can_back = history_index > 0
        can_fwd = history_index < len(history) - 1
    if not vivo:
        # Morto nao finge navegavel nem carregando (provado: can_go_back
        # True com Chrome morto) e o uptime congela na morte.
        can_back = can_fwd = False
        if not info.get("dead_since"):
            info["dead_since"] = agora
    lease_until = float(info.get("viewport_lease_until") or 0)
    lease_ativo = vivo and lease_until > agora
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
        "loading": bool(tel.get("loading")) and vivo,
        "can_go_back": can_back,
        "can_go_forward": can_fwd,
        "nav_index": tel.get("nav_index"),
        "nav_total": tel.get("nav_total"),
        "viewport": viewport,
        # Dono so enquanto o lease vive; vencido = None + prazo exposto
        # (antes o dono velho ficava para sempre e ninguem sabia o retry).
        "viewport_owner": info.get("viewport_owner") if lease_ativo else None,
        "viewport_lease_until": round(lease_until, 3) if lease_ativo else None,
        "viewport_lease_remaining_sec": round(lease_until - agora, 1) if lease_ativo else 0,
        "viewport_generation": int(info.get("viewport_generation") or 0),
        "uptime_sec": round((info.get("dead_since") or agora) - info["started_at"], 1),
        "dead_for_sec": round(agora - info["dead_since"], 1) if info.get("dead_since") else None,
        "refresh_stale": bool(tel.get("refresh_stale")),
        "sinal_subrecurso": tel.get("sinal_subrecurso"),
        "last_navigation_ms": tel.get("last_navigation_ms"),
        "last_navigation_at": tel.get("last_navigation_at"),
        "page_response_ms": tel.get("page_response_ms"),
        "page_load_ms": tel.get("page_load_ms"),
        "last_error": tel.get("last_error"),
        "capture_fps": capture_fps,
        "frame_age_sec": round(agora - tel["last_frame_at"], 1) if tel.get("last_frame_at") else None,
        # Frame congelado nao finge ao vivo: >10s sem frame novo com o
        # slot vivo = frame_stale explicito (congelou ~3min sem aviso,
        # 2026-12-12). Painel/cliente mostra o selo em vez da imagem velha.
        "frame_stale": bool(vivo and tel.get("last_frame_at")
                            and agora - tel["last_frame_at"] > 10),
        "last_capture_error": tel.get("last_capture_error"),
        "last_capture_error_at": tel.get("last_capture_error_at"),
        "geo_proxy": info.get("geo_proxy"),
        "op_em_curso": (_OP_HOLDERS.get(slot_id) or {}).get("op"),
        "op_desde_sec": (round(agora - _OP_HOLDERS[slot_id]["desde"], 1)
                         if slot_id in _OP_HOLDERS else None),
        "navigation_age_sec": round(agora - tel["last_navigation_at"], 1) if tel.get("last_navigation_at") else None,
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
    # Teto: historico em memoria crescia sem limite em slot de vida longa.
    excesso = len(history) - 200
    if excesso > 0:
        del history[:excesso]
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
        # Detalhe persistido/exposto sem query: URL de checkpoint pode
        # carregar token e nao pode vazar para freio.json/telemetria.
        detalhe_limpo = re.sub(r"https?://[^\s\"']+",
                               lambda m: _url_sem_query(m.group(0)), str(detalhe or ""))
        estado = registrar_freio(slot_id, tipo, detalhe=detalhe_limpo, host=host)
    except Exception:
        return
    info = _SLOTS.get(slot_id)
    if info:
        tel = info.setdefault("telemetry", _new_slot_telemetry())
        tel["freio"] = estado
        tel["last_error"] = f"FREIO {tipo} em {host or url}"[:300]
    print(f"[motor-v5] FREIO slot #{slot_id}: {tipo} em {host or url}", flush=True)


def _registrar_sinal_subrecurso(slot_id: int, status: int, rtype: str,
                                url: str, mesmo_host: bool) -> None:
    """Sinal fraco de bloqueio: telemetria apenas, sem freio."""
    info = _SLOTS.get(slot_id)
    if not info:
        return
    tel = info.setdefault("telemetry", _new_slot_telemetry())
    anterior = tel.get("sinal_subrecurso") or {}
    tel["sinal_subrecurso"] = {
        "status": status,
        "resource_type": rtype,
        "host": urlparse(url or "").hostname or "",
        "mesmo_host": mesmo_host,
        "url": _url_sem_query(url),
        "count": int(anterior.get("count") or 0) + 1,
        "at": round(time.time(), 3),
    }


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
        """Freio em sub-recurso sem falso positivo destrutivo.

        Provado antes: iframe mesmo-host 403 e XHR 429 repetido passavam
        invisiveis. Regra agora:
        - documento principal 403/429: freio (como antes);
        - documento de iframe MESMO host da pagina 403/429 ou URL
          checkpoint/captcha: freio (login/checkpoint embutido);
        - XHR/fetch mesmo host 429 repetido (2+ em 60s): freio backoff;
        - resto (img/script/css, cross-host, XHR 403 isolado, recaptcha
          de terceiro): so telemetria sinal_subrecurso, nunca congela —
          403 de anuncio/favicon/embed nao pode travar a conta.
        """
        try:
            status = response.status
            if status not in (403, 429):
                # Checkpoint/captcha em iframe mesmo host (documento 200).
                if response.request.resource_type == "document" and response.frame != page.main_frame:
                    tipo = detectar_sinal_bloqueio(None, response.url, "")
                    main_host = urlparse(page.url or "").hostname or ""
                    if tipo in ("checkpoint", "captcha") and main_host and \
                            (urlparse(response.url or "").hostname or "") == main_host:
                        _registrar_sinal_bloqueio(
                            slot_id, tipo, f"iframe {response.url}", response.url)
                return
            tipo = detectar_sinal_bloqueio(status, response.url, "")
            rtype = response.request.resource_type
            main_host = urlparse(page.url or "").hostname or ""
            resp_host = urlparse(response.url or "").hostname or ""
            mesmo_host = bool(main_host) and resp_host == main_host
            if rtype == "document" and response.frame == page.main_frame:
                _registrar_sinal_bloqueio(
                    slot_id, tipo, f"HTTP {status} {response.url}", response.url)
                return
            if rtype == "document" and mesmo_host:
                _registrar_sinal_bloqueio(
                    slot_id, tipo, f"iframe HTTP {status} {response.url}",
                    response.url)
                return
            if rtype in ("xhr", "fetch") and mesmo_host and status == 429:
                info = _SLOTS.get(slot_id)
                tel = info.setdefault("telemetry", _new_slot_telemetry()) if info else {}
                agora = time.time()
                janela = [t for t in tel.get("xhr429_times", []) if agora - t <= 60]
                janela.append(agora)
                tel["xhr429_times"] = janela
                if len(janela) >= 2:
                    _registrar_sinal_bloqueio(
                        slot_id, tipo,
                        f"XHR 429 repetido ({len(janela)}x/60s) {response.url}",
                        response.url)
                    return
            _registrar_sinal_subrecurso(slot_id, status, rtype, response.url, mesmo_host)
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
        # Teto de 1,5s: pagina com JS travado (loop) pendurava a
        # telemetria inteira >10s (provado) — justo quando ela importa.
        # Estourou: mantem ultimo valor e marca refresh_stale.
        state = await asyncio.wait_for(
            page.evaluate(
                "() => ({readyState: document.readyState, url: location.href, "
                "title: document.title, innerWidth, innerHeight})"
            ),
            timeout=1.5,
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
        tel["refresh_stale"] = False
        await _refresh_nav_history(slot_id, page)
    except Exception as exc:
        tel["refresh_stale"] = True
        tel["last_refresh_error"] = _sanitize_error(exc, 160)


async def _refresh_nav_history(slot_id: int, page: Page) -> None:
    """can_go_back/forward autoritativos via CDP Page.getNavigationHistory.

    A heuristica por URL erra com URL repetida e goto repetido (provado:
    A->B->A marcava avancar; back pulava entrada). O Chrome sabe o indice
    real, incluindo pushState/hash."""
    info = _SLOTS.get(slot_id)
    if not info:
        return
    try:
        cdp = info.get("cdp_session")
        if cdp is None:
            cdp = await info["context"].new_cdp_session(page)
            info["cdp_session"] = cdp
        hist = await asyncio.wait_for(cdp.send("Page.getNavigationHistory"), timeout=1.5)
        entries = hist.get("entries") or []
        tel = info.setdefault("telemetry", _new_slot_telemetry())
        tel["nav_index"] = int(hist.get("currentIndex") or 0)
        tel["nav_total"] = len(entries)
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
        tel["last_error"] = _sanitize_error(exc)
        raise
    finally:
        tel["last_navigation_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
        tel["last_navigation_at"] = round(time.time(), 3)
        tel["loading"] = False
    await _record_page_timing(slot_id, page)
    await _refresh_nav_history(slot_id, page)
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
    tel_slot = _slot_telemetry(slot_id)
    return {
        "status": "OK",
        "accountId": slot_id,
        "action": action,
        "moved": moved,
        "can_go_back": tel_slot["can_go_back"],
        "can_go_forward": tel_slot["can_go_forward"],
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


def _upstream_da_cadeia(slot_id: int) -> str:
    """Upstream (Webshare) da cadeia local, sem ecoar credencial.

    Ordem: V5_PROXY_URL_<N> (V5_PROXY_URL so slot 1) e, na falta, o
    proxy proprio depositado pelo bootstrap da infra em
    ~/.config/v5-apollo/proxy.txt (600). Caso real slot 38
    (2026-12-17): slot configurado com a cadeia loopback do template
    (127.0.0.1:19001) e sem V5_PROXY_URL_38 no .env morria em
    FAIL_CLOSED_NO_CHAIN_UPSTREAM mesmo com o proxy.txt presente.
    """
    upstream = (
        os.environ.get(f"V5_PROXY_URL_{slot_id}")
        or (os.environ.get("V5_PROXY_URL") if int(slot_id) == 1 else "")
        or ""
    ).strip()
    if upstream and "USUARIO:SENHA" not in upstream and "IP_PROXY" not in upstream:
        return upstream
    try:
        caminho = Path.home() / ".config" / "v5-apollo" / "proxy.txt"
        for linha in caminho.read_text(encoding="utf-8").splitlines():
            candidato = linha.strip()
            if not candidato or "://" not in candidato:
                continue
            host = (urlparse(candidato).hostname or "").lower()
            if host in ("127.0.0.1", "localhost"):
                continue
            return candidato
    except OSError:
        pass
    return ""


def _ensure_chain(slot_id: int, proxy_url: str) -> None:
    """Garante a cadeia local de encadeamento (proxy_cadeia.py) quando o
    proxy do slot aponta para um endereco de loopback sem ninguem ouvindo.

    A cadeia faz: navegador -> 127.0.0.1:PORTA -> proxy de saida (egress)
    -> proxy Webshare -> destino. Sem ela, a VM nao alcanca o Webshare
    direto (a rede bloqueia TCP direto para o proxy de saida).

    O upstream (Webshare) vem de V5_PROXY_URL_<N> (V5_PROXY_URL so
    slot 1) ou do proxy.txt do bootstrap (ver _upstream_da_cadeia). As
    credenciais vao por ambiente (WEBSHARE_PROXY_USER/PASS), NUNCA na
    linha de comando. Se a porta ja tem ouvinte, nao faz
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
    upstream = _upstream_da_cadeia(slot_id)
    if not upstream:
        raise RuntimeError(
            f"FAIL_CLOSED_NO_CHAIN_UPSTREAM: Slot #{slot_id} aponta para cadeia local "
            f"127.0.0.1:{port} sem ninguem ouvindo e sem upstream configurado. "
            f"Configure V5_PROXY_URL_{slot_id} no .env ou rode o bootstrap "
            f"da infra (deposita ~/.config/v5-apollo/proxy.txt)."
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
    anterior = _viewport_real(tel.get("viewport"))
    tel["viewport"] = actual
    # Lease/geracao (contrato provado com 2 clientes):
    # - geracao so sobe quando tamanho ou dono mudam de verdade;
    # - client_id presente vira dono por 15s (renova a cada resize dele);
    # - legado sem client_id LIMPA o dono (antes mudava o tamanho e o
    #   dono velho continuava bloqueando o cliente legitimo).
    cid = _normalizar_client_id(client_id)
    dono_anterior = info.get("viewport_owner")
    if cid:
        info["viewport_owner"] = cid
        info["viewport_lease_until"] = time.time() + 15
    else:
        info["viewport_owner"] = None
        info["viewport_lease_until"] = 0
    if anterior != actual or dono_anterior != info.get("viewport_owner"):
        info["viewport_generation"] = int(info.get("viewport_generation") or 0) + 1
    return actual


def _pids_do_slot(slot_id: int) -> List[int]:
    """PIDs do Chrome DESTE slot: cmdline com --user-data-dir do perfil.

    Bug real (2026-12-11): casar só o caminho do perfil matava qualquer
    processo que mencionasse o caminho na linha de comando (um shell de
    diagnóstico morreu com SIGTERM no cleanup do slot 1). Só processo
    Chrome lançado com este user-data-dir entra na lista."""
    alvo = f"profiles/slot_{int(slot_id)}/chrome_data"
    pids = []
    for proc in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            cmd = proc.read_bytes().replace(b"\x00", b" ").decode(errors="replace")
        except Exception:
            continue
        if "--user-data-dir=" in cmd and alvo in cmd:
            pids.append(int(proc.parent.name))
    return pids


def _pids_principais_do_slot(slot_id: int) -> List[int]:
    """PID(s) do processo principal do Chrome do slot (sem --type=).

    E o principal que coordena o fechamento e grava cookies/storage;
    renderers/zygote/gpu sao filhos (--type=...)."""
    alvo = f"profiles/slot_{int(slot_id)}/chrome_data"
    pids = []
    for proc in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            cmd = proc.read_bytes().replace(b"\x00", b" ").decode(errors="replace")
        except Exception:
            continue
        if "--user-data-dir=" in cmd and alvo in cmd and "--type=" not in cmd:
            pids.append(int(proc.parent.name))
    return pids


def _matar_chrome_do_slot(slot_id: int) -> int:
    """TERM no principal -> espera flush -> TERM no resto -> KILL.

    Stop em pagina travada devolvia OK mas deixava zygote/gpu/renderer
    orfaos segurando perfil e RAM (provado). E TERM simultaneo em TODOS
    os processos (principal + filhos) impedia o Chrome de gravar a
    sessao recem-logada: login da conta 2 completou e o cookie de
    sessao nao persistiu no fechar/abrir (2026-12-11). Quem fecha
    graciosamente e o processo principal; filhos morrem com ele."""
    import signal as _signal
    pids = _pids_do_slot(slot_id)
    if not pids:
        return 0
    principais = _pids_principais_do_slot(slot_id) or pids
    for pid in principais:
        try:
            os.kill(pid, _signal.SIGTERM)
        except Exception:
            pass

    def _esperar_morrer(tentativas: int) -> list:
        for _ in range(tentativas):
            restantes = _pids_do_slot(slot_id)
            if not restantes:
                return []
            time.sleep(0.1)
        return _pids_do_slot(slot_id)

    # Espera generosa pelo fechamento gracioso: Chrome precisa gravar
    # cookies/storage antes de morrer; matar cedo demais perde sessao
    # recem-logada (journal de Cookies nao zerado). Retorna quantos
    # precisaram de forca alem do TERM gracioso no principal (0 = limpo;
    # antes retornava a arvore inteira e o log fingia kill em massa).
    restantes = _esperar_morrer(80)
    if not restantes:
        return 0
    forcados = len(restantes)
    for pid in restantes:
        try:
            os.kill(pid, _signal.SIGTERM)
        except Exception:
            pass
    restantes = _esperar_morrer(20)
    if not restantes:
        return forcados
    for pid in restantes:
        try:
            os.kill(pid, _signal.SIGKILL)
        except Exception:
            pass
    restantes = _esperar_morrer(20)
    if restantes:
        print(f"[motor-v5] AVISO slot #{slot_id}: {len(restantes)} processo(s) "
              "Chrome ainda vivos apos SIGKILL (travados/D state?); "
              "perfil e RAM podem ficar presos ate morrerem", flush=True)
    return forcados


async def _cleanup_slot(item: Dict[str, Any]) -> None:
    """Fecha CDP/contexto/browser/driver de um slot, tolerando morto.
    No fim confere processo: sobrou Chrome do slot = mata a arvore."""
    try:
        cdp = item.get("cdp_session")
        if cdp:
            await asyncio.wait_for(cdp.detach(), timeout=5)
    except Exception:
        pass
    # Falha de fechamento gracioso nao pode ser silenciosa: se contexto/
    # browser/driver nao fecham, o Chrome restante morre por sinal e a
    # sessao pode nao gravar. Loga cada etapa que falhar.
    for etapa, coro in (
        ("contexto", item["context"].close()),
        ("browser", item["browser"].close() if item.get("browser") else None),
    ):
        if coro is None:
            continue
        try:
            await asyncio.wait_for(coro, timeout=10)
        except Exception as exc:
            print(f"[motor-v5] cleanup slot #{item.get('accountId')}: "
                  f"fechar {etapa} falhou: {type(exc).__name__}", flush=True)
    try:
        uc_driver = item.get("uc_driver")
        if uc_driver:
            await asyncio.wait_for(asyncio.to_thread(uc_driver.quit), timeout=15)
    except Exception as exc:
        print(f"[motor-v5] cleanup slot #{item.get('accountId')}: "
              f"driver.quit falhou: {type(exc).__name__}", flush=True)
    slot_id = item.get("accountId")
    if slot_id is not None:
        try:
            forcados = await asyncio.to_thread(_matar_chrome_do_slot, int(slot_id))
            if forcados:
                print(f"[motor-v5] cleanup slot #{slot_id}: {forcados} processo(s) "
                      "Chrome restantes encerrados a forca (alem do "
                      "fechamento gracioso)", flush=True)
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
            # Conflito explicito nao e ignorado em silencio: pedir outro
            # proxy/modo num slot ja aberto devolve 409 (o chamador nao
            # pode achar que rotacionou — anti-rotacao tambem e isto).
            if proxy_mode and proxy_mode.strip().lower() != str(existing.get("proxy_mode") or ""):
                raise RuntimeError(
                    f"SLOT_JA_ABERTO_MODO_DIFERENTE: slot #{slot_id} ja aberto em "
                    f"modo {existing.get('proxy_mode')}; feche antes de reabrir "
                    f"em modo {proxy_mode}."
                )
            if proxy_url:
                pedido = urlparse(proxy_url)
                pedido_hp = f"{pedido.hostname}:{pedido.port}" if pedido.port else (pedido.hostname or "")
                if pedido_hp and pedido_hp != str(existing.get("proxy_host") or ""):
                    raise RuntimeError(
                        f"SLOT_JA_ABERTO_PROXY_DIFERENTE: slot #{slot_id} ja aberto "
                        f"com proxy {existing.get('proxy_host')}; feche antes "
                        "(anti-rotacao: conta existente nao muda de rede)."
                    )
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
                "started_now": False,
                "motivo": "slot ja estava aberto; nada foi reiniciado",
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
        # Em thread: _ensure_chain dorme ate 15s esperando /saude e, direto
        # no event loop, congelava status/telemetria/close de todos os slots.
        await asyncio.to_thread(_ensure_chain, slot_id, proxy_info["url"])
        exit_ip = "DIRECT"
        fwd_url = ""
        proxy_state = "direct"
        proxy_verified_at = None
        if proxy_info["proxy_mode"] == "proxy":
            chk = await asyncio.to_thread(verify_proxy_exit, proxy_info["url"], proxy_info["expected_ip"], 12.0)
            exit_ip = chk["exit_ip"]
            proxy_state = "verified_on_open"
            proxy_verified_at = round(time.time(), 3)
            # Geo multi-fonte do IP MEDIDO pelo proxy: fonte unica mentiu
            # (mapa Sao Paulo, Google Hale Center TX, 2026-12-12).
            # Divergencia de pais/fuso ou <2 fontes = fail-closed, nao
            # abre. Coerente: timezone/locale derivados do consenso.
            geo_proxy_info = None
            if os.environ.get("MOTOR_V5_GEO_CHECK", "on").strip().lower() != "off":
                tz_cfg = (load_slots().get(str(slot_id)) or {}).get("timezone") \
                    or proxy_info.get("timezone") or "America/Sao_Paulo"
                geo_proxy_info = await asyncio.to_thread(
                    verificar_geo_ip, exit_ip, tz_cfg)
                if not geo_proxy_info.get("coerente"):
                    raise RuntimeError(
                        f"FAIL_CLOSED_GEO_INCOERENTE: slot #{slot_id} IP de "
                        f"saida {exit_ip} geo {geo_proxy_info.get('status')}: "
                        f"{geo_proxy_info.get('motivo')}. Nao abre/loga: "
                        "proxy com localizacao incoerente queima a conta. "
                        "Trocar o proxy e decisao humana (anti-rotacao)."
                    )
            _, fwd_url = ensure_local_forwarder(slot_id, proxy_info)

        slots_cfg = load_slots()
        slot_cfg = dict(slots_cfg.get(str(slot_id)) or {})
        # Timezone/locale da localizacao REAL medida (consenso multi-
        # fonte) vence cfg/mapa; sem geo (check off/clean), cfg/mapa.
        geo_info = locals().get("geo_proxy_info") or {}
        if geo_info.get("timezone"):
            slot_cfg["timezone"] = geo_info["timezone"]
        if geo_info.get("locale"):
            slot_cfg["locale"] = geo_info["locale"]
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
        except Exception:
            # Falha entre lancar o Chrome e registrar o slot (connect,
            # contexto, pagina): sem limpeza o Chrome orfao segurava
            # perfil+porta CDP e toda reabertura falhava do mesmo jeito.
            try:
                await asyncio.to_thread(uc_driver.quit)
            except Exception:
                pass
            try:
                await asyncio.to_thread(_matar_chrome_do_slot, slot_id)
            except Exception:
                pass
            raise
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
            "geo_proxy": locals().get("geo_proxy_info"),
            "fingerprint": fp,
            "started_at": time.time(),
            "telemetry": _new_slot_telemetry(page.url, viewport=fp.get("viewport")),
            "telemetry_attached": True,
            "cdp_session": None,
        }
        _attach_page_telemetry(slot_id, page)
        _SLOT_RUNTIME[slot_id] = {"proxy_mode": proxy_info["proxy_mode"]}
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
        _STOPPED_MANUALLY.discard(slot_id)
        return {
            "status": "OK",
            "accountId": slot_id,
            "already_running": False,
            "started_now": True,
            "url": page.url,
            "exit_ip": exit_ip,
            "proxy_host": _SLOTS[slot_id]["proxy_host"],
            "fingerprint": fp,
            "telemetry": _telemetry_payload(slot_id, include_history=False),
        }


def _fechar_auxiliares_slot(slot_id: int) -> None:
    """Forwarder (porta 18000+slot, credencial em memoria) e cadeia local
    morrem com o slot; locks ociosos nao acumulam por slot ja fechado."""
    try:
        stop_local_forwarder(slot_id)
    except Exception:
        pass
    proc = _CHAINS.pop(slot_id, None)
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    for locks in (_OP_LOCKS, _CAPTURE_LOCKS):
        lock = locks.get(int(slot_id))
        if lock is not None and not lock.locked():
            locks.pop(int(slot_id), None)


async def _stop_slot(slot_id: int) -> Dict[str, Any]:
    async with _LOCK:
        item = _SLOTS.pop(slot_id, None)
        # Fechamento deliberado: navigate/import NAO reabrem sozinhos;
        # so start explicito (ou autostart de boot) reabre.
        _STOPPED_MANUALLY.add(int(slot_id))
        if not item:
            _fechar_auxiliares_slot(slot_id)
            return {"status": "OK", "accountId": slot_id, "was_running": False,
                    "stopped": False,
                    "motivo": "slot ja estava fechado; marcado fechado manual"}
        await _cleanup_slot(item)
        _fechar_auxiliares_slot(slot_id)
        return {"status": "OK", "accountId": slot_id, "was_running": True,
                "stopped": True,
                "motivo": "fechado manual; navigate nao reabre sozinho"}


# Erros sempre JSON curto (nunca 500 texto puro com traceback no log):
# freio = 409, slot morto = 409, erro de pagina/Playwright = 502.
@app.exception_handler(FreioAtivoError)
async def _handler_freio(_req, exc: FreioAtivoError):
    return JSONResponse(status_code=409, content={"detail": _sanitize_error(exc, 500)})


@app.exception_handler(SlotMortoError)
async def _handler_slot_morto(_req, exc: SlotMortoError):
    return JSONResponse(status_code=409, content={"detail": _sanitize_error(exc, 500)})


@app.exception_handler(SlotOcupadoError)
async def _handler_slot_ocupado(_req, exc: SlotOcupadoError):
    return JSONResponse(status_code=503, content={"detail": _sanitize_error(exc, 500)})


@app.exception_handler(Exception)
async def _handler_generico(_req, exc: Exception):
    print(f"[motor-v5] erro nao tratado: {_sanitize_error(exc)}", flush=True)
    return JSONResponse(
        status_code=502,
        content={"detail": _sanitize_error(exc) or exc.__class__.__name__},
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    """Painel bilateral: lista TODOS os slots configurados; Entrar abre
    o slot da outra conta (proxy/sessao DELA) no muse.ai pra falar.
    Fechar nao desloga. Slot sem proxy/sessao provisionados falha
    fechado e mostra o erro, sem logar no navegador errado."""
    configurados = load_slots()
    cards = []
    for sid in sorted((int(k) for k in configurados if str(k).isdigit())):
        info = _SLOTS.get(sid)
        nome = _html.escape(str(configurados.get(str(sid), {}).get("name", f"slot {sid}")))
        estado = "aberto" if info and _slot_alive(info) else "fechado"
        cards.append(
            f"<div class=card><b>{sid} · {nome}</b><span>{estado}</span>"
            f"<button onclick=entrar({sid})>Entrar e falar</button>"
            f"<button onclick=fechar({sid})>Fechar sem deslogar</button></div>")
    body = "".join(cards) or "<p>Nenhum slot configurado. Provisione os slots da equipe (kit) e recarregue.</p>"
    return ("<html><head><meta charset=utf-8><meta name=color-scheme content=dark>"
      "<title>Motor V5 — slots da equipe</title><style>"
      "body{background:#12081f;color:#e8eaed;font-family:sans-serif;margin:16px}"
      ".card{border:1px solid #334155;border-radius:10px;padding:10px;margin:8px 0;"
      "display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:#171a21}"
      "button{background:#7c3aed;color:#fff;border:0;border-radius:8px;padding:8px 12px;font-weight:700}"
      "span{color:#9aa0a8}</style></head><body>"
      "<h2>Motor V5 — falar com a equipe</h2>"
      "<p>Entrar abre o slot da outra conta, com proxy e sessao dela. Fechar nao desloga.</p>"
      "<p id=msg></p>" + body +
      "<script>async function post(u,b){let r=await fetch(u,{method:'POST',"
      "headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});"
      "return [r.status,await r.json().catch(()=>({}))]}"
      "async function entrar(s){msg.textContent='abrindo slot '+s+'...';"
      "let[a,b]=await post('/api/command/start',{accountId:s});"
      "if(a!=200){msg.textContent='slot '+s+' nao abriu: '+JSON.stringify(b);return}"
      "await post('/api/agent/navigate',{accountId:s,url:'https://muse.ai'});"
      "msg.textContent='slot '+s+' aberto no muse.ai. Fala la.';"
      "setTimeout(()=>location.reload(),1500)}"
      "async function fechar(s){await post('/api/command/stop',{accountId:s});location.reload()}"
      "</script></body></html>")


def _resolve_status_slot(accountId: Optional[int] = None,
                         slot: Optional[int] = None) -> int:
    """Slot da telemetria de status: pedido explicito vence (`slot` ou
    `accountId`); sem pedido, um slot ATIVO (o menor), nunca o slot 1
    morto com outro vivo — era isso que deixava o painel preto com o
    slot 3 aberto (2026-12-12). Sem nenhum ativo, slot 1 (honesto:
    running=false)."""
    if slot is not None:
        return int(slot)
    if accountId is not None:
        return int(accountId)
    ativos = sorted(s for s, i in _SLOTS.items() if _slot_alive(i))
    return ativos[0] if ativos else 1


@app.get("/api/status")
@app.get("/api/fleet/health")
async def api_status(accountId: Optional[int] = Query(None),
                     slot: Optional[int] = Query(None)):
    return {
        "status": "ONLINE",
        "engine": "Motor V5 Linux (Playwright + Anti-Detect + Fail-Closed Proxy)",
        "version": app.version,
        "port": int(os.environ.get("MOTOR_V5_PORT", "5055")),
        # Zumbi fora dos ativos (numero velho nao finge vivo).
        "active_slots": sorted(s for s, i in _SLOTS.items() if _slot_alive(i)),
        "dead_slots": sorted(s for s, i in _SLOTS.items() if not _slot_alive(i)),
        "configured_slots": sorted(int(k) for k in load_slots().keys() if str(k).isdigit()),
        "telemetry": _telemetry_payload(_resolve_status_slot(accountId, slot),
                                        include_history=False),
    }


@app.get("/api/telemetry")
async def api_telemetry(accountId: Optional[int] = Query(None),
                        slot: Optional[int] = Query(None),
                        since: float = Query(0)):
    """CPU/memória reais da VM (histórico de 3 min, 1 amostra/s) + slot.

    Com `since` (timestamp da última amostra que o cliente já tem), o
    histórico volta só com as amostras novas — a janela não baixa os
    180 pontos de novo a cada segundo.
    """
    sid = _resolve_status_slot(accountId, slot)
    await _refresh_slot_state(sid)
    return _telemetry_payload(sid, include_history=True, since=since)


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
    global _XVFB_PROC
    for sid, item in list(_SLOTS.items()):
        _SLOTS.pop(sid, None)
        await _cleanup_slot(item)
        _fechar_auxiliares_slot(sid)
    for sid, proc in list(_CHAINS.items()):
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    _CHAINS.clear()
    # Xvfb proprio morre com o servidor: start_new_session sem terminate
    # vazava um Xvfb por restart (display ocupado p/ sempre).
    if _XVFB_PROC is not None:
        try:
            if _XVFB_PROC.poll() is None:
                _XVFB_PROC.terminate()
        except Exception:
            pass
        _XVFB_PROC = None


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


class VerifyProxyReq(BaseModel):
    accountId: int = 1
    proxy_url: str = ""


@app.post("/api/agent/verify_proxy")
async def api_verify_proxy(req: Optional[VerifyProxyReq] = None,
                           accountId: int = Query(1), proxy_url: str = Query("")):
    # Corpo JSON e o caminho certo: proxy_url na query ia parar no access
    # log do uvicorn com usuario:senha (provado com credencial fake).
    # Query continua aceita p/ compat, mas access_log esta desligado.
    if req is not None and (req.proxy_url or req.accountId != 1):
        accountId, proxy_url = req.accountId, req.proxy_url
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
    if req.accountId in _STOPPED_MANUALLY and req.accountId not in _SLOTS:
        raise HTTPException(
            status_code=409,
            detail=f"SLOT_FECHADO_MANUALMENTE: slot #{req.accountId} foi "
                   "fechado deliberadamente; navigate nao reabre sozinho. "
                   "Abra com POST /api/command/start.")
    if req.accountId not in _SLOTS or not _slot_alive(_SLOTS[req.accountId]):
        # Slot ausente ou zumbi: (re)abre ja navegando (auto-cura), no
        # mesmo modo da abertura anterior (clean nao vira fail-closed).
        modo = (_SLOT_RUNTIME.get(req.accountId) or {}).get("proxy_mode")
        started = await _start_slot(req.accountId, url=req.url, proxy_mode=modo)
        return {**started, "action": "goto", "moved": True}
    lock = _op_lock(req.accountId)
    await _acquire(lock, req.accountId, 20.0, "navigate")
    try:
        page = _pick_page(_SLOTS[req.accountId]["context"])
        return await _navigate_timed(req.accountId, page, "goto", req.url)
    finally:
        _release_op(lock, req.accountId)


async def _nav_action(req: NavActionReq, action: str):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    lock = _op_lock(req.accountId)
    await _acquire(lock, req.accountId, 15.0, action)
    try:
        page = _pick_page(_SLOTS[req.accountId]["context"])
        try:
            return await _navigate_timed(req.accountId, page, action)
        except (HTTPException, FreioAtivoError, SlotMortoError):
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_sanitize_error(exc))
    finally:
        _release_op(lock, req.accountId)


@app.post("/api/agent/back")
async def api_back(req: NavActionReq):
    return await _nav_action(req, "back")


@app.post("/api/agent/forward")
async def api_forward(req: NavActionReq):
    return await _nav_action(req, "forward")


@app.post("/api/agent/reload")
async def api_reload(req: NavActionReq):
    return await _nav_action(req, "reload")


async def _eval_com_timeout(alvo, script: str, timeout_sec: float):
    """Eval serializado pelo chamador + teto: promise infinita nao
    pendura task do servidor, e eval durante navigate nao estoura
    'Execution context was destroyed' (ambos provados)."""
    teto = max(1.0, min(120.0, float(timeout_sec or 30.0)))
    try:
        return await asyncio.wait_for(alvo.evaluate(script), timeout=teto)
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=f"EVAL_TIMEOUT: script nao terminou em {teto:.0f}s "
                   "(timeout_sec ajustavel ate 120).",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_sanitize_error(exc))


@app.post("/api/agent/eval")
@_serialized(espera_sec=15.0)
async def api_eval(req: EvalReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    res = await _eval_com_timeout(page, req.script, req.timeout_sec)
    return {"status": "OK", "result": res}


@app.post("/api/agent/eval_frame")
@_serialized(espera_sec=15.0)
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
    res = await _eval_com_timeout(frame, req.script, req.timeout_sec)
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

    # Teto no clique: pagina que trava no handler (loop JS) pendurava o
    # click >30s segurando o lock do slot (provado).
    try:
        if req.human:
            await asyncio.wait_for(
                page.mouse.move(tx + random.uniform(-2, 2), ty + random.uniform(-2, 2),
                                steps=random.randint(10, 20)), timeout=10.0)
            await asyncio.sleep(random.uniform(0.05, 0.16))
        await asyncio.wait_for(
            page.mouse.click(tx, ty, button=req.button, click_count=req.click_count),
            timeout=10.0)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503,
                            detail="CLICK_TIMEOUT: pagina nao respondeu ao clique em 10s (JS travado/pesado).")
    _mark_interaction(req.accountId)
    return {"status": "OK", "x": tx, "y": ty}


_FOCO_SCRIPT = """() => {
  const el = document.activeElement;
  if (!el) return {tag: null, editable: false};
  const tag = el.tagName;
  const editable = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' ||
    el.isContentEditable === true || el.getAttribute('role') === 'textbox';
  return {tag, editable, type: el.getAttribute('type')};
}"""


@app.post("/api/agent/type")
@_serialized
async def api_type(req: TypeReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    if len(req.text) > 20000:
        raise HTTPException(status_code=400,
                            detail="TEXTO_LONGO_DEMAIS: maximo 20000 caracteres por chamada; divida em lotes.")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    if req.selector:
        loc = _visible_locator(page, req.selector)
        try:
            await loc.wait_for(state="visible", timeout=10000)
        except PlaywrightTimeoutError:
            raise HTTPException(status_code=408, detail=f"Elemento nao ficou visivel em 10s: {req.selector}")
        await loc.click()
    # Foco perdido nao finge sucesso: digitar no BODY perdia os caracteres
    # e devolvia OK (provado). Sem foco editavel = 409, salvo force=true.
    foco = {"tag": None, "editable": False}
    try:
        foco = await asyncio.wait_for(page.evaluate(_FOCO_SCRIPT), timeout=2.0)
    except Exception:
        pass
    if not req.force and not foco.get("editable"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SEM_FOCO_EDITAVEL",
                "message": "nenhum campo editavel focado; clique no campo ou passe selector (force=true para canvas/terminal).",
                "foco": foco,
            },
        )
    if req.clear_first:
        # Limpeza por teclado (Ctrl+A + Backspace): funciona em qualquer
        # tipo de input (text, password, search) sem depender de fill(),
        # que falha em alguns campos controlados por frameworks. Sem
        # seletor, limpa o campo focado (antes era ignorado em silencio).
        await page.keyboard.press("ControlOrMeta+a")
        await page.keyboard.press("Backspace")
    # Delay humano com teto total (~15s): 1000 chars a 95ms seguravam o
    # lock do slot por ~95s e todo o resto esperava na fila.
    if req.human and req.text:
        delay = max(2, min(random.randint(35, 95), int(15000 / max(1, len(req.text)))))
    else:
        delay = 0
    await page.keyboard.type(req.text, delay=delay)
    _mark_interaction(req.accountId)
    return {"status": "OK", "typed_chars": len(req.text), "foco": foco,
            "delay_ms": delay}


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


def _prune_screenshots(keep: int = 100, max_age_days: float = 7.0) -> int:
    """Poda screenshots/ (579 arquivos/78MB acumulados sem limpeza,
    provado): mantem os `keep` mais novos e nada alem de max_age_days.
    So arquivos slot_*.png do proprio Motor."""
    try:
        arquivos = sorted(SCREENSHOTS_DIR.glob("slot_*.png"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return 0
    limite_idade = time.time() - max_age_days * 86400
    removidos = 0
    for i, p in enumerate(arquivos):
        try:
            if i >= keep or p.stat().st_mtime < limite_idade:
                p.unlink()
                removidos += 1
        except Exception:
            pass
    return removidos


@app.post("/api/agent/screenshot")
async def api_screenshot(accountId: int = Query(1), full_page: bool = Query(False)):
    # Lock de CAPTURA, nao o de operacao: screenshot atras de um eval de
    # 30s so gerava SLOT_OCUPADO repetido (2026-12-12); captura nao mexe
    # na pagina e ja tem lock proprio, igual ao screenshot_b64.
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    clock = _capture_lock(accountId)
    await _acquire(clock, accountId, 6.0, "screenshot")
    try:
        return await _screenshot_locked(accountId, full_page)
    finally:
        clock.release()


async def _screenshot_locked(accountId: int, full_page: bool):
    page = _pick_page(_SLOTS[accountId]["context"])
    # Nome unico em ms: duas capturas no mesmo segundo sobrescreviam o
    # mesmo arquivo e o path anterior passava a apontar p/ outra imagem.
    out = SCREENSHOTS_DIR / f"slot_{accountId}_{int(time.time() * 1000)}.png"
    raw = await _screenshot_with_retry(page, path=str(out), full_page=full_page)
    _prune_screenshots()
    return {
        "status": "OK",
        "path": str(out),
        "url": page.url,
        "base64_len": len(base64.b64encode(raw)),
    }


_KEY_ALIASES = {
    "backspace": "Backspace", "enter": "Enter", "tab": "Tab",
    "escape": "Escape", "esc": "Escape", "delete": "Delete", "del": "Delete",
    "space": "Space", "home": "Home", "end": "End",
    "pageup": "PageUp", "pagedown": "PageDown",
    "arrowup": "ArrowUp", "arrowdown": "ArrowDown",
    "arrowleft": "ArrowLeft", "arrowright": "ArrowRight",
    "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
    "meta": "Meta", "cmd": "Meta", "command": "Meta",
    "controlormeta": "ControlOrMeta",
}


def _normalizar_key(key: str) -> str:
    """'backspace'/'ctrl+a' funcionam; Playwright exige caixa exata e
    devolvia 502 para minusculas (provado)."""
    partes = [p.strip() for p in str(key or "").split("+") if p.strip()]
    return "+".join(_KEY_ALIASES.get(p.lower(), p) for p in partes)


@app.post("/api/agent/key")
@_serialized
async def api_key(req: KeyReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    key = _normalizar_key(req.key)
    if not key:
        raise HTTPException(status_code=400, detail="TECLA_VAZIA: informe key (ex.: Enter, Backspace, ControlOrMeta+a).")
    try:
        await asyncio.wait_for(page.keyboard.press(key), timeout=5.0)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503,
                            detail="KEY_TIMEOUT: pagina nao respondeu a tecla em 5s (JS travado/pesado).")
    except HTTPException:
        raise
    except Exception as exc:
        if "Unknown key" in str(exc):
            raise HTTPException(
                status_code=400,
                detail=f"TECLA_DESCONHECIDA: {req.key!r}. Exemplos: Enter, Tab, "
                       "Backspace, Delete, Escape, ArrowDown, ControlOrMeta+a/v/c.",
            )
        raise HTTPException(status_code=502, detail=_sanitize_error(exc))
    _mark_interaction(req.accountId)
    return {"status": "OK", "key": key}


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
    cid = _normalizar_client_id(req.client_id)
    # Lease de viewport: outro cliente segurando = 409 estruturado, nao
    # disputa silenciosa. Mesmo tamanho pedido por outro cliente NAO
    # rouba o lease (provado: confirmar o tamanho tomava a posse e
    # bloqueava o dono) — devolve o estado atual sem aplicar nem renovar.
    owner = info.get("viewport_owner")
    lease_until = float(info.get("viewport_lease_until") or 0)
    atual = _viewport_real((info.get("telemetry") or {}).get("viewport"))
    if cid and owner and owner != cid and time.time() < lease_until:
        if atual == {"width": w, "height": h}:
            return {
                "status": "OK", "accountId": req.accountId,
                "width": atual["width"], "height": atual["height"],
                "requested_width": w, "requested_height": h,
                "viewport_ok": True, "aviso": None,
                "viewport_owner": owner,
                "viewport_lease_until": round(lease_until, 3),
                "viewport_lease_remaining_sec": round(lease_until - time.time(), 1),
                "viewport_generation": int(info.get("viewport_generation") or 0),
                "lease_held_by_other": True,
            }
        raise HTTPException(
            status_code=409,
            detail={
                "code": "VIEWPORT_EM_USO",
                "message": (
                    f"viewport do slot #{req.accountId} segurado por outro "
                    f"cliente ({atual['width']}x{atual['height']})"
                ),
                "viewport": atual,
                "viewport_owner": owner,
                "viewport_lease_until": round(lease_until, 3),
                "retry_after_sec": round(max(0.0, lease_until - time.time()), 1),
                "viewport_generation": int(info.get("viewport_generation") or 0),
            },
        )
    actual = await _apply_viewport(req.accountId, page, w, h, client_id=cid)
    bateu = actual == {"width": w, "height": h}
    lease_until = float(info.get("viewport_lease_until") or 0)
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
        "viewport_lease_until": round(lease_until, 3) if lease_until else None,
        "viewport_lease_remaining_sec": round(max(0.0, lease_until - time.time()), 1) if lease_until else 0,
        "viewport_generation": int(info.get("viewport_generation") or 0),
        "lease_held_by_other": False,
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


def _capture_budget(quality: int, scale: float,
                    mem: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Qualidade adaptativa sob pressao de RAM (degradacao honesta).

    VM a 90%+ de RAM: frame q92/escala2 custa CPU/memoria que falta.
    Abaixo de 500MB livres capa q55/escala0.75; abaixo de 300MB, q40/0.5.
    O chamador recebe requested vs effective + degraded/motivo."""
    mem = mem if mem is not None else _read_memory()
    avail = mem.get("memory_available_mb")
    eff_q, eff_s, motivo = int(quality), float(scale), None
    if avail is not None and avail < 300:
        eff_q, eff_s, motivo = min(eff_q, 40), min(eff_s, 0.5), "ram_critica"
    elif avail is not None and avail < 500:
        eff_q, eff_s, motivo = min(eff_q, 55), min(eff_s, 0.75), "ram_alta"
    return {"quality": eff_q, "scale": eff_s,
            "degraded": (eff_q, eff_s) != (int(quality), float(scale)),
            "degrade_reason": motivo, "memory_available_mb": avail}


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
    # Teto de 5s: pagina travada pendurava a captura >25s segurando o
    # lock (provado). Quem chama degrada e tenta de novo, ou 503 honesto.
    result = await asyncio.wait_for(
        cdp.send(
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
        ),
        timeout=5.0,
    )
    return base64.b64decode(result["data"])


@app.post("/api/agent/screenshot_b64")
async def api_screenshot_b64(
    accountId: int = Query(1),
    quality: int = Query(72),
    scale: float = Query(1.0),
    known_hash: str = Query(""),
):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    # Lock de captura proprio (fora do lock de operacao): frame nao espera
    # navigate/click; duas capturas simultaneas serializam com teto 4s.
    clock = _capture_lock(accountId)
    await _acquire(clock, accountId, 4.0, "screenshot_b64")
    try:
        return await _screenshot_b64_locked(accountId, quality, scale, known_hash)
    finally:
        clock.release()


async def _screenshot_b64_locked(accountId: int, quality: int, scale: float,
                                 known_hash: str) -> Dict[str, Any]:
    page = _pick_page(_SLOTS[accountId]["context"])
    requested_quality = max(30, min(92, int(quality)))
    requested_scale = max(0.5, min(2.0, float(scale)))
    budget = _capture_budget(requested_quality, requested_scale)
    quality, scale = budget["quality"], budget["scale"]
    # JPEG adaptativo: a janela pede qualidade/escala menores durante
    # interação e maiores parada. Se o frame for idêntico ao que o cliente
    # já tem (hash), devolve unchanged sem reenviar o base64 inteiro.
    # Com comando em curso no slot, pula o refresh (evaluate esperaria a
    # navegacao e atrasaria o frame; o CDP captura mesmo assim).
    if not _op_lock(accountId).locked():
        await _refresh_slot_state(accountId)
    started = time.perf_counter()
    try:
        raw = await _capture_jpeg(accountId, page, quality, scale)
    except Exception:
        # Degradacao honesta: uma tentativa leve; persistiu = 503 claro
        # (antes pendurava >25s em pagina travada).
        try:
            quality, scale = min(quality, 45), min(scale, 0.6)
            budget = {**budget, "degraded": True,
                      "degrade_reason": budget["degrade_reason"] or "captura_lenta"}
            raw = await _capture_jpeg(accountId, page, quality, scale)
        except Exception as exc:
            tel_erro = _SLOTS[accountId].setdefault(
                "telemetry", _new_slot_telemetry(page.url))
            tel_erro["last_capture_error"] = _sanitize_error(exc, 160)
            tel_erro["last_capture_error_at"] = round(time.time(), 3)
            raise HTTPException(
                status_code=503,
                detail="CAPTURA_INDISPONIVEL: pagina nao entregou frame "
                       f"({ _sanitize_error(exc, 120) }); tente de novo.",
            )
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
    tel["last_capture_error"] = None
    tel["last_capture_error_at"] = None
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
        "requested_quality": requested_quality,
        "requested_scale": requested_scale,
        "degraded": budget["degraded"],
        "degrade_reason": budget["degrade_reason"],
        "viewport_generation": int(info.get("viewport_generation") or 0),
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
    if req.accountId in _STOPPED_MANUALLY and req.accountId not in _SLOTS:
        raise HTTPException(
            status_code=409,
            detail=f"SLOT_FECHADO_MANUALMENTE: slot #{req.accountId} "
                   "fechado deliberadamente; abra com start explicito.")
    if req.accountId not in _SLOTS:
        modo = (_SLOT_RUNTIME.get(req.accountId) or {}).get("proxy_mode")
        await _start_slot(req.accountId, proxy_mode=modo)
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
    # access_log desligado: a linha de acesso ecoava query string com
    # credencial de proxy (provado) e crescia sem rotacao.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)
