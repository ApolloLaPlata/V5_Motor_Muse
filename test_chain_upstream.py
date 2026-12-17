"""Cadeia local: upstream cai para o proxy.txt do bootstrap (slot 38)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import motor_server as ms


class TestUpstreamDaCadeia(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cfg = Path(self.tmp.name) / ".config" / "v5-apollo"
        cfg.mkdir(parents=True)
        (cfg / "proxy.txt").write_text(
            "http://usuario:senha@203.0.113.10:5311\n", encoding="utf-8")
        patcher = mock.patch.object(Path, "home", return_value=Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ("V5_PROXY_URL", "V5_PROXY_URL_38"):
            patcher_env = mock.patch.dict(os.environ, {}, clear=False)
            patcher_env.start()
            self.addCleanup(patcher_env.stop)
            os.environ.pop(var, None)

    def test_sem_env_usa_proxy_txt(self):
        self.assertEqual(
            ms._upstream_da_cadeia(38),
            "http://usuario:senha@203.0.113.10:5311")

    def test_env_tem_prioridade(self):
        os.environ["V5_PROXY_URL_38"] = "http://u:p@198.51.100.7:6000"
        self.assertEqual(
            ms._upstream_da_cadeia(38), "http://u:p@198.51.100.7:6000")

    def test_ensure_chain_sobe_com_proxy_txt_sem_credencial_no_argv(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        with mock.patch.object(ms, "_port_listening", return_value=False), \
                mock.patch.object(ms, "_chain_saude", return_value=True), \
                mock.patch.object(ms.subprocess, "Popen", return_value=proc) as popen:
            ms._ensure_chain(38, "http://127.0.0.1:19038")
        argv = popen.call_args[0][0]
        self.assertIn("203.0.113.10:5311", argv)
        self.assertNotIn("senha", " ".join(argv))
        env = popen.call_args[1]["env"]
        self.assertEqual(env["WEBSHARE_PROXY_USER"], "usuario")


if __name__ == "__main__":
    unittest.main()
