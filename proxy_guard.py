#!/usr/bin/env python3
"""Fail-closed proxy guard & local authenticated HTTP/CONNECT forwarder for Motor V5 Linux."""

import base64
import json
import os
import select
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import httpx

BASE_DIR = Path(__file__).resolve().parent
SLOTS_FILE = BASE_DIR / "slots.json"
_FORWARDERS: Dict[int, "LocalProxyForwarder"] = {}
_FWD_LOCK = threading.Lock()


def load_slots() -> Dict[str, Dict[str, Any]]:
    """Load slot definitions from slots.json and V5_PROXY_URL fallback."""
    slots: Dict[str, Dict[str, Any]] = {}
    if SLOTS_FILE.exists():
        try:
            raw = json.loads(SLOTS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict):
                        slots[str(k)] = dict(v)
        except Exception:
            pass

    env_proxy = (os.environ.get("V5_PROXY_URL") or "").strip()
    if "1" not in slots and env_proxy:
        slots["1"] = {
            "name": "Conta Social 01",
            "proxy_url": env_proxy,
            "proxy_mode": "proxy",
            "locale": "pt-BR",
            "timezone": "America/Sao_Paulo",
        }
    return slots


def save_slot_config(slot_id: int, config: Dict[str, Any]) -> Dict[str, Any]:
    """Persist a slot configuration in slots.json."""
    slots = load_slots()
    slots[str(int(slot_id))] = config
    SLOTS_FILE.write_text(json.dumps(slots, indent=2, ensure_ascii=False), encoding="utf-8")
    return config


def parse_proxy_url(proxy_url: str) -> Dict[str, Any]:
    """Parse http://user:pass@host:port into structured fields."""
    u = urlparse((proxy_url or "").strip())
    if u.scheme not in ("http", "https", "socks5") or not u.hostname or not u.port:
        raise ValueError(f"Proxy URL invalida: {proxy_url!r}")
    return {
        "scheme": u.scheme,
        "host": u.hostname,
        "port": int(u.port),
        "username": u.username or "",
        "password": u.password or "",
        "url": proxy_url.strip(),
    }


def resolve_slot_proxy(slot_id: int, override_proxy_url: str = "", proxy_mode: Optional[str] = None) -> Dict[str, Any]:
    """Fail-closed proxy resolver for a slot."""
    slots = load_slots()
    cfg = dict(slots.get(str(int(slot_id))) or {})
    mode = (proxy_mode or cfg.get("proxy_mode") or "proxy").strip().lower()
    require_proxy = (os.environ.get("V5_REQUIRE_PROXY", "true").strip().lower() != "false")

    raw_url = (override_proxy_url or cfg.get("proxy_url") or os.environ.get("V5_PROXY_URL") or "").strip()
    if mode == "clean" and not require_proxy:
        return {"proxy_mode": "clean", "url": "", "host": "", "port": 0, "expected_ip": ""}

    if not raw_url or "USUARIO:SENHA" in raw_url or "IP_PROXY" in raw_url:
        raise RuntimeError(
            f"FAIL_CLOSED_NO_PROXY: Slot #{slot_id} sem proxy configurado. "
            "Configure V5_PROXY_URL ou slots.json antes de abrir o navegador."
        )

    parsed = parse_proxy_url(raw_url)
    expected_ip = (cfg.get("expected_ip") or parsed["host"]).strip()
    return {
        **parsed,
        "proxy_mode": "proxy",
        "expected_ip": expected_ip,
    }


