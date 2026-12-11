#!/usr/bin/env python3
"""Simple CLI for Motor V5 Linux (:5055) — designed for Muse AI agents and automation."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from proxy_guard import parse_proxy_url, save_slot_config

BASE_URL = os.environ.get("MOTOR_V5_URL", "http://127.0.0.1:5055").rstrip("/")


def _req(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    url = f"{BASE_URL}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "MotorV5-CLI/1.0"}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        print(f"HTTP {e.code}: {raw}", file=sys.stderr)
        raise SystemExit(1)
    except Exception as e:
        print(f"ERROR connecting to {url}: {e}", file=sys.stderr)
        raise SystemExit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Motor V5 Linux CLI (:5055)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")
    p_tel = sub.add_parser("telemetry")
    p_tel.add_argument("--slot", type=int, default=1)

    p_sp = sub.add_parser("set-proxy")
    p_sp.add_argument("--slot", type=int, default=1)
    p_sp.add_argument("--name", default="Conta Social")
    p_sp.add_argument("--proxy", required=True, help="http://user:pass@ip:port")

    p_vp = sub.add_parser("verify-proxy")
    p_vp.add_argument("--slot", type=int, default=1)
    p_vp.add_argument("--proxy", default="")

    p_op = sub.add_parser("open")
    p_op.add_argument("--slot", type=int, default=1)
    p_op.add_argument("--url", default="https://api.ipify.org")
    p_op.add_argument("--proxy", default="")

    p_nav = sub.add_parser("navigate")
    p_nav.add_argument("--slot", type=int, default=1)
    p_nav.add_argument("--url", required=True)

    for _cmd in ("back", "forward", "reload"):
        _p = sub.add_parser(_cmd)
        _p.add_argument("--slot", type=int, default=1)

    p_clk = sub.add_parser("click")
    p_clk.add_argument("--slot", type=int, default=1)
    p_clk.add_argument("--selector", default=None)
    p_clk.add_argument("--x", type=float, default=0)
    p_clk.add_argument("--y", type=float, default=0)

    p_typ = sub.add_parser("type")
    p_typ.add_argument("--slot", type=int, default=1)
    p_typ.add_argument("--selector", default=None)
    p_typ.add_argument("--text", required=True)
    p_typ.add_argument("--clear", action="store_true")

    p_up = sub.add_parser("upload")
    p_up.add_argument("--slot", type=int, default=1)
    p_up.add_argument("--selector", default="input[type='file']")
    p_up.add_argument("--file", action="append", required=True)

    p_ev = sub.add_parser("eval")
    p_ev.add_argument("--slot", type=int, default=1)
    p_ev.add_argument("--script", required=True)

    p_sc = sub.add_parser("screenshot")
    p_sc.add_argument("--slot", type=int, default=1)
    p_sc.add_argument("--full", action="store_true")

    p_key = sub.add_parser("key")
    p_key.add_argument("--slot", type=int, default=1)
    p_key.add_argument("--key", required=True, help="ex.: Enter, Tab, Backspace, ArrowDown, Escape")

    p_scr = sub.add_parser("scroll")
    p_scr.add_argument("--slot", type=int, default=1)
    p_scr.add_argument("--dx", type=float, default=0)
    p_scr.add_argument("--dy", type=float, default=0)

    p_rsz = sub.add_parser("resize")
    p_rsz.add_argument("--slot", type=int, default=1)
    p_rsz.add_argument("--width", type=int, required=True)
    p_rsz.add_argument("--height", type=int, required=True)

    p_ck = sub.add_parser("cookies")
    p_ck.add_argument("--slot", type=int, default=1)

    p_cl = sub.add_parser("close")
    p_cl.add_argument("--slot", type=int, default=1)

    args = ap.parse_args()

    if args.cmd == "status":
        print(json.dumps(_req("GET", "/api/status"), indent=2, ensure_ascii=False))
    elif args.cmd == "telemetry":
        print(json.dumps(_req("GET", f"/api/telemetry?accountId={args.slot}"), indent=2, ensure_ascii=False))
    elif args.cmd in ("back", "forward", "reload"):
        print(json.dumps(_req("POST", f"/api/agent/{args.cmd}", {"accountId": args.slot}), indent=2, ensure_ascii=False))
    elif args.cmd == "set-proxy":
        p = parse_proxy_url(args.proxy)
        cfg = save_slot_config(
            args.slot,
            {
                "name": args.name,
                "proxy_url": p["url"],
                "expected_ip": p["host"],
                "proxy_mode": "proxy",
                "locale": "pt-BR",
                "timezone": "America/Sao_Paulo",
            },
        )
        print(json.dumps({"ok": True, "slot": args.slot, "proxy_host": f"{p['host']}:{p['port']}", "locale": cfg["locale"]}, indent=2))
    elif args.cmd == "verify-proxy":
        q = f"?accountId={args.slot}" + (f"&proxy_url={urllib.parse.quote(args.proxy)}" if args.proxy else "")
        print(json.dumps(_req("POST", f"/api/agent/verify_proxy{q}"), indent=2, ensure_ascii=False))
    elif args.cmd == "open":
        print(json.dumps(_req("POST", "/api/command/start", {"accountId": args.slot, "url": args.url, "proxy_url": args.proxy}), indent=2, ensure_ascii=False))
    elif args.cmd == "navigate":
        print(json.dumps(_req("POST", "/api/agent/navigate", {"accountId": args.slot, "url": args.url}), indent=2, ensure_ascii=False))
    elif args.cmd == "click":
        print(json.dumps(_req("POST", "/api/agent/click", {"accountId": args.slot, "selector": args.selector, "x": args.x, "y": args.y}), indent=2, ensure_ascii=False))
    elif args.cmd == "type":
        print(json.dumps(_req("POST", "/api/agent/type", {"accountId": args.slot, "selector": args.selector, "text": args.text, "clear_first": args.clear}), indent=2, ensure_ascii=False))
    elif args.cmd == "upload":
        print(json.dumps(_req("POST", "/api/agent/upload", {"accountId": args.slot, "selector": args.selector, "file_paths": args.file}), indent=2, ensure_ascii=False))
    elif args.cmd == "eval":
        print(json.dumps(_req("POST", "/api/agent/eval", {"accountId": args.slot, "script": args.script}), indent=2, ensure_ascii=False))
    elif args.cmd == "screenshot":
        print(json.dumps(_req("POST", f"/api/agent/screenshot?accountId={args.slot}&full_page={'true' if args.full else 'false'}"), indent=2, ensure_ascii=False))
    elif args.cmd == "key":
        print(json.dumps(_req("POST", "/api/agent/key", {"accountId": args.slot, "key": args.key}), indent=2, ensure_ascii=False))
    elif args.cmd == "scroll":
        print(json.dumps(_req("POST", "/api/agent/scroll", {"accountId": args.slot, "delta_x": args.dx, "delta_y": args.dy}), indent=2, ensure_ascii=False))
    elif args.cmd == "resize":
        print(json.dumps(_req("POST", "/api/agent/resize", {"accountId": args.slot, "width": args.width, "height": args.height}), indent=2, ensure_ascii=False))
    elif args.cmd == "cookies":
        print(json.dumps(_req("GET", f"/api/agent/cookies?accountId={args.slot}"), indent=2, ensure_ascii=False))
    elif args.cmd == "close":
        print(json.dumps(_req("POST", f"/api/command/stop?id={args.slot}"), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
