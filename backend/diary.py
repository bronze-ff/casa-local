"""Diário da casa: um resumo pequeno por dia, montado só com o que o painel já sabe.

Movimento das câmeras, minutos de luz acesa, horas estimadas do ar, rotinas que rodaram e quedas (o
tempo em que este servidor ficou sem funcionar, o que aqui quase sempre é falta de energia). Chegadas e
saídas NÃO entram: a localização fica só no arquivo cifrado dela. Um registro por minuto na memória,
um arquivo pequeno gravado a cada 5 min.
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import threading
import time

TICK = 60
SAVE_EVERY = 5  # ticks
KEEP_DAYS = 400
OUTAGE = 600  # s sem registro para contar como queda (reiniciar o painel leva segundos)
SHOWN = 14


class Diary:
    def __init__(self, data_dir, app, motion, energy, clock=time.time):
        self.path = Path(data_dir) / "diario.json"
        self.app, self.motion, self.energy, self.clock = app, motion, energy, clock
        self.lock = threading.Lock()
        self.thread, self.ticks = None, 0
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        self.days = saved["days"] if isinstance(saved.get("days"), dict) else {}
        self.beat = saved.get("beat") if isinstance(saved.get("beat"), (int, float)) else None

    def _save(self):
        for old in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[old]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"days": self.days, "beat": self.beat}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)

    def _day(self, moment):
        return self.days.setdefault(moment.strftime("%Y-%m-%d"), {"lights": {}, "routines": [0, 0], "outages": []})

    def wake(self):
        """Ao subir: se o último registro é antigo, a casa ficou esse tempo sem servidor."""
        with self.lock:
            now = self.clock()
            if self.beat is not None and now - self.beat > OUTAGE:
                gap = [int(self.beat), int(now)]
                for key in {datetime.fromtimestamp(t).strftime("%Y-%m-%d") for t in gap}:
                    self._day(datetime.strptime(key, "%Y-%m-%d"))["outages"].append(gap)
            self.beat = now
            self._save()

    def _motion_of(self, start, end):
        """Movimento entre dois instantes, no relógio deste servidor (o DVR pode estar adiantado)."""
        with self.motion.lock:
            offset = self.motion.offset
            found = [(e["camera"], e["start"] - offset) for e in self.motion.events if start <= e["start"] - offset < end]
        if not found:
            return {"total": 0, "cameras": {}, "peakHour": None, "last": None}
        cameras, hours = {}, {}
        for camera, moment in found:
            cameras[camera] = cameras.get(camera, 0) + 1
            hour = datetime.fromtimestamp(moment).hour
            hours[hour] = hours.get(hour, 0) + 1
        return {"total": len(found), "cameras": cameras, "peakHour": max(hours, key=hours.get), "last": int(max(m for _, m in found))}

    def _measure(self, moment):
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        begin, end = start.timestamp(), (start + timedelta(days=1)).timestamp()
        day = self._day(moment)
        day["motion"] = self._motion_of(begin, end)
        with self.energy.lock:
            hours = self.energy._hours_between(begin, end)
            config = dict(self.energy.config)
        day["ac"] = {"hours": round(hours, 2), "cost": round(hours * config["watts"] / 1000 * config["tariff"], 2)}

    def tick(self):
        with self.app.lock:
            lit = [d["id"] for d in self.app.devices if d["kind"] == "light" and d["connection"] == "online" and d["state"].get("power") is True]
        with self.lock:
            now = datetime.fromtimestamp(self.clock())
            before = datetime.fromtimestamp(self.beat) if self.beat else now
            if before.date() != now.date():
                self._measure(before)  # fecha o dia que acabou com os últimos minutos dele
            lights = self._day(now)["lights"]
            for device_id in lit:
                lights[device_id] = lights.get(device_id, 0) + TICK // 60
            self.beat = self.clock()
            self.ticks += 1
            if self.ticks % SAVE_EVERY == 1:
                self._measure(now)
                self._save()

    def on_routine(self, _name, ok, _message):
        with self.lock:
            self._day(datetime.fromtimestamp(self.clock()))["routines"][0 if ok else 1] += 1

    def status(self):
        with self.lock:
            now = datetime.fromtimestamp(self.clock())
            self._measure(now)
            return {"today": now.strftime("%Y-%m-%d"), "days": [{"date": key, **json.loads(json.dumps(self.days[key]))} for key in sorted(self.days, reverse=True)[:SHOWN]]}

    def start(self, stop_event):
        if self.thread is not None:
            return
        self.wake()

        def loop():
            while True:
                try:
                    self.tick()
                except Exception:
                    pass  # disco cheio ou dado estranho não pode parar o diário
                if stop_event.wait(TICK):
                    return

        self.thread = threading.Thread(target=loop, daemon=True, name="casa-diario")
        self.thread.start()
