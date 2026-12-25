"""llama-server à la demande : démarré pour une étape, puis arrêté pour rendre la VRAM."""

import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from animeforge import vram

HOST = "127.0.0.1"
# Sans passer par un éventuel proxy du système.
_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LlamaError(RuntimeError):
    pass


class LlamaServer:
    """À utiliser avec `with`, ou `start` et `stop`. N'arrête que le processus qu'il a lancé.

    `needed` est la VRAM nécessaire en octets, contexte compris. `start` est à appeler depuis un fil
    qui dure autant que le serveur : le noyau arrête llama-server à la fin de ce fil.
    """

    def __init__(self, binary: Path, model: Path, needed: int, log: Path, port: int = 8190,
                 args=(), start_timeout: float = 300, stop_timeout: float = 20):
        self.binary, self.model, self.needed, self.log = binary, model, needed, log
        self.port, self.args = port, args
        self.start_timeout, self.stop_timeout = start_timeout, stop_timeout
        self.process: subprocess.Popen | None = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, kind, error, trace):
        self.stop()

    def start(self):
        if self.process:
            raise LlamaError("llama-server est déjà démarré")
        for path in (self.binary, self.model):
            if not path.is_file():
                raise LlamaError(f"fichier absent : {path}")
        self._check_port()
        vram.require_vram(self.needed, self.model.name)
        # setpriv : le noyau tue llama-server si AnimeForge est tué, sinon la VRAM resterait prise.
        # --fit off et -ngl all : échouer plutôt que de placer des couches en RAM.
        command = ["setpriv", "--pdeathsig", "KILL", self.binary, "--model", self.model,
                   "--host", HOST, "--port", self.port, "--n-gpu-layers", "all", "--fit", "off",
                   "--device", "Vulkan0", "--offline", *self.args]
        self.log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.log, "wb") as log:
                self.process = subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL,
                                                stdout=log, stderr=log, start_new_session=True)
            self._wait_ready()
            vram.check_spill(self.process.pid, self.model.name)
        except BaseException:  # Ctrl-C compris
            self.stop()
            raise

    def stop(self):
        process = self.process
        if process is None:
            return
        process.terminate()
        try:
            process.wait(self.stop_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        self.process = None

    def request(self, path: str, body: dict, timeout: float = 600) -> dict:
        """Envoie une demande JSON, après avoir vérifié que le modèle est toujours en VRAM."""
        if self.process is None:
            raise LlamaError("llama-server n'est pas démarré")
        if self.process.poll() is not None:
            raise self._stopped()
        vram.check_spill(self.process.pid, self.model.name)
        request = urllib.request.Request(f"http://{HOST}:{self.port}{path}", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        try:
            with _http.open(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise LlamaError(f"llama-server refuse la demande ({error.code}) : "
                             f"{error.read().decode(errors='replace')[:500]}") from error
        except (OSError, ValueError) as error:
            try:
                self.process.wait(1)  # une connexion coupée précède de peu la fin du processus
            except subprocess.TimeoutExpired:
                raise LlamaError(f"llama-server ne répond plus : {error}") from error
            raise self._stopped() from error

    def _check_port(self):
        """Un autre programme sur ce port répondrait à la place de llama-server."""
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, self.port))
            except OSError as error:
                raise LlamaError(f"port {self.port} indisponible : {error}") from error

    def _wait_ready(self):
        limit = time.monotonic() + self.start_timeout
        while time.monotonic() < limit:
            if self.process.poll() is not None:
                raise self._stopped()
            try:
                with _http.open(f"http://{HOST}:{self.port}/health", timeout=2):
                    return
            except OSError:  # pas encore à l'écoute, ou 503 pendant le chargement
                time.sleep(0.1)
        raise LlamaError(f"llama-server n'est pas prêt après {self.start_timeout:g} s, journal : {self.log}")

    def _stopped(self) -> LlamaError:
        tail = "\n".join(self.log.read_text(errors="replace").splitlines()[-8:])
        return LlamaError(f"llama-server s'est arrêté (code {self.process.returncode}), "
                          f"{vram.gb(vram.read_vram().free)} de VRAM libres. Journal {self.log} :\n{tail}")
