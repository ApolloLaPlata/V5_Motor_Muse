#!/usr/bin/env python3
"""Fail-closed proxy guard & local authenticated HTTP/CONNECT forwarder for Motor V5 Linux.

Pré-voo ASSERTIVO (grau do PC, analise 2026-12-11 §3/§4): antes de abrir,
mede o IP de saída pelo proxy e EXIGE igualdade com o IP esperado real
(slots.json ou MAPA-CONTAS). Divergiu = FAIL_CLOSED_EXIT_IP_MISMATCH, não
abre. Anti-rotação e quarentena vêm de regras_proxy.py. Sem proxy ou proxy
morto = fail-closed, nunca navega direto (kill-switch).
"""

import base64
import ipaddress
import json
import os
import re
import select
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from regras_proxy import proxy_em_quarentena, validar_sem_rotacao

BASE_DIR = Path(__file__).resolve().parent
# MOTOR_V5_SLOTS_FILE permite testar o CLI num slots.json isolado (tmp),
# sem tocar na configuracao real da conta.
SLOTS_FILE = Path(os.environ.get("MOTOR_V5_SLOTS_FILE") or (BASE_DIR / "slots.json"))
_FORWARDERS: Dict[int, "LocalProxyForwarder"] = {}
_FWD_LOCK = threading.Lock()


def _load_slots_file() -> Dict[str, Dict[str, Any]]:
    """So o que esta gravado em slots.json (sem fallback de ambiente)."""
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
    return slots


