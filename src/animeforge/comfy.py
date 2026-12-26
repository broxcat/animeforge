"""Client de l'API de ComfyUI : contrôle d'un workflow, exécution, déchargement.

Tout calcul passe par `Comfy.run`, donc par la protection thermique (thermal.py), qui peut tuer le service.
"""

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from animeforge import thermal, vram
from animeforge.engines.base import Cancelled, GpuLost, Outage
from animeforge.vram import read_vram

log = logging.getLogger("animeforge.comfy")
SERVICE = "comfyui"
CLIENT = "animeforge-"  # début du nom sous lequel nous envoyons nos calculs
LEFTOVER = 1_000_000_000  # VRAM gardée par ComfyUI au-delà de laquelle un modèle est encore chargé
SPILL_SECONDS = 5  # débordement en RAM toléré : ROCm déplace parfois un bloc un instant
_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ComfyError(RuntimeError):
    pass


class ComfyDown(ComfyError, Outage):
    """ComfyUI ne répond pas : la panne toucherait toutes les demandes."""


class ComfyBusy(ComfyDown):
    """ComfyUI tourne mais tarde à répondre, ce qui arrive pendant qu'il lit un gros modèle."""


def service_pid() -> int:
    """Processus principal du service ComfyUI, d'après systemd ; 0 s'il est arrêté."""
    try:
        return int(subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", SERVICE],
                                  capture_output=True, text=True, timeout=10).stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ComfyDown(f"état du service ComfyUI illisible : {error}") from error


def is_service(pid: int, port: int, proc: Path = Path("/proc")) -> bool:
    """Ce processus est-il bien ComfyUI : le groupe du service, notre utilisateur, et le port que nous appelons ?"""
    try:
        folder = proc / str(pid)
        groups = [line.rpartition(":")[2] for line in (folder / "cgroup").read_text().splitlines()]
        command = (folder / "cmdline").read_bytes().split(b"\0")
        return (folder.stat().st_uid == os.getuid() and f"/system.slice/{SERVICE}.service" in groups
                and [b"--port", str(port).encode()] in [command[i:i + 2] for i in range(len(command))])
    except OSError:  # processus terminé
        return False


def service_processes(groups: Path = Path("/sys/fs/cgroup")) -> list[int]:
    """Processus du service en ce moment. Lecture directe, plus rapide et plus sûre que systemctl pendant une coupure."""
    try:
        return [int(pid) for pid in (groups / f"system.slice/{SERVICE}.service/cgroup.procs").read_text().split()]
    except (OSError, ValueError):  # service arrêté
        return []


class SpillWatch:
    """Débordement de ComfyUI en RAM, une fois par seconde : le pilote ne le signale pas, tout devient très lent."""

    def __init__(self):
        self.due, self.since = 0.0, None

    def check(self) -> vram.VramShortage | None:
        now = time.monotonic()
        if now < self.due:
            return None
        self.due = now + 1
        lost = sum(vram.spilled(pid) for pid in service_processes())
        if lost <= vram.SPILL_TOLERANCE:
            self.since = None
            return None
        self.since = self.since or now
        return vram.spill_shortage(lost, "ComfyUI") if now - self.since >= SPILL_SECONDS else None


