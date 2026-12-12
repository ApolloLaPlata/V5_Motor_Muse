#!/usr/bin/env python3
"""Simple CLI for Motor V5 Linux (:5055) — designed for Muse AI agents and automation."""

import argparse
import time
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from proxy_guard import load_slots, parse_proxy_url, save_slot_config
from regras_proxy import proxy_em_quarentena

BASE_URL = os.environ.get("MOTOR_V5_URL", "http://127.0.0.1:5055").rstrip("/")
BASE_DIR = Path(__file__).resolve().parent
# Log local das trocas forcadas de proxy (host:porta apenas, sem credencial).
# *.log esta no .gitignore; MOTOR_V5_TROCAS_LOG permite isolar em teste.
TROCAS_LOG = Path(os.environ.get("MOTOR_V5_TROCAS_LOG") or (BASE_DIR / "trocas_proxy.log"))


class SetProxyError(RuntimeError):
    """Recusa do set-proxy (anti-rotacao/quarentena/reuso). codigo p/ o JSON."""

    def __init__(self, codigo: str, mensagem: str):
        super().__init__(mensagem)
        self.codigo = codigo


def _host_porta(url: str) -> str:
    """'host:porta' de uma URL de proxy, sem credencial; '' se invalida/vazia."""
    try:
        p = parse_proxy_url(url or "")
    except ValueError:
        return ""
    return f"{p['host'].lower()}:{p['port']}"


def _proxy_configurado(cfg: Dict[str, Any]) -> str:
    """host:porta ja configurado no slot; '' se conta nova/sem proxy real.

    Placeholder de template nao conta como configurado. A cadeia local
    (127.0.0.1:19000+slot) conta: a conta ja tem proxy fixo via .env.
    """
    url = str((cfg or {}).get("proxy_url") or "").strip()
    if not url or "USUARIO:SENHA" in url or "IP_PROXY" in url:
        return ""
    return _host_porta(url)


def _registrar_troca(slot: int, de: str, para: str, motivo: str) -> None:
    registro = {
        "registrado_em": datetime.now(timezone.utc).isoformat(),
        "slot": int(slot),
        "de_host_porta": de,
        "para_host_porta": para,
        "motivo": str(motivo or "")[:300],
        "via": "motor_cli set-proxy --forcar-troca",
    }
    TROCAS_LOG.parent.mkdir(parents=True, exist_ok=True)
    with TROCAS_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(registro, ensure_ascii=False) + "\n")


