"""Les deux ports : l'interface en HTTPS, et un petit serveur séparé qui ne sait que rediriger vers elle."""

import asyncio
import logging
import re

import uvicorn

from animeforge.auth import is_local, split_host
from animeforge.certs import Certificates
from animeforge.owned import ADMIN

DAY, HOUR = 86400, 3600
HEAD_BYTES = 8192
HEAD_SECONDS = 10
MAX_CLIENTS = 64

log = logging.getLogger("animeforge")


class Redirect:
    """GET et HEAD sont renvoyés vers HTTPS. Rien d'autre : ni API, ni cookie, ni corps lu."""

    def __init__(self, names: set[str], https_port: int):
        self.names, self.https_port, self.clients = names, https_port, 0
        self.port: int | None = None
        self.server: asyncio.Server | None = None

    async def start(self, host: str, port: int):
        self.server = await asyncio.start_server(self.handle, host, port, limit=HEAD_BYTES)
        self.port = self.server.sockets[0].getsockname()[1]

    async def close(self):
        if self.server:
            self.server.close()
            self.server = None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.clients += 1
        try:
            if self.clients > MAX_CLIENTS:
                return
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_SECONDS)
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                return
            peer = writer.get_extra_info("peername")
            writer.write(self.answer(head[:HEAD_BYTES], peer[0] if peer else ""))
            await asyncio.wait_for(writer.drain(), HEAD_SECONDS)
        except (TimeoutError, ConnectionError):
            pass
        finally:
            self.clients -= 1
            writer.close()

    def answer(self, head: bytes, address: str) -> bytes:
        def reply(status: str, *headers: str) -> bytes:
            return "\r\n".join([f"HTTP/1.1 {status}", *headers, "Content-Length: 0", "Connection: close",
                                "Cache-Control: no-store", "", ""]).encode("ascii")

        lines = head.decode("latin-1").split("\r\n")
        request = lines[0].split(" ")
        if len(request) != 3 or not request[2].startswith("HTTP/1."):
            return reply("400 Bad Request")
        method, target = request[0], request[1]
        if not is_local(address):
            return reply("403 Forbidden")
        if method not in ("GET", "HEAD"):
            return reply("405 Method Not Allowed", "Allow: GET, HEAD")
        hosts = [line.partition(":")[2].strip() for line in lines[1:] if line.lower().startswith("host:")]
        name, port = split_host(hosts[0]) if len(hosts) == 1 else (None, None)
        if name not in self.names or (port or 80) != self.port:
            return reply("421 Misdirected Request")
        if not re.fullmatch(r"/[!-~]*", target):
            return reply("400 Bad Request")
        # 308 garderait la redirection en mémoire du navigateur, même après un retour en arrière : no-store.
        return reply("308 Permanent Redirect", f"Location: https://{name}:{self.https_port}{target}")


async def watch_certificate(certificates: Certificates, context, publish, interval=DAY, retry=HOUR):
    """Renouvelle au démarrage puis chaque jour, et recharge sans redémarrage."""
    shown, loaded = None, None
    while True:
        try:
            await asyncio.to_thread(certificates.renew_if_due)
            stamp = certificates.server.stat().st_mtime_ns
            if stamp != loaded:
                certificates.reload(context)  # dans la boucle : aucune connexion n'est en train de s'ouvrir
                loaded = stamp
            state = await asyncio.to_thread(certificates.state)
        except Exception as error:  # la surveillance ne s'arrête jamais ; le certificat chargé reste servi
            log.error("surveillance du certificat : %s", error)
            certificates.error = ("Le certificat n'a pas pu être vérifié. Lance « journalctl -u animeforge-web » "
                                  "dans le container.")
            state = {"expires": shown and shown["expires"], "error": certificates.error}
        if state != shown:
            publish("certificate", state)
            shown = state
        await asyncio.sleep(retry if certificates.error else interval)


async def run(app, certificates: Certificates, host: str, https_port: int, http_port: int, names: set[str],
              interval: float = DAY, started=None):
    context = certificates.context()
    # proxy_headers : l'adresse du visiteur vient de la connexion, jamais d'un en-tête qu'il écrirait lui-même.
    config = uvicorn.Config(app, host=host, port=https_port, proxy_headers=False, server_header=False,
                            access_log=False, timeout_graceful_shutdown=3,
                            ssl_context_factory=lambda config, default: context)
    server = uvicorn.Server(config)
    redirect = Redirect(names, https_port)
    await redirect.start(host, http_port)
    def publish(kind, data):  # le certificat ne regarde que l'administrateur
        app.state.hub.publish(kind, data, ADMIN)

    watcher = asyncio.create_task(watch_certificate(certificates, context, publish, interval))
    if started:
        started(server, redirect)
    try:
        await server.serve()
    finally:
        watcher.cancel()
        await redirect.close()