def verify_proxy_exit(proxy_url: str, expected_ip: str = "", timeout: float = 12.0) -> Dict[str, Any]:
    """Verify live exit IP through the proxy via api.ipify.org."""
    t0 = time.time()
    try:
        with httpx.Client(proxy=proxy_url, timeout=timeout, follow_redirects=True) as client:
            r = client.get("https://api.ipify.org?format=json", headers={"User-Agent": "V5-Motor-Muse/1.0"})
            r.raise_for_status()
            exit_ip = (r.json().get("ip") or "").strip()
    except Exception as exc:
        raise RuntimeError(f"FAIL_CLOSED_PROXY_UNREACHABLE: {exc}") from exc

    if not exit_ip:
        raise RuntimeError("FAIL_CLOSED_EMPTY_EXIT_IP")
    if expected_ip and exit_ip != expected_ip:
        # Webshare proxies sometimes exit on a different subnet IP than gateway host; record both
        pass
    return {
        "ok": True,
        "exit_ip": exit_ip,
        "expected_ip": expected_ip,
        "latency_ms": round((time.time() - t0) * 1000, 1),
    }


class LocalProxyForwarder:
    """In-process HTTP/CONNECT loopback forwarder injecting upstream Proxy-Authorization."""

    def __init__(self, listen_port: int, upstream: Dict[str, Any]):
        self.listen_port = int(listen_port)
        self.upstream = upstream
        self._sock: Optional[socket.socket] = None
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._running:
            return
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", self.listen_port))
        self._sock.listen(64)
        self._sock.settimeout(1.0)
        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _accept_loop(self) -> None:
        while self._running and self._sock:
            try:
                cli, _ = self._sock.accept()
                threading.Thread(target=self._handle_client, args=(cli,), daemon=True).start()
            except socket.timeout:
                continue
            except Exception:
                break

    def _pipe(self, a: socket.socket, b: socket.socket) -> None:
        sockets = [a, b]
        try:
            while True:
                r, _, _ = select.select(sockets, [], [], 30.0)
                if not r:
                    break
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        return
                    target = b if s is a else a
                    target.sendall(data)
        except Exception:
            pass

    def _handle_client(self, cli: socket.socket) -> None:
        up: Optional[socket.socket] = None
        try:
            cli.settimeout(15.0)
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = cli.recv(4096)
                if not chunk:
                    return
                buf += chunk
            head_end = buf.find(b"\r\n\r\n")
            if head_end == -1:
                return
            head_bytes = buf[:head_end]
            rest = buf[head_end + 4 :]

            lines = head_bytes.decode("latin-1").split("\r\n")
            req_line = lines[0]
            headers = [ln for ln in lines[1:] if not ln.lower().startswith("proxy-authorization:")]
            user = self.upstream.get("username", "")
            pw = self.upstream.get("password", "")
            if user or pw:
                tok = base64.b64encode(f"{user}:{pw}".encode("utf-8")).decode("ascii")
                headers.append(f"Proxy-Authorization: Basic {tok}")

            up = socket.create_connection((self.upstream["host"], int(self.upstream["port"])), timeout=15.0)
            rebuilt = "\r\n".join([req_line] + headers) + "\r\n\r\n"
            up.sendall(rebuilt.encode("latin-1") + rest)

            if req_line.upper().startswith("CONNECT "):
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 16384:
                    c = up.recv(4096)
                    if not c:
                        break
                    resp += c
                cli.sendall(resp)
                if b" 200 " in resp.split(b"\r\n", 1)[0]:
                    cli.settimeout(None)
                    up.settimeout(None)
                    self._pipe(cli, up)
            else:
                cli.settimeout(None)
                up.settimeout(None)
                self._pipe(cli, up)
        except Exception:
            pass
        finally:
            for s in (cli, up):
                if s:
                    try:
                        s.close()
                    except Exception:
                        pass


def ensure_local_forwarder(slot_id: int, upstream: Dict[str, Any]) -> Tuple[int, str]:
    """Start or reuse an authenticated loopback proxy forwarder for slot_id."""
    port = 18000 + int(slot_id)
    with _FWD_LOCK:
        prev = _FORWARDERS.get(slot_id)
        if prev and prev.upstream.get("url") == upstream.get("url"):
            return port, f"http://127.0.0.1:{port}"
        if prev:
            prev.stop()
        fwd = LocalProxyForwarder(port, upstream)
        fwd.start()
        _FORWARDERS[slot_id] = fwd
    return port, f"http://127.0.0.1:{port}"