def set_proxy(slot: int, proxy_url: str, name: Optional[str] = None,
              forcar_troca: bool = False, confirmacao: str = "",
              motivo: str = "") -> Dict[str, Any]:
    """Configura o proxy do slot com a trava anti-rotacao do servidor v1.4.0.

    - Conta nova (slot sem proxy): primeiro proxy entra direto.
    - Mesmo host:porta (ex.: credencial atualizada): permitido.
    - Host:porta diferente em slot ja configurado: ERRO (ANTI_ROTACAO_PROXY).
      Proxy morto = conta para e ticket humano; nunca rotaciona, nunca
      reusa proxy de outro slot, reserva so nasce com conta nova.
      Liberacao so explicita: forcar_troca + confirmacao 'TROCAR-<slot>',
      registrada em log local sem credencial. A variavel
      MOTOR_V5_PERMITIR_TROCA_PROXY NAO libera o CLI (e so do servidor,
      para setup de conta nova).
    - Proxy de outro slot ou em quarentena: erro sempre, nem com a flag.
    """
    p = parse_proxy_url(proxy_url)
    novo = f"{p['host'].lower()}:{p['port']}"
    slots = load_slots()
    cfg_atual = dict(slots.get(str(int(slot))) or {})
    atual = _proxy_configurado(cfg_atual)
    # Slot 1 sem entrada no arquivo, mas com V5_PROXY_URL no ambiente:
    # load_slots ja injeta esse proxy como configurado (anti-rotacao vale).

    if proxy_em_quarentena(novo):
        raise SetProxyError(
            "FAIL_CLOSED_PROXY_QUARENTENA",
            f"proxy {novo} consta queimado na quarentena; nunca vai para "
            "conta social (pool social e exclusivo).")
    for outro_id, outro_cfg in slots.items():
        if str(outro_id) == str(int(slot)):
            continue
        outro = _proxy_configurado(outro_cfg if isinstance(outro_cfg, dict) else {})
        if outro and outro == novo and not novo.startswith("127.0.0.1:"):
            raise SetProxyError(
                "ANTI_ROTACAO_PROXY_OUTRO_SLOT",
                f"proxy {novo} ja e do slot #{outro_id}: nunca reusar proxy "
                "de outro slot (1 conta = 1 proxy fixo). Reserva so nasce "
                "com conta nova, com proxy proprio dela.")

    troca = bool(atual and atual != novo)
    if troca and not forcar_troca:
        raise SetProxyError(
            "ANTI_ROTACAO_PROXY",
            f"slot #{slot} ja tem proxy fixo ({atual}) e tentaram trocar "
            f"para ({novo}). Conta existente nao muda de rede: proxy com "
            "erro/morto = conta para e ticket humano, nunca rotaciona. "
            "Se for troca deliberada e aprovada pelo Apollo, repita com "
            "--forcar-troca --motivo \"...\" (pede confirmacao e registra "
            "em log local sem credencial).")
    if troca and confirmacao.strip() != f"TROCAR-{int(slot)}":
        raise SetProxyError(
            "TROCA_NAO_CONFIRMADA",
            f"troca forcada do slot #{slot} ({atual} -> {novo}) nao "
            f"confirmada: digite TROCAR-{int(slot)} quando pedido. "
            "Nada foi alterado.")

    cfg = dict(cfg_atual)
    cfg.update({
        "name": name or cfg.get("name") or "Conta Social",
        "proxy_url": p["url"],
        "expected_ip": p["host"],
        "proxy_mode": "proxy",
        "locale": cfg.get("locale") or "pt-BR",
        "timezone": cfg.get("timezone") or "America/Sao_Paulo",
    })
    save_slot_config(slot, cfg)
    if troca:
        _registrar_troca(slot, atual, novo, motivo)
    return {"ok": True, "slot": int(slot), "proxy_host": novo,
            "locale": cfg["locale"], "troca_forcada": troca}


def _req(method: str, path: str, body: Optional[Dict[str, Any]] = None,
         timeout: float = 60) -> Any:
    url = f"{BASE_URL}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "MotorV5-CLI/1.0"}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # Sem proxy de saida da VM: o HTTP_PROXY do ambiente desvia ate o
    # 127.0.0.1:5055 quando o NO_PROXY nao cobre (mesma armadilha da
    # janela). Timeout por comando: abrir slot/navegar passa de 45s.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        print(f"HTTP {e.code}: {raw}", file=sys.stderr)
        raise SystemExit(1)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        # Servidor morto/porta errada: mensagem clara, sem traceback.
        print(f"ERRO: Motor V5 nao respondeu em {BASE_URL} ({e}). "
              "Servidor desligado? Suba com: bash start.sh", file=sys.stderr)
        raise SystemExit(1)
    except ValueError as e:
        print(f"ERRO: resposta nao-JSON de {url}: {e}", file=sys.stderr)
        raise SystemExit(1)


