#!/usr/bin/env python3
"""Regressoes da 3a rodada de caca a bugs (2026-12-11, cantos nao exercitados).

Confirmados no codigo antes da correcao:
- SingletonLock orfao pos-troca de VM (hostname antigo) sem tratamento:
  Chrome trata perfil como em uso por outra maquina e nao abre.
- Porta CDP ocupada por orfao/alheio: UC falhava opaco ou o
  connect_over_cdp podia conectar em Chrome que nao e do slot.
- _ensure_chain sincrono no event loop (ate 15s congelando tudo).
- Falha entre lancar Chrome e registrar slot (contexto/pagina) deixava
  Chrome orfao segurando perfil+CDP (so o connect tinha limpeza).
- motor_cli no python do sistema: traceback de httpx (import no topo do
  proxy_guard) ate para status/set-proxy.
- slots.json corrompido: save partia de {} e apagava os outros slots;
  escrita nao-atomica podia rasgar o arquivo.
- Forwarder morto registrado era reusado (slot abria com proxy local
  morto); porta do forwarder ocupada = OSError cru.
- Xvfb proprio vazava por restart; lock X orfao pulava display p/ sempre.
- Historico de navegacao em memoria sem teto; log de cleanup contava a
  arvore inteira mesmo no fechamento gracioso.
- CLI contra servidor morto sem dica de remedio.
Uso: .venv/bin/python -m unittest test_auditoria3_motor
"""
import asyncio
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import motor_cli
import motor_server as ms
import proxy_guard as pg

REPO = Path(__file__).resolve().parent


