#!/usr/bin/env python3
"""proxy_cadeia.py — proxy local de encadeamento do Motor V5 Linux.

Parte do Motor V5 (origem: V5 Online). O servidor (motor_server.py) sobe
esta cadeia automaticamente quando o proxy do slot aponta para um
endereco de loopback sem ninguem ouvindo (veja _ensure_chain).

Problema: nesta VM o proxy de saída (egress) bloqueia TCP direto. Um
navegador (ou o requests) NÃO consegue falar direto com um proxy Webshare:
a rede intercepta e devolve "Other TCP connections is turned off".

Solução: encadear. O navegador fala com ESTE proxy local (localhost), e
ele faz o caminho em dois CONNECTs:

  navegador -> localhost:PORTA -> proxy de saída (CONNECT para o Webshare)
            -> proxy Webshare (CONNECT para o destino) -> site

  1. Abre TCP com o proxy de saída e manda CONNECT <webshare_host:porta>.
  2. Dentro desse túnel, manda CONNECT <destino:porta> com a autenticação
     do Webshare.
  3. Repassa os bytes nos dois sentidos até fechar.

Uso:
  python3 proxy_cadeia.py --port 18080 \
      --upstream http://USUARIO:SENHA@203.0.113.44:6312

  --upstream também aceita host:porta, com usuário/senha por
  --upstream-user / --upstream-pass ou pelas variáveis de ambiente
  WEBSHARE_PROXY_USER e WEBSHARE_PROXY_PASS.

  O proxy de saída vem da variável de ambiente HTTP_PROXY/HTTPS_PROXY
  (já existe nesta VM) ou de --egress http://host:porta. A senha do
  proxy de saída, se houver, é lida do ambiente e NUNCA escrita em
  arquivo ou log.

Também responde GET /saude (200 {"ok": true}) para checagem local.

Só biblioteca padrão Python. Escuta só em 127.0.0.1.
"""

import argparse
import base64
import json
import os
import select
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

# --------------------------------------------------------------------------
# utilidades


def _basic_auth(user, password):
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return "Basic " + token


def _parse_proxy_url(url):
    """Devolve (host, port, user, password) de uma URL de proxy."""
    p = urlparse(url)
    return (
        p.hostname,
        p.port or 3128,
        p.username,
        p.password,
    )


def _egress_proxy():
    """Proxy de saída: variável de ambiente, senão o padrão desta VM."""
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(var)
        if val:
            return _parse_proxy_url(val)
    return ("198.19.0.1", 3128, None, None)


