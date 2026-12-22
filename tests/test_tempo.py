import json
from pathlib import Path
import tempfile
import unittest

from backend.weather import EVERY, RETRY, STALE, Weather, kind_of, parse, read_place

ANSWER = {"current": {"temperature_2m": 31.4, "apparent_temperature": 34.5, "relative_humidity_2m": 40, "is_day": 1, "weather_code": 0},
          "daily": {"time": ["2026-12-22", "2026-12-23"], "weather_code": [3, 95], "temperature_2m_max": [32.7, 33.5],
                    "temperature_2m_min": [20.2, 21.5], "precipitation_probability_max": [2, None]}}


class Tempo(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name) / "tempo.json"
        self.now, self.asked, self.answer = 1000.0, [], ANSWER

    def reader(self, place):
        self.asked.append(place)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def weather(self):
        return Weather(self.folder.name, reader=self.reader, clock=lambda: self.now)

    def place(self, **changes):
        self.file.write_text(json.dumps({"name": "Cidade", "lat": -10.123456, "lon": -40.987654, **changes}), encoding="utf-8")

    def test_sem_cidade_nao_consulta_nada(self):
        weather = self.weather()
        self.assertEqual(weather.tick(), RETRY)
        self.assertEqual(self.asked, [])
        self.assertIsNone(weather.status()["now"])

    def test_so_vai_a_coordenada_arredondada(self):
        self.place()
        self.assertEqual(self.weather().tick(), EVERY)
        self.assertEqual((self.asked[0]["lat"], self.asked[0]["lon"]), (-10.12, -40.99))

    def test_cidade_estragada_vale_como_nenhuma(self):
        for changes in ({"lat": 200}, {"lon": "x"}, {"name": " "}):
            self.place(**changes)
            self.assertIsNone(read_place(self.file), changes)
        self.file.write_text("[1", encoding="utf-8")
        self.assertIsNone(read_place(self.file))

    def test_leitura_e_arredondamento(self):
        data = parse(ANSWER)
        self.assertEqual(data["now"], {"temp": 31, "feels": 34, "humidity": 40, "day": True, "kind": "clear", "text": "Céu limpo"})
        self.assertEqual(data["days"][1], {"date": "2026-12-23", "kind": "storm", "text": "Temporal", "max": 34, "min": 22, "rain": None})

    def test_falha_guarda_a_anterior_ate_vencer(self):
        self.place()
        weather = self.weather()
        weather.tick()
        for broken in (OSError("sem internet"), {"current": {}}):
            self.answer = broken
            self.assertEqual(weather.tick(), RETRY)
            self.assertEqual(weather.status()["now"]["temp"], 31)
        self.now += STALE + 1
        self.assertIsNone(weather.status()["now"])

    def test_todo_codigo_tem_tipo_conhecido(self):
        for code in range(100):
            self.assertIn(kind_of(code)[0], {"clear", "partly", "cloudy", "fog", "rain", "snow", "storm"})


if __name__ == "__main__":
    unittest.main()
