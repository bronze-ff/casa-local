"""Janelas da bandeja: geometria, mensagens, o popup que fica pronto e escondido e o alerta que nasce e sai."""
from pathlib import Path
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tray"))
import casa_janela  # noqa: E402

FAKE = r"""
import os, sys
os.write(1, b"open:cameras:cam1\n")
for line in sys.stdin:
    if line.strip() == "hide":
        os.write(1, b"tab:clima\n")
        break
"""

RESIDENT = r"""
import os, sys
for line in sys.stdin:
    line = line.strip()
    if line.startswith("show:"):
        os.write(1, b"shown\n")
    elif line == "hide":
        os.write(1, b"tab:clima\nhidden\n")
    elif line == "quit":
        break
"""

# Popup cujo motor morreu: ao receber o clique, avisa e sai.
DEAD = r"""
import os, sys
for line in sys.stdin:
    if line.startswith("show:"):
        os.write(1, b"dead" + bytes([10]))
        os._exit(3)
"""


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class BandejaTest(unittest.TestCase):
    def test_popup_cabe_na_area_de_trabalho_e_o_alerta_fica_no_canto(self):
        work = (0, 0, 1920, 1040)
        # Popup do tamanho de um tablet em pé (880x1000).
        self.assertEqual(casa_janela.window_rect("popup", work, 1.0), (880, 1000, 1920 - 880 - 12, 1040 - 1000 - 12))
        self.assertEqual(casa_janela.window_rect("alerta", work, 1.0), (390, 176, 1920 - 390 - 12, 1040 - 176 - 12))
        # Tela baixa (150% de escala): o popup encolhe para não passar da área de trabalho.
        width, height, x, y = casa_janela.window_rect("popup", (0, 0, 1920, 900), 1.5)
        self.assertEqual((width, height, y), (880, 576, 600 - 576 - 12))
        # Tela estreita: a largura também encolhe (abaixo de 760 o painel usa o layout compacto da bandeja).
        width, height, x, y = casa_janela.window_rect("popup", (0, 0, 1280, 720), 1.5)
        self.assertEqual((width, height, x), (829, 456, 853 - 829 - 12))

    def test_endereco_do_navegador_nao_leva_tray_e_valida_o_alvo(self):
        base = "http://127.0.0.1:8787"
        self.assertEqual(casa_janela.browser_url(base, ""), base + "/#/")
        self.assertEqual(casa_janela.browser_url(base + "/", "cameras/cam3"), base + "/#/cameras/cam3")
        self.assertEqual(casa_janela.browser_url(base, "#/luzes"), base + "/#/luzes")
        self.assertNotIn("tray", casa_janela.browser_url(base, "lab"))
        self.assertIsNone(casa_janela.browser_url(base, "x" * 80))
        self.assertIsNone(casa_janela.browser_url(base, None))

    def test_pagina_travada_nao_prende_quem_so_quer_esconder(self):
        self.assertEqual(casa_janela.call_with_timeout(lambda: "luzes", 1), (True, "luzes"))
        self.assertEqual(casa_janela.call_with_timeout(lambda: 1 / 0, 1), (True, None))
        inicio = time.monotonic()
        self.assertEqual(casa_janela.call_with_timeout(lambda: time.sleep(5), 0.2), (False, None))
        self.assertLess(time.monotonic() - inicio, 2)

    def test_mensagens_da_janela(self):
        self.assertEqual(casa_janela.parse_message("tab:clima\n"), ("tab", "clima"))
        self.assertEqual(casa_janela.parse_message("open:cameras:cam1"), ("open", "cameras:cam1"))
        self.assertEqual(casa_janela.parse_message("shown\n"),("shown", ""))
        self.assertEqual(casa_janela.parse_message("hidden"), ("hidden", ""))
        self.assertEqual(casa_janela.parse_message("pid:4242"), ("pid", "4242"))
        self.assertIsNone(casa_janela.parse_message("pid:abc"))
        for ruim in ("tab:", "x:y", "", "lixo", "hidden:x"):
            self.assertIsNone(casa_janela.parse_message(ruim))

    def test_processo_sai_ao_esconder_e_devolve_a_aba(self):
        tabs, opened, exited = [], [], threading.Event()
        janela = casa_janela.Janela("popup", "http://x", tabs.append, opened.append, lambda proc: exited.set(),
                                    command=[sys.executable, "-c", FAKE])
        self.assertFalse(janela.alive())
        self.assertFalse(janela.send("luzes"))  # fechada: o chamador deve abrir
        janela.start("luzes")
        self.assertTrue(janela.alive())
        self.assertTrue(janela.send("cameras:cam2"))
        janela.stop()
        self.assertTrue(exited.wait(10))
        self.assertEqual(tabs, ["clima"])
        self.assertEqual(opened, ["cameras:cam1"])
        self.assertFalse(janela.alive())
        self.assertFalse(janela.send("luzes"))

    def test_janela_fechando_conta_como_fechada(self):
        janela = casa_janela.Janela("popup", "http://x", lambda tab: None, lambda alvo: None, lambda proc: None, command=[sys.executable, "-c", FAKE])
        janela.start("luzes")
        janela.stop()
        self.assertFalse(janela.alive())  # o próximo clique abre outra, sem ser engolido
        self.assertFalse(janela.send("luzes"))
        janela.start("luzes")
        self.assertTrue(janela.alive())
        janela.stop()

    def test_popup_fica_pronto_escondido_e_so_aparece_e_some(self):
        tabs, hidden, exited = [], [], threading.Event()
        janela = casa_janela.Janela("popup", "http://x", tabs.append, lambda alvo: None, lambda proc: exited.set(),
                                    command=[sys.executable, "-c", RESIDENT], resident=True, on_hidden=lambda: hidden.append(1))
        janela.warm("luzes")
        self.assertTrue(janela.alive())
        self.assertFalse(janela.visible())  # pronto, mas fora da tela
        proc = janela.proc
        janela.show("clima")
        self.assertTrue(janela.visible())
        janela.hide()
        self.assertTrue(wait_for(lambda: hidden))
        self.assertFalse(janela.visible())
        self.assertIs(janela.proc, proc)  # o mesmo processo: nada foi reaberto
        self.assertEqual(tabs, ["clima"])
        janela.show("luzes")
        self.assertTrue(wait_for(janela.visible))
        self.assertIs(janela.proc, proc)
        janela.stop()
        self.assertTrue(exited.wait(10))
        self.assertFalse(janela.alive())

    def test_popup_sem_processo_abre_na_hora_do_clique(self):
        janela = casa_janela.Janela("popup", "http://x", lambda tab: None, lambda alvo: None, lambda proc: None,
                                    command=[sys.executable, "-c", RESIDENT], resident=True)
        janela.show("luzes")
        self.assertTrue(janela.visible())
        janela.warm("luzes")  # já existe: não abre outro
        janela.stop()

    def test_popup_que_morre_no_clique_avisa_que_era_para_estar_na_tela(self):
        exited = threading.Event()
        janela = casa_janela.Janela("popup", "http://x", lambda tab: None, lambda alvo: None, lambda proc: exited.set(),
                                    command=[sys.executable, "-c", DEAD], resident=True)
        janela.warm("luzes")
        janela.show("clima")
        self.assertTrue(exited.wait(10))
        self.assertTrue(janela.wanted_visible)  # a bandeja reabre já na tela
        self.assertFalse(janela.alive())

    def test_popup_que_morre_escondido_nao_pede_tela(self):
        exited = threading.Event()
        janela = casa_janela.Janela("popup", "http://x", lambda tab: None, lambda alvo: None, lambda proc: exited.set(),
                                    command=[sys.executable, "-c", "import sys; sys.exit(3)"], resident=True)
        janela.warm("luzes")
        self.assertTrue(exited.wait(10))
        self.assertFalse(janela.wanted_visible)


if __name__ == "__main__":
    unittest.main()