class SingletonOrfaoTest(unittest.TestCase):
    def _perfil(self, td):
        d = Path(td)
        (d / "SingletonLock").symlink_to("outra-vm-12345")
        (d / "SingletonSocket").write_text("x")
        (d / "SingletonCookie").write_text("x")
        (d / "DevToolsActivePort").write_text("9221")
        return d

    def test_remove_orfao_sem_chrome_vivo(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._perfil(td)
            with mock.patch.object(ms, "_pids_do_slot", return_value=[]):
                removidos = ms._limpar_locks_orfaos_perfil(98, d)
            self.assertEqual(len(removidos), 4)
            self.assertEqual(list(d.iterdir()), [])

    def test_nao_toca_perfil_em_uso(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._perfil(td)
            with mock.patch.object(ms, "_pids_do_slot", return_value=[4242]):
                self.assertEqual(ms._limpar_locks_orfaos_perfil(98, d), [])
            self.assertTrue((d / "SingletonLock").is_symlink())


class CdpOcupadaTest(unittest.TestCase):
    def test_porta_cdp_ocupada_fail_closed(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(ms, "_pids_do_slot", return_value=[]), \
             mock.patch.object(ms, "_port_listening", return_value=True):
            with self.assertRaises(RuntimeError) as ctx:
                ms._launch_uc_chrome(98, Path(td), {}, "", True)
            self.assertIn("FAIL_CLOSED_CDP_PORTA_OCUPADA", str(ctx.exception))


class ChromeOrfaoTest(unittest.TestCase):
    def test_orfao_vivo_bloqueia_launch(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(ms, "_pids_do_slot", return_value=[4242, 4243]):
            with self.assertRaises(RuntimeError) as ctx:
                ms._launch_uc_chrome(98, Path(td), {}, "", True)
            self.assertIn("FAIL_CLOSED_CHROME_ORFAO_SLOT", str(ctx.exception))


class DisplayLivreTest(unittest.TestCase):
    def test_lock_orfao_removido_e_vivo_respeitado(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / ".X11-unix").mkdir()
            morto = subprocess.Popen(["sleep", "0.01"])
            morto.wait()
            (base / ".X99-lock").write_text(f" {morto.pid}\n")
            (base / ".X11-unix" / "X99").write_text("")
            self.assertTrue(ms._display_livre(99, base))
            self.assertFalse((base / ".X99-lock").exists())

            (base / ".X100-lock").write_text(f" {os.getpid()}\n")
            self.assertFalse(ms._display_livre(100, base))
            self.assertTrue((base / ".X100-lock").exists())


class MatarForcadosTest(unittest.TestCase):
    def test_escalada_conta_so_quem_precisou_de_forca(self):
        vivos = {10, 11}
        sinais = []

        def kill(pid, sig):
            sinais.append((pid, sig))
            if sig == signal.SIGTERM and pid == 10:
                vivos.discard(10)  # principal fecha; filho fica
            elif sig == signal.SIGTERM and pid == 11:
                vivos.discard(11)

        with mock.patch.object(ms, "_pids_do_slot",
                               side_effect=lambda s: sorted(vivos)), \
             mock.patch.object(ms, "_pids_principais_do_slot", return_value=[10]), \
             mock.patch.object(ms.os, "kill", side_effect=kill), \
             mock.patch.object(ms.time, "sleep", return_value=None):
            forcados = ms._matar_chrome_do_slot(98)
        self.assertEqual(forcados, 1)
        self.assertEqual(sinais[0], (10, signal.SIGTERM))


class HistoricoTetoTest(unittest.TestCase):
    def test_historico_limitado(self):
        ms._SLOTS[97] = {"telemetry": ms._new_slot_telemetry()}
        try:
            for i in range(250):
                ms._record_history(97, f"http://127.0.0.1/{i}")
            tel = ms._SLOTS[97]["telemetry"]
            self.assertEqual(len(tel["history"]), 200)
            self.assertEqual(tel["history"][-1], "http://127.0.0.1/249")
            self.assertEqual(tel["history_index"], 199)
        finally:
            ms._SLOTS.pop(97, None)


class ShutdownXvfbTest(unittest.TestCase):
    def test_xvfb_termina_no_shutdown(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        slots, chains = dict(ms._SLOTS), dict(ms._CHAINS)
        ms._SLOTS.clear()
        ms._CHAINS.clear()
        ms._XVFB_PROC = proc
        try:
            asyncio.run(ms._shutdown_limpo())
        finally:
            ms._SLOTS.update(slots)
            ms._CHAINS.update(chains)
            ms._XVFB_PROC = None
        proc.terminate.assert_called_once()


class StartOrfaoTest(unittest.TestCase):
    def test_falha_pos_launch_limpa_chrome_e_nao_registra(self):
        driver = mock.Mock()
        browser = mock.Mock()
        browser.contexts = []
        browser.new_context = mock.AsyncMock(side_effect=RuntimeError("ctx falhou"))
        pw = mock.Mock()
        pw.chromium.connect_over_cdp = mock.AsyncMock(return_value=browser)
        fp = {"viewport": {"width": 800, "height": 600},
              "locale": "pt-BR", "timezone": "America/Sao_Paulo"}
        proxy_info = {"proxy_mode": "proxy", "url": "http://127.0.0.1:19098",
                      "expected_ip": "", "host": "127.0.0.1", "port": 19098,
                      "timezone": "America/Sao_Paulo", "locale": "pt-BR"}
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(ms, "resolve_slot_proxy", return_value=proxy_info), \
             mock.patch.object(ms, "_ensure_chain"), \
             mock.patch.object(ms, "verify_proxy_exit",
                               return_value={"exit_ip": "203.0.113.7"}), \
             mock.patch.object(ms, "verificar_geo_ip", return_value={
                 "coerente": True, "status": "coerente",
                 "timezone": "America/Sao_Paulo", "locale": "pt-BR"}), \
             mock.patch.object(ms, "ensure_local_forwarder",
                               return_value=(18098, "http://127.0.0.1:18098")), \
             mock.patch.object(ms, "load_slots", return_value={}), \
             mock.patch.object(ms, "load_or_create_fingerprint", return_value=fp), \
             mock.patch.object(ms, "get_slot_profile_dir", return_value=Path(td)), \
             mock.patch.object(ms, "_ensure_pw", mock.AsyncMock(return_value=pw)), \
             mock.patch.object(ms, "_launch_uc_chrome", return_value=(driver, 9318)), \
             mock.patch.object(ms, "_matar_chrome_do_slot", return_value=0) as matar:
            with self.assertRaises(RuntimeError):
                asyncio.run(ms._start_slot(98))
        driver.quit.assert_called_once()
        matar.assert_called_once_with(98)
        self.assertNotIn(98, ms._SLOTS)

    def test_ensure_chain_fora_do_event_loop(self):
        import inspect
        self.assertIn("asyncio.to_thread(_ensure_chain",
                      inspect.getsource(ms._start_slot))


class SlotsJsonTest(unittest.TestCase):
    def test_corrompido_recusa_sobrescrever(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "slots.json"
            f.write_text("{quebrado", encoding="utf-8")
            with mock.patch.object(pg, "SLOTS_FILE", f):
                with self.assertRaises(RuntimeError) as ctx:
                    pg.save_slot_config(2, {"name": "x"})
            self.assertIn("SLOTS_JSON_CORROMPIDO", str(ctx.exception))
            self.assertEqual(f.read_text(encoding="utf-8"), "{quebrado")

    def test_save_atomico_preserva_outros_slots(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "slots.json"
            f.write_text(json.dumps({"1": {"name": "um"}}), encoding="utf-8")
            with mock.patch.object(pg, "SLOTS_FILE", f):
                pg.save_slot_config(2, {"name": "dois"})
            dados = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(sorted(dados), ["1", "2"])
            self.assertEqual(list(Path(td).glob("*.tmp-motor-v5")), [])


class ForwarderTest(unittest.TestCase):
    UP = {"url": "http://127.0.0.1:9", "host": "127.0.0.1", "port": 9,
          "username": "", "password": ""}

    def test_morto_registrado_e_substituido(self):
        morto = mock.Mock()
        morto.upstream = dict(self.UP)
        morto.is_alive.return_value = False
        pg._FORWARDERS[91] = morto
        try:
            port, url = pg.ensure_local_forwarder(91, dict(self.UP))
            self.assertEqual((port, url), (18091, "http://127.0.0.1:18091"))
            self.assertTrue(pg._FORWARDERS[91].is_alive())
            morto.stop.assert_called_once()
        finally:
            pg.stop_local_forwarder(91)

    def test_porta_ocupada_erro_claro(self):
        ocupante = socket.socket()
        ocupante.bind(("127.0.0.1", 18092))
        ocupante.listen(1)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                pg.ensure_local_forwarder(92, dict(self.UP))
            self.assertIn("FAIL_CLOSED_FORWARDER_PORTA_OCUPADA",
                          str(ctx.exception))
            self.assertNotIn(92, pg._FORWARDERS)
        finally:
            ocupante.close()
            pg.stop_local_forwarder(92)


class SemHttpxTest(unittest.TestCase):
    def test_verify_sem_httpx_fail_closed_claro(self):
        with mock.patch.dict(sys.modules, {"httpx": None}):
            with self.assertRaises(RuntimeError) as ctx:
                pg.verify_proxy_exit("http://127.0.0.1:9", "", 1.0)
        self.assertIn("FAIL_CLOSED_SEM_HTTPX", str(ctx.exception))

    def test_cli_importa_no_python_do_sistema(self):
        r = subprocess.run(
            ["python3", "-c", "import motor_cli; print('ok')"],
            cwd=REPO, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok", r.stdout)


class CliServidorMortoTest(unittest.TestCase):
    def test_mensagem_clara_sem_traceback(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
        s.close()
        erro = io.StringIO()
        with mock.patch.object(motor_cli, "BASE_URL",
                               f"http://127.0.0.1:{porta}"), \
             redirect_stderr(erro):
            with self.assertRaises(SystemExit) as ctx:
                motor_cli._req("GET", "/api/status", timeout=3)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("bash start.sh", erro.getvalue())
        self.assertNotIn("Traceback", erro.getvalue())


if __name__ == "__main__":
    unittest.main()
