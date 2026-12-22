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
        # DVR ocupado com outra foto: não decodifica no servidor; quem pediu fica com a foto anterior.
        with patch.object(bridge.dvr, "fetch", return_value=cameras.BUSY), patch.object(bridge, "_open") as go2rtc:
            with self.assertRaises(cameras.AppError):
                bridge._fetch("cam1")
            go2rtc.assert_not_called()


class RenovaSoOQueEstaNaTela(unittest.TestCase):
    def test_dvr_ocupado_mantem_a_foto_anterior(self):
        import threading
        bridge = cameras.CameraBridge()
        bridge._store("cam1", b"antiga")
        calls = []
        def fetch(camera_id):
            calls.append(camera_id)
            bridge.close()
            raise cameras.AppError("ocupado", 429, "busy")
        bridge._fetch = fetch
        bridge._next_due = lambda: "cam1"
        with patch.object(cameras.threading, "Thread") as thread, patch.object(cameras, "CACHE_WORKERS", 1):
            bridge.start()
            thread.call_args.kwargs["target"]()
        self.assertEqual(calls, ["cam1"])
        self.assertEqual(bridge.recent("cam1")[0], b"antiga")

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

    def test_sem_timer_e_sem_arquivos_esconde_so_no_linux(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from backend import homelab
        with TemporaryDirectory() as folder, patch.object(homelab, "BACKUP_DIR", Path(folder)), \
             patch.object(homelab, "systemd_backup", return_value=None):
            with patch.object(homelab, "NATIVE", True):
                self.assertIsNone(homelab.Homelab.backups())
            with patch.object(homelab, "NATIVE", False):
                self.assertEqual(homelab.Homelab.backups()["count"], 0)
            (Path(folder) / "homelab-20261222.tar.gz").write_bytes(b"x")
            with patch.object(homelab, "NATIVE", True):
                self.assertEqual(homelab.Homelab.backups()["count"], 1)


class LuzNoInterruptor(unittest.TestCase):
    """Lâmpada cortada no interruptor não é falha nem dispara aviso; os outros aparelhos continuam sendo."""

    def report(self, **offline):
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from backend import health
        devices = [{"id": i, "name": i, "kind": k, "configured": True, "connection": "offline" if offline.get(k) else "online"}
                   for i, k in (("quarto-luz", "light"), ("ar-quarto", "climate"))]
        with patch.object(health, "machine", return_value={}), patch.object(health, "watchdog_status", return_value={"installed": True, "lastRestart": None}):
            return health.report(NS(snapshot=lambda: {"devices": devices}, data_dir="."), NS(available=lambda: True),
                                 NS(status=lambda hours: {"connected": True}), NS(status=lambda: {"tvs": [{"paired": True}]}),
                                 NS(status=lambda: {"last": 1000, "count": 1, "error": None}), 0, clock=lambda: 1000)

    def test_luz_e_neutra_e_ar_e_falha(self):
        got = self.report(light=True)
        self.assertEqual((got["state"], got["checks"][1]["state"]), ("ok", "off"))
        self.assertEqual(self.report(climate=True)["state"], "fail")

    def test_apagar_e_religar_nao_avisa(self):
        from unittest.mock import Mock
        from backend.notify import Notifier
        fake = Mock(health_states={})
        for report in (self.report(), self.report(light=True), self.report()):
            Notifier.check_health(fake, report)
        fake.push.assert_not_called()
        Notifier.check_health(fake, self.report(climate=True))
        fake.push.assert_called_once()


class DigestDoDvr(unittest.TestCase):
    """O DVR bloqueia a conta com logins errados: uma tentativa por foto e pausa ao primeiro 401."""

    def test_cabecalho_do_exemplo_da_rfc_2617(self):
        challenge = 'Digest realm="testrealm@host.com", qop="auth,auth-int", nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", opaque="5ccc069c403ebaf9f0171e9517f40e41"'
        header = cameras.DvrSnapshots.authorization(challenge, "Mufasa", "Circle Of Life", "/dir/index.html", "0a4f113b")
        self.assertIn('response="6629fae49393a05397450978507c4ef1"', header)
        self.assertIn('qop=auth, nc=00000001, cnonce="0a4f113b"', header)
        self.assertIn('opaque="5ccc069c403ebaf9f0171e9517f40e41"', header)
        self.assertIsNone(cameras.DvrSnapshots.authorization('Basic realm="x"', "a", "b", "/", "c"))

    def setUp(self):
        self.now = [1000.0]
        self.folder = tempfile.TemporaryDirectory()
        path = Path(self.folder.name) / "go2rtc.yaml"
        path.write_text(YAML, encoding="utf-8")
        self.dvr = cameras.DvrSnapshots(path, clock=lambda: self.now[0])
        self.calls = []

    def tearDown(self):
        self.folder.cleanup()

    def answer(self, *replies):
        replies = list(replies)
        def get(host, path, headers=None):
            self.calls.append(headers or {})
            return replies.pop(0)
        self.dvr._get = get

    def test_foto_com_um_desafio_e_uma_resposta(self):
        challenge = 'Digest realm="Login to X", qop="auth", nonce="123", opaque=""'
        self.answer((401, challenge, "text/plain", b""), (200, "", "image/jpeg", b"\xff\xd8foto"))
        self.assertEqual(self.dvr.fetch("cam1"), b"\xff\xd8foto")
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[1]["Authorization"].startswith('Digest username="admin"'))

    def test_login_recusado_pausa_e_nao_insiste(self):
        challenge = 'Digest realm="Login to X", qop="auth", nonce="123"'
        self.answer((401, challenge, "", b""), (401, challenge, "", b""))
        self.assertIsNone(self.dvr.fetch("cam1"))
        self.assertEqual(len(self.calls), 2, "uma tentativa de login só")
        for _ in range(5):
            self.assertIsNone(self.dvr.fetch("cam5"))
        self.assertEqual(len(self.calls), 2, "pausado: nenhum pedido novo ao DVR")
        self.now[0] += cameras.LOCK_PAUSE + 1
        self.answer((200, "", "image/jpeg", b"\xff\xd8ok"))
        self.assertEqual(self.dvr.fetch("cam1"), b"\xff\xd8ok")

    def test_tres_falhas_de_rede_pausam_um_minuto(self):
        def broken(host, path, headers=None):
            self.calls.append(1)
            raise OSError("rede")
        self.dvr._get = broken
        for _ in range(3):
            self.assertIsNone(self.dvr.fetch("cam1"))
        self.assertIsNone(self.dvr.fetch("cam1"))
        self.assertEqual(len(self.calls), 3)
        self.now[0] += cameras.ERROR_PAUSE + 1
        self.assertIsNone(self.dvr.fetch("cam1"))
        self.assertEqual(len(self.calls), 4)

    def test_um_pedido_por_vez(self):
        import threading
        inside, peak = [0], [0]
        lock = threading.Lock()
        def slow(host, path, headers=None):
            with lock:
                inside[0] += 1; peak[0] = max(peak[0], inside[0])
            time.sleep(0.05)
            with lock:
                inside[0] -= 1
            return 200, "", "image/jpeg", b"\xff\xd8x"
        self.dvr._get = slow
        threads = [threading.Thread(target=self.dvr.fetch, args=("cam1",)) for _ in range(4)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(peak[0], 1)
