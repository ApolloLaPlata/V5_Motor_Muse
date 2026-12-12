#!/usr/bin/env python3
"""Regressoes da 2a rodada de caca a bugs (2026-12-11, so backend/CLI).

Provados ao vivo em fixture local antes da correcao:
- lease: mesmo tamanho roubava a posse; legado sem client_id mudava o
  tamanho e o dono velho bloqueava; sem prazo/retry expostos
- historico A->B->A marcava avancar inexistente (heuristica por URL)
- freio cego p/ iframe mesmo-host 403 e XHR 429 repetido
- captura pendurada >25s em pagina travada, sem degradacao por RAM
- type sem foco devolvia OK perdendo caracteres; key minuscula = 502
- eval sem timeout/serializacao; fila do slot sem teto
- screenshot arquivo sobrescrevia no mesmo segundo; 579 arquivos sem poda
- credencial fake na query do verify_proxy foi parar no access log
- slot morto com can_go_back=True; FPS velho; uptime crescendo morto
- start sem .env: 'Binary Location Must be a String'
Uso: .venv/bin/python -m unittest test_auditoria2_motor
"""
import os
import time
import unittest
from unittest import mock

import motor_server as ms


class ClientIdTest(unittest.TestCase):
    def test_vazio_e_espacos_sao_legado(self):
        self.assertIsNone(ms._normalizar_client_id(""))
        self.assertIsNone(ms._normalizar_client_id("   "))
        self.assertIsNone(ms._normalizar_client_id(None))

    def test_strip_e_teto(self):
        self.assertEqual(ms._normalizar_client_id("  janela "), "janela")
        self.assertEqual(len(ms._normalizar_client_id("x" * 200)), 64)


class KeyTest(unittest.TestCase):
    def test_minusculas_e_combos(self):
        self.assertEqual(ms._normalizar_key("backspace"), "Backspace")
        self.assertEqual(ms._normalizar_key("ctrl+a"), "Control+a")
        self.assertEqual(ms._normalizar_key("ControlOrMeta+v"), "ControlOrMeta+v")
        self.assertEqual(ms._normalizar_key("esc"), "Escape")
        self.assertEqual(ms._normalizar_key("Enter"), "Enter")


class CaptureBudgetTest(unittest.TestCase):
    def test_ram_folgada_nao_degrada(self):
        b = ms._capture_budget(92, 2.0, {"memory_available_mb": 2000})
        self.assertFalse(b["degraded"])
        self.assertEqual((b["quality"], b["scale"]), (92, 2.0))

    def test_ram_alta_e_critica(self):
        b = ms._capture_budget(92, 2.0, {"memory_available_mb": 400})
        self.assertTrue(b["degraded"])
        self.assertEqual((b["quality"], b["scale"]), (55, 0.75))
        b = ms._capture_budget(92, 2.0, {"memory_available_mb": 200})
        self.assertEqual((b["quality"], b["scale"]), (40, 0.5))
        self.assertEqual(b["degrade_reason"], "ram_critica")

    def test_pedido_ja_leve_nao_marca_degradado(self):
        b = ms._capture_budget(40, 0.5, {"memory_available_mb": 200})
        self.assertFalse(b["degraded"])


class Sanitize2Test(unittest.TestCase):
    def test_call_log_fora(self):
        exc = Exception('Page.goto: Target closed Call log:\n  - navigating to "x"')
        out = ms._sanitize_error(exc)
        self.assertNotIn("Call log", out)
        self.assertNotIn("navigating", out)

    def test_token_em_query_mascarado(self):
        out = ms._sanitize_error(Exception("falhou https://h/x?token=abc123&y=1"))
        self.assertNotIn("abc123", out)

    def test_url_sem_query(self):
        self.assertEqual(ms._url_sem_query("https://h/checkpoint?t=segredo#f"),
                         "https://h/checkpoint")


