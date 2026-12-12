#!/usr/bin/env python3
"""Testes da 4a rodada (2026-12-12): geo multi-fonte fail-closed,
freio nao disparando em pagina de senha do Google, frame stale,
SLOT_OCUPADO com dono, slot fechado manual nao reabre sozinho.

Rodar: .venv/bin/python -m unittest test_auditoria4_motor
"""
import asyncio
import time
import unittest
from unittest import mock

import geo_proxy
import motor_server as ms
from regras_proxy import detectar_sinal_bloqueio


def _fonte(pais, cidade="São Paulo", tz="America/Sao_Paulo", nome="x"):
    return {"fonte": nome, "pais": pais, "regiao": cidade,
            "cidade": cidade, "timezone": tz}


class GeoTest(unittest.TestCase):
    def test_divergencia_pais_incoerente(self):
        # Caso real slot 1: 3 fontes BR/SP, db-ip US/NY (Google: TX/US).
        v = geo_proxy.avaliar_geo([
            _fonte("BR", nome="ip-api.com"), _fonte("BR", nome="ipwho.is"),
            _fonte("BR", nome="ipinfo.io"),
            _fonte("US", "New York", None, "db-ip.com"),
        ], "America/Sao_Paulo")
        self.assertEqual(v["status"], "incoerente")
        self.assertFalse(v["coerente"])

    def test_consenso_coerente_deriva_tz_locale(self):
        v = geo_proxy.avaliar_geo([_fonte("BR"), _fonte("BR")],
                                  "America/Sao_Paulo")
        self.assertTrue(v["coerente"])
        self.assertEqual(v["timezone"], "America/Sao_Paulo")
        self.assertEqual(v["locale"], "pt-BR")

    def test_fuso_real_diferente_do_configurado_incoerente(self):
        v = geo_proxy.avaliar_geo([
            _fonte("US", "Hale Center", "America/Chicago"),
            _fonte("US", "Hale Center", "America/Chicago"),
        ], "America/Sao_Paulo")
        self.assertEqual(v["status"], "incoerente")

    def test_uma_fonte_so_indeterminado_fail_closed(self):
        v = geo_proxy.avaliar_geo([_fonte("BR")], "America/Sao_Paulo")
        self.assertEqual(v["status"], "indeterminado")
        self.assertFalse(v["coerente"])

    def test_verificar_com_fontes_injetadas(self):
        v = geo_proxy.verificar_geo_ip(
            "203.0.113.9", "America/Sao_Paulo",
            fontes=[lambda ip: _fonte("BR"), lambda ip: _fonte("BR"),
                    lambda ip: (_ for _ in ()).throw(OSError("fora"))])
        self.assertTrue(v["coerente"])
        self.assertEqual(len(v["erros_fontes"]), 1)


class FreioGoogleTest(unittest.TestCase):
    def test_pagina_senha_google_nao_e_checkpoint(self):
        self.assertIsNone(detectar_sinal_bloqueio(
            None,
            "https://accounts.google.com/v3/signin/challenge/pwd?TL=x", ""))
        self.assertIsNone(detectar_sinal_bloqueio(
            None, "https://accounts.google.com/v3/signin/identifier", ""))

    def test_checkpoint_real_continua_freando(self):
        self.assertEqual(detectar_sinal_bloqueio(
            None, "https://www.facebook.com/checkpoint/123", ""), "checkpoint")
        self.assertEqual(detectar_sinal_bloqueio(
            None, "https://example.com/challenge/verify", ""), "checkpoint")
        self.assertEqual(detectar_sinal_bloqueio(403, "https://x.com/", ""),
                         "http_403")


