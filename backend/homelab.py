"""Home lab no WSL (Debian "homelab" + Docker) e o modo jogo.

- Lab: a tarefa CasaLocal-homelab mantém a distro ligada (sem cliente o WSL a desliga) e os
  containers sobem com `docker compose up -d` em ~/homelab.
- Jogo: para os serviços pesados (downloads, Radarr/Sonarr) e esvazia o cache do Linux para o
  Windows retomar a memória. O Jellyfin e os leves de aviso continuam (ntfy, Uptime Kuma, Dozzle...): o
  celular segue recebendo os avisos de câmera durante a partida. Pode entrar sozinho quando um jogo
  da lista abre (ex.: cs2.exe) e sair 2 min depois que fecha; o modo jogo ligado à mão só sai à mão.
- Monitor: CPU, memória, GPU (nvidia-smi), discos e memória da VM do WSL, com 24 h de histórico.

O status dos containers é lido só com a distro já ligada (`wsl -d` a ligaria se estivesse parada).

No Linux nativo (CachyOS) o Docker roda direto na máquina: `docker` sem wsl.exe, sem tarefa agendada
e sem devolver memória da VM (não há VM); "WSL ligado" passa a significar "Docker respondendo".
"""
from collections import deque
from copy import deepcopy
import csv
from datetime import datetime
import ctypes
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

from .models import AppError

DISTRO, TASK, STACK = "homelab", "CasaLocal-homelab", "/home/filippe/homelab"
# Runners do GitHub Actions da empresa: stack própria, parada no modo jogo. Job em andamento falha
# e precisa de re-run; os novos ficam na fila do GitHub até o home lab voltar.
RUNNERS = "/home/filippe/homelab/github-runner"
GAMES = ("cs2.exe",)
AUTO_EXIT_SECONDS = 120
POLL_SECONDS = 15
NO_WINDOW = 0x08000000
# Serviços na aba Lab. link: ("http", porta) no endereço do painel; ("https", porta) ou ("path", caminho)
# pelo Tailscale Serve; ("tls", porta) https com certificado próprio do serviço; None sem página.
SERVICES = [
    {"id": "jellyfin", "name": "Jellyfin", "purpose": "Filmes e séries", "link": ("path", "/jellyfin")},
    {"id": "seerr", "name": "Seerr", "purpose": "Pedir filmes e séries", "link": ("https", 8446)},
    {"id": "opengym-web", "name": "openGym", "purpose": "Treinos e peso", "link": ("https", 8443)},
    {"id": "actual", "name": "Actual", "purpose": "Finanças da casa", "link": ("https", 8445)},
    {"id": "ntfy", "name": "ntfy", "purpose": "Avisos no celular", "link": ("https", 10000)},
    {"id": "uptime-kuma", "name": "Uptime Kuma", "purpose": "Disponibilidade dos serviços", "link": ("https", 8455)},
    {"id": "qbittorrent", "name": "qBittorrent", "purpose": "Downloads", "link": ("https", 8448)},
    {"id": "radarr", "name": "Radarr", "purpose": "Filmes", "link": ("https", 8449)},
    {"id": "sonarr", "name": "Sonarr", "purpose": "Séries e animes", "link": ("https", 8450)},
    {"id": "prowlarr", "name": "Prowlarr", "purpose": "Indexadores", "link": ("https", 8451)},
    {"id": "bazarr", "name": "Bazarr", "purpose": "Legendas PT-BR", "link": ("https", 8452)},
    {"id": "filebrowser", "name": "Arquivos", "purpose": "Biblioteca pelo navegador", "link": ("https", 8453)},
    {"id": "dozzle", "name": "Dozzle", "purpose": "Logs dos serviços", "link": ("https", 8454)},
    {"id": "unpackerr", "name": "Unpackerr", "purpose": "Extrai downloads compactados", "link": None},
    {"id": "diun", "name": "Diun", "purpose": "Avisa atualizações", "link": None},
    {"id": "flaresolverr", "name": "FlareSolverr", "purpose": "Apoio aos indexadores", "link": None},
]
# Continuam no modo jogo: leves, e os avisos do celular dependem deles. O Jellyfin fica para a
# Lorena assistir enquanto você joga.
KEEP_IN_GAME = {"ntfy", "uptime-kuma", "diun", "dozzle", "opengym-api", "opengym-web", "jellyfin", "adguard", "casalocal-adguard"}
# Mídia no PC de casa (WSL do Windows), não neste servidor: com CASA_MEDIA_HOST (nome .ts.net do PC)
# o estado desses serviços vem de uma checagem HTTPS pelo Tailscale Serve do PC e o link usa o nome do PC.
# Unpackerr e FlareSolverr não têm página publicada: somem da lista nesse caso.
MEDIA_HOST = (os.environ.get("CASA_MEDIA_HOST") or "").strip().rstrip(".") or None
MEDIA_PROBES = {"jellyfin": "/jellyfin/health", "seerr": ":8446/api/v1/status", "qbittorrent": ":8448/", "radarr": ":8449/ping",
                "sonarr": ":8450/ping", "prowlarr": ":8451/ping", "bazarr": ":8452/", "filebrowser": ":8453/"}
