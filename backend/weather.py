"""Previsão do tempo da cidade (Open-Meteo, sem cadastro nem chave).

É a única consulta do painel a um serviço de fora: só existe se `.data/tempo.json` disser a cidade
({"name": "...", "lat": -10.12, "lon": -40.12}). Vai apenas a coordenada do centro da cidade, com duas
casas (~1 km), nunca o endereço da casa nem a localização de ninguém. Uma leitura a cada 30 min, para
todos os aparelhos; nada é gravado. Sem internet, a última previsão vale por 3 h e depois some.
"""
import json
from pathlib import Path
import threading
import time
import urllib.parse
import urllib.request

EVERY, RETRY, STALE = 1800, 300, 3 * 3600
URL = "https://api.open-meteo.com/v1/forecast"
MAX_BYTES = 200_000
DAYS = 4


def kind_of(code):
    """Código WMO -> (tipo, texto)."""
    if code in (0, 1):
        return "clear", "Céu limpo" if code == 0 else "Quase sem nuvens"
    if code == 2:
        return "partly", "Parcialmente nublado"
    if code == 3:
        return "cloudy", "Nublado"
    if code in (45, 48):
        return "fog", "Neblina"
    if 51 <= code <= 57:
        return "rain", "Garoa"
    if 61 <= code <= 67 or 80 <= code <= 82:
        return "rain", "Chuva forte" if code in (65, 67, 82) else "Chuva"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow", "Neve"
    if code in (95, 96, 99):
        return "storm", "Temporal"
    return "cloudy", "Tempo instável"


def read_place(path):
    """Cidade do arquivo, ou None se não houver ou estiver errada."""
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        name, lat, lon = str(saved["name"]).strip()[:60], round(float(saved["lat"]), 2), round(float(saved["lon"]), 2)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"name": name, "lat": lat, "lon": lon} if name and -90 <= lat <= 90 and -180 <= lon <= 180 else None


def fetch(place, timeout=12):
    query = urllib.parse.urlencode({
        "latitude": place["lat"], "longitude": place["lon"], "timezone": "auto", "forecast_days": DAYS,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,is_day,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    with urllib.request.urlopen(f"{URL}?{query}", timeout=timeout) as response:
        return json.loads(response.read(MAX_BYTES))


def parse(answer):
    now, daily = answer["current"], answer["daily"]
    kind, text = kind_of(int(now["weather_code"]))
    days = []
    for date, code, high, low, rain in zip(daily["time"], daily["weather_code"], daily["temperature_2m_max"],
                                           daily["temperature_2m_min"], daily["precipitation_probability_max"]):
        day_kind, day_text = kind_of(int(code))
        days.append({"date": date, "kind": day_kind, "text": day_text, "max": round(high), "min": round(low),
                     "rain": None if rain is None else round(rain)})
    return {"now": {"temp": round(now["temperature_2m"]), "feels": round(now["apparent_temperature"]),
                    "humidity": round(now["relative_humidity_2m"]), "day": bool(now["is_day"]), "kind": kind, "text": text},
            "days": days}


class Weather:
    def __init__(self, data_dir, reader=fetch, clock=time.time):
        self.path, self.reader, self.clock = Path(data_dir) / "tempo.json", reader, clock
        self.lock = threading.Lock()
        self.thread, self.data, self.at = None, None, 0.0

    def tick(self):
        """Uma leitura; devolve em quantos segundos tentar de novo."""
        place = read_place(self.path)
        if place is None:
            with self.lock:
                self.data = None
            return RETRY
        try:
            parsed = parse(self.reader(place))
        except Exception:  # sem internet, resposta estranha: fica a anterior até vencer
            return RETRY
        with self.lock:
            self.data, self.at = {"place": place["name"], **parsed}, self.clock()
        return EVERY

    def status(self):
        with self.lock:
            if self.data is None or self.clock() - self.at > STALE:
                return {"place": None, "now": None, "days": []}
            return {**self.data, "at": int(self.at)}

    def start(self, stop_event):
        if self.thread is not None:
            return

        def loop():
            while not stop_event.wait(self.tick()):
                pass

        self.thread = threading.Thread(target=loop, daemon=True, name="casa-tempo")
        self.thread.start()