class Comfy:
    def __init__(self, url: str = "http://127.0.0.1:8188", timeout: float = 1800, restart_timeout: float = 180):
        self.url, self.timeout, self.restart_timeout = url, timeout, restart_timeout
        self._inside = False  # une unité protégée est en cours

    def call(self, path: str, body: dict | bytes | None = None, kind: str = "application/json") -> bytes:
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(f"{self.url}/api/{path}", data, {"Content-Type": kind})
        try:
            with _http.open(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise ComfyError(f"ComfyUI refuse {path} ({error.code}) : "
                             f"{error.read().decode(errors='replace')[:800]}") from error
        except TimeoutError as error:
            raise ComfyBusy("ComfyUI n'a pas répondu en 60 s : systemctl status comfyui") from error
        except OSError as error:
            raise ComfyDown(f"ComfyUI ne répond pas ({error}) : systemctl status comfyui") from error

    def json(self, path: str, body: dict | None = None):
        return json.loads(self.call(path, body))

    def upload(self, name: str, png: bytes) -> str:
        """Dépose une image dans le dossier temporaire de ComfyUI et rend le nom à donner à LoadImage."""
        mark = uuid.uuid4().hex
        fields = "".join(f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
                         for key, value in (("type", "temp"), ("overwrite", "true")))
        head = (f'{fields}--{mark}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                "Content-Type: image/png\r\n\r\n")
        body = head.encode() + png + f"\r\n--{mark}--\r\n".encode()
        reply = json.loads(self.call("upload/image", body, f"multipart/form-data; boundary={mark}"))
        return f"{reply['name']} [{reply['type']}]"

    def check(self, workflow: dict):
        """Compare chaque nœud à ce que ComfyUI déclare : nom, entrées, valeurs permises, fichiers de modèles."""
        problems = []
        for name, node in workflow.items():
            kind = node["class_type"]
            info = self.json(f"object_info/{kind}").get(kind)
            if info is None:
                problems.append(f"{name} : nœud {kind} inconnu")
                continue
            required = info["input"].get("required", {})
            known = {**required, **info["input"].get("optional", {})}
            problems += [f"{name} : entrée {key} absente" for key in required if key not in node["inputs"]]
            for key, value in node["inputs"].items():
                if key not in known:
                    problems.append(f"{name} : entrée {key} inconnue de {kind}")
                elif not isinstance(value, list) and not (known[key][1:] or [{}])[0].get("image_upload"):
                    spec = known[key]
                    options = spec[0] if isinstance(spec[0], list) else (spec[1:] or [{}])[0].get("options")
                    if options is not None and value not in options:
                        problems.append(f"{name} : {key} = {value} n'est pas proposé par ComfyUI")
        if problems:
            raise ComfyError("workflow refusé :\n" + "\n".join(problems))

    def unit(self, work, cancelled=None, paused=None):
        """Protège une unité de calcul : toute une image ou toute une vidéo, dépôt et lecture des fichiers compris.

        Si ComfyUI est coupé parce que la carte est trop chaude, il perd ses fichiers temporaires et ses résultats
        intermédiaires : `work` est refait en entier.
        """
        if self._inside:
            return work()
        self._inside = True
        try:
            return thermal.guard().unit(work, self._aim, self._wait_restarted, cancelled, paused)
        finally:
            self._inside = False

    def _aim(self):
        """Prépare la coupure avant de calculer : sans processus vérifié à tuer, aucun calcul ne commence."""
        pid, port = service_pid(), urllib.parse.urlsplit(self.url).port
        if not pid:
            raise ComfyDown("ComfyUI est arrêté : systemctl status comfyui")
        if not is_service(pid, port):
            raise ComfyError(f"le processus {pid} n'est pas le ComfyUI du port {port} : calcul refusé, "
                             "la protection thermique ne pourrait pas le couper")

        def current() -> int | None:
            """Le service peut avoir redémarré depuis : c'est son processus actuel qu'il faut couper."""
            return next((found for found in (pid, *service_processes()) if is_service(found, port)), None)
        return current

    def _wait_restarted(self, cancelled=None):
        """Après une coupure, systemd relance le service : attendre qu'il réponde."""
        end = time.monotonic() + self.restart_timeout
        while True:
            try:
                return self.json("system_stats")
            except ComfyDown:
                if time.monotonic() > end:
                    raise
            if cancelled and cancelled():
                raise Cancelled("demande annulée")
            time.sleep(0.5)

    def run(self, workflow: dict, progress=None, cancelled=None, targets: list[str] | None = None) -> dict:
        """Exécute un workflow et rend son historique. `progress` reçoit les pas de calcul faits et prévus.

        `targets` limite le calcul à certains nœuds de sortie ; ComfyUI garde le reste pour l'appel suivant.
        """
        return self.unit(lambda: self._run(workflow, progress, cancelled, targets), cancelled)

    def _run(self, workflow: dict, progress, cancelled, targets) -> dict:
        body = {"prompt": workflow} | ({"partial_execution_targets": targets} if targets else {})
        client = CLIENT + uuid.uuid4().hex
        with ExitStack() as opened:
            socket = self._listen(client, opened) if progress else None
            thermal.guard().check()  # après une coupure, rien ne part vers un ComfyUI relancé
            ident = self.json("prompt", {**body, "client_id": client})["prompt_id"]
            limit = time.monotonic() + self.timeout
            stopping = None  # heure limite et erreur à lever, une fois l'arrêt demandé
            watch = SpillWatch()
            while time.monotonic() < limit:
                thermal.guard().check()
                try:
                    entry = self.json(f"history/{ident}").get(ident)
                except ComfyBusy:
                    entry = None
                if stopping and (entry or time.monotonic() > stopping[0]):
                    raise stopping[1]
                if entry:
                    return self._finished(entry)
                if not stopping:
                    error = Cancelled("demande annulée") if cancelled and cancelled() else watch.check()
                    if error:
                        self.call(f"jobs/{ident}/cancel", {})
                        stopping = time.monotonic() + 30, error
                if socket:
                    socket = self._follow(socket, ident, progress)
                else:
                    time.sleep(0.2)
            self.call("interrupt", {"prompt_id": ident})
            raise ComfyError(f"ComfyUI n'a pas fini en {self.timeout:g} s")

    @staticmethod
    def _finished(entry: dict) -> dict:
        if entry["status"]["status_str"] == "success":
            return entry
        errors = [data for kind, data in entry["status"]["messages"] if kind == "execution_error"]
        detail = f"{errors[0]['node_type']} : {errors[0]['exception_message']}" if errors else entry["status"]
        kind, text = errors[0].get("exception_type", "") if errors else "", str(detail)
        if "OutOfMemory" in kind or "out of memory" in text.lower():
            found = vram.usage()
            if found.external > vram.FOREIGN:
                raise vram.VramShortage(f"ComfyUI a manqué de VRAM. {found.blame()} Détail : {text}", external=True)
        elif "AcceleratorError" in kind or "HIP error" in text or "CUDA error" in text:
            raise GpuLost(f"ComfyUI ne peut plus calculer sur la carte graphique : {text}")
        raise ComfyError(f"échec dans ComfyUI, {detail}")

    def _listen(self, client: str, opened: ExitStack):
        """La progression est un confort : sans WebSocket, le calcul se fait quand même."""
        try:
            return opened.enter_context(connect(
                f"ws{self.url.removeprefix('http')}/ws?clientId={client}", proxy=None,
                open_timeout=5, close_timeout=1, max_size=None, ping_interval=None))
        except (OSError, WebSocketException):
            return None

    @staticmethod
    def _follow(socket, ident: str, progress):
        """Lit les messages pendant 0,2 s. Rend None si la connexion est perdue."""
        end = time.monotonic() + 0.2
        try:
            while (left := end - time.monotonic()) > 0:
                message = socket.recv(timeout=left)
                if isinstance(message, str):
                    event = json.loads(message)
                    data = event.get("data") or {}
                    if event.get("type") == "progress" and data.get("prompt_id") == ident:
                        progress(data["value"], data["max"])
        except TimeoutError:
            pass
        except (OSError, WebSocketException):
            return None
        return socket

    def files(self, entry: dict, node: str, kind: str = "images"):
        found = entry["outputs"].get(node, {}).get(kind)
        if not found:
            raise ComfyError(f"aucun fichier rendu par le nœud {node}")
        for item in found:
            fields = {key: item[key] for key in ("filename", "subfolder", "type")}
            yield self.call("view?" + urllib.parse.urlencode(fields))

    def file(self, entry: dict, node: str, kind: str = "images") -> bytes:
        return next(self.files(entry, node, kind))

    def free(self, limit: int = 1_000_000_000, timeout: float = 60, cache: bool = True):
        """Décharge les modèles et attend que la VRAM soit vraiment rendue. `cache` : oublie aussi les résultats."""
        if self._inside:
            thermal.guard().check()
        elif thermal.guard().cut:
            self._wait_restarted()  # tué puis relancé : il ne garde rien, mais met quelques secondes à répondre
        self.call("free", {"unload_models": True, "free_memory": cache})
        end = time.monotonic() + timeout
        while (held := self.held()) > limit:
            if time.monotonic() > end:
                raise ComfyError(f"ComfyUI garde {held / 1e9:.1f} Go de VRAM après le déchargement")
            time.sleep(0.2)
        # Le pilote rend la mémoire jusqu'à une demi-seconde après PyTorch : attendre qu'elle ne baisse plus.
        before, used = None, read_vram().used
        while (before is None or used < before) and time.monotonic() < end:
            time.sleep(0.6)
            before, used = used, read_vram().used

    def reclaim(self, timeout: float = 180):
        """Avant de charger : reprend la carte à un AnimeForge arrêté net. À appeler avec le verrou du GPU.

        ComfyUI finit sinon le calcul que le mort lui avait confié, et garde son modèle.
        """
        if self._orphans():
            self.unit(lambda: self._stop_orphans(timeout))
        if self.held() > LEFTOVER:
            self.free()

    def _orphans(self) -> list[str]:
        waiting = self.json("queue")
        return [item[1] for kind in ("queue_running", "queue_pending") for item in waiting.get(kind, [])
                if str(item[3].get("client_id", "")).startswith(CLIENT)]

    def _stop_orphans(self, timeout: float):
        """ComfyUI ne s'arrête qu'entre deux étapes : jusqu'à 31 s pour une vidéo."""
        log.warning("calcul laissé par un AnimeForge arrêté net : température surveillée, arrêt demandé")
        end = time.monotonic() + timeout
        while found := self._orphans():
            thermal.guard().check()
            if time.monotonic() > end:
                raise ComfyError(f"ComfyUI n'a pas arrêté un ancien calcul en {timeout:g} s")
            for ident in found:
                self.call(f"jobs/{ident}/cancel", {})
            time.sleep(0.5)
        log.warning("calcul abandonné arrêté")

    def held(self) -> int:
        """VRAM réservée par PyTorch dans ComfyUI, en octets."""
        return self.json("system_stats")["devices"][0]["torch_vram_total"]
