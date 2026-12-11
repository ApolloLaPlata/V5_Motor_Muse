#!/usr/bin/env python3
"""Motor V5 Linux Server (:5055) — Fail-Closed Proxy + Anti-Detect Fingerprint Browser Fleet."""

import asyncio
import base64
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.request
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


def _launch_uc_chrome(slot_id: int, chrome_dir: Path, fp: Dict[str, Any], fwd_url: str, headless: bool):
    """Lança o Chrome real via undetected-chromedriver (síncrono; rodar em thread).
    Retorna (driver, cdp_port). O driver precisa ser guardado para fechar depois."""
    import undetected_chromedriver as uc

    cdp_port = _UC_CDP_PORT_BASE + slot_id
    opts = uc.ChromeOptions()
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    opts.add_argument("--enforce-webrtc-ip-permission-check")
    opts.add_argument(f"--lang={fp['locale']}")
    opts.add_argument(f"--window-size={fp['viewport']['width']},{fp['viewport']['height']}")
    # Fingerprint do slot: o Chrome via CDP não aceita user_agent no
    # launch, então passa via argumento (evita "HeadlessChrome"/Linux
    # no UA e mantém Windows/Chrome 131 da fingerprint).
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

BASE_DIR = Path(__file__).resolve().parent
SCREENSHOTS_DIR = BASE_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Motor V5 Linux (Muse VM)", version="1.0.0")

_PW: Optional[Playwright] = None
_SLOTS: Dict[int, Dict[str, Any]] = {}
_LOCK = asyncio.Lock()


class NavigateReq(BaseModel):
    accountId: int = 1
    url: str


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


class UploadReq(BaseModel):
    accountId: int = 1
    selector: str = "input[type='file']"
    file_paths: List[str]


class StartReq(BaseModel):
    accountId: int = 1
    url: str = "about:blank"
    proxy_url: str = ""
    proxy_mode: Optional[str] = None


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
    raise RuntimeError("Nenhuma aba aberta neste slot")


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


async def _start_slot(slot_id: int, url: str = "about:blank", proxy_url: str = "", proxy_mode: Optional[str] = None) -> Dict[str, Any]:
    async with _LOCK:
        existing = _SLOTS.get(slot_id)
        if existing:
            page = _pick_page(existing["context"])
            if url and url != "about:blank":
                await _goto_verified(page, url)
            return {
                "status": "OK",
                "accountId": slot_id,
                "already_running": True,
                "url": page.url,
                "exit_ip": existing["exit_ip"],
                "fingerprint": existing["fingerprint"],
            }

        proxy_info = resolve_slot_proxy(slot_id, override_proxy_url=proxy_url, proxy_mode=proxy_mode)
        # Se o proxy do slot e uma cadeia local sem ouvinte, sobe a cadeia
        # do proprio repo (proxy_cadeia.py) antes de verificar o IP.
        _ensure_chain(slot_id, proxy_info["url"])
        exit_ip = "DIRECT"
        fwd_url = ""
        if proxy_info["proxy_mode"] == "proxy":
            chk = await asyncio.to_thread(verify_proxy_exit, proxy_info["url"], proxy_info["expected_ip"], 12.0)
            exit_ip = chk["exit_ip"]
            _, fwd_url = ensure_local_forwarder(slot_id, proxy_info)

        slots_cfg = load_slots()
        slot_cfg = slots_cfg.get(str(slot_id)) or {}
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
        browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context(
            user_agent=fp["user_agent"],
            locale=fp["locale"],
            timezone_id=fp["timezone"],
            viewport=fp["viewport"],
            geolocation=fp["geolocation"],
            permissions=["geolocation"],
        )
        # O undetected-chromedriver já esconde a automação; aplica só o
        # script próprio da fingerprint (plataforma, idiomas, hardware,
        # WebGL, ruído de canvas) para manter a fingerprint do slot.
        await ctx.add_init_script(build_stealth_init_script(fp))
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        if url and url != "about:blank":
            await _goto_verified(page, url)

        _SLOTS[slot_id] = {
            "accountId": slot_id,
            "context": ctx,
            "browser": browser,
            "uc_driver": uc_driver,
            "exit_ip": exit_ip,
            "proxy_host": f"{proxy_info['host']}:{proxy_info['port']}" if proxy_info.get("host") else "DIRECT",
            "fingerprint": fp,
            "started_at": time.time(),
        }
        return {
            "status": "OK",
            "accountId": slot_id,
            "url": page.url,
            "exit_ip": exit_ip,
            "proxy_host": _SLOTS[slot_id]["proxy_host"],
            "fingerprint": fp,
        }


async def _stop_slot(slot_id: int) -> Dict[str, Any]:
    async with _LOCK:
        item = _SLOTS.pop(slot_id, None)
        if not item:
            return {"status": "OK", "accountId": slot_id, "was_running": False}
        try:
            await item["context"].close()
        except Exception:
            pass
        try:
            browser = item.get("browser")
            if browser:
                await browser.close()
        except Exception:
            pass
        try:
            uc_driver = item.get("uc_driver")
            if uc_driver:
                await asyncio.to_thread(uc_driver.quit)
        except Exception:
            pass
        return {"status": "OK", "accountId": slot_id, "stopped": True}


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
            f"<b>Slot #{sid}</b> | Exit IP: <code>{info['exit_ip']}</code> | Proxy: <code>{info['proxy_host']}</code><br/>"
            f"URL: <code>{cur_url}</code> | UA: <small>{info['fingerprint']['user_agent'][:75]}...</small></div>"
        )
    body = "".join(cards) or "<p>Nenhum slot aberto no momento. Use <code>motor_cli.py open --slot 1</code>.</p>"
    return f"<html><body style='background:#020617;color:#e2e8f0;font-family:sans-serif;padding:24px'><h2>Motor V5 Linux (Muse VM :5055)</h2>{body}</body></html>"


