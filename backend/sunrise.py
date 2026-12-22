"""Despertar: a luz clareia aos poucos, em branco quente, até o brilho escolhido.

Um passo por minuto, pelo mesmo caminho dos comandos do painel. O despertar NUNCA insiste: se a luz já
estava acesa ele não começa, e se alguém apagar, mudar o brilho ou cortar a energia no interruptor no
meio do caminho ele para ali e não mexe mais.
"""
import threading

from .models import AppError

WARM = "#FFD6A0"
STEP_SECONDS = 60
MINUTES = (5, 45)


def validate(action, lights):
    minutes, brightness = action.get("minutes"), action.get("brightness")
    if set(action) != {"type", "device", "minutes", "brightness"} or action.get("device") not in lights:
        raise AppError("Despertar inválido: escolha uma luz.")
    if type(minutes) is not int or not MINUTES[0] <= minutes <= MINUTES[1]:
        raise AppError(f"O despertar dura de {MINUTES[0]} a {MINUTES[1]} minutos.")
    if type(brightness) is not int or not 20 <= brightness <= 100:
        raise AppError("O brilho final vai de 20 a 100%.")


def levels(minutes, target):
    """Brilho de cada minuto: começa em 1% e cresce devagar no início (o olho percebe mais o escuro)."""
    return [max(1, round(1 + (target - 1) * (i / minutes) ** 1.8)) for i in range(minutes + 1)]


class Sunrise:
    def __init__(self, app, stop_event):
        self.app, self.stop_event = app, stop_event
        self.lock = threading.Lock()
        self.running = set()

    def _state(self, device_id):
        with self.app.lock:
            device = next(d for d in self.app.devices if d["id"] == device_id)
            return device["connection"], dict(device["state"])

    def begin(self, name, action, done):
        """Começa em segundo plano. Devolve o texto do histórico; `done(motivo)` só é chamado se parar antes do fim."""
        device_id, steps = action["device"], levels(action["minutes"], action["brightness"])
        connection, state = self._state(device_id)
        if state.get("power") is True:
            return "a luz já estava acesa; nada foi mudado"
        if connection not in {"online", "preview"}:
            raise AppError("Luz sem conexão (interruptor desligado?).", 409, "device_unavailable")
        with self.lock:
            if device_id in self.running:
                raise AppError("Já há um despertar em andamento nesta luz.", 409, "busy")
            self.running.add(device_id)
        try:
            self.app.command(device_id, {"action": "set", "values": {"power": True, "brightness": steps[0], "colorHex": WARM}}, origin=f"Rotina {name}")
        except Exception:
            self._finish(device_id)
            raise
        threading.Thread(target=self._climb, args=(name, device_id, steps, done), daemon=True, name="casa-despertar").start()
        return f"clareando por {action['minutes']} min"

    def _finish(self, device_id):
        with self.lock:
            self.running.discard(device_id)

    def _climb(self, name, device_id, steps, done):
        try:
            reason = self.climb(device_id, steps, self.stop_event.wait)
            if reason:
                done(reason)
        finally:
            self._finish(device_id)

    def climb(self, device_id, steps, wait):
        """Do 2º passo ao último. Devolve por que parou antes do fim, ou None."""
        last = steps[0]
        for level in steps[1:]:
            if wait(STEP_SECONDS):
                return "parou: o painel reiniciou"
            connection, state = self._state(device_id)
            if connection not in {"online", "preview"}:
                return "parou: a luz ficou sem conexão"
            if state.get("power") is not True:
                return "parou: alguém apagou a luz"
            if abs((state.get("brightness") or 0) - last) > 2:
                return "parou: alguém mudou o brilho"
            if level == last:
                continue
            try:
                # Sem "power": se a luz for apagada entre a leitura e o envio, isto não a acende de novo.
                self.app.command(device_id, {"action": "set", "values": {"brightness": level}}, quiet=True)
            except AppError as error:
                return f"parou: {error}"
            last = level
        return None
