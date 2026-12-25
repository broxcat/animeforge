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


class ComfyBusy(ComfyDown):
    """ComfyUI tourne mais tarde à répondre, ce qui arrive pendant qu'il lit un gros modèle."""


class Comfy:
    def __init__(self, url: str = "http://127.0.0.1:8188", timeout: float = 1800):
        self.url, self.timeout = url, timeout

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

    def run(self, workflow: dict, progress=None, cancelled=None, targets: list[str] | None = None) -> dict:
        """Exécute un workflow et rend son historique. `progress` reçoit les pas de calcul faits et prévus.

        `targets` limite le calcul à certains nœuds de sortie ; ComfyUI garde le reste pour l'appel suivant.
        """
        body = {"prompt": workflow} | ({"partial_execution_targets": targets} if targets else {})
        client = uuid.uuid4().hex
        with ExitStack() as opened:
            socket = self._listen(client, opened) if progress else None
            ident = self.json("prompt", {**body, "client_id": client})["prompt_id"]
            limit = time.monotonic() + self.timeout
            stopping = None
            while time.monotonic() < limit:
                try:
                    entry = self.json(f"history/{ident}").get(ident)
                except ComfyBusy:
                    entry = None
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

    def held(self) -> int:
        """VRAM réservée par PyTorch dans ComfyUI, en octets."""
        return self.json("system_stats")["devices"][0]["torch_vram_total"]
