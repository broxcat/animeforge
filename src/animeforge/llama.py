"""llama-server à la demande : démarré pour une étape, puis arrêté pour rendre la VRAM.

Chargement et requêtes passent par la protection thermique (thermal.py), qui peut tuer le serveur.
"""

import http.client
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from animeforge import thermal, vram
from animeforge.engines.base import Cancelled, GpuLost, Outage

HOST = "127.0.0.1"
# Sans passer par un éventuel proxy du système.
_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LlamaError(RuntimeError):
    pass


class LlamaDown(LlamaError, Outage):
    """llama-server ne démarre pas : aucune demande ne passerait."""


class LlamaServer:
    """À utiliser avec `with`, ou `start` et `stop`. N'arrête que le processus qu'il a lancé.

    `needed` est la VRAM nécessaire en octets, contexte compris. `start` et `request` sont à appeler depuis un fil
    qui dure autant que le serveur : le noyau arrête llama-server à la fin du fil qui l'a lancé, et `request` le
    relance si la carte trop chaude a obligé à le couper.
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

    def start(self, cancelled=None, paused=None):
        if self.process:
            raise LlamaError("llama-server est déjà démarré")
        self._unit(lambda: self._launch(cancelled), cancelled, paused)

    def _unit(self, work, cancelled, paused):
        return thermal.guard().unit(work, lambda: self._pid, lambda cancelled: self.stop(), cancelled, paused)

    def _pid(self) -> int | None:
        process = self.process
        return process.pid if process and process.poll() is None else None

    def _launch(self, cancelled):
        for path in (self.binary, self.model):
            if not path.is_file():
                raise LlamaDown(f"fichier absent : {path}")
        self._check_port()
        vram.require_vram(self.needed, self.model.name)
        # setpriv : le noyau tue llama-server si AnimeForge est tué, sinon la VRAM resterait prise.
        # --fit off et -ngl all : échouer plutôt que de placer des couches en RAM.
        command = ["setpriv", "--pdeathsig", "KILL", self.binary, "--model", self.model,
                   "--host", HOST, "--port", self.port, "--n-gpu-layers", "all", "--fit", "off",
                   "--device", "Vulkan0", "--offline", *self.args]
        thermal.guard().check()  # coupure décidée entre-temps : ne pas lancer
        self.log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.log, "wb") as log:
                self.process = subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL,
                                                stdout=log, stderr=log, start_new_session=True,
                                                env={**os.environ, vram.MARK: "llama-server"})
            self._wait_ready(cancelled)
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

    def request(self, path: str, body: dict, timeout: float = 600, cancelled=None, paused=None) -> dict:
        """Envoie une demande JSON, après avoir vérifié que le modèle est toujours en VRAM.

        `timeout` ne compte pas les pauses de la carte. `cancelled` arrête aussi une génération en cours.
        """
        if self.process is None:
            raise LlamaError("llama-server n'est pas démarré")

        def work():
            if self.process is None:  # coupé puis refroidi
                self._launch(cancelled)
            if self.process.poll() is not None:
                raise self._stopped()
            vram.check_spill(self.process.pid, self.model.name)
            return self._exchange(path, body, timeout, cancelled)
        return self._unit(work, cancelled, paused)

    def _exchange(self, path: str, body: dict, timeout: float, cancelled) -> dict:
        """La réponse est attendue dans un autre fil : celui-ci surveille l'annulation et le relevé de température."""
        thermal.guard().check()
        connection, box = http.client.HTTPConnection(HOST, self.port, timeout=timeout), {}

        def talk():
            try:
                connection.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
                response = connection.getresponse()
                box["status"], box["data"] = response.status, response.read()
            except Exception as error:
                box["error"] = error

        thread = threading.Thread(target=talk, daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                thread.join(0.2)
                thermal.guard().check()
                if cancelled and cancelled():
                    raise Cancelled("demande annulée")
        finally:
            if thread.is_alive() and connection.sock:
                try:
                    connection.sock.shutdown(socket.SHUT_RDWR)  # llama-server arrête alors de générer
                except OSError:
                    pass
            thread.join(5)
            connection.close()
        try:
            if "error" in box:
                raise box["error"]
            if box["status"] >= 400:
                raise LlamaError(f"llama-server refuse la demande ({box['status']}) : "
                                 f"{box['data'].decode(errors='replace')[:500]}")
            return json.loads(box["data"])
        except (OSError, ValueError, http.client.HTTPException) as error:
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
                raise LlamaDown(f"port {self.port} indisponible : {error}") from error

    def _wait_ready(self, cancelled):
        limit = time.monotonic() + self.start_timeout
        while time.monotonic() < limit:
            thermal.guard().check()
            if cancelled and cancelled():
                raise Cancelled("demande annulée")
            if self.process.poll() is not None:
                try:
                    vram.require_vram(self.needed, self.model.name)
                except vram.VramShortage as shortage:
                    if shortage.external:  # carte prise depuis le contrôle : il faut attendre, llama-server n'a rien
                        raise
                raise self._stopped(LlamaDown)
            try:
                with _http.open(f"http://{HOST}:{self.port}/health", timeout=2):
                    return
            except OSError:  # pas encore à l'écoute, ou 503 pendant le chargement
                time.sleep(0.1)
        raise LlamaDown(f"llama-server n'est pas prêt après {self.start_timeout:g} s, journal : {self.log}")

    def _stopped(self, kind=LlamaError) -> RuntimeError:
        tail = "\n".join(self.log.read_text(errors="replace").splitlines()[-8:])
        if "DeviceLost" in tail:  # vk::DeviceLostError
            return GpuLost(f"llama-server a perdu la carte graphique. Journal {self.log} :\n{tail}")
        return kind(f"llama-server s'est arrêté (code {self.process.returncode}), "
                    f"{vram.gb(vram.read_vram().free)} de VRAM libres. Journal {self.log} :\n{tail}")