class TelemetryMortoTest(unittest.TestCase):
    def test_morto_nao_finge_navegavel_nem_dono(self):
        ctx = mock.Mock()
        ctx.pages = []
        agora = time.time()
        ms._SLOTS[97] = {
            "context": ctx, "browser": None, "started_at": agora - 100,
            "exit_ip": "DIRECT", "proxy_host": "DIRECT", "proxy_mode": "clean",
            "viewport_owner": "janela", "viewport_lease_until": agora + 10,
            "viewport_generation": 3,
            "telemetry": {**ms._new_slot_telemetry("http://127.0.0.1/b"),
                          "nav_index": 2, "nav_total": 3, "loading": True,
                          "last_frame_at": agora - 30},
        }
        try:
            with mock.patch.object(ms, "load_slots", return_value={}), \
                 mock.patch.object(ms, "estado_freio", return_value={"ativo": False}):
                tel = ms._slot_telemetry(97)
            self.assertFalse(tel["running"])
            self.assertTrue(tel["dead"] and tel["stale"])
            self.assertFalse(tel["can_go_back"] or tel["can_go_forward"])
            self.assertFalse(tel["loading"])
            self.assertIsNone(tel["viewport_owner"])
            self.assertIsNone(tel["capture_fps"])
            self.assertGreaterEqual(tel["frame_age_sec"], 29)
            self.assertIsNotNone(tel["dead_for_sec"])
        finally:
            ms._SLOTS.pop(97, None)


class ChromeBinTest(unittest.TestCase):
    def test_env_explicita_vence(self):
        with mock.patch.dict(os.environ, {"MOTOR_V5_CHROME_BIN": "/bin/true"}):
            self.assertEqual(ms._discover_chrome_bin(), "/bin/true")

    def test_sem_chrome_erro_claro(self):
        with mock.patch.dict(os.environ, {"MOTOR_V5_CHROME_BIN": "/nao/existe"}), \
             mock.patch.object(ms.shutil, "which", return_value=None), \
             mock.patch.object(ms.Path, "home", return_value=ms.Path("/nao-existe-home")):
            # /usr/bin/google-chrome pode existir em outra maquina; so
            # exige erro claro quando de fato nao ha candidato.
            if not os.path.exists("/usr/bin/google-chrome"):
                with self.assertRaises(RuntimeError) as ctx:
                    ms._discover_chrome_bin()
                self.assertIn("SEM_CHROME", str(ctx.exception))


class PruneScreenshotsTest(unittest.TestCase):
    def test_poda_mantem_novos(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for i in range(5):
                p = d / f"slot_1_{i}.png"
                p.write_bytes(b"x")
                os.utime(p, (time.time() - (5 - i) * 60,) * 2)
            (d / "outro.txt").write_text("fica")
            with mock.patch.object(ms, "SCREENSHOTS_DIR", d):
                removidos = ms._prune_screenshots(keep=2, max_age_days=365)
            self.assertEqual(removidos, 3)
            self.assertEqual(len(list(d.glob("slot_*.png"))), 2)
            self.assertTrue((d / "outro.txt").exists())


if __name__ == "__main__":
    unittest.main()


class PidsDoSlotTest(unittest.TestCase):
    """Cleanup nao pode matar processo que so menciona o caminho."""

    def test_exige_user_data_dir_no_cmdline(self):
        import inspect
        src = inspect.getsource(ms._pids_do_slot)
        self.assertIn("--user-data-dir=", src)

    def test_shell_que_menciona_perfil_nao_e_alvo(self):
        # O proprio processo de teste nao e Chrome do slot 1.
        self.assertNotIn(os.getpid(), ms._pids_do_slot(1))

    def test_principal_exclui_filhos_type(self):
        import inspect
        src = inspect.getsource(ms._pids_principais_do_slot)
        self.assertIn('"--type=" not in cmd', src)

    def test_fechamento_term_so_no_principal_primeiro(self):
        # Sessao recem-logada se perdeu com TERM em todos os processos:
        # o principal fecha e grava cookies; filhos nao recebem sinal
        # se a arvore morrer no fechamento gracioso.
        import signal as _signal
        sinais = []
        estados = iter([[10, 11, 12], []])
        with mock.patch.object(ms, "_pids_do_slot",
                               side_effect=lambda s: next(estados)), \
             mock.patch.object(ms, "_pids_principais_do_slot",
                               return_value=[10]), \
             mock.patch.object(ms.os, "kill",
                               side_effect=lambda pid, sig: sinais.append((pid, sig))), \
             mock.patch.object(ms.time, "sleep", return_value=None):
            forcados = ms._matar_chrome_do_slot(2)
        # Fechamento gracioso: 0 forcados (antes retornava a arvore
        # inteira e o log fingia kill em massa).
        self.assertEqual(forcados, 0)
        self.assertEqual(sinais, [(10, _signal.SIGTERM)])