MEDIA_HIDDEN = {"unpackerr", "flaresolverr"}
HISTORY_EVERY, HISTORY_POINTS = 300, 288  # um ponto a cada 5 min, 24 h


def probe_media(host, probes=MEDIA_PROBES, timeout=6):
    """{serviço: estado} pelos endereços HTTPS do PC; qualquer resposta HTTP (até 401/403) conta como ligado."""
    import ssl
    import urllib.error
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    context = ssl.create_default_context()

    def one(item):
        name, path = item
        try:
            with urllib.request.urlopen(f"https://{host}{path}", timeout=timeout, context=context):
                return name, ("running", "Ligado no PC de casa")
        except urllib.error.HTTPError:
            return name, ("running", "Ligado no PC de casa")
        except Exception:
            return name, ("exited", "Sem resposta do PC de casa")

    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        return {name: {"state": state, "status": status} for name, (state, status) in pool.map(one, probes.items())}
# Backup noturno do home lab (timer homelab-backup no WSL): configs dos serviços e o .env no HD.
BACKUP_DIR = Path(os.environ.get("CASA_HOMELAB_BACKUPS", r"D:\Homelab\backups"))
BACKUP_UNIT = os.environ.get("CASA_BACKUP_UNIT", "backup-fora-de-casa")
BACKUP_WHERE = os.environ.get("CASA_BACKUP_WHERE", "fora de casa (restic)")


def systemd_time(text):
    """Epoch de "Wed 2026-12-09 18:33:49 -03" (formato do `systemctl show`), "@1796848429" ou None ("n/a", vazio)."""
    text = text.strip()
    if text.startswith("@") and text[1:].isdigit():
        return int(text[1:]) or None
    match = re.fullmatch(r"(?:\w+ )?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ([+-]\d{2})(\d{2})?", text)
    if match:
        offset = f"{match[2]}{match[3] or '00'}"
        return int(datetime.strptime(f"{match[1]} {offset}", "%Y-%m-%d %H:%M:%S %z").timestamp())
    match = re.fullmatch(r"(?:\w+ )?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC", text)
    if match:
        return int(datetime.strptime(f"{match[1]} +0000", "%Y-%m-%d %H:%M:%S %z").timestamp())
    return None