def renovar_demanda() -> None:
    """Uso real renova a janela de demanda (30 min) do Motor sob
    demanda; sem uso, o reconciliador desliga limpo e nao religa."""
    try:
        estado = Path(__file__).with_name("motor_estado_desejado")
        if estado.read_text(encoding="utf-8").startswith("ligado"):
            estado.write_text(f"ligado {int(time.time()) + 1800}\n", encoding="utf-8")
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Motor V5 Linux CLI (:5055)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")
    p_tel = sub.add_parser("telemetry")
    p_tel.add_argument("--slot", type=int, default=1)

    p_sp = sub.add_parser("set-proxy")
    p_sp.add_argument("--slot", type=int, default=1)
    p_sp.add_argument("--name", default=None)
    p_sp.add_argument("--proxy", required=True, help="http://user:pass@ip:port")
    p_sp.add_argument("--forcar-troca", action="store_true",
                      help="liberacao explicita p/ trocar proxy de slot ja "
                           "configurado (pede confirmacao; registra log local)")
    p_sp.add_argument("--motivo", default="",
                      help="motivo da troca forcada (vai para o log local, sem credencial)")

    p_vp = sub.add_parser("verify-proxy")
    p_vp.add_argument("--slot", type=int, default=1)
    p_vp.add_argument("--proxy", default="")

    p_op = sub.add_parser("open")
    p_op.add_argument("--slot", type=int, default=1)
    p_op.add_argument("--url", default="about:blank")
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
    p_rsz.add_argument("--client-id", default="agente",
                       help="identidade p/ lease de viewport (padrao: agente; "
                            "a janela usa o id dela e nao disputa em silencio)")

    p_ck = sub.add_parser("cookies")
    p_ck.add_argument("--slot", type=int, default=1)

    p_cl = sub.add_parser("close")
    p_cl.add_argument("--slot", type=int, default=1)

    args = ap.parse_args()
    renovar_demanda()

    if args.cmd == "status":
        print(json.dumps(_req("GET", "/api/status"), indent=2, ensure_ascii=False))
    elif args.cmd == "telemetry":
        print(json.dumps(_req("GET", f"/api/telemetry?accountId={args.slot}"), indent=2, ensure_ascii=False))
    elif args.cmd in ("back", "forward", "reload"):
        print(json.dumps(_req("POST", f"/api/agent/{args.cmd}", {"accountId": args.slot}, timeout=120), indent=2, ensure_ascii=False))
    elif args.cmd == "set-proxy":
        confirmacao = ""
        if args.forcar_troca:
            # Confirmacao explicita: so pede se for troca de verdade; o
            # set_proxy() recusa sem ela. Host:porta apenas, sem credencial.
            atual = _proxy_configurado(load_slots().get(str(args.slot)) or {})
            novo = _host_porta(args.proxy)
            if atual and novo and atual != novo:
                print(f"ATENCAO: trocar o proxy fixo do slot #{args.slot} "
                      f"({atual} -> {novo}) quebra a regra anti-rotacao e "
                      "so pode ser feito com aprovacao do Apollo.",
                      file=sys.stderr)
                # Prompt no stderr: o stdout continua sendo so o JSON.
                print(f"Digite TROCAR-{args.slot} para confirmar: ",
                      end="", file=sys.stderr, flush=True)
                confirmacao = sys.stdin.readline().strip()
        try:
            resultado = set_proxy(args.slot, args.proxy, name=args.name,
                                  forcar_troca=args.forcar_troca,
                                  confirmacao=confirmacao, motivo=args.motivo)
        except SetProxyError as exc:
            print(json.dumps({"ok": False, "erro": exc.codigo,
                              "mensagem": str(exc)}, indent=2, ensure_ascii=False),
                  file=sys.stderr)
            raise SystemExit(2)
        except ValueError as exc:
            print(json.dumps({"ok": False, "erro": "PROXY_INVALIDO",
                              "mensagem": str(exc)}, indent=2, ensure_ascii=False),
                  file=sys.stderr)
            raise SystemExit(2)
        print(json.dumps(resultado, indent=2))
    elif args.cmd == "verify-proxy":
        # Corpo JSON, nunca query: proxy_url com credencial na URL ia
        # parar no access log do servidor (provado em auditoria).
        print(json.dumps(_req("POST", "/api/agent/verify_proxy",
                              {"accountId": args.slot, "proxy_url": args.proxy}),
                         indent=2, ensure_ascii=False))
    elif args.cmd == "open":
        print(json.dumps(_req("POST", "/api/command/start", {"accountId": args.slot, "url": args.url, "proxy_url": args.proxy}, timeout=240), indent=2, ensure_ascii=False))
    elif args.cmd == "navigate":
        print(json.dumps(_req("POST", "/api/agent/navigate", {"accountId": args.slot, "url": args.url}, timeout=120), indent=2, ensure_ascii=False))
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
        print(json.dumps(_req("POST", "/api/agent/resize", {"accountId": args.slot, "width": args.width, "height": args.height, "client_id": args.client_id}), indent=2, ensure_ascii=False))
    elif args.cmd == "cookies":
        print(json.dumps(_req("GET", f"/api/agent/cookies?accountId={args.slot}"), indent=2, ensure_ascii=False))
    elif args.cmd == "close":
        print(json.dumps(_req("POST", f"/api/command/stop?id={args.slot}"), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
