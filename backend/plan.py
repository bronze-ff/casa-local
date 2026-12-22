"""Planta da casa: só a ORDEM em que o dono arrumou os cômodos no esquema. O desenho mora na tela."""
import json
from pathlib import Path
import threading

from .cameras import IDS
from .models import AppError

ROOMS = {"quarto", "banheiro", *IDS}


class Plan:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "planta.json"
        self.lock = threading.Lock()
        try:
            order = json.loads(self.path.read_text(encoding="utf-8"))["order"]
        except (OSError, ValueError, KeyError, TypeError):
            order = None
        self.order = order if self._valid(order) else None

    @staticmethod
    def _valid(order):
        return isinstance(order, list) and all(isinstance(r, str) for r in order) and len(order) == len(ROOMS) and set(order) == ROOMS

    def status(self):
        with self.lock:
            return {"order": list(self.order) if self.order else None}

    def save(self, body):
        if not isinstance(body, dict) or set(body) != {"order"} or not (body["order"] is None or self._valid(body["order"])):
            raise AppError("Ordem inválida: cada cômodo aparece uma vez.")
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"order": body["order"]}), encoding="utf-8")
            temporary.replace(self.path)
            self.order = body["order"]
        return self.status()
