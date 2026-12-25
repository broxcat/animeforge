"""Client de l'API de ComfyUI : contrôle d'un workflow, exécution, déchargement."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import ExitStack

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from animeforge.engines.base import Cancelled
from animeforge.vram import read_vram

_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ComfyError(RuntimeError):
    pass


class ComfyDown(ComfyError):
    """ComfyUI ne répond pas : la panne toucherait toutes les demandes."""


class Comfy:
    def __init__(self, url: str = "http://127.0.0.1:8188", timeout: float = 1800):
        self.url, self.timeout = url, timeout

    def call(self, path: str, body: dict | None = None) -> bytes:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{self.url}/api/{path}", data, {"Content-Type": "application/json"})
        try:
            with _http.open(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise ComfyError(f"ComfyUI refuse {path} ({error.code}) : "
                             f"{error.read().decode(errors='replace')[:800]}") from error
        except OSError as error:
            raise ComfyDown(f"ComfyUI ne répond pas ({error}) : systemctl status comfyui") from error

    def json(self, path: str, body: dict | None = None):
        return json.loads(self.call(path, body))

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
                elif not isinstance(value, list):
                    spec = known[key]
                    options = spec[0] if isinstance(spec[0], list) else (spec[1:] or [{}])[0].get("options")
                    if options is not None and value not in options:
                        problems.append(f"{name} : {key} = {value} n'est pas proposé par ComfyUI")
        if problems:
            raise ComfyError("workflow refusé :\n" + "\n".join(problems))

    def run(self, workflow: dict, progress=None, cancelled=None) -> dict:
        """Exécute un workflow et rend son historique. `progress` reçoit les pas de calcul faits et prévus."""
        client = uuid.uuid4().hex
        with ExitStack() as opened:
            socket = self._listen(client, opened) if progress else None
            ident = self.json("prompt", {"prompt": workflow, "client_id": client})["prompt_id"]
            limit = time.monotonic() + self.timeout
            stopping = None
            while time.monotonic() < limit:
                entry = self.json(f"history/{ident}").get(ident)
                if stopping and (entry or time.monotonic() > stopping):
                    raise Cancelled("demande annulée")
                if entry:
                    return self._finished(entry)
                if not stopping and cancelled and cancelled():
                    self.call(f"jobs/{ident}/cancel", {})
                    stopping = time.monotonic() + 30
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
        raise ComfyError(f"échec dans ComfyUI, {detail}")

    def _listen(self, client: str, opened: ExitStack):
        """La progression est un confort : sans WebSocket, le calcul se fait quand même."""
        try:
            return opened.enter_context(connect(
                f"ws{self.url.removeprefix('http')}/ws?clientId={client}", proxy=None,
                open_timeout=5, close_timeout=1, max_size=None))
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

    def file(self, entry: dict, node: str, kind: str = "images") -> bytes:
        found = entry["outputs"].get(node, {}).get(kind)
        if not found:
            raise ComfyError(f"aucun fichier rendu par le nœud {node}")
        fields = {key: found[0][key] for key in ("filename", "subfolder", "type")}
        return self.call("view?" + urllib.parse.urlencode(fields))

    def free(self, limit: int = 1_000_000_000, timeout: float = 60):
        """Décharge les modèles, vide le cache, et attend que la VRAM soit vraiment rendue."""
        self.call("free", {"unload_models": True, "free_memory": True})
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

    def held(self) -> int:
        """VRAM réservée par PyTorch dans ComfyUI, en octets."""
        return self.json("system_stats")["devices"][0]["torch_vram_total"]