def systemd_backup(unit, run=None):
    """{last, ok, where} do timer `unit` do systemd, ou None se ele não existir. Nada é escrito."""
    run = run or subprocess.run
    try:
        timer = run(["systemctl", "show", f"{unit}.timer", "-p", "LoadState", "-p", "LastTriggerUSec"], capture_output=True, text=True, timeout=5)
        service = run(["systemctl", "show", f"{unit}.service", "-p", "Result", "-p", "ActiveState"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    fields = dict(line.split("=", 1) for line in (timer.stdout + service.stdout).splitlines() if "=" in line)
    if fields.get("LoadState") != "loaded":
        return None
    last = systemd_time(fields.get("LastTriggerUSec", ""))
    running = fields.get("ActiveState") in ("active", "activating")
    return {"last": last, "count": None, "sizeMb": None, "where": BACKUP_WHERE, "ok": running or fields.get("Result") == "success", "running": running}
DROP_CACHE_EVERY = 600  # o WSL demora a devolver o cache de disco ao Windows (após um reinício, ~4 GB)
# O WSL só devolve ao Windows blocos de memória livres e contíguos: sem compactar, o modo jogo ficava
# com ~4 GB presos na VM; compactando, cai para ~2 GB (medido em 24/10/2026).
RECLAIM = "sync; echo 3 > /proc/sys/vm/drop_caches; echo 1 > /proc/sys/vm/compact_memory"
NATIVE = os.name != "nt"  # Linux nativo: Docker local, sem WSL
WSL = shutil.which("wsl.exe") or r"C:\Windows\System32\wsl.exe"
# Sem extensão: no Windows o which acha o .exe pelo PATHEXT; no Linux, o binário.
NVIDIA_SMI = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
TAILSCALE = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
DOCKER = ["docker"] if NATIVE else [WSL, "-d", DISTRO, "-u", "filippe", "--", "docker"]
LOG = logging.getLogger(__name__)


def run(args, timeout=60, cwd=None):
    """Comando do Windows sem janela; devolve (código, saída). wsl.exe às vezes responde em UTF-16."""
    try:
        done = subprocess.run(args, capture_output=True, timeout=timeout, cwd=cwd, creationflags=NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as error:
        return -1, str(error)
    raw = done.stdout + done.stderr
    text = raw.decode("utf-16-le", "ignore") if raw[1:2] == b"\x00" else raw.decode("utf-8", "ignore")
    return done.returncode, text.replace("\x00", "")


class _Times(ctypes.Structure):
    _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]


class Machine:
    """Uso de CPU (diferença entre leituras), memória, GPU e discos deste PC."""

    def __init__(self):
        self.last = None

    def cpu(self):
        if NATIVE:
            try:  # 1ª linha do /proc/stat: user nice system idle iowait irq softirq steal (em ticks)
                ticks = [int(v) for v in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
            except (OSError, ValueError):
                return None
            return self._usage((ticks[3] + ticks[4], sum(ticks)))
        try:
            idle, kernel, user = _Times(), _Times(), _Times()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        except (AttributeError, OSError):
            return None
        value = lambda t: (t.high << 32) | t.low
        return self._usage((value(idle), value(kernel) + value(user)))

    def _usage(self, now):
        """now = (ocioso, total) acumulados; o uso é a diferença desde a leitura anterior."""
        before, self.last = self.last, now
        if not before or now[1] == before[1]:
            return None
        return round(100 * (1 - (now[0] - before[0]) / (now[1] - before[1])))

    @staticmethod
    def gpu():
        code, out = run([NVIDIA_SMI, "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw",
                         "--format=csv,noheader,nounits"], timeout=10)
        if code != 0 or not out.strip():
            return None
        name, temp, util, used, total, power = [p.strip() for p in out.strip().splitlines()[0].split(",")]
        number = lambda v: float(v) if re.fullmatch(r"[\d.]+", v) else None
        return {"name": name, "temp": number(temp), "use": number(util), "memUsed": number(used), "memTotal": number(total), "watts": number(power)}

    @staticmethod
    def disks():
        result = []
        # shortcut: no Linux só a raiz; incluir os pontos de montagem dos discos de dados quando existirem.
        for letter, label in ((("/", "Linux"),) if NATIVE else (("C", "Windows"), ("E", "SSD dados"), ("D", "HD mídia"))):
            try:
                usage = shutil.disk_usage(letter if NATIVE else f"{letter}:\\")
            except OSError:
                continue
            result.append({"drive": letter, "label": label, "freeGb": round(usage.free / 2**30), "totalGb": round(usage.total / 2**30),
                           "used": round(100 * usage.used / usage.total)})
        return result

    @staticmethod
    def wsl_memory():
        if NATIVE:
            return None  # sem VM do WSL: o painel mostra "—"
        code, out = run(["tasklist", "/fi", "imagename eq vmmemWSL", "/fo", "csv", "/nh"], timeout=10)
        rows = list(csv.reader(io.StringIO(out))) if code == 0 else []
        for row in rows:
            if len(row) >= 5 and row[0].lower().startswith("vmmem"):
                digits = re.sub(r"\D", "", row[4])
                return round(int(digits) / 1024 / 1024, 1) if digits else None
        return 0.0


class Homelab:
    def __init__(self, data_dir, enabled=True, clock=time.time, runner=run, machine=None):
        self.enabled, self.clock, self.run = enabled, clock, runner
        self.path = Path(data_dir) / "homelab.json"
        self.lock = threading.Lock()
        self.busy = threading.Lock()  # uma troca de modo por vez
        self.machine = machine or Machine()
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        self.auto = saved.get("auto", True) is True
        self.games = [g for g in saved.get("games", GAMES) if isinstance(g, str) and re.fullmatch(r"[\w .()-]{1,40}\.exe", g, re.I)] or list(GAMES)
        # O modo jogo não sobrevive a um reinício: ao subir, o home lab volta (a tarefa sobe no login).
        self.mode, self.reason, self.changed, self.step = "lab", None, clock(), None
        self.game_gone, self.games_open, self.host = None, [], None
        self.containers, self.running, self.stats, self.checked = {}, None, {}, 0
        self.history, self.history_at = deque(maxlen=HISTORY_POINTS), 0
        self.dropped_at = 0
        self.stop_event = threading.Event()
        self.thread = None

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"auto": self.auto, "games": self.games}), encoding="utf-8")
        temporary.replace(self.path)

    # ---- WSL ----
    def distro_running(self):
        if NATIVE:
            return self.run([*DOCKER, "info", "--format", "{{.ServerVersion}}"], timeout=20)[0] == 0
        code, out = self.run([WSL, "-l", "--running", "-q"], timeout=20)
        return code == 0 and DISTRO in [line.strip() for line in out.splitlines()]

    def compose(self, *args, timeout=180):
        if NATIVE:  # o cwd faz valer o COMPOSE_FILE do .env da stack, como o --cd do wsl
            return self.run([*DOCKER, "compose", *args], timeout=timeout, cwd=STACK)
        return self.run([WSL, "-d", DISTRO, "-u", "filippe", "--cd", STACK, "--", "docker", "compose", *args], timeout=timeout)

    def read_containers(self):
        code, out = self.run([*DOCKER, "ps", "-a", "--format", "{{json .}}"], timeout=30)
        if code != 0:
            return None
        found = {}
        for line in out.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            found[item.get("Names", "")] = {"state": item.get("State"), "status": item.get("Status")}
        return found

    def restore_dns(self, containers=None):
        """Religa somente o AdGuard existente e parado; nunca cria ou reinicia."""
        if containers is None:
            containers = self.read_containers()
        if containers is None:
            LOG.warning("Não foi possível consultar contêineres para restaurar DNS")
            return
        state = (containers or {}).get("casalocal-adguard", {}).get("state")
        if state in {"exited", "created"}:
            code, _ = self.run([*DOCKER, "start", "casalocal-adguard"], timeout=60)
            if code != 0:
                LOG.warning("Não foi possível iniciar o contêiner DNS existente")

    def start_lab_services(self):
        code, out = self.compose("config", "--services", timeout=60)
        if code != 0 or not out.strip() or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", s) for s in out.splitlines()):
            LOG.warning("Não foi possível enumerar os serviços do home lab; inicialização ignorada")
            return False
        services = sorted(set(out.split()) - {"adguard", "casalocal-adguard"})
        if not services:
            return True
        if self.compose("up", "-d", "--no-deps", *services, timeout=300)[0] != 0:
            time.sleep(10)
            if self.compose("up", "-d", "--no-deps", *services, timeout=300)[0] != 0:
                LOG.warning("Não foi possível iniciar os serviços do home lab")
                return False
        return True

    def runners(self, action):
        if NATIVE and os.path.isdir(RUNNERS):
            if action == ["up", "-d"]:
                code, out = self.run([*DOCKER, "compose", "config", "--services"], timeout=60, cwd=RUNNERS)
                if code != 0 or not out.strip() or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", s) for s in out.splitlines()):
                    LOG.warning("Não foi possível enumerar os runners; inicialização ignorada")
                    return
                services = sorted(set(out.split()) - {"adguard", "casalocal-adguard"})
                if not services:
                    return
                action = [*action, "--no-deps", *services]
            self.run([*DOCKER, "compose", *action], timeout=120, cwd=RUNNERS)

    def reclaim(self):
        """Esvazia o cache do Linux para o Windows retomar a memória da VM; no Linux nativo não há o que devolver."""
        if not NATIVE:
            self.run([WSL, "-d", DISTRO, "-u", "root", "--", "sh", "-c", RECLAIM], timeout=60)

    # ---- modos ----
    def set_mode(self, body):
        if not self.enabled:
            raise AppError("O home lab só roda no PC de casa.", 409, "preview_mode")
        if not isinstance(body, dict) or not set(body) <= {"mode", "auto", "restart"} or not body:
            raise AppError("Pedido inválido.")
        if "restart" in body:
            if body["restart"] not in {s["id"] for s in SERVICES} | (KEEP_IN_GAME - {"adguard", "casalocal-adguard"}):
                raise AppError("Serviço desconhecido.")
            if MEDIA_HOST and body["restart"] in MEDIA_PROBES:
                raise AppError("Esse serviço roda no PC de casa; reinicie por lá.", 409, "media_pc")
            if self.mode == "jogo" and body["restart"] not in KEEP_IN_GAME:
                raise AppError("No modo jogo esse serviço fica parado.", 409, "game_mode")
            threading.Thread(target=self.compose, args=("restart", body["restart"]), kwargs={"timeout": 120}, daemon=True).start()
        if "auto" in body:
            if type(body["auto"]) is not bool:
                raise AppError("Pedido inválido.")
            with self.lock:
                self.auto = body["auto"]
                self._save()
        if "mode" in body:
            if body["mode"] not in {"lab", "jogo"}:
                raise AppError("Modo inválido.")
            if self.busy.locked():
                raise AppError("Já estou trocando de modo; espere um instante.", 409, "busy")
            threading.Thread(target=self._switch, args=(body["mode"], "manual"), daemon=True).start()
            time.sleep(0.2)
        return self.status()

    def _switch(self, mode, reason):
        with self.busy:
            if mode == self.mode and self.step is None:
                with self.lock:
                    self.reason = reason
                return
            try:
                if mode == "jogo":
                    with self.lock:
                        self.step = "Parando o home lab…"
                    if self.distro_running():
                        code, out = self.compose("config", "--services", timeout=60)
                        heavy = sorted({line.strip() for line in out.splitlines() if line.strip()} - KEEP_IN_GAME) if code == 0 else []
                        if heavy:
                            self.compose("stop", *heavy, timeout=240)
                        self.runners(["stop"])
                        # O Linux guarda a memória liberada como cache; esvaziar devolve ao Windows já.
                        self.reclaim()
                else:
                    with self.lock:
                        self.step = "Ligando o home lab…"
                    if not NATIVE:  # no Linux o Docker é serviço do sistema, já ligado
                        self.run(["schtasks", "/run", "/tn", TASK], timeout=20)
                    for _ in range(30):
                        if self.distro_running():
                            break
                        time.sleep(2)
                    self.restore_dns()
                    self.start_lab_services()
                    self.runners(["up", "-d"])
            finally:
                with self.lock:
                    self.mode, self.reason, self.changed, self.step = mode, reason, self.clock(), None
                    self.game_gone = None
                    self.checked = 0  # relê os containers já

    def running_games(self):
        if NATIVE:
            # Nomes dos processos (comm, até 15 caracteres); jogo pelo Proton aparece como "cs2.exe", nativo como "cs2".
            names = set()
            for comm in Path("/proc").glob("[0-9]*/comm"):
                try:
                    names.add(comm.read_text().strip().lower())
                except OSError:
                    pass
            return [g for g in self.games if g.lower()[:15] in names or g.lower()[:-4][:15] in names]
        code, out = self.run(["tasklist", "/fo", "csv", "/nh"], timeout=15)
        if code != 0:
            return []
        names = {row[0].lower() for row in csv.reader(io.StringIO(out)) if row}
        return [g for g in self.games if g.lower() in names]

    def tick(self):
        """Uma volta do vigia: jogo automático, containers e números do PC."""
        games = self.running_games() if self.auto else []
        if games and self.mode == "lab" and not self.busy.locked():
            self._switch("jogo", f"auto:{games[0]}")
        elif self.mode == "jogo" and (self.reason or "").startswith("auto:") and not games and not self.busy.locked():
            self.game_gone = self.game_gone or self.clock()
            if self.clock() - self.game_gone >= AUTO_EXIT_SECONDS:
                self._switch("lab", "auto")
        elif games:
            self.game_gone = None
        running = self.distro_running()
        containers = self.read_containers() if running else {}
        if MEDIA_HOST:
            # O PC de casa responde pela mídia; o Docker deste servidor não tem esses containers.
            containers = {**(containers or {}), **probe_media(MEDIA_HOST)}
        if running and self.mode == "lab" and not self.busy.locked():
            self.restore_dns(containers)
        stats = {"cpu": self.machine.cpu(), "gpu": self.machine.gpu(), "disks": self.machine.disks(), "wslGb": self.machine.wsl_memory()}
        try:
            from .health import machine
            stats.update(machine())
        except Exception:
            pass
        with self.lock:
            self.running, self.containers, self.stats, self.checked = running, containers or {}, stats, self.clock()
        # No boot o Docker religa os containers sozinho (restart policy), às vezes depois de o modo
        # jogo já ter parado tudo: no modo jogo, qualquer serviço pesado que aparecer ligado é parado de novo.
        if self.mode == "jogo" and not self.busy.locked():
            awake = sorted(name for name, info in (containers or {}).items()
                           if info.get("state") == "running" and name not in KEEP_IN_GAME and not (MEDIA_HOST and name in MEDIA_PROBES))
            if awake:
                # São nomes de container (docker ps), não de serviço do compose.
                self.run([*DOCKER, "stop", *awake], timeout=240)
                self.reclaim()
        if running and self.clock() - self.dropped_at >= DROP_CACHE_EVERY:
            self.dropped_at = self.clock()
            self.reclaim()
        with self.lock:
            self.games_open = games
            if self.clock() - self.history_at >= HISTORY_EVERY:
                self.history_at = self.clock()
                gpu = stats.get("gpu") or {}
                self.history.append([int(self.clock()), stats.get("cpu"), (stats.get("memory") or {}).get("used"), gpu.get("temp"), stats.get("wslGb")])

    @staticmethod
    def backups():
        """Último backup noturno do home lab (o arquivo mais novo da pasta de backups no HD).

        No Linux nativo (debian) o backup de verdade é o timer systemd BACKUP_UNIT (restic para fora de casa): vale o
        último disparo dele e se o serviço terminou bem. Sem esse timer, cai na pasta de arquivos, como no PC.
        """
        if NATIVE and BACKUP_UNIT:
            unit = systemd_backup(BACKUP_UNIT)
            if unit is not None:
                return unit
        try:
            files = sorted(BACKUP_DIR.glob("homelab-*.tar.gz"))
        except OSError:
            files = []
        if not files:
            return {"last": None, "count": 0, "sizeMb": None}
        latest = files[-1].stat()
        return {"last": int(latest.st_mtime), "count": len(files), "sizeMb": round(latest.st_size / 2**20)}

    def status(self):
        backups = self.backups()
        with self.lock:
            services = []
            for service in SERVICES:
                if MEDIA_HOST and service["id"] in MEDIA_HIDDEN:
                    continue
                state = self.containers.get(service["id"], {})
                kind, target = service["link"] or (None, None)
                link = {"kind": kind, "target": target} if kind else None
                if link and MEDIA_HOST and service["id"] in MEDIA_PROBES:
                    link["host"] = MEDIA_HOST  # a página abre no PC de casa, não neste servidor
                services.append({"id": service["id"], "name": service["name"], "purpose": service["purpose"], "link": link,
                                 "keep": service["id"] in KEEP_IN_GAME, "state": state.get("state") or ("stopped" if self.running is not None else "unknown"),
                                 "status": state.get("status")})
            return {"enabled": self.enabled, "mode": self.mode, "reason": self.reason, "since": int(self.changed), "step": self.step,
                    "auto": self.auto, "games": list(self.games), "gamesOpen": list(self.games_open), "host": self.host,
                    "wsl": self.running, "native": NATIVE, "services": services, "stats": deepcopy(self.stats), "checked": int(self.checked), "backups": backups,
                    "history": [list(point) for point in self.history]}

    def tailnet_host(self):
        """Nome do PC no Tailscale (links HTTPS do openGym e do Jellyfin funcionam de qualquer aparelho)."""
        code, out = self.run([TAILSCALE, "status", "--json"], timeout=20)
        try:
            # No boot o Tailscale ainda pode estar subindo e devolver o nome vazio.
            return json.loads(out)["Self"]["DNSName"].rstrip(".") or None if code == 0 else None
        except (ValueError, KeyError, TypeError, AttributeError):
            return None

    def start(self):
        if not self.enabled or self.thread is not None:
            return
        self.host = self.tailnet_host()

        def loop():
            self.machine.cpu()  # primeira leitura de referência
            self.restore_dns()
            # Ao subir (login), garante a stack ligada: containers parados à mão não voltam sozinhos.
            if not self.running_games():
                self.start_lab_services()
            while not self.stop_event.is_set():
                try:
                    # Relê a cada volta: o nome .ts.net pode mudar (máquina renomeada, login novo).
                    self.host = self.tailnet_host() or self.host
                    self.tick()
                except Exception:
                    pass
                self.stop_event.wait(POLL_SECONDS)

        self.thread = threading.Thread(target=loop, daemon=True, name="casa-homelab")
        self.thread.start()

    def close(self):
        self.stop_event.set()
