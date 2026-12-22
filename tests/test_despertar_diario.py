"""Despertar, diário e planta: relógio falso, nenhum aparelho nem rede."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest

from backend import diary, plan, routines, sunrise
from backend.cameras import IDS
from backend.models import AppError


class FakeApp:
    def __init__(self, power=False, connection="online"):
        self.lock, self.sent = threading.RLock(), []
        self.devices = [{"id": "quarto-luz", "kind": "light", "connection": connection, "state": {"power": power, "brightness": 40}},
                        {"id": "ar-quarto", "kind": "climate", "connection": "online", "state": {"power": None}}]
        self.modes = NS(exists=lambda _id: True)

    def command(self, device_id, body, origin=None, *, quiet=False):
        self.sent.append((body["values"], quiet))
        self.devices[0]["state"].update(body["values"])


ACTION = {"type": "sunrise", "device": "quarto-luz", "minutes": 10, "brightness": 80}


class DespertarTest(unittest.TestCase):
    def test_sobe_sem_voltar_e_chega_no_brilho(self):
        for minutes in (5, 20, 45):
            for target in (20, 80, 100):
                steps = sunrise.levels(minutes, target)
                self.assertEqual((steps[0], steps[-1], len(steps)), (1, target, minutes + 1))
                self.assertEqual(steps, sorted(steps))

    def run_climb(self, app, on_wait=lambda n: None):
        calls = []

        def wait(_seconds):
            calls.append(1)
            on_wait(len(calls))
            return False
        app.devices[0]["state"].update(power=True, brightness=1)
        return sunrise.Sunrise(app, threading.Event()).climb("quarto-luz", sunrise.levels(10, 80), wait)

    def test_vai_ate_o_fim_sem_mandar_ligar_de_novo(self):
        app = FakeApp()
        self.assertIsNone(self.run_climb(app))
        self.assertEqual(app.devices[0]["state"]["brightness"], 80)
        self.assertTrue(all(set(values) == {"brightness"} and quiet for values, quiet in app.sent))

    def test_apagar_mudar_o_brilho_ou_cortar_a_energia_encerra(self):
        for change, text in ((lambda d: d["state"].update(power=False), "apagou"), (lambda d: d["state"].update(brightness=100), "brilho"),
                             (lambda d: d.update(connection="offline"), "sem conexão")):
            app = FakeApp()
            reason = self.run_climb(app, lambda n, app=app, change=change: change(app.devices[0]) if n == 4 else None)
            self.assertIn(text, reason)
            self.assertLessEqual(len(app.sent), 3)

    def test_luz_ja_acesa_nao_muda_e_sem_energia_falha(self):
        app = FakeApp(power=True)
        self.assertIn("já estava acesa", sunrise.Sunrise(app, threading.Event()).begin("x", ACTION, print))
        self.assertEqual(app.sent, [])
        with self.assertRaises(AppError):
            sunrise.Sunrise(FakeApp(connection="offline"), threading.Event()).begin("x", ACTION, print)

    def test_cadastro_recusa_ar_tempo_e_brilho_fora(self):
        routines.validate_action(ACTION)
        for bad in ({"device": "ar-quarto"}, {"minutes": 4}, {"minutes": 46}, {"minutes": True}, {"brightness": 10}, {"extra": 1}):
            with self.assertRaises(AppError):
                routines.validate_action({**ACTION, **bad})

    def test_rotina_registra_o_inicio_e_segue_livre(self):
        with tempfile.TemporaryDirectory() as folder:
            app = FakeApp()
            scheduler = routines.Routines(app, folder)
            self.assertTrue(scheduler.run("Acordar", ACTION))
            scheduler.stop_event.set()  # encerra na espera do segundo passo
            for thread in [t for t in threading.enumerate() if t.name == "casa-despertar"]:
                thread.join(2)
            self.assertEqual(scheduler.log[0]["message"], "clareando por 10 min")
            self.assertEqual([row["message"] for row in scheduler.log], ["clareando por 10 min", "parou: o painel reiniciou"])
            self.assertEqual(app.sent, [({"power": True, "brightness": 1, "colorHex": sunrise.WARM}, False)])


class DiarioTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.now = datetime(2026, 12, 22, 23, 58).timestamp()
        self.motion = NS(lock=threading.Lock(), offset=0, events=[])
        self.energy = NS(lock=threading.Lock(), config={"watts": 1000, "tariff": 1.0}, _hours_between=lambda a, b: 2.0)
        self.app = FakeApp(power=True)

    def make(self):
        return diary.Diary(self.folder.name, self.app, self.motion, self.energy, clock=lambda: self.now)

    def test_soma_luz_movimento_ar_e_vira_o_dia(self):
        book = self.make()
        self.motion.events = [{"camera": "cam1", "start": self.now - 7200}, {"camera": "cam1", "start": self.now - 7100}, {"camera": "cam2", "start": self.now - 60}]
        for _ in range(4):
            book.tick()
            self.now += 60
        days = {d["date"]: d for d in book.status()["days"]}
        self.assertEqual(days["2026-12-22"]["lights"], {"quarto-luz": 2})
        self.assertEqual(days["2026-12-23"]["lights"], {"quarto-luz": 2})
        self.assertEqual(days["2026-12-22"]["motion"]["cameras"], {"cam1": 2, "cam2": 1})
        self.assertEqual(days["2026-12-22"]["motion"]["peakHour"], 21)
        self.assertEqual(days["2026-12-23"]["motion"]["total"], 0)
        self.assertEqual(days["2026-12-22"]["ac"], {"hours": 2.0, "cost": 2.0})

    def test_queda_longa_conta_reinicio_nao(self):
        book = self.make()
        book.wake()
        self.now += 120
        again = self.make()
        again.wake()
        self.assertEqual(again.status()["days"][0]["outages"], [])
        self.now += 3600
        after = self.make()
        after.wake()
        days = {d["date"]: d for d in after.status()["days"]}
        self.assertEqual(len(days["2026-12-23"]["outages"]), 1)
        self.assertEqual(sum(b - a for a, b in days["2026-12-23"]["outages"]), 3600)

    def test_rotina_e_arquivo_estragado(self):
        Path(self.folder.name, "diario.json").write_text("[1", encoding="utf-8")
        book = self.make()
        book.on_routine("a", True, "")
        book.on_routine("b", False, "")
        self.assertEqual(book.status()["days"][0]["routines"], [1, 1])

    def test_guarda_so_os_dias_do_limite(self):
        book = self.make()
        book.days = {f"2020-{m:02d}-{d:02d}": {"lights": {}, "routines": [0, 0], "outages": []} for m in range(1, 13) for d in range(1, 29)}
        book.days.update({k.replace("2020", "2021"): v for k, v in list(book.days.items())})
        book._save()
        self.assertEqual(len(json.loads(book.path.read_text(encoding="utf-8"))["days"]), diary.KEEP_DAYS)


class PlantaTest(unittest.TestCase):
    def test_guarda_a_ordem_e_recusa_repetido_ou_desconhecido(self):
        with tempfile.TemporaryDirectory() as folder:
            store = plan.Plan(folder)
            order = sorted({"quarto", "banheiro", *IDS}, reverse=True)
            store.save({"order": order})
            self.assertEqual(plan.Plan(folder).status(), {"order": order})
            for bad in (order[:-1], order[:-1] + [order[0]], order[:-1] + ["cam99"], order[:-1] + [3], "x"):
                with self.assertRaises(AppError):
                    store.save({"order": bad})
            self.assertEqual(store.save({"order": None}), {"order": None})


if __name__ == "__main__":
    unittest.main()
