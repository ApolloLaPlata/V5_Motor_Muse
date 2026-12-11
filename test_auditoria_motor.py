#!/usr/bin/env python3
"""Regressoes da auditoria profunda 2026-12-11 (bugs provados ao vivo).

- viewport 0x0 na telemetria apos navegar (viewport_size CDP vencia o real)
- erro com stacktrace/credencial vazando para a API
- slot != 1 herdando o proxy do slot 1 (V5_PROXY_URL) em silencio
- IP esperado placeholder (127.0.0.1) fingindo conferencia assertiva
- freio furado por voltar/recarregar (guard de navegacao)
Uso: .venv/bin/python -m unittest test_auditoria_motor
"""
import os
import unittest
from unittest import mock

import motor_server as ms
import proxy_guard as pg


class ViewportRealTest(unittest.TestCase):
    def test_zero_nao_vence_real(self):
        self.assertEqual(
            ms._viewport_real({"width": 1440, "height": 900}, {"width": 0, "height": 0}),
            {"width": 1440, "height": 900},
        )

    def test_real_depois_do_zero(self):
        self.assertEqual(
            ms._viewport_real({"width": 0, "height": 0}, {"width": 390, "height": 718}),
            {"width": 390, "height": 718},
        )

    def test_nenhum_presta(self):
        self.assertEqual(ms._viewport_real(None, {}, {"width": 0}), {"width": 0, "height": 0})


class SanitizeErrorTest(unittest.TestCase):
    def test_stacktrace_selenium_fora(self):
        exc = Exception(
            "Message: session not created: cannot connect to chrome\n"
            "Stacktrace:\n#0 0x59c16dc18eca <unknown>\n#1 0x59c16d41e102 <unknown>"
        )
        out = ms._sanitize_error(exc)
        self.assertIn("cannot connect to chrome", out)
        self.assertNotIn("0x59c", out)
        self.assertNotIn("Stacktrace", out)

    def test_credencial_mascarada(self):
        out = ms._sanitize_error(Exception("falhou http://user:pass@1.2.3.4:8080/x"))
        self.assertNotIn("pass@", out)
        self.assertIn("***@", out)


class ProxyFallbackTest(unittest.TestCase):
    def test_slot2_nao_herda_proxy_do_slot1(self):
        env = {"V5_PROXY_URL": "http://user:pass@203.0.113.10:8080", "V5_REQUIRE_PROXY": "true"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("V5_PROXY_URL_2", None)
            with mock.patch.object(pg, "load_slots", return_value={}):
                with self.assertRaises(RuntimeError) as ctx:
                    pg.resolve_slot_proxy(2)
        self.assertIn("FAIL_CLOSED_NO_PROXY", str(ctx.exception))

    def test_expected_placeholder_vira_vazio(self):
        slots = {"1": {"proxy_url": "http://127.0.0.1:19001", "expected_ip": "127.0.0.1"}}
        with mock.patch.object(pg, "load_slots", return_value=slots), \
             mock.patch.object(pg, "_mapa_contas_slot", return_value={}):
            info = pg.resolve_slot_proxy(1)
        self.assertEqual(info["expected_ip"], "")


class FreioGuardTest(unittest.IsolatedAsyncioTestCase):
    async def test_back_e_reload_freados(self):
        from regras_proxy import FreioAtivoError
        page = mock.AsyncMock()
        page.url = "http://127.0.0.1:8899/403"
        with mock.patch.object(ms, "verificar_liberado",
                               side_effect=FreioAtivoError("FREIO_ATIVO")):
            for action in ("back", "forward", "reload"):
                with self.assertRaises(FreioAtivoError):
                    await ms._navigate_timed(1, page, action)
            with self.assertRaises(FreioAtivoError):
                await ms._navigate_timed(1, page, "goto", "https://www.v5apollo.com/")

    async def test_about_blank_liberado_com_freio(self):
        page = mock.AsyncMock()
        page.url = "about:blank"
        page.goto = mock.AsyncMock()
        with mock.patch.object(ms, "verificar_liberado",
                               side_effect=AssertionError("nao devia consultar")), \
             mock.patch.object(ms, "_record_page_timing", new=mock.AsyncMock()), \
             mock.patch.object(ms, "_refresh_nav_history", new=mock.AsyncMock()), \
             mock.patch.object(ms, "_slot_telemetry",
                               return_value={"can_go_back": False,
                                             "can_go_forward": False}), \
             mock.patch.object(ms, "_telemetry_payload", return_value={}), \
             mock.patch.object(ms, "estado_freio", return_value={"ativo": True}):
            ms._SLOTS[1] = {"telemetry": ms._new_slot_telemetry()}
            try:
                out = await ms._navigate_timed(1, page, "goto", "about:blank")
            finally:
                ms._SLOTS.pop(1, None)
        self.assertEqual(out["status"], "OK")


if __name__ == "__main__":
    unittest.main()
