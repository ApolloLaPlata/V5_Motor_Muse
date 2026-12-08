#!/usr/bin/env python3
"""Motor V5 Linux Server (:5055) — Fail-Closed Proxy + Anti-Detect Fingerprint Browser Fleet."""

import asyncio
import base64
import json
import os
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from playwright.async_api import async_playwright, BrowserContext, Page, Playwright
from pydantic import BaseModel

from fingerprint import build_stealth_init_script, get_slot_profile_dir, load_or_create_fingerprint
from proxy_guard import ensure_local_forwarder, load_slots, resolve_slot_proxy, save_slot_config, verify_proxy_exit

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


async def _start_slot(slot_id: int, url: str = "about:blank", proxy_url: str = "", proxy_mode: Optional[str] = None) -> Dict[str, Any]:
    async with _LOCK:
        existing = _SLOTS.get(slot_id)
        if existing:
            page = _pick_page(existing["context"])
            if url and url != "about:blank":
                await page.goto(url, wait_until="domcontentloaded", timeout=35000)
            return {
                "status": "OK",
                "accountId": slot_id,
                "already_running": True,
                "url": page.url,
                "exit_ip": existing["exit_ip"],
                "fingerprint": existing["fingerprint"],
            }

        proxy_info = resolve_slot_proxy(slot_id, override_proxy_url=proxy_url, proxy_mode=proxy_mode)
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
        launch_kwargs: Dict[str, Any] = {
            "user_data_dir": str(chrome_dir),
            "headless": headless,
            "args": args,
            "user_agent": fp["user_agent"],
            "locale": fp["locale"],
            "timezone_id": fp["timezone"],
            "viewport": fp["viewport"],
            "geolocation": fp["geolocation"],
            "permissions": ["geolocation"],
            "ignore_https_errors": False,
        }
        if fwd_url:
            launch_kwargs["proxy"] = {"server": fwd_url}

        ctx = await pw.chromium.launch_persistent_context(**launch_kwargs)
        await ctx.add_init_script(build_stealth_init_script(fp))
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        if url and url != "about:blank":
            await page.goto(url, wait_until="domcontentloaded", timeout=35000)

        _SLOTS[slot_id] = {
            "accountId": slot_id,
            "context": ctx,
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
    return {"status": "OK", "slots": slots, "configured": load_slots()}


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


@app.post("/api/agent/click")
async def api_click(req: ClickReq):
    if req.accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{req.accountId} nao esta aberto")
    page = _pick_page(_SLOTS[req.accountId]["context"])
    tx, ty = req.x, req.y
    if req.selector:
        loc = page.locator(req.selector).first
        await loc.wait_for(state="visible", timeout=10000)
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
        loc = page.locator(req.selector).first
        await loc.wait_for(state="visible", timeout=10000)
        await loc.click()
        if req.clear_first:
            await loc.fill("")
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


@app.post("/api/agent/screenshot")
async def api_screenshot(accountId: int = Query(1), full_page: bool = Query(False)):
    if accountId not in _SLOTS:
        raise HTTPException(status_code=404, detail=f"Slot #{accountId} nao esta aberto")
    page = _pick_page(_SLOTS[accountId]["context"])
    out = SCREENSHOTS_DIR / f"slot_{accountId}_{int(time.time())}.png"
    raw = await page.screenshot(path=str(out), full_page=full_page)
    return {
        "status": "OK",
        "path": str(out),
        "url": page.url,
        "base64_len": len(base64.b64encode(raw)),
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
    uvicorn.run(app, host=host, port=port, log_level="info")
