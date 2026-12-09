"""Fotos pelo DVR, renovação só das câmeras vistas e arquivos do build comprimidos/em cache (09/12/2026)."""
import gzip
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from backend import cameras, server

YAML = """streams:
  cam1: rtsp://admin:s%40nha@192.168.0.50:554/cam/realmonitor?channel=1&subtype=1
  cam1_hd: rtsp://admin:s%40nha@192.168.0.50:554/cam/realmonitor?channel=1&subtype=0
  cam1_live: ffmpeg:cam1#video=mjpeg
  "cam5": 'rtsp://admin:s%40nha@192.168.0.50:554/cam/realmonitor?channel=5&subtype=1'
  cam99: rtsp://admin:x@192.168.0.50:554/cam/realmonitor?channel=9&subtype=1
"""


class FotosDoDvr(unittest.TestCase):
    def test_le_canais_e_credenciais_do_go2rtc(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "go2rtc.yaml"
            path.write_text(YAML, encoding="utf-8")
            found = cameras.dvr_channels(path)
        self.assertEqual(found["cam1"], ("192.168.0.50", "admin", "s@nha", 1))
        self.assertNotIn("cam1_hd", found)
        self.assertNotIn("cam99", found)  # só câmeras conhecidas do painel

    def test_sem_arquivo_nao_quebra(self):
        self.assertEqual(cameras.dvr_channels(Path(tempfile.gettempdir()) / "nao-existe-go2rtc.yaml"), {})
        self.assertIsNone(cameras.DvrSnapshots(Path(tempfile.gettempdir()) / "nao-existe-go2rtc.yaml").fetch("cam1"))

    def test_fetch_usa_dvr_e_so_cai_no_go2rtc_se_falhar(self):
        bridge = cameras.CameraBridge()
        with patch.object(bridge.dvr, "fetch", return_value=b"\xff\xd8dvr"), patch.object(bridge, "_open") as go2rtc:
            self.assertEqual(bridge._fetch("cam1"), b"\xff\xd8dvr")
            go2rtc.assert_not_called()
        with patch.object(bridge.dvr, "fetch", return_value=None), patch.object(bridge, "_open", side_effect=OSError) as go2rtc:
            with self.assertRaises(OSError):
                bridge._fetch("cam1")
            go2rtc.assert_called_once()


class RenovaSoOQueEstaNaTela(unittest.TestCase):
    def test_camera_vista_renova_rapido_e_as_outras_esperam(self):
        bridge = cameras.CameraBridge()
        now = time.monotonic()
        for camera in cameras.CAMERAS:  # todas acabaram de ser buscadas
            bridge.attempted[camera["id"]] = now
        bridge.viewed["cam2"] = now
        bridge.attempted["cam2"] = now - cameras.ACTIVE_REFRESH - 0.1
        self.assertEqual(bridge._next_due(), "cam2")
        self.assertIsNone(bridge._next_due())  # cam2 em andamento; as outras ainda dentro do IDLE_REFRESH

    def test_sem_ninguem_vendo_tudo_no_ritmo_lento(self):
        bridge = cameras.CameraBridge()
        now = time.monotonic()
        for camera in cameras.CAMERAS:
            bridge.attempted[camera["id"]] = now - cameras.ACTIVE_REFRESH - 1
        self.assertIsNone(bridge._next_due())


class ArquivosDoBuild(unittest.TestCase):
    def test_gzip_so_quando_ajuda_e_em_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            big = Path(folder) / "a.js"
            big.write_text("const x = 1;\n" * 400, encoding="utf-8")
            data, packed = server.static_body(big, True)
            self.assertTrue(packed)
            self.assertEqual(gzip.decompress(data), big.read_bytes())
            self.assertIs(server.static_body(big, True), server.static_body(big, True))
            self.assertEqual(server.static_body(big, False), (big.read_bytes(), False))
            small = Path(folder) / "b.js"
            small.write_text("x", encoding="utf-8")
            self.assertEqual(server.static_body(small, True), (b"x", False))


if __name__ == "__main__":
    unittest.main()


class BackupNoDebian(unittest.TestCase):
    def run_with(self, timer, service):
        from types import SimpleNamespace
        from backend import homelab
        outputs = iter([timer, service])
        return homelab.systemd_backup("backup-fora-de-casa", run=lambda *a, **k: SimpleNamespace(stdout=next(outputs)))

    def test_ultimo_disparo_e_resultado(self):
        got = self.run_with("LoadState=loaded\nLastTriggerUSec=Wed 2026-12-09 18:33:49 -03\n", "Result=success\nActiveState=inactive\n")
        self.assertEqual((got["last"], got["ok"], got["running"]), (1796852029, True, False))
        self.assertIn("restic", got["where"])

    def test_falha_e_timer_ausente(self):
        self.assertFalse(self.run_with("LoadState=loaded\nLastTriggerUSec=@1796848429\n", "Result=exit-code\nActiveState=failed\n")["ok"])
        self.assertIsNone(self.run_with("LoadState=not-found\nLastTriggerUSec=\n", "Result=success\n"))
        self.assertIsNone(self.run_with("LoadState=loaded\nLastTriggerUSec=n/a\n", "Result=success\nActiveState=inactive\n")["last"])