def load_slots() -> Dict[str, Dict[str, Any]]:
    """Load slot definitions from slots.json and V5_PROXY_URL fallback."""
    slots = _load_slots_file()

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
    """Persist a slot configuration in slots.json.

    Grava a partir do arquivo puro: o fallback V5_PROXY_URL (slot 1 via
    .env) nao e materializado em slots.json ao salvar outro slot.

    Arquivo existente mas ilegivel (JSON quebrado apos troca de VM/kill
    no meio da escrita): RECUSA salvar. _load_slots_file tolera e devolve
    {} para leitura fail-closed; se o save partisse dai, apagaria a
    configuracao de TODOS os outros slots em silencio. Escrita atomica
    (tmp + replace) para nao deixar slots.json rasgado.
    """
    if SLOTS_FILE.exists():
        try:
            bruto = json.loads(SLOTS_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(
                "SLOTS_JSON_CORROMPIDO: slots.json existe mas nao e JSON "
                "valido; nao vou sobrescrever (apagaria os outros slots). "
                "Confira/restaure o arquivo e tente de novo."
            ) from exc
        if not isinstance(bruto, dict):
            raise RuntimeError(
                "SLOTS_JSON_CORROMPIDO: slots.json nao e um objeto JSON; "
                "nao vou sobrescrever (apagaria os outros slots)."
            )
    slots = _load_slots_file()
    slots[str(int(slot_id))] = config
    SLOTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SLOTS_FILE.with_suffix(SLOTS_FILE.suffix + ".tmp-motor-v5")
    tmp.write_text(json.dumps(slots, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SLOTS_FILE)
    return config


def parse_proxy_url(proxy_url: str) -> Dict[str, Any]:
    """Parse http://user:pass@host:port into structured fields."""
    u = urlparse((proxy_url or "").strip())
    if u.scheme not in ("http", "https", "socks5") or not u.hostname or not u.port:
        # Nunca ecoar a URL: ela carrega usuario:senha do proxy.
        raise ValueError("Proxy URL invalida (esperado http://USUARIO:SENHA@IP:PORTA)")
    return {
        "scheme": u.scheme,
        "host": u.hostname,
        "port": int(u.port),
        "username": u.username or "",
        "password": u.password or "",
        "url": proxy_url.strip(),
    }


def _ip_real(valor: str) -> bool:
    """True se é IP de verdade (não vazio, não loopback, não unspecified)."""
    texto = (valor or "").strip()
    if not texto:
        return False
    try:
        ip = ipaddress.ip_address(texto)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_unspecified)


def assert_exit_ip(exit_ip: str, expected_ip: str) -> None:
    """Asserta IP de saída == esperado quando o esperado é IP real.

    Testável sem rede. Esperado vazio/loopback (cadeia local sem mapa)
    não asserta — mas com MAPA-CONTAS o esperado é sempre o IP real.
    """
    if _ip_real(expected_ip) and (exit_ip or "").strip() != expected_ip.strip():
        raise RuntimeError(
            f"FAIL_CLOSED_EXIT_IP_MISMATCH: IP de saida medido {exit_ip!r} "
            f"!= IP esperado {expected_ip!r}. Nao abre: proxy trocado, "
            "remanejado por sync ou de outra conta. Conta existente nao "
            "muda de rede (anti-rotacao)."
        )


def _mapa_contas_slot(slot_id: int) -> Dict[str, Any]:
    """Entrada do slot no MAPA-CONTAS (fonte do IP esperado real)."""
    path = Path(os.environ.get(
        "V5_MAPA_CONTAS",
        str(Path.home() / "workspace" / "hive-buzz-v5" / "MAPA-CONTAS.json"),
    )).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    for conta in (data.get("contas") or []) if isinstance(data, dict) else []:
        if isinstance(conta, dict) and conta.get("slot") == int(slot_id):
            return conta
    return {}


def resolve_slot_proxy(slot_id: int, override_proxy_url: str = "", proxy_mode: Optional[str] = None) -> Dict[str, Any]:
    """Fail-closed proxy resolver for a slot.

    Anti-rotação: override com host:porta diferente do configurado é erro,
    salvo MOTOR_V5_PERMITIR_TROCA_PROXY=1 (só setup de conta nova).
    Proxy em quarentena (queimado) é erro fail-closed. expected_ip real
    vem do cfg ou, se cfg traz loopback/vazio (cadeia local), do
    MAPA-CONTAS (contas[].ip_saida do slot).
    """
    slots = load_slots()
    cfg = dict(slots.get(str(int(slot_id))) or {})
    mode = (proxy_mode or cfg.get("proxy_mode") or "proxy").strip().lower()
    require_proxy = (os.environ.get("V5_REQUIRE_PROXY", "true").strip().lower() != "false")

    # V5_PROXY_URL e o proxy do SLOT 1. Antes, qualquer slot sem proxy_url
    # herdava o proxy do slot 1 em silencio (duas contas, mesmo IP =
    # quebra do 1 conta = 1 proxy). Demais slots: V5_PROXY_URL_<N>.
    env_proxy = (
        os.environ.get("V5_PROXY_URL")
        if int(slot_id) == 1
        else os.environ.get(f"V5_PROXY_URL_{int(slot_id)}")
    )
    configurado = (cfg.get("proxy_url") or env_proxy or "").strip()
    override = (override_proxy_url or "").strip()
    if override and configurado and os.environ.get(
        "MOTOR_V5_PERMITIR_TROCA_PROXY", ""
    ).strip() != "1":
        validar_sem_rotacao(slot_id, configurado, override)

    raw_url = (override or configurado).strip()
    if mode == "clean" and not require_proxy:
        return {"proxy_mode": "clean", "url": "", "host": "", "port": 0, "expected_ip": ""}

    if not raw_url or "USUARIO:SENHA" in raw_url or "IP_PROXY" in raw_url:
        raise RuntimeError(
            f"FAIL_CLOSED_NO_PROXY: Slot #{slot_id} sem proxy configurado. "
            "Configure V5_PROXY_URL ou slots.json antes de abrir o navegador."
        )

    parsed = parse_proxy_url(raw_url)
    mapa = _mapa_contas_slot(slot_id)
    expected_cfg = str(cfg.get("expected_ip") or "").strip()
    if _ip_real(expected_cfg):
        expected_ip = expected_cfg
    elif _ip_real(str(mapa.get("ip_saida") or "")):
        expected_ip = str(mapa["ip_saida"]).strip()
    else:
        # Placeholder loopback/vazio nao e IP esperado: pre-voo sai
        # NAO-assertivo e diz isso (antes reportava 127.0.0.1 como se
        # fosse o esperado, fingindo conferencia).
        expected_ip = ""

    if proxy_em_quarentena(f"{parsed['host']}:{parsed['port']}") or (
        _ip_real(expected_ip) and proxy_em_quarentena(expected_ip)
    ):
        raise RuntimeError(
            f"FAIL_CLOSED_PROXY_QUARENTENA: proxy/IP esperado do slot "
            f"#{slot_id} consta queimado na quarentena. Proxy queimado "
            "nunca vai para social; pool social e exclusivo."
        )

    return {
        **parsed,
        "proxy_mode": "proxy",
        "expected_ip": expected_ip,
        "timezone": cfg.get("timezone") or mapa.get("timezone") or "America/Sao_Paulo",
        "locale": cfg.get("locale") or "pt-BR",
    }


def verify_proxy_exit(proxy_url: str, expected_ip: str = "", timeout: float = 12.0) -> Dict[str, Any]:
    """Mede o IP de saída pelo proxy e ASSERTE igualdade com o esperado."""
    # httpx so aqui: importar no topo quebrava o motor_cli inteiro no
    # python do sistema (sem .venv) com traceback, ate p/ status/set-proxy
    # que nao usam httpx. Sem httpx = fail-closed com mensagem clara.
    try:
        import httpx
    except ImportError as exc:
        raise RuntimeError(
            "FAIL_CLOSED_SEM_HTTPX: dependencia httpx ausente (sem .venv?). "
            "Rode bash install.sh ou use .venv/bin/python. Nao abre sem "
            "verificar o proxy."
        ) from exc
    t0 = time.time()
    try:
        with httpx.Client(proxy=proxy_url, timeout=timeout, follow_redirects=True) as client:
            r = client.get("https://api.ipify.org?format=json", headers={"User-Agent": "V5-Motor-Muse/1.0"})
            r.raise_for_status()
            exit_ip = (r.json().get("ip") or "").strip()
    except Exception as exc:
        # httpx pode ecoar a URL do proxy com credencial: mascara sempre.
        limpo = re.sub(r"(://)[^/@\s]+@", r"\1***@", str(exc))[:300]
        raise RuntimeError(f"FAIL_CLOSED_PROXY_UNREACHABLE: {limpo}") from exc

    if not exit_ip:
        raise RuntimeError("FAIL_CLOSED_EMPTY_EXIT_IP")
    assert_exit_ip(exit_ip, expected_ip)
    assertivo = _ip_real(expected_ip)
    return {
        "ok": True,
        "exit_ip": exit_ip,
        "expected_ip": expected_ip,
        # Sem IP esperado real nao houve conferencia de identidade:
        # o chamador ve isso em vez de um ok fingido.
        "assertivo": assertivo,
        "aviso": None if assertivo else (
            "sem IP esperado real (slots.json expected_ip ou MAPA-CONTAS): "
            "IP de saida medido, mas nao conferido contra o esperado"
        ),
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

    def is_alive(self) -> bool:
        """Ouvindo de verdade (thread de accept viva), nao so registrado."""
        return bool(self._running and self._sock is not None
                    and self._thread is not None and self._thread.is_alive())

    def start(self) -> None:
        if self.is_alive():
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", self.listen_port))
        except OSError as exc:
            sock.close()
            raise RuntimeError(
                f"FAIL_CLOSED_FORWARDER_PORTA_OCUPADA: 127.0.0.1:"
                f"{self.listen_port} ja tem ouvinte (processo alheio ou "
                "forwarder orfao de outra instancia). Nao abre: o Chrome "
                "sairia por um proxy que nao e o do slot."
            ) from exc
        sock.listen(64)
        sock.settimeout(1.0)
        self._sock = sock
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
        # Reuso so se vivo: accept loop morto com registro presente fazia
        # o slot abrir com forwarder morto (verify mede o upstream direto,
        # nao via forwarder) e toda navegacao falhava sem causa clara.
        if prev and prev.upstream.get("url") == upstream.get("url") and prev.is_alive():
            return port, f"http://127.0.0.1:{port}"
        if prev:
            prev.stop()
        fwd = LocalProxyForwarder(port, upstream)
        fwd.start()
        _FORWARDERS[slot_id] = fwd
    return port, f"http://127.0.0.1:{port}"


def stop_local_forwarder(slot_id: int) -> bool:
    """Fecha o forwarder do slot (porta 18000+slot) e solta a credencial
    da memoria. Sem isto, fechar o slot deixava a porta escutando com a
    credencial do proxy viva no processo (vazamento provado em auditoria:
    stop do slot nao chamava stop() de ninguem)."""
    with _FWD_LOCK:
        fwd = _FORWARDERS.pop(int(slot_id), None)
    if fwd is None:
        return False
    fwd.stop()
    return True