class FrameStaleTest(unittest.TestCase):
    def test_frame_velho_marcado_stale(self):
        tel = ms._new_slot_telemetry("https://example.com")
        tel["last_frame_at"] = time.time() - 180
        info = {"context": mock.Mock(pages=[mock.Mock(
                    is_closed=lambda: False, url="https://example.com",
                    viewport_size={"width": 1440, "height": 900})]),
                "browser": mock.Mock(is_connected=lambda: True),
                "telemetry": tel, "started_at": time.time() - 600,
                "exit_ip": "203.0.113.9", "proxy_host": "x:1",
                "proxy_mode": "proxy"}
        with mock.patch.dict(ms._SLOTS, {91: info}):
            out = ms._slot_telemetry(91)
        self.assertTrue(out["frame_stale"])
        self.assertGreaterEqual(out["frame_age_sec"], 179)


class SlotOcupadoTest(unittest.TestCase):
    def test_erro_nomeia_dono(self):
        async def run():
            lock = ms._op_lock(92)
            await ms._acquire(lock, 92, 1.0, "api_eval")
            try:
                with self.assertRaises(ms.SlotOcupadoError) as ctx:
                    await ms._acquire(lock, 92, 0.05, "api_reload")
                self.assertIn("api_eval", str(ctx.exception))
                self.assertIn("retry_after_sec", str(ctx.exception))
            finally:
                ms._release_op(lock, 92)
        asyncio.run(run())


class FechadoManualTest(unittest.TestCase):
    def test_navigate_nao_reabre_fechado_manual(self):
        async def run():
            ms._STOPPED_MANUALLY.add(93)
            try:
                with self.assertRaises(Exception) as ctx:
                    await ms.api_navigate(
                        ms.NavigateReq(accountId=93, url="https://example.com"))
                self.assertIn("SLOT_FECHADO_MANUALMENTE", str(ctx.exception.detail))
            finally:
                ms._STOPPED_MANUALLY.discard(93)
        asyncio.run(run())

    def test_stop_explicito_marca_manual(self):
        async def run():
            out = await ms._stop_slot(94)
            try:
                self.assertFalse(out["was_running"])
                self.assertIn(94, ms._STOPPED_MANUALLY)
            finally:
                ms._STOPPED_MANUALLY.discard(94)
        asyncio.run(run())


class StatusSlotTest(unittest.TestCase):
    """Painel preto 2026-12-12: /api/status?slot=3 era ignorado (o
    parametro chamava accountId com padrao 1) e a telemetria mostrava
    o slot 1 morto com o slot 3 vivo."""

    def _vivo(self):
        page = mock.Mock()
        page.is_closed.return_value = False
        ctx = mock.Mock()
        ctx.pages = [page]
        return {"context": ctx, "browser": None,
                "started_at": time.time(), "exit_ip": "203.0.113.3",
                "proxy_host": "127.0.0.1:19003", "fingerprint": {}}

    def test_slot_explicito_vence(self):
        self.assertEqual(ms._resolve_status_slot(None, 3), 3)
        self.assertEqual(ms._resolve_status_slot(2, 3), 3)

    def test_accountid_explicito_respeitado(self):
        self.assertEqual(ms._resolve_status_slot(2, None), 2)

    def test_sem_pedido_mostra_slot_ativo(self):
        with mock.patch.dict(ms._SLOTS, {3: self._vivo()}, clear=True):
            self.assertEqual(ms._resolve_status_slot(), 3)

    def test_sem_ativo_volta_slot1_honesto(self):
        with mock.patch.dict(ms._SLOTS, {}, clear=True):
            self.assertEqual(ms._resolve_status_slot(), 1)

    def test_api_status_slot3_telemetria_do_slot3(self):
        async def run():
            with mock.patch.dict(ms._SLOTS, {3: self._vivo()}, clear=True):
                out = await ms.api_status(accountId=None, slot=3)
                self.assertEqual(out["active_slots"], [3])
                self.assertEqual(
                    out["telemetry"]["slot"]["accountId"], 3)
                out2 = await ms.api_status(accountId=None, slot=None)
                self.assertEqual(
                    out2["telemetry"]["slot"]["accountId"], 3)
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
