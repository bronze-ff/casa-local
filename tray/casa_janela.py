"""Janela do painel da bandeja (popup ou alerta de movimento), num processo próprio.

A bandeja não carrega o WebView2: cada janela é um subprocesso (`pythonw casa_janela.py popup|alerta
URL ALVO [--oculta]`).

- O popup fica PRONTO E ESCONDIDO entre os cliques (residente). Abrir o WebView2 do zero leva de 3 a 8 s
  (medido em 09/12/2026); mostrar uma janela já pronta é instantâneo. Escondido, o painel pausa as leituras
  (visibilitychange) e o WebView2 é suspenso, então não gasta CPU nem rede, e a memória fica ociosa.
- O alerta nasce quando há movimento e sai ao sumir.

Conversa com a bandeja por linhas de texto:
- bandeja -> janela (stdin): `show:<alvo>` mostra o popup no alvo; `hide` esconde (o alerta fecha);
  `quit` fecha de vez; qualquer outra linha é o novo alvo (location.hash) da janela aberta;
- janela -> bandeja (stdout): `tab:<aba>` ao esconder o popup; `shown`/`hidden` quando o popup aparece e
  some; `open:<alvo>` quando o alerta pede o painel.
"""
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser

MARGIN = 12
# O popup abre do tamanho de um tablet em pé (o painel usa o layout de tablet a partir de 760 px de largura);
# em tela pequena encolhe até caber e, abaixo de 760, o painel cai sozinho no layout compacto da bandeja.
SIZES = {"popup": (880, 1000), "alerta": (390, 176)}
ALERT_SECONDS = 25  # o alerta some sozinho
RELOAD_AFTER = 30 * 60  # escondido por mais que isso, o popup recarrega a página ao abrir (pega versão nova do painel)


def window_rect(kind, work, scale):
    """(largura, altura, x, y) em pixels lógicos, no canto inferior direito da área de trabalho."""
    width, height = SIZES[kind]
    left, top, right, bottom = work
    if kind == "popup":
        width = min(width, round((right - left) / scale) - 2 * MARGIN)
        height = min(height, round((bottom - top) / scale) - 2 * MARGIN)
    return width, height, round(right / scale) - width - MARGIN, round(bottom / scale) - height - MARGIN


def parse_message(line):
    kind, _, value = line.strip().partition(":")
    if kind in {"shown", "hidden"} and not value:
        return kind, ""
    return (kind, value) if kind in {"tab", "open"} and value else None