def _read_status_line(sock, timeout=20):
    """Lê uma linha de status HTTP de um socket. Devolve (codigo, resto)."""
    sock.settimeout(timeout)
    buf = b""
    while not buf.endswith(b"\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise ConnectionError("conexão fechada antes da resposta")
        buf += chunk
        if len(buf) > 4096:
            raise ConnectionError("linha de status muito longa")
    partes = buf.decode("iso-8859-1").strip().split(" ", 2)
    return int(partes[1]), buf


def _read_headers(sock, timeout=20):
    """Consome os cabeçalhos HTTP até a primeira linha em branco."""
    sock.settimeout(timeout)
    while True:
        linha = b""
        while not linha.endswith(b"\r\n"):
            chunk = sock.recv(1)
            if not chunk:
                raise ConnectionError("conexão fechada lendo cabeçalhos")
            linha += chunk
            if len(linha) > 65536:
                raise ConnectionError("linha de cabeçalho muito longa")
        if linha == b"\r\n":
            return


def _connect_via_egress(alvo_host, alvo_port, egress, timeout=20):
    """Abre TCP com o proxy de saída e faz CONNECT para alvo. Devolve o socket."""
    host, port, user, password = egress
    s = socket.create_connection((host, port), timeout=timeout)
    req = (
        f"CONNECT {alvo_host}:{alvo_port} HTTP/1.1\r\n"
        f"Host: {alvo_host}:{alvo_port}\r\n"
    )
    if user:
        req += f"Proxy-Authorization: {_basic_auth(user, password)}\r\n"
    req += "\r\n"
    s.sendall(req.encode())
    codigo, _ = _read_status_line(s, timeout)
    _read_headers(s, timeout)
    if codigo != 200:
        s.close()
        raise ConnectionError(f"proxy de saída recusou CONNECT ({codigo})")
    return s


def _repassar(a, b):
    """Copia bytes de a para b até EOF ou erro."""
    try:
        while True:
            dados = a.recv(65536)
            if not dados:
                break
            b.sendall(dados)
    except (OSError, ConnectionError):
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass


# --------------------------------------------------------------------------
# servidor


class CadeiaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    upstream = ("", 0, None, None)  # (host, port, user, pass) do Webshare
    egress = ("198.19.0.1", 3128, None, None)

    def log_message(self, fmt, *args):
        # Log enxuto: método e destino, nunca credencial nem corpo.
        sys.stderr.write("[proxy-cadeia] " + fmt % args + "\n")

    # -- saúde ------------------------------------------------------------
    def _saude(self):
        corpo = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    # -- encadeamento -----------------------------------------------------
    def _abrir_cadeia(self, alvo_host, alvo_port):
        """Túnel: saída -> Webshare -> alvo. Devolve o socket pronto.

        Em modo direto (sem upstream), o túnel é só saída -> alvo.
        """
        if not self.upstream or not self.upstream[0]:
            return _connect_via_egress(alvo_host, alvo_port, self.egress)
        tunel = _connect_via_egress(
            self.upstream[0], self.upstream[1], self.egress
        )
        try:
            req = (
                f"CONNECT {alvo_host}:{alvo_port} HTTP/1.1\r\n"
                f"Host: {alvo_host}:{alvo_port}\r\n"
            )
            if self.upstream[2]:
                req += (
                    "Proxy-Authorization: "
                    + _basic_auth(self.upstream[2], self.upstream[3])
                    + "\r\n"
                )
            req += "\r\n"
            tunel.sendall(req.encode())
            codigo, _ = _read_status_line(tunel)
            _read_headers(tunel)
            if codigo != 200:
                raise ConnectionError(
                    f"proxy Webshare recusou CONNECT para "
                    f"{alvo_host}:{alvo_port} ({codigo})"
                )
            return tunel
        except Exception:
            tunel.close()
            raise

    def _retransmitir(self, tunel):
        """Troca o socket do cliente pelo túnel e repassa nos dois sentidos."""
        cliente = self.connection
        cliente.settimeout(None)
        tunel.settimeout(None)
        t1 = threading.Thread(target=_repassar, args=(cliente, tunel), daemon=True)
        t2 = threading.Thread(target=_repassar, args=(tunel, cliente), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        try:
            tunel.close()
        except OSError:
            pass

    # -- verbos -----------------------------------------------------------
    def do_CONNECT(self):
        alvo = self.path
        if ":" in alvo:
            host, porta = alvo.rsplit(":", 1)
            try:
                porta = int(porta)
            except ValueError:
                self.send_error(400, "porta inválida")
                return
        else:
            host, porta = alvo, 443
        try:
            tunel = self._abrir_cadeia(host, porta)
        except Exception as e:
            sys.stderr.write(f"[proxy-cadeia] CONNECT {host}:{porta} falhou: {e}\n")
            self.send_error(502, f"cadeia falhou: {e}")
            return
        self.send_response(200, "Connection Established")
        self.end_headers()
        self._retransmitir(tunel)

    def _requisicao_http(self):
        """GET/POST/etc em forma absoluta: repassa pelo túnel."""
        if self.path == "/saude" or self.path == "/saude/":
            self._saude()
            return
        if not self.path.startswith("http://") and not self.path.startswith(
            "https://"
        ):
            self.send_error(400, "só aceito URL absoluta ou CONNECT")
            return
        p = urlparse(self.path)
        porta = p.port or (443 if p.scheme == "https" else 80)
        try:
            tunel = self._abrir_cadeia(p.hostname, porta)
        except Exception as e:
            sys.stderr.write(f"[proxy-cadeia] {self.command} {p.hostname} falhou: {e}\n")
            self.send_error(502, f"cadeia falhou: {e}")
            return
        # Reenvia a requisição em forma origem pelo túnel.
        caminho = p.path or "/"
        if p.query:
            caminho += "?" + p.query
        linhas = [f"{self.command} {caminho} HTTP/1.1"]
        corpo_len = 0
        for chave, valor in self.headers.items():
            baixo = chave.lower()
            if baixo in ("proxy-authorization", "proxy-connection", "connection"):
                continue
            if baixo == "content-length":
                corpo_len = int(valor)
            linhas.append(f"{chave}: {valor}")
        linhas.append(f"Host: {p.hostname}")
        linhas.append("Connection: close")
        linhas.append("")
        linhas.append("")
        tunel.sendall("\r\n".join(linhas).encode("iso-8859-1"))
        if corpo_len:
            restante = corpo_len
            while restante > 0:
                bloco = self.rfile.read(min(restante, 65536))
                if not bloco:
                    break
                tunel.sendall(bloco)
                restante -= len(bloco)
        # Devolve a resposta ao cliente.
        self._retransmitir_resposta(tunel)
        tunel.close()

    def _retransmitir_resposta(self, tunel):
        """Copia a resposta do túnel para o cliente (só leitura)."""
        try:
            while True:
                dados = tunel.recv(65536)
                if not dados:
                    break
                self.wfile.write(dados)
                self.wfile.flush()
        except (OSError, ConnectionError):
            pass

    do_GET = _requisicao_http
    do_POST = _requisicao_http
    do_PUT = _requisicao_http
    do_DELETE = _requisicao_http
    do_HEAD = _requisicao_http
    do_OPTIONS = _requisicao_http


def main():
    ap = argparse.ArgumentParser(description="Proxy local de encadeamento (V5 Online)")
    ap.add_argument("--port", type=int, default=18080, help="porta local (padrão 18080)")
    ap.add_argument("--upstream", default=None,
                    help="proxy Webshare: host:porta ou http://usuario:senha@host:porta "
                         "(omitir para modo direto: só proxy de saída -> destino)")
    ap.add_argument("--direto", action="store_true",
                    help="modo direto: sem Webshare, só o proxy de saída")
    ap.add_argument("--upstream-user", default=None)
    ap.add_argument("--upstream-pass", default=None)
    ap.add_argument("--egress", default=None,
                    help="proxy de saída: http://host:porta (padrão: variável de ambiente)")
    args = ap.parse_args()

    if args.direto or not args.upstream:
        up_host, up_port, up_user, up_pass = ("", 0, None, None)
        modo = "direto (só saída)"
    elif "://" in args.upstream:
        up_host, up_port, up_user, up_pass = _parse_proxy_url(args.upstream)
        modo = f"encadeado (-> Webshare {up_host}:{up_port})"
    else:
        if ":" in args.upstream:
            up_host, up_port = args.upstream.rsplit(":", 1)
            up_port = int(up_port)
        else:
            up_host, up_port = args.upstream, 8080
        up_user = up_pass = None
        modo = f"encadeado (-> Webshare {up_host}:{up_port})"
    if up_user is None:
        up_user = args.upstream_user or os.environ.get("WEBSHARE_PROXY_USER")
    if up_pass is None:
        up_pass = args.upstream_pass or os.environ.get("WEBSHARE_PROXY_PASS")

    if args.egress:
        egress = _parse_proxy_url(args.egress)
    else:
        egress = _egress_proxy()

    CadeiaHandler.upstream = (up_host, up_port, up_user, up_pass)
    CadeiaHandler.egress = egress

    servidor = ThreadingHTTPServer(("127.0.0.1", args.port), CadeiaHandler)
    sys.stderr.write(
        f"[proxy-cadeia] ouvindo em 127.0.0.1:{args.port} "
        f"modo {modo} via saída {egress[0]}:{egress[1]}\n"
    )
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
