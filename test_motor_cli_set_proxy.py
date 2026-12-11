#!/usr/bin/env python3
"""Testes do `motor_cli.py set-proxy` (trava anti-rotacao no CLI).

Rodam o CLI de verdade, isolado: MOTOR_V5_SLOTS_FILE e MOTOR_V5_TROCAS_LOG
apontam para um tmp, sem conta social e sem credencial real (IPs ficticios
de documentacao 203.0.113.0/24, TEST-NET-3; usuario/senha ficticios).

Rodar: .venv/bin/python -m unittest test_motor_cli_set_proxy -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROXY_A = "http://usera:passa@203.0.113.10:8080"
PROXY_A_NOVA_SENHA = "http://usera:outrasenha@203.0.113.10:8080"
PROXY_B = "http://userb:passb@203.0.113.20:8080"


class TestSetProxyCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        raiz = Path(self.tmp.name)
        self.slots_file = raiz / "slots.json"
        self.trocas_log = raiz / "trocas_proxy.log"
        self.env = dict(os.environ)
        self.env.update({
            "MOTOR_V5_SLOTS_FILE": str(self.slots_file),
            "MOTOR_V5_TROCAS_LOG": str(self.trocas_log),
        })
        # Nada do ambiente real pode vazar para o teste.
        for chave in ("V5_PROXY_URL", "MOTOR_V5_PERMITIR_TROCA_PROXY"):
            self.env.pop(chave, None)

    def cli(self, *args, entrada=""):
        return subprocess.run(
            [sys.executable, str(BASE_DIR / "motor_cli.py"), "set-proxy", *args],
            input=entrada, capture_output=True, text=True,
            cwd=str(BASE_DIR), env=self.env, timeout=30)

    def slots(self):
        return json.loads(self.slots_file.read_text(encoding="utf-8"))

    def test_conta_nova_recebe_primeiro_proxy(self):
        r = self.cli("--slot", "9", "--proxy", PROXY_A)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_A)
        self.assertFalse(self.trocas_log.exists())

    def test_troca_sem_flag_bloqueia_e_nao_altera(self):
        self.assertEqual(self.cli("--slot", "9", "--proxy", PROXY_A).returncode, 0)
        r = self.cli("--slot", "9", "--proxy", PROXY_B)
        self.assertEqual(r.returncode, 2)
        self.assertIn("ANTI_ROTACAO_PROXY", r.stderr)
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_A)  # intacto
        # A variavel do servidor NAO libera o CLI.
        self.env["MOTOR_V5_PERMITIR_TROCA_PROXY"] = "1"
        r = self.cli("--slot", "9", "--proxy", PROXY_B)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_A)

    def test_mesmo_host_porta_credencial_nova_permite(self):
        self.assertEqual(self.cli("--slot", "9", "--proxy", PROXY_A).returncode, 0)
        r = self.cli("--slot", "9", "--proxy", PROXY_A_NOVA_SENHA)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_A_NOVA_SENHA)

    def test_forcar_sem_confirmacao_nao_altera(self):
        self.assertEqual(self.cli("--slot", "9", "--proxy", PROXY_A).returncode, 0)
        r = self.cli("--slot", "9", "--proxy", PROXY_B, "--forcar-troca",
                     entrada="sim\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("TROCA_NAO_CONFIRMADA", r.stderr)
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_A)
        self.assertFalse(self.trocas_log.exists())

    def test_forcar_com_confirmacao_troca_e_registra_sem_credencial(self):
        self.assertEqual(self.cli("--slot", "9", "--proxy", PROXY_A).returncode, 0)
        r = self.cli("--slot", "9", "--proxy", PROXY_B, "--forcar-troca",
                     "--motivo", "troca aprovada em teste", entrada="TROCAR-9\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["troca_forcada"])
        self.assertEqual(self.slots()["9"]["proxy_url"], PROXY_B)
        log = self.trocas_log.read_text(encoding="utf-8")
        registro = json.loads(log.strip().splitlines()[-1])
        self.assertEqual(registro["slot"], 9)
        self.assertEqual(registro["de_host_porta"], "203.0.113.10:8080")
        self.assertEqual(registro["para_host_porta"], "203.0.113.20:8080")
        self.assertEqual(registro["motivo"], "troca aprovada em teste")
        for segredo in ("passa", "passb", "usera", "userb"):
            self.assertNotIn(segredo, log)
            self.assertNotIn(segredo, r.stdout)
            self.assertNotIn(segredo, r.stderr)

    def test_proxy_de_outro_slot_nunca_reusa_nem_forcando(self):
        self.assertEqual(self.cli("--slot", "9", "--proxy", PROXY_A).returncode, 0)
        r = self.cli("--slot", "10", "--proxy", PROXY_A)
        self.assertEqual(r.returncode, 2)
        self.assertIn("ANTI_ROTACAO_PROXY_OUTRO_SLOT", r.stderr)
        r = self.cli("--slot", "10", "--proxy", PROXY_A, "--forcar-troca",
                     entrada="TROCAR-10\n")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("10", self.slots())

    def test_proxy_invalido_nao_ecoa_credencial(self):
        r = self.cli("--slot", "9", "--proxy", "http://usera:passa@sem-porta")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("passa", r.stderr)


if __name__ == "__main__":
    unittest.main()