class Janela:
    """Lado da bandeja: dono do subprocesso de uma janela.

    resident=True (popup): o processo fica vivo e escondido; `show` só mostra, `hide` só esconde.
    resident=False (alerta): o processo nasce em `show` e sai em `hide`.
    """

    def __init__(self, kind, url, on_tab, on_open, on_exit, command=None, resident=False, on_hidden=None):
        self.kind, self.url, self.on_tab, self.on_open, self.on_exit = kind, url, on_tab, on_open, on_exit
        self.on_hidden = on_hidden or (lambda: None)
        self.command = command or [sys.executable, os.path.abspath(__file__)]
        self.resident = resident
        self.proc, self.closing, self.showing = None, False, False
        self.lock = threading.Lock()

    def alive(self):
        """Processo vivo e sem ter pedido para fechar (já fechando, um novo clique deve abrir outra)."""
        return self.proc is not None and self.proc.poll() is None and not self.closing

    def visible(self):
        """A janela está na tela."""
        return self.alive() and (self.showing or not self.resident)

    def start(self, target, hidden=False):
        with self.lock:
            if self.alive():
                return
            self.closing, self.showing = False, not hidden
            self.proc = subprocess.Popen([*self.command, self.kind, self.url, target, *(["--oculta"] if hidden else [])],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def warm(self, target):
        """Popup: deixa o processo pronto e escondido, se ainda não estiver."""
        if self.resident and not self.alive():
            self.start(target, hidden=True)

    def send(self, line):
        """Escreve uma linha para a janela; False se ela não está aberta."""
        with self.lock:
            if not self.alive():
                return False
            try:
                self.proc.stdin.write((line + "\n").encode())
                self.proc.stdin.flush()
                return True
            except OSError:
                return False

    def show(self, target):
        """Mostra a janela no alvo (abre o processo se preciso)."""
        if self.resident:
            if self.alive():
                allow_foreground(self.proc.pid)  # o processo já existe: passa a ele o direito de pegar o foco
            if self.send("show:" + target):
                self.showing = True
                return
        elif self.send(target):
            return
        self.start(target)

    def hide(self):
        """Tira a janela da tela: o popup se esconde, o alerta fecha."""
        if self.resident:
            self.send("hide")
        else:
            self.stop()

    def stop(self):
        """Pede para a janela fechar de vez; se ela não sair em 3 s, encerra o processo."""
        proc = self.proc
        if self.send("quit" if self.resident else "hide"):
            self.closing = True
            killer = threading.Timer(3, lambda: proc.poll() is None and proc.kill())
            killer.daemon = True
            killer.start()

    def _read(self, proc):
        for raw in proc.stdout:
            message = parse_message(raw.decode("utf-8", "replace"))
            if not message:
                continue
            kind, value = message
            if kind == "shown":
                self.showing = True
            elif kind == "hidden":
                self.showing = False
                self.on_hidden()
            elif kind == "tab":
                if not self.resident:
                    self.closing = True  # a janela está saindo
                self.on_tab(value)
            else:
                if not self.resident:
                    self.closing = True
                self.on_open(value)
        proc.wait()
        self.showing = False
        self.on_exit(proc)


def allow_foreground(pid):
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(int(pid))
    except (AttributeError, OSError):
        pass


# ---- lado da janela (subprocesso) ----
def emit(line):
    try:
        os.write(1, (line + "\n").encode())
    except OSError:
        pass


def work_area():
    rect = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
    return rect.left, rect.top, rect.right, rect.bottom


def browser_url(url, alvo):
    """Endereço do painel completo no navegador: sem ?tray, alvo vazio = Início. None se o alvo não for texto curto."""
    if not isinstance(alvo, str) or len(alvo) >= 80:
        return None
    return f"{url.rstrip('/')}/#/{alvo.lstrip('#/')}"


def main(kind, url, target, *flags):
    import webview

    alert = kind == "alerta"
    resident = not alert
    hidden = "--oculta" in flags
    user32 = ctypes.windll.user32

    def geometry():
        return window_rect(kind, work_area(), user32.GetDpiForSystem() / 96)  # pywebview usa pixels lógicos

    width, height, x, y = geometry()
    state = {"hwnd": None, "had_focus": False, "shown_at": 0.0, "timer": None, "closing": False,
             "visible": not hidden, "hidden_at": time.monotonic()}
    ui_lock = threading.Lock()  # show/hide vêm de threads diferentes (stdin, foco, página)

    def on_ui(fn):
        """Roda fn na thread da janela (WinForms) e espera."""
        from System import Action
        window.native.Invoke(Action(fn))

    def core():
        return window.native.browser.webview.CoreWebView2

    def set_view_visible(visible):
        """Avisa o navegador de dentro. O Form.Hide do pywebview não avisa: sem isto a página escondida continua
        'visible' (segue lendo o servidor) e o WebView2 recusa dormir. Precisa vir ANTES de esconder a janela."""
        def run():
            try:
                window.native.browser.webview.Visible = visible
            except Exception:
                pass
        try:
            on_ui(run)
        except Exception:
            pass

    def suspend():
        """Escondido: pede ao WebView2 para dormir e soltar memória (volta sozinho ao aparecer)."""
        def run():
            if state["visible"]:
                return  # reapareceu nesse meio-tempo
            try:
                from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel
                core().MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low
            except Exception:
                pass
            try:
                if not core().IsSuspended:
                    core().TrySuspendAsync()
            except Exception:
                pass

        def later():
            time.sleep(1)  # deixa a página tratar o visibilitychange (pausa as leituras) antes de dormir
            try:
                on_ui(run)
            except Exception:
                pass
        threading.Thread(target=later, daemon=True).start()

    def resume():
        def run():
            try:
                from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel
                core().MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Normal
            except Exception:
                pass
            try:
                core().Resume()
            except Exception:
                pass
        try:
            on_ui(run)
        except Exception:
            pass

    def setup_hwnd():
        """Estilo da janela: fora da barra de tarefas e do Alt+Tab, cantos arredondados; o alerta não rouba o foco."""
        if state["hwnd"]:
            return state["hwnd"]
        hwnd = state["hwnd"] = int(window.native.Handle.ToInt64())
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, (style | 0x80 | (0x08000000 if alert else 0)) & ~0x40000)
        preference = ctypes.c_int(2)  # cantos arredondados do Windows 11
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(preference), ctypes.sizeof(preference))
        return hwnd

    def focus(hwnd):
        user32.SetForegroundWindow(hwnd)
        if user32.GetForegroundWindow() != hwnd:
            # O Windows às vezes nega o foco a um processo em segundo plano; um Alt "fantasma" libera.
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)

    def finish():
        """Popup: esconde e volta a esperar. Alerta: fecha."""
        with ui_lock:
            if state["closing"] or (resident and not state["visible"]):
                return
            if resident:
                try:
                    emit("tab:" + str(window.evaluate_js("location.hash.slice(1)") or "").split(":")[0])
                except Exception:
                    pass
                state["visible"], state["had_focus"], state["hidden_at"] = False, False, time.monotonic()
                set_view_visible(False)
                window.hide()
                emit("hidden")
                suspend()
                return
            state["closing"] = True
        try:
            window.destroy()
        except Exception:
            pass

    def quit_window():
        state["closing"] = True
        try:
            window.destroy()
        except Exception:
            pass

    def show(alvo):
        """Popup escondido -> na tela, no alvo pedido, já com o foco."""
        with ui_lock:
            if state["closing"]:
                return
            resume()
            stale = time.monotonic() - state["hidden_at"] > RELOAD_AFTER
            try:
                if stale:
                    window.load_url(f"{url}/?tray=1#{alvo}")
                else:
                    window.evaluate_js(f"location.hash = {json.dumps(alvo)}")
            except Exception:
                pass
            w, h, left, top = geometry()  # a barra de tarefas ou a escala podem ter mudado
            window.resize(w, h)
            window.move(left, top)
            hwnd = setup_hwnd()
            state["had_focus"], state["shown_at"], state["visible"] = False, time.monotonic(), True
            set_view_visible(True)
            window.show()
            focus(hwnd)
            emit("shown")

    class Api:
        """Exposto à página: Esc/foco fecham o popup; o alerta pode ser dispensado ou abrir o painel."""

        def hide(self):
            threading.Thread(target=finish, daemon=True).start()

        def dismiss(self):
            finish()

        def open(self, alvo):
            if isinstance(alvo, str) and len(alvo) < 80:
                emit("open:" + alvo)
                finish()

        def open_browser(self, alvo=""):
            """Só no popup: abre o painel inteiro no navegador padrão e esconde a janela."""
            link = None if alert else browser_url(url, alvo)
            if link:
                webbrowser.open(link)
                threading.Thread(target=finish, daemon=True).start()

    def rearm():
        if state["timer"]:
            state["timer"].cancel()
        state["timer"] = threading.Timer(ALERT_SECONDS, finish)
        state["timer"].start()

    def navigate(alvo):
        window.evaluate_js(f"location.hash = {json.dumps(alvo)}")
        if alert:
            rearm()

    def on_shown():
        try:
            hwnd = setup_hwnd()
            if hidden:
                return  # nasceu escondido: o Form.Show/Hide do pywebview dispara este evento sem aparecer
            state["shown_at"] = time.monotonic()
            if alert:
                user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)  # por cima, sem ativar
                rearm()
            else:
                user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def on_loaded():
        if not alert:
            window.evaluate_js("window.addEventListener('keydown', e => { if (e.key === 'Escape' && !document.querySelector('dialog[open]')) window.pywebview && window.pywebview.api.hide(); })")
            if hidden and not state["visible"]:
                suspend()

    def watch_focus():
        """Esconde o popup quando outra janela recebe o foco (só depois de ele ter tido o foco)."""
        while not state["closing"]:
            time.sleep(0.15)
            if not state["visible"] or not state["hwnd"] or time.monotonic() - state["shown_at"] < 0.5:
                continue
            foreground = user32.GetAncestor(user32.GetForegroundWindow(), 2)  # GA_ROOT
            if foreground == state["hwnd"]:
                state["had_focus"] = True
            elif foreground and state["had_focus"]:
                finish()

    def read_commands():
        for raw in open(0, "rb"):  # sys.stdin é None no pythonw
            line = raw.decode("utf-8-sig", "replace").strip()
            if line == "quit" or (line == "hide" and not resident):
                break
            if line == "hide":
                finish()
            elif line.startswith("show:") and resident:
                show(line[5:])
            elif line:
                navigate(line)
        quit_window() if resident else finish()  # "quit"/"hide" ou a bandeja saiu (stdin fechou)

    query = "?tray=1&alerta=1" if alert else "?tray=1"
    window = webview.create_window(
        "Casa · Alerta" if alert else "Casa Local", f"{url}/{query}#{target}", js_api=Api(), width=width, height=height, x=x, y=y,
        frameless=True, easy_drag=False, on_top=True, resizable=False, focus=not alert, hidden=hidden,
        background_color="#2E2E2D",
    )
    window.events.shown += on_shown
    window.events.loaded += on_loaded
    threading.Thread(target=read_commands, daemon=True).start()
    if not alert:
        threading.Thread(target=watch_focus, daemon=True).start()
    webview.start(private_mode=False, storage_path=os.path.join(os.path.expanduser("~"), "AppData", "Local", "CasaLocalBandeja", "webview"))


if __name__ == "__main__":
    main(*sys.argv[1:])
