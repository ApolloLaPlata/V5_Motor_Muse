#!/usr/bin/env python3
"""Testes sem rede das regras de proxy (v1.4.0): anti-rotação, freio,
quarentena, jitter, pré-voo assertivo e fingerprint nativo/game_spoof.

Rodar: .venv/bin/python -m unittest test_regras_proxy -v
IPs usados são fictícios de documentação (203.0.113.0/24, TEST-NET-3).
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import fingerprint
import proxy_guard
import regras_proxy
from fingerprint import build_stealth_init_script, load_or_create_fingerprint
from proxy_guard import assert_exit_ip, resolve_slot_proxy
from regras_proxy import (
    AntiRotacaoError,
    FreioAtivoError,
    detectar_sinal_bloqueio,
    estado_freio,
    horarios_dessincronizados,
    jitter_postagem,
    liberar_freio,
    proxy_em_quarentena,
    registrar_freio,
    validar_sem_rotacao,
    verificar_liberado,
)

PROXY_A = "http://user:pass@203.0.113.10:8080"
PROXY_B = "http://user:pass@203.0.113.20:8080"


class BaseTmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        raiz = Path(self.tmp.name)
        self.profiles = raiz / "profiles"
        self.quarentena = raiz / "quarentena_proxies.json"
        self.quarentena.write_text(json.dumps({"proxies": [
            {"posicao": 1, "ip_porta": "203.0.113.99:8080", "status": "queimado"},
            {"posicao": 2, "ip_porta": None, "status": "queimado"},
        ]}), encoding="utf-8")
        for modulo, atributo, valor in (
            (regras_proxy, "PROFILES_DIR", self.profiles),
            (regras_proxy, "QUARENTENA_FILE", self.quarentena),
            (fingerprint, "PROFILES_DIR", self.profiles),
        ):
            patcher = mock.patch.object(modulo, atributo, valor)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for chave in ("V5_PROXY_URL", "MOTOR_V5_PERMITIR_TROCA_PROXY",
                      "MOTOR_V5_FREIO_429_HORAS", "V5_MAPA_CONTAS"):
            os.environ.pop(chave, None)
        os.environ["V5_REQUIRE_PROXY"] = "true"


class TestAssertExitIp(BaseTmp):
    def test_certo_passa(self):
        assert_exit_ip("203.0.113.10", "203.0.113.10")

    def test_errado_falha_fechado(self):
        with self.assertRaises(RuntimeError) as ctx:
            assert_exit_ip("203.0.113.20", "203.0.113.10")
        self.assertIn("FAIL_CLOSED_EXIT_IP_MISMATCH", str(ctx.exception))

    def test_esperado_loopback_ou_vazio_nao_asserta(self):
        assert_exit_ip("203.0.113.10", "127.0.0.1")
        assert_exit_ip("203.0.113.10", "")


class TestAntiRotacao(BaseTmp):
    def test_bloqueia_troca(self):
        with self.assertRaises(AntiRotacaoError):
            validar_sem_rotacao(1, PROXY_A, PROXY_B)
        with self.assertRaises(AntiRotacaoError):
            validar_sem_rotacao(1, "203.0.113.10:8080", "203.0.113.10:9090")

    def test_permite_mesmo_proxy_e_conta_nova(self):
        validar_sem_rotacao(1, PROXY_A, "http://outro:pass@203.0.113.10:8080")
        validar_sem_rotacao(9, "", PROXY_B)   # conta nova: primeiro proxy
        validar_sem_rotacao(1, PROXY_A, "")   # sem override


class TestQuarentena(BaseTmp):
    def test_ip_listado_bloqueia(self):
        self.assertTrue(proxy_em_quarentena("203.0.113.99:8080"))
        self.assertTrue(proxy_em_quarentena("203.0.113.99:1234"))  # IP queimado
        self.assertFalse(proxy_em_quarentena("203.0.113.10:8080"))
        self.assertFalse(proxy_em_quarentena(""))


class TestFreio(BaseTmp):
    def test_403_congela_ate_liberacao_manual(self):
        registrar_freio(1, "http_403", "HTTP 403", "exemplo.com")
        estado = estado_freio(1)
        self.assertTrue(estado["ativo"])
        self.assertTrue(estado["congelado"])
        self.assertIsNone(estado["libera_em"])
        with self.assertRaises(FreioAtivoError) as ctx:
            verificar_liberado(1)
        self.assertIn("FREIO_ATIVO", str(ctx.exception))
        liberar_freio(1, "humano resolveu na janela")
        self.assertFalse(estado_freio(1)["ativo"])
        verificar_liberado(1)  # não levanta

    def test_checkpoint_e_captcha_congelam(self):
        for tipo in ("checkpoint", "captcha"):
            registrar_freio(2, tipo, "", "exemplo.com")
            self.assertTrue(estado_freio(2)["congelado"])
            liberar_freio(2, "ok")

    def test_429_backoff_de_horas_e_expira(self):
        registrar_freio(3, "http_429", "HTTP 429", "exemplo.com")
        estado = estado_freio(3)
        self.assertTrue(estado["ativo"])
        self.assertFalse(estado["congelado"])
        libera = datetime.fromisoformat(estado["libera_em"])
        delta_h = (libera - datetime.now(timezone.utc)).total_seconds() / 3600
        self.assertAlmostEqual(delta_h, 4.0, delta=0.1)  # padrão 4h
        # Vencido: inativo sem liberação manual.
        arquivo = self.profiles / "slot_3" / "freio.json"
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        dados["libera_em"] = (datetime.now(timezone.utc)
                              - timedelta(minutes=1)).isoformat()
        arquivo.write_text(json.dumps(dados), encoding="utf-8")
        self.assertFalse(estado_freio(3)["ativo"])
        verificar_liberado(3)

    def test_429_nao_rebaixa_freio_congelado(self):
        registrar_freio(4, "checkpoint", "", "exemplo.com")
        registrar_freio(4, "http_429", "", "exemplo.com")
        self.assertEqual(estado_freio(4)["tipo"], "checkpoint")
        self.assertTrue(estado_freio(4)["congelado"])


class TestDetectarSinal(BaseTmp):
    def test_status(self):
        self.assertEqual(detectar_sinal_bloqueio(403, "https://x.com/", ""),
                         "http_403")
        self.assertEqual(detectar_sinal_bloqueio(429, "https://x.com/", ""),
                         "http_429")
        self.assertIsNone(detectar_sinal_bloqueio(200, "https://x.com/", "Oi"))

    def test_url_checkpoint_challenge_captcha(self):
        self.assertEqual(
            detectar_sinal_bloqueio(None, "https://x.com/checkpoint/123", ""),
            "checkpoint")
        self.assertEqual(
            detectar_sinal_bloqueio(None, "https://x.com/signin/challenge/pwd", ""),
            "checkpoint")
        self.assertEqual(
            detectar_sinal_bloqueio(None, "https://x.com/captcha", ""), "captcha")

    def test_sem_falso_positivo(self):
        self.assertIsNone(detectar_sinal_bloqueio(
            200, "https://x.com/watch?v=challenge-accepted",
            "O desafio do captcha explicado"))
        self.assertIsNone(detectar_sinal_bloqueio(
            None, "https://x.com/videos/checkpoints-da-historia", "História"))


class TestJitter(BaseTmp):
    def test_deterministico_por_conta_e_dia(self):
        a = jitter_postagem("canal-1", "2026-12-11")
        self.assertEqual(a, jitter_postagem("canal-1", "2026-12-11"))
        self.assertTrue(0 <= a <= 90)
        offsets = {jitter_postagem("canal-1", f"2026-12-{d:02d}")
                   for d in range(1, 29)}
        self.assertGreater(len(offsets), 10)  # varia por dia

    def test_horarios_distintos_16_canais(self):
        canais = [f"canal-{i}" for i in range(1, 17)]
        horarios = horarios_dessincronizados(canais, base_minutos=600,
                                             janela_min=90)
        self.assertEqual(len(set(horarios.values())), 16)
        self.assertTrue(all(600 <= h <= 690 for h in horarios.values()))
        # Determinístico e independente da ordem de entrada.
        self.assertEqual(horarios, horarios_dessincronizados(
            list(reversed(canais)), 600, 90))

    def test_janela_insuficiente_e_erro(self):
        with self.assertRaises(ValueError):
            horarios_dessincronizados(["a", "b", "c"], 600, janela_min=1)


class TestFingerprint(BaseTmp):
    def test_nativo_sem_spoof_e_script_vazio(self):
        fp = load_or_create_fingerprint(1, {"locale": "pt-BR",
                                            "timezone": "America/Sao_Paulo"})
        self.assertEqual(fp["identity_mode"], "native_coherent")
        for campo in fingerprint.SPOOF_FIELDS:
            self.assertNotIn(campo, fp)
        self.assertEqual(build_stealth_init_script(fp), "")

    def test_migracao_spoof_antigo_para_nativo(self):
        pdir = self.profiles / "slot_5"
        pdir.mkdir(parents=True)
        antigo = {"slot_id": 5, "user_agent": "UA-velho", "platform": "Win32",
                  "locale": "pt-BR", "timezone": "America/Fortaleza",
                  "viewport": {"width": 1366, "height": 768},
                  "hardware_concurrency": 8, "device_memory": 8,
                  "webgl_vendor": "v", "webgl_renderer": "r",
                  "canvas_noise_seed": 42}
        (pdir / "fingerprint.json").write_text(json.dumps(antigo),
                                               encoding="utf-8")
        fp = load_or_create_fingerprint(5, {})
        self.assertEqual(fp["identity_mode"], "native_coherent")
        self.assertEqual(fp["viewport"], {"width": 1366, "height": 768})
        self.assertEqual(fp["timezone"], "America/Fortaleza")  # preservado
        for campo in fingerprint.SPOOF_FIELDS:
            self.assertNotIn(campo, fp)
        gravado = json.loads((pdir / "fingerprint.json").read_text("utf-8"))
        self.assertNotIn("user_agent", gravado)

    def test_game_spoof_explicito_mantem_script(self):
        fp = load_or_create_fingerprint(7, {"identity_mode": "game_spoof"})
        self.assertEqual(fp["identity_mode"], "game_spoof")
        self.assertIn("user_agent", fp)
        script = build_stealth_init_script(fp)
        self.assertIn("webgl", script.lower())
        self.assertIn("platform", script)


class TestResolveSlotProxy(BaseTmp):
    def _slots(self, cfg):
        patcher = mock.patch.object(proxy_guard, "load_slots",
                                    return_value=cfg)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sem_proxy_fail_closed(self):
        self._slots({})
        with self.assertRaises(RuntimeError) as ctx:
            resolve_slot_proxy(1)
        self.assertIn("FAIL_CLOSED_NO_PROXY", str(ctx.exception))

    def test_anti_rotacao_no_resolve_e_permissao_setup(self):
        self._slots({"1": {"proxy_url": PROXY_A, "proxy_mode": "proxy"}})
        with self.assertRaises(AntiRotacaoError):
            resolve_slot_proxy(1, override_proxy_url=PROXY_B)
        mesmo = resolve_slot_proxy(1, override_proxy_url=PROXY_A)
        self.assertEqual(mesmo["host"], "203.0.113.10")
        os.environ["MOTOR_V5_PERMITIR_TROCA_PROXY"] = "1"  # setup conta nova
        trocado = resolve_slot_proxy(1, override_proxy_url=PROXY_B)
        self.assertEqual(trocado["host"], "203.0.113.20")

    def test_quarentena_no_resolve_fail_closed(self):
        self._slots({"1": {"proxy_url": "http://user:pass@203.0.113.99:8080",
                           "proxy_mode": "proxy"}})
        with self.assertRaises(RuntimeError) as ctx:
            resolve_slot_proxy(1)
        self.assertIn("FAIL_CLOSED_PROXY_QUARENTENA", str(ctx.exception))

    def test_expected_real_do_mapa_quando_cfg_loopback(self):
        mapa = Path(self.tmp.name) / "MAPA-CONTAS.json"
        mapa.write_text(json.dumps({"contas": [
            {"slot": 1, "ip_saida": "203.0.113.10",
             "timezone": "America/Sao_Paulo"}]}), encoding="utf-8")
        os.environ["V5_MAPA_CONTAS"] = str(mapa)
        self._slots({"1": {"proxy_url": "http://127.0.0.1:19001",
                           "expected_ip": "127.0.0.1", "proxy_mode": "proxy"}})
        resolvido = resolve_slot_proxy(1)
        self.assertEqual(resolvido["expected_ip"], "203.0.113.10")
        self.assertEqual(resolvido["timezone"], "America/Sao_Paulo")


if __name__ == "__main__":
    unittest.main()
