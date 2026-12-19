"""Janela do painel da bandeja (popup ou alerta de movimento), num processo próprio.

A bandeja não carrega o WebView2: cada janela é um subprocesso (`pythonw casa_janela.py popup|alerta
URL ALVO [--oculta]`).

- O popup fica PRONTO E ESCONDIDO entre os cliques (residente). Abrir o WebView2 do zero leva de 3 a 8 s
  (medido em 09/12/2026); mostrar uma janela já pronta é instantâneo. Escondido, o painel pausa as leituras
  (visibilitychange), então não gasta CPU nem rede. Se o motor (msedgewebview2) cair, a janela sai com `dead`
  e a bandeja abre outra.
- O alerta nasce quando há movimento e sai ao sumir.

Conversa com a bandeja por linhas de texto:
- bandeja -> janela (stdin): `show:<alvo>` mostra o popup no alvo; `hide` esconde (o alerta fecha);
  `quit` fecha de vez; qualquer outra linha é o novo alvo (location.hash) da janela aberta;
- janela -> bandeja (stdout): `tab:<aba>` ao esconder o popup; `shown`/`hidden` quando o popup aparece e
  some; `dead` antes de sair porque o motor caiu; `pid:<n>` ao nascer; `open:<alvo>` quando o alerta pede o painel.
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
    if kind in {"shown", "hidden", "dead"} and not value:
        return kind, ""
    if kind == "pid":
        return (kind, value) if value.isdigit() else None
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
        self.wanted_visible = False  # ao sair: a janela estava (ou ia ficar) na tela?
        self.window_pid = None  # o pythonw do venv é um lançador: a janela mora num processo filho, que avisa o PID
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
                allow_foreground(self.window_pid or self.proc.pid)  # passa à janela o direito de pegar o foco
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
            if kind == "pid":
                self.window_pid = int(value)
            elif kind == "shown":
                self.showing = True
            elif kind == "hidden":
                self.showing = False
                self.on_hidden()
            elif kind == "dead":
                pass  # o motor caiu; a saída do processo chega logo abaixo
            elif kind == "tab":
                if not self.resident:
                    self.closing = True  # a janela está saindo
                self.on_tab(value)
            else:
                if not self.resident:
                    self.closing = True
                self.on_open(value)
        proc.wait()
        self.wanted_visible, self.showing, self.window_pid = self.showing, False, None
        self.on_exit(proc)


def call_with_timeout(fn, seconds):
    """Roda fn numa thread e espera no máximo `seconds`. Devolve (respondeu, valor); um erro conta como resposta vazia.
    Serve para a página travada não prender quem só quer esconder a janela."""
    box = []

    def run():
        try:
            box.append(fn())
        except Exception:
            box.append(None)
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    return (True, box[0]) if box else (False, None)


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
        'visible' e segue lendo o servidor. Precisa vir ANTES de esconder a janela.
        (Não suspendemos o WebView2: em 09/12 o TrySuspend/Resume derrubou o motor ao reabrir, e não poupava memória.)"""
        def run():
            try:
                window.native.browser.webview.Visible = visible
            except Exception:
                pass
        try:
            on_ui(run)
        except Exception:
            pass

    def engine_alive():
        """O processo do motor (msedgewebview2) ainda existe? Se morreu, a janela só mostraria o fundo cinza."""
        pid = state.get("engine_pid")
        if not pid:
            return True  # ainda não carregou: não dá para saber, deixa seguir
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: segue rodando
        finally:
            kernel32.CloseHandle(handle)

    def engine_died(*_):
        """O motor caiu: sai do processo. A bandeja percebe e abre outro (já na tela, se era para estar)."""
        emit("dead")
        state["closing"] = True
        os._exit(3)

    def watch_engine():
        """Guarda o PID do motor e escuta as quedas dele."""
        def run():
            try:
                state["engine_pid"] = int(core().BrowserProcessId)
                core().ProcessFailed += engine_died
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
        foreground = user32.GetForegroundWindow()
        if foreground and foreground != hwnd:
            # O Windows às vezes nega o foco a um processo em segundo plano. Liga por um instante a fila de
            # entrada da janela da frente à nossa (sem apertar teclas: um Alt falso acendia o foco do teclado na página).
            theirs = user32.GetWindowThreadProcessId(foreground, None)
            ours = user32.GetWindowThreadProcessId(hwnd, None)
            if theirs and ours and user32.AttachThreadInput(theirs, ours, True):
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                finally:
                    user32.AttachThreadInput(theirs, ours, False)

    def finish():
        """Popup: esconde e volta a esperar. Alerta: fecha."""
        with ui_lock:
            if state["closing"] or (resident and not state["visible"]):
                return
            if resident:
                answered, hash_ = call_with_timeout(lambda: window.evaluate_js("location.hash.slice(1)"), 1.5)
                if not answered:
                    # A página (ou o motor) travou: esconder também travaria e o painel ficaria preso por cima de
                    # tudo (19/12/2026). Sair do processo tira a janela da tela; a bandeja prepara outra escondida.
                    state["visible"] = False
                    emit("hidden")
                    engine_died()
                if hash_ is not None:
                    emit("tab:" + str(hash_ or "").split(":")[0])
                state["visible"], state["had_focus"], state["hidden_at"] = False, False, time.monotonic()
                set_view_visible(False)
                window.hide()
                emit("hidden")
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
            if not engine_alive():
                engine_died()
            stale = time.monotonic() - state["hidden_at"] > RELOAD_AFTER
            answered = threading.Event()

            def go():
                try:
                    if stale:
                        window.load_url(f"{url}/?tray=1#{alvo}")
                    else:
                        window.evaluate_js(f"location.hash = {json.dumps(alvo)}")
                except Exception:
                    pass
                answered.set()
            threading.Thread(target=go, daemon=True).start()
            if not answered.wait(3):
                engine_died()  # a página não respondeu: melhor abrir uma janela nova que mostrar o cinza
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
            if not state.get("engine_pid"):
                watch_engine()

    user32.WindowFromPoint.argtypes = [wintypes.POINT]

    def ours(hwnd):
        """A janela é o popup ou algo dele (a página, uma lista aberta de um <select>)?"""
        return bool(hwnd) and user32.GetAncestor(hwnd, 3) == state["hwnd"]  # GA_ROOTOWNER

    def clicked_outside():
        """Algum botão do mouse apertado com o cursor fora do popup."""
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04)):
            return False
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return not ours(user32.WindowFromPoint(point))

    def watch_focus():
        """Esconde o popup quando outra janela recebe o foco ou quando há um clique fora dele.
        O clique cobre a vez em que o Windows não entrega o foco ao popup: aí ele ficava por cima sem
        nunca ter tido o foco, e clicar no fundo da tela não fechava.
        Um erro numa volta não pode matar esta vigia (sem ela o painel não fecha mais ao clicar fora), e o
        motor que cair com o painel na tela troca o processo em vez de deixar uma janela morta por cima."""
        next_engine_check = 0.0
        while not state["closing"]:
            time.sleep(0.04 if state["visible"] else 0.25)
            try:
                if not state["visible"] or not state["hwnd"] or time.monotonic() - state["shown_at"] < 0.3:
                    continue
                if time.monotonic() >= next_engine_check:
                    next_engine_check = time.monotonic() + 1.0
                    if not engine_alive():
                        engine_died()
                foreground = user32.GetForegroundWindow()
                mine = ours(foreground)
                if mine:
                    state["had_focus"] = True
                if (foreground and not mine and state["had_focus"]) or clicked_outside():
                    finish()
            except Exception:
                time.sleep(0.25)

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

    emit(f"pid:{os.getpid()}")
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