@app.get("/api/status")
@app.get("/api/fleet/health")
async def api_status():
    return {
        "status": "ONLINE",
        "engine": "Motor V5 Linux (Playwright + Anti-Detect + Fail-Closed Proxy)",
        "port": int(os.environ.get("MOTOR_V5_PORT", "5055")),
        "active_slots": sorted(_SLOTS.keys()),
        "configured_slots": sorted(int(k) for k in load_slots().keys() if str(k).isdigit()),
    }


@app.on_event("startup")
async def _autostart_slots():
    """Abre sozinho os slots de inicializacao (padrao: slot 1 no muse.ai).

    Garante que, apos um reboot, o navegador ja esteja aberto com proxy e
    fingerprint, sem ninguem precisar abrir a mao. Se o proxy nao estiver
    configurado, falha fechado (log) e o servidor continua no ar.
    Desligar: MOTOR_V5_AUTOSTART_SLOTS= (vazio) no .env.
    """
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
            print(f"[motor-v5] autostart slot #{sid} falhou (fail-closed): {exc}", flush=True)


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
        })
    return {"status": "OK", "slots": slots, "configured": {k: _sanitize_slot_config(v) for k, v in load_slots().items()}}


@app.post("/api/agent/verify_proxy")
async def api_verify_proxy(accountId: int = Query(1), proxy_url: str = Query("")):
    try:
        p = resolve_slot_proxy(accountId, override_proxy_url=proxy_url)
        res = await asyncio.to_thread(verify_proxy_exit, p["url"], p["expected_ip"], 12.0)
        return {"accountId": accountId, "proxy_host": f"{p['host']}:{p['port']}", **res}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/command/start")
async def api_start(req: Optional[StartReq] = None, id: int = Query(1), url: str = Query("about:blank")):
    sid = req.accountId if req else id
    target = req.url if req else url
    prx = req.proxy_url if req else ""
    pmode = req.proxy_mode if req else None
    try:
        return await _start_slot(sid, url=target, proxy_url=prx, proxy_mode=pmode)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/command/stop")
async def api_stop(id: int = Query(1)):
    return await _stop_slot(id)


@app.post("/api/agent/navigate")
async def api_navigate(req: NavigateReq):
    if req.accountId not in _SLOTS:
        await _start_slot(req.accountId, url=req.url)
    page = _pick_page(_SLOTS[req.accountId]["context"])
    await page.goto(req.url, wait_until="domcontentloaded", timeout=35000)
    return {"status": "OK", "accountId": req.accountId, "url": page.url, "title": await page.title()}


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
    return {"status": "OK", "x": tx, "y": ty}


@app.post("/api/agent/type")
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
            # que falha em alguns campos controlados por frameworks.
            await page.keyboard.press("ControlOrMeta+a")
            await page.keyboard.press("Backspace")
    delay = random.randint(35, 95) if req.human else 0
    await page.keyboard.type(req.text, delay=delay)
    return {"status": "OK", "typed_chars": len(req.text)}


@app.post("/api/agent/upload")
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
async def api_key(req: KeyReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    await page.keyboard.press(req.key)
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
async def api_scroll(req: ScrollReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    if req.x is None or req.y is None:
        await page.mouse.wheel(req.delta_x, req.delta_y)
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
    return {"status": "OK", "delta_x": req.delta_x, "delta_y": req.delta_y}


@app.post("/api/agent/resize")
async def api_resize(req: ResizeReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    w = max(240, min(2560, int(req.width)))
    h = max(240, min(1600, int(req.height)))
    await page.set_viewport_size({"width": w, "height": h})
    return {"status": "OK", "accountId": req.accountId, "width": w, "height": h}


@app.post("/api/agent/screenshot_b64")
async def api_screenshot_b64(accountId: int = Query(1)):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    page = _pick_page(_SLOTS[accountId]["context"])
    # JPEG q72 em vez de PNG: a tela ao vivo e capturada a cada ~1,5 s e
    # trafega em base64 ate a janela do usuario. PNG de viewport cheio
    # custava ~166 ms de encode e 5-10x mais bytes; JPEG corta o encode
    # e a transferencia drasticamente, com nitidez de texto preservada
    # em q72 — a digitaçao e a rolagem param de disputar CPU/rede com
    # a captura. O campo "mime" diz ao cliente o formato real.
    raw = await _screenshot_with_retry(page, type="jpeg", quality=72)
    vp = page.viewport_size or {"width": 0, "height": 0}
    return {
        "status": "OK",
        "url": page.url,
        "title": await page.title(),
        "width": vp["width"],
        "height": vp["height"],
        "mime": "image/jpeg",
        "base64": base64.b64encode(raw).decode("ascii"),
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
