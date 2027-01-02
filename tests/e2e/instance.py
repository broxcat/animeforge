"""Instance d'essai jetable de l'interface : données toujours identiques, moteur d'images piloté, aucun GPU.

    python tests/e2e/instance.py DOSSIER [--port 8743] [--static DOSSIER] [--empty] [--tls DOSSIER]

Elle passe par le vrai démarrage de `animeforge serve` : HTTPS sur 8743, redirection HTTP sur 8380 (toujours 363 de moins).
Compte jetable : essayeur, essai-jetable. Autorité d'essai dans DOSSIER/acces/tls, jamais celle de Lucas.

Le fichier DOSSIER/mode décide de ce que fait le moteur, à chaque pas :
    fast (défaut)  huit pas rapides            slow     huit pas de 0,5 s
    hold           s'arrête au pas 5           comfy    ComfyUI arrêté
    vram           carte prise                 lost     carte perdue        error  erreur inconnue
    oom            mémoire épuisée au calcul   vram-ours  place prise par nos propres moteurs
    sourd          comme hold, mais une annulation n'est vue qu'au changement de mode
    tetu           comme hold, et une annulation n'est jamais vue : au changement de mode, le calcul finit et écrit ses fichiers
    burn           chaque calcul monte à 111 °C, la carte refroidit pendant l'attente
    flash          huit pas presque immédiats, pour les longs parcours
Un mode peut ne viser qu'une étape, ou un plan : « hold:video », « error:image:p2 ». Ailleurs, le moteur va vite (flash).
DOSSIER/calculs.jsonl : chaque chargement et chaque calcul des moteurs (Qwen4, Anima et AniSora simulés), écrit aussitôt.
DOSSIER/externe : octets pris sur la carte par un programme extérieur. Avant chaque image, la vraie règle d'Anima (`need`)
est appliquée à la carte simulée, avec les 0,6 Go que le fond et ComfyUI au repos y tiennent en vrai.
DOSSIER/tue : « moment étape plan » ; le serveur se tue (SIGKILL) à ce moment, une seule fois. Moments : load (étape
seule, avant de charger), milieu (pas 5), apres (fichier écrit, pas encore enregistré), montage (sans étape ni plan).
DOSSIER/plans : nombre de plans du prochain storyboard (3 sans ce fichier) ; « 10 long » remplit chaque texte au plus long.
DOSSIER/identique : une réécriture de plan rend le même texte ; sinon l'action change.
DOSSIER/chaleur : point chaud lu par la vraie protection thermique (50 °C sans ce fichier). Un petit processus d'essai
tient la place de ComfyUI et peut être tué ; DOSSIER/coupes.txt le note. La pause vient après 2 s au lieu de 30,
la reprise après 3 s de suite sous 70 °C au lieu de 30 (`ANIMEFORGE_E2E_COOL`, en secondes).
DOSSIER/horloge contient des secondes ajoutées à l'heure du serveur : durées des sessions et des attentes.
DOSSIER/ecoule contient des secondes ajoutées à son horloge monotone (`Clock`) : temps passé, sans que l'heure du système change.
DOSSIER/requetes.txt note chaque demande reçue sous /api : « méthode adresse code », dans l'ordre d'arrivée des réponses.
DOSSIER/mort : le prochain démarrage se tue (SIGKILL) à cette étape d'une suppression automatique, une seule fois :
    journal (avant l'enregistrement)   ligne (ligne partie, fichiers là)   fichier (un sur deux)   fin (fichiers partis)
DOSSIER/maison : le HOME du serveur, où vont les sauvegardes faites avant une migration.
ANIMEFORGE_E2E_OUVERT : les routes de calcul sont ouvertes aux utilisateurs, pour éprouver le second verrou.
ANIMEFORGE_E2E_COUPE=1 : DOSSIER/coupe, « avant débit » ou « apres remboursement », tue le serveur (SIGKILL) juste avant ou juste
    après la validation de la première transaction qui écrit cette sorte de mouvement de crédits, une seule fois.
DOSSIER/moteur-voix : dossier des voix simulées (AF-43), jamais le vrai. Les étapes analysis, separation, speakers, review et drop
    obéissent aux mêmes modes et aux mêmes coupures : « hold:separation », « milieu analysis », « apres speakers ».
    Autres moments de DOSSIER/tue : « morceau » (la moitié d'un morceau écrite), « controle » (fichier vérifié, pas encore enregistré),
    « controle-fini » (enregistré, réponse pas partie), « menage » (analyse enregistrée, vidéo pas effacée),
    « menage-fini » (vidéo effacée, pas encore noté).
DOSSIER/lent : secondes d'attente de chaque mesure du disque des voix, comme sous une forte charge.
DOSSIER/libre : octets libres annoncés au contrôle du disque des voix, à la place de la vraie mesure.
DOSSIER/reserve.json : remplissage de la réserve de l'hôte (AF-44), 50 % au premier démarrage ; `Instance.pool` le change.
ANIMEFORGE_E2E_RESERVE : octets toujours libres pour les voix, 10 Go en vrai.
ANIMEFORGE_E2E_DECODE : secondes d'attente d'un import quand deux images se décodent déjà, 30 en vrai.
ANIMEFORGE_E2E_CLEANUP : secondes entre deux passages de la suppression automatique, 60 en vrai.
DOSSIER/device imite les compteurs de VRAM : la vraie carte n'est jamais lue.
"""

import argparse
import ctypes
import http.client
import json
import os
import random
import re
import shutil
import signal
import sqlite3
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager, suppress
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).parents[2]
USER, PASSWORD = "essayeur", "essai-jetable"
HOST = "192.168.0.128"  # seule adresse admise par le certificat
COOKIE = "__Host-animeforge"
TOTAL = 25_753_026_560
REST = 600_000_000  # relevé le 28/12/2026 : carte sans calcul, ComfyUI lancé
START = 1_798_200_000  # date fixe : les captures d'avant et d'après montrent les mêmes données
COOL = float(os.environ.get("ANIMEFORGE_E2E_COOL", 3))  # attente au froid, 30 s en vrai
SAMPLES = Path("/srv/projects/af06-anima")  # lues, jamais modifiées
VIGNETTES = ROOT / "web/public/vignettes"

LONG = ("wide establishing shot of a rain-soaked rooftop district at blue hour, dozens of tiled roofs, water tanks, "
        "antennas and laundry lines, a 17 year old girl with short midnight blue hair and a long red scarf running "
        "toward the camera, scarf trailing behind her, puddles reflecting neon signs, volumetric mist between the "
        "buildings, distant elevated train with lit windows, birds taking off on the left, cinematic composition, "
        "detailed background art, soft film grain, warm lights against a cold sky, ") * 4
PROMPTS = [
    "@[Mika](perso:a00000000001) runs across tiled rooftops at dusk, wide shot, red scarf in the wind",
    "@[Mika](perso:a00000000001) and @[Ren](perso:a00000000002) face each other in the rain, medium shot",
    "close-up of a smiling girl, amber eyes, soft evening light, detailed hair",
    "an empty train station at night, vending machines glowing, light rain, wide shot",
    "a quiet shopping street under paper lanterns, summer night, low angle",
    "a boy with silver hair looks up at the stars, long green coat, back view",
    LONG,
    "old wooden shrine on a hill, morning fog, crows, very wide shot",
]
NAMES = {
    "toits": "Les toits de Kumo", "pluie": "Épisode 2, scène 14 : la longue conversation sous la pluie devant la gare",
    "decors": "Décors", "echecs": "Essais en échec", "course": "Course au crépuscule", "vide": "Nouveau départ",
}
CHARACTERS = [
    ("a00000000001", "Mika", "a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf, "
     "a navy school uniform and worn white sneakers", 3),
    ("a00000000002", "Ren", "a 19 year old boy with silver hair, grey eyes and a long dark green coat", 6),
    ("a00000000003", "Grand-mère Hanae des montagnes du Nord", LONG[:900], None),
    ("a00000000004", "Tomo", "a small round robot with one blue eye and a cracked white shell", None),
]
ERROR = ("Le moteur d'images est arrêté. Lance « sudo systemctl restart comfyui » dans le container, puis réessaie.")
RATIOS = ["16:9"] * 5 + ["9:16", "1:1", "4:3", "3:4", "21:9", "2:3"]


def settings(folder: Path, **more):
    from animeforge.config import Settings
    if "busy_retry" in Settings.__dataclass_fields__:  # carte prise : nouvel essai toutes les 30 s en vrai
        more["busy_retry"] = float(os.environ.get("ANIMEFORGE_E2E_RETRY", 1))
    if "backup_dir" in Settings.__dataclass_fields__:  # même lancé à la main, jamais dans le vrai ~/sauvegardes
        more["backup_dir"] = folder / "maison/sauvegardes"
    if "decode_wait" in Settings.__dataclass_fields__ and "ANIMEFORGE_E2E_DECODE" in os.environ:  # 30 s en vrai
        more["decode_wait"] = float(os.environ["ANIMEFORGE_E2E_DECODE"])
    if "voice_dir" in Settings.__dataclass_fields__:  # absent des anciennes versions
        more.setdefault("voice_dir", folder / "moteur-voix")  # jamais celui du dépôt
    if "voice_reserve_bytes" in Settings.__dataclass_fields__ and "ANIMEFORGE_E2E_RESERVE" in os.environ:
        more["voice_reserve_bytes"] = int(os.environ["ANIMEFORGE_E2E_RESERVE"])
    for field, name in (("upscale_reserve_bytes", "ANIMEFORGE_E2E_RESERVE"), ("upscale_quota_bytes", "ANIMEFORGE_E2E_PLACE")):
        if field in Settings.__dataclass_fields__ and name in os.environ:
            more[field] = int(os.environ[name])
    if "pool_file" in Settings.__dataclass_fields__:  # absent avant AF-44 ; jamais le vrai relevé de l'hôte
        more["pool_file"] = folder / "reserve.json"
    return Settings(**more, projects_dir=folder / "projets", gpu_lock=folder / "gpu.lock",
                    config_dir=folder / "acces", comfy_url="http://127.0.0.1:9",
                    idle_seconds=float(os.environ.get("ANIMEFORGE_E2E_IDLE", 300)))


def set_vram(folder: Path, used: int):
    device = folder / "device"
    device.mkdir(exist_ok=True)
    for name, value in (("total", TOTAL), ("used", used)):  # jamais lu à moitié écrit : le serveur et l'essai écrivent tous deux
        part = device / f"{name}.{os.getpid()}.{threading.get_ident()}"
        part.write_text(str(value))
        part.rename(device / f"mem_info_vram_{name}")


def set_mode(folder: Path, mode: str):
    (folder / "mode.part").write_text(mode)
    (folder / "mode").unlink(missing_ok=True)
    (folder / "mode.part").rename(folder / "mode")


def shift_clock(folder: Path):
    """Ajoute à time.time() les secondes de DOSSIER/horloge. À appeler avant d'importer animeforge."""
    real, shift, read = time.time, 0.0, -1.0

    def now():
        nonlocal shift, read
        if time.monotonic() - read > .1:
            read = time.monotonic()
            try:
                shift = float((folder / "horloge").read_text())
            except (OSError, ValueError):
                shift = 0.0
        return real() + shift
    time.time = now


def shift_elapsed(folder: Path):
    """Ajoute à Clock.monotonic() les secondes de DOSSIER/ecoule. Ne touche pas à time.monotonic, dont dépendent les fils."""
    from animeforge.cleanup import Clock
    real = Clock.monotonic

    def monotonic(self):
        path = folder / "ecoule"
        return real(self) + (float(path.read_text()) if path.exists() else 0)
    Clock.monotonic = monotonic


def trust(home: Path, authority: Path):
    """Fait reconnaître l'autorité d'essai par un Chromium lancé avec HOME=home. Ne touche pas au vrai profil."""
    der = ssl.PEM_cert_to_DER_cert(authority.read_text())
    store = home / ".pki/nssdb"
    store.mkdir(parents=True, mode=0o700)
    nss, smime = ctypes.CDLL("libnss3.so"), ctypes.CDLL("libsmime3.so")

    class Flags(ctypes.Structure):
        _fields_ = [("ssl", ctypes.c_uint), ("email", ctypes.c_uint), ("code", ctypes.c_uint)]
    for function in (nss.PK11_GetInternalKeySlot, nss.CERT_GetDefaultCertDB, smime.CERT_DecodeCertFromPackage):
        function.restype = ctypes.c_void_p

    def check(code, what):
        if code:
            raise RuntimeError(f"NSS : {what}")
    check(nss.NSS_InitReadWrite(f"sql:{store}".encode()), "ouverture")
    slot = ctypes.c_void_p(nss.PK11_GetInternalKeySlot())
    if nss.PK11_NeedUserInit(slot):
        check(nss.PK11_InitPin(slot, None, b""), "création")
    cert = ctypes.c_void_p(smime.CERT_DecodeCertFromPackage(der, len(der)))
    check(nss.PK11_ImportCert(slot, cert, 0, b"essai", 0), "ajout")
    flags = Flags(0x98, 0, 0)  # comme « certutil -t C,, »
    check(nss.CERT_ChangeCertTrust(ctypes.c_void_p(nss.CERT_GetDefaultCertDB()), cert, ctypes.byref(flags)), "confiance")
    nss.CERT_DestroyCertificate(cert)
    nss.PK11_FreeSlot(slot)
    check(nss.NSS_Shutdown(), "fermeture")


AUTHORITY = "animeforge-ca.crt"


def prepare(config):
    """Compte et certificats d'essai, par les fonctions du produit."""
    from animeforge.accounts import Accounts
    from animeforge.certs import Certificates
    Accounts(config.config_dir).create(USER, PASSWORD)
    certificates = Certificates(config.tls_dir, config.address, config.name)
    certificates.create_authority()
    if certificates.due():
        certificates.issue()


class Journal:
    """Note ce que le serveur a vraiment reçu : Playwright n'annonce pas la demande d'un lien `download`."""

    def __init__(self, app, path: Path):
        self.app, self.path = app, path

    async def __call__(self, scope, receive, send):
        async def noted(message):
            if message["type"] == "http.response.start" and scope["path"].startswith("/api"):
                query = scope["query_string"].decode("latin-1")
                with suppress(OSError), open(self.path, "a") as file:  # essai du disque plein
                    file.write(f"{scope['method']} {scope['path']}{'?' + query if query else ''} {message['status']}\n")
            await send(message)
        await self.app(scope, receive, noted if scope["type"] == "http" else send)


def serve(config, engines, device: Path, port: int, listen=None) -> int:
    """Le vrai `cli.serve_web`, migration comprise ; seuls changent le moteur, la carte lue et le rythme du certificat.
    `listen` remplace l'écoute : pour n'essayer que ce qui la précède."""
    from animeforge import api, cli, server
    build, run = api.create_app, server.run

    def create_app(settings, _, accounts, **options):
        app = build(settings, engines, accounts, device=device, **options)
        app.add_middleware(Journal, path=device.parent / "requetes.txt")
        return app
    api.create_app = create_app
    server.run = listen or (lambda *args: run(*args, interval=float(os.environ.get("ANIMEFORGE_E2E_RENEW", 86400))))
    args = argparse.Namespace(simulate=False, simulate_seconds=0, host="0.0.0.0", https_port=port, http_port=port - 363)
    return cli.serve_web(config, args)


def open_routes():
    """ANIMEFORGE_E2E_OUVERT : la liste fermée des utilisateurs laisse passer les calculs. Le second verrou doit suffire."""
    from animeforge import auth
    auth.USER_ROUTES = (*auth.USER_ROUTES, ("POST", "/api/creations"), ("POST", "/api/films"), ("POST", "/api/films/.*"),
                        ("POST", "/api/media/[0-9a-z-]+/redo"), ("POST", "/api/media/[0-9a-z-]+/retry"), ("POST", "/api/takes/.*"),
                        *((method, "/api/voices.*") for method in ("GET", "POST", "PUT", "PATCH", "DELETE")))


def die_on_money(folder: Path):
    """Coupure nette autour de la validation (COMMIT) d'une transaction qui écrit dans le registre des crédits, ou qui crée un compte.

    « compte » : sa ligne d'access.db ; « ouverture » : sa ligne de crédits, quelle que soit la sorte du mouvement.

    Lu dans le SQL vraiment exécuté : l'essai ne dépend pas de la fonction du produit qui débite."""
    real = sqlite3.connect

    def cut(moment, kinds):
        try:
            when, kind = (folder / "coupe").read_text().split()
        except (OSError, ValueError):
            return
        if when == moment and kind in kinds:
            (folder / "coupe").unlink()
            die()

    class Cut(sqlite3.Connection):
        kinds = frozenset()

        def traced(self, sql):
            if sql.startswith("BEGIN"):
                self.kinds = frozenset()
            elif "INSERT INTO credit_moves" in sql:
                self.kinds |= {k for k in ("débit", "remboursement", "recharge", "fixé") if f"'{k}'" in sql}
            elif re.match(r"\s*INSERT( OR \w+)? INTO (credit_)?accounts\b", sql):
                self.kinds |= {"ouverture" if "credit_accounts" in sql else "compte"}
            elif sql.startswith("COMMIT") and self.kinds:
                cut("avant", self.kinds)

        def committed(self):
            kinds, self.kinds = self.kinds, frozenset()
            kinds and not self.in_transaction and cut("apres", kinds)

        def __exit__(self, *error):
            found = super().__exit__(*error)
            error[0] is None and self.committed()
            return found

        def commit(self):
            super().commit()
            self.committed()

        def execute(self, sql, *args):
            found = super().execute(sql, *args)
            sql.strip().upper().startswith("COMMIT") and self.committed()
            return found

    def connect(path, *args, **options):
        if Path(str(path)).name not in ("animeforge.db", "access.db"):
            return real(path, *args, **options)
        conn = real(path, *args, **{"factory": Cut, **options})
        conn.set_trace_callback(conn.traced)
        return conn
    sqlite3.connect = connect


@contextmanager
def chromium(folder: Path):
    """Chromium qui reconnaît une autorité neuve. Rend (navigateur, dossier tls à donner aux instances)."""
    from playwright.sync_api import sync_playwright
    config = settings(folder / "autorite")
    prepare(config)
    tls = config.config_dir / "tls"
    trust(folder / "home", tls / AUTHORITY)
    os.environ["NODE_EXTRA_CA_CERTS"] = str(tls / AUTHORITY)  # pour context.request
    with sync_playwright() as p:
        browser = p.chromium.launch(env={**os.environ, "HOME": str(folder / "home")})
        browser.home = str(folder / "home")  # pour en lancer un second, avec d'autres options
        try:
            yield browser, tls
        finally:
            browser.close()


def pictures(folder: Path):
    """Recadre les images d'exemple dans chaque format ; rend (image, vignette) par source et par format."""
    from PIL import Image, ImageOps

    from animeforge.catalog import SIZES
    from animeforge.pictures import write_thumb
    folder.mkdir(parents=True)
    sources = [*sorted(SAMPLES.glob("*.png")), *sorted(VIGNETTES.glob("*.webp"))]
    if not sources:
        raise SystemExit("Aucune image d'exemple.")
    cache = {}

    def get(source: int, ratio: str):
        source %= len(sources)
        if (source, ratio) not in cache:
            path, thumb = folder / f"{source}-{ratio.replace(':', 'x')}.png", folder / f"{source}-{ratio.replace(':', 'x')}.webp"
            with Image.open(sources[source]) as image:
                ImageOps.fit(image.convert("RGB"), SIZES["720p"][ratio]).save(path, compress_level=1)
            write_thumb(path, thumb)
            cache[source, ratio] = path, thumb
        return cache[source, ratio]
    return get


def seed(folder: Path):
    """Remplit la base : 160 médias, 6 projets de plus, 4 personnages. Mêmes données à chaque appel."""
    from animeforge.catalog import SIZES
    from animeforge.db import Database
    from animeforge.engines.fake import demo_storyboard
    config, dice, picture = settings(folder), random.Random(27), pictures(folder / "exemples")
    config.media_dir.mkdir(parents=True, exist_ok=True)
    rows = []

    def add(project, count, status="done", origin="creation", **values):
        for _ in range(count):
            n = len(rows) + 1
            ratio = dice.choice(RATIOS)
            prompt = PROMPTS[dice.randrange(len(PROMPTS))]
            width, height = SIZES["720p"][ratio]
            made = origin == "creation"
            row = {"id": f"b{n:011x}", "project": project, "origin": origin, "kind": "image", "status": status,
                   "batch": f"c{(n // 2 if made else n):011x}", "title": "" if made else f"référence-{n:03}.png",
                   "prompt": prompt if made else "", "full_prompt": prompt if made else "",
                   "model": "anima-turbo-v1.2" if made else "", "ratio": ratio if made else "",
                   "resolution": "720p" if made else "", "width": width, "height": height,
                   "seed": dice.randrange(2**32) if made else None, "ext": "png",
                   "favorite": int(status == "done" and dice.random() < .15), "error": ERROR if status == "failed" else None,
                   "seconds": round(3 + dice.random(), 2) if made and status == "done" else None,
                   "created": START + n * 60, "finished": START + n * 60 + 4, **values}
            rows.append(row)
            if status == "done":
                image, thumb = picture(dice.randrange(100), ratio)
                os.link(image, config.media_dir / f"{row['id']}.png")
                os.link(thumb, config.media_dir / f"{row['id']}.thumb.webp")

    add("defaut", 74)
    add("decors", 12, origin="import")
    add("pluie", 18)
    add("echecs", 3, status="failed")
    add("echecs", 1, status="failed", error="La carte graphique a manqué de mémoire. Choisis 480p, ou réessaie.")
    add("echecs", 4)
    add("course", 9)
    add("toits", 39)
    with closing(Database(config.db_path)) as db:
        db.conn.execute("BEGIN")
        with db.conn:
            for i, (ident, name) in enumerate([("defaut", "Mes créations"), *NAMES.items()]):
                db.conn.execute("INSERT INTO projects (id, idea, name, created) VALUES (?, '', ?, ?)",
                                (ident, name, f"2026-12-2{i} 10:00:00"))
            db.conn.execute("UPDATE projects SET storyboard = ? WHERE id = 'toits'", (demo_storyboard("Toits"),))
            for row in rows:
                db.conn.execute(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", [*row.values()])
            for ident, name, description, portrait in CHARACTERS:
                db.conn.execute("INSERT INTO characters (id, name, description, portrait, created) VALUES (?, ?, ?, ?, ?)",
                                (ident, name, description, portrait and f"b{portrait:011x}", START))


class Heat:
    """Capteurs d'essai, lus dans un fichier."""

    def __init__(self, folder: Path):
        self.file = folder / "chaleur"

    def junction(self) -> float:
        try:
            return float(self.file.read_text() or 50)
        except FileNotFoundError:
            return 50.0

    def read(self) -> dict:
        return {"junction": self.junction()}


def armed(folder: Path, *wanted: str) -> bool:
    """Vrai une seule fois, si DOSSIER/tue désigne ce moment."""
    try:
        found = (folder / "tue").read_text().split()
    except OSError:
        return False
    if found != [w for w in wanted if w]:
        return False
    (folder / "tue").unlink()
    return True


def die():
    os.kill(os.getpid(), signal.SIGKILL)


def die_in_montage(folder: Path):
    """Coupure pendant le montage du film : un fichier incomplet reste sur le disque."""
    from animeforge import montage
    real = montage.ffmpeg

    def cut(*args):
        if armed(folder, "montage"):
            Path(args[-1]).write_bytes(b"incomplet")
            die()
        return real(*args)
    montage.ffmpeg = cut


def longer(text: str, count: str, size: str = "") -> str:
    """La scène simulée étendue à `count` plans : p1, p2... Avec `long`, les textes approchent les limites du schéma."""
    board = json.loads(text)
    shots = [{**board["shots"][n % 3], "id": f"p{n + 1}"} for n in range(int(count))]
    for number, shot in enumerate(shots, 1):
        shot["summary"] = f"Plan {number}. {shot['summary']}"
        if size:
            shot["summary"] = (shot["summary"] + " " + "Le vent se lève sur la ville endormie et les tuiles brillent encore de pluie. " * 9)[:SUMMARY].rstrip()
            shot["lines"] = [{**line, "text": (line["text"] + " Je ne pensais pas te revoir ici, si tard.")[:60]} for line in shot["lines"][:1]]
            shot["action"] += ", " + "with the old tiled rooftops far behind and warm light on the edges of every roof, " * 2 + "at dusk"
    if size:
        board["characters"][0]["name"] = "Mika-Alexandrine de la Tour"
        board["characters"][0]["role"] = ("Une lycéenne qui attendait son ami depuis des années sur le même toit, chaque soir. " * 3)[:195].rstrip()
    return json.dumps({**board, "shots": shots}, ensure_ascii=False)


SUMMARY = 300


def engines(folder: Path):
    """Qwen4, Anima et AniSora simulés, pilotés par les fichiers du dossier d'essai."""
    from animeforge import thermal
    from animeforge.comfy import ComfyDown
    from animeforge.engines.base import Cancelled, Engines, GpuLost
    from animeforge.engines.fake import FakeCard, FakeImage, FakeLLM, FakeVideo, Scenario
    from animeforge.engines.anima import need
    from animeforge.vram import VramShortage, require_vram

    guard = thermal._guard = thermal.Guard(Heat(folder), thermal.Limits(hot_seconds=2, cool_seconds=COOL))
    heat = guard.sensors.file

    class Card(FakeCard):
        @property
        def external(self):
            try:
                return int((folder / "externe").read_text())
            except (OSError, ValueError):
                return 0

        @external.setter
        def external(self, value):
            pass

    scenario = Scenario(card=Card())

    def note(event: str, engine, job=None, **more):
        line = {"event": event, "pid": os.getpid(), "model": engine.model, "used": scenario.card.usage().used, "external": scenario.card.external, **more}
        if job:
            line |= {"step": job.step, "shot": job.shot, "seed": job.seed, "prompt": job.prompt, "out": str(job.out or "")}
            line |= {k: job.params[k] for k in ("voice", "scene", "file", "speakers", "target") if job.params.get(k)} if job.step in VOICE_STEPS else {}
        with suppress(OSError), open(folder / "calculs.jsonl", "a") as file:  # essai du disque plein
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

    def piloted(base, step: str, held: int, **options):
        class Piloted(base):
            needed = size = held
            process = stubborn = None

            def run(self, job):
                """Le calcul passe par la vraie protection, comme avec Comfy.unit."""
                def aim():
                    if not self.process or self.process.poll() is not None:
                        self.process = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", "sleep", "3600"])
                    return lambda: self.process.pid if self.process.poll() is None else None

                def restart(cancelled):
                    with open(folder / "coupes.txt", "a") as file:
                        file.write(f"{self.process.wait(5)}\n")

                def paused(cause, degrees):
                    if cause and self.mode(job) == "burn":
                        heat.write_text("60")
                    job.paused and job.paused(cause, degrees)
                return guard.unit(lambda: super(Piloted, self).run(job), aim, restart, job.cancelled, paused)

            def mode(self, job=None):
                """Le mode voulu pour ce calcul ; « nom:étape:plan » ne vise que ceux-là."""
                try:
                    name, *target = (folder / "mode").read_text().strip().split(":")
                except (OSError, ValueError):
                    return "fast"
                here = [job.step, job.shot] if job else [step]
                return name if all(a == b for a, b in zip(target, here)) and len(target) <= len(here) else "flash"

            def fail(self, job=None):
                problem = {"comfy": ComfyDown("arrêté"), "vram": VramShortage("prise"), "lost": GpuLost("perdue"),
                           "error": RuntimeError("essai"), "oom": RuntimeError("HIP out of memory"),
                           "vram-ours": VramShortage("24,3 Go nécessaires", False)}.get(self.mode(job))
                if problem:
                    raise problem

            def place_on_card(self, job):
                """La place exigée selon la taille, comme AnimaEngine : ce que le modèle tient déjà compte comme libre."""
                if job.step == "image":
                    card = scenario.card.usage()
                    require_vram(need(job.params["width"], job.params["height"]), self.model, held=self.size,
                                 read=lambda: replace(card, used=min(card.total, card.used + REST)))

            def load(self):
                armed(folder, "load", step) and die()
                self.fail()
                time.sleep(.4 if self.mode() != "flash" else .02)
                before = scenario.card.usage()
                super().load()
                set_vram(folder, 600_000_000 + scenario.card.usage().used)
                note("load", self, held_before=before.used - before.external)

            def unload(self):
                was = self.loaded
                super().unload()
                set_vram(folder, 600_000_000 + scenario.card.usage().used)
                was and note("unload", self)

            def produce(self, job):
                self.place_on_card(job)
                note("start", self, job)
                try:
                    for value in range(1, 9):
                        value == 5 and armed(folder, "milieu", job.step, job.shot) and die()
                        self.wait(job, value)
                        job.progress and job.progress(value, 8)
                    result = super().produce(job)
                except BaseException as error:
                    note("stop", self, job, error=type(error).__name__)
                    raise
                note("end", self, job)
                armed(folder, "apres", job.step, job.shot) and die()
                return self.changed(job, result)

            def wait(self, job, value):
                while True:
                    self.fail(job)
                    mode = self.mode(job)
                    if mode == "tetu":
                        self.stubborn = job
                    if mode == "burn" and value > 2:
                        heat.write_text("111")
                    guard.check()
                    if self.process.poll() is not None:
                        raise ComfyDown("processus tué")
                    if mode != "sourd" and self.stubborn is not job and job.cancelled and job.cancelled():
                        raise Cancelled("demande annulée")
                    if not (mode in ("hold", "sourd", "tetu") and value > 5 or mode == "burn" and value > 3):
                        break
                    time.sleep(.05)
                time.sleep({"slow": .5, "flash": .005}.get(mode, .05))

            def changed(self, job, result):
                if job.step == "storyboard" and (folder / "plans").exists():
                    result.text = longer(result.text, *(folder / "plans").read_text().split())
                if job.step == "shot" and not (folder / "identique").exists():
                    result.text = json.dumps({**json.loads(result.text), "action": "one figure kneels on the roof ridge"},
                                             ensure_ascii=False)
                return result
        Piloted.__name__ = f"essai-{step}"  # nom du modèle dans les journaux et les prises
        return Piloted(scenario=scenario, **options)
    return Engines(llm=piloted(FakeLLM, "storyboard", 20_800_000_000), voice=None, image=piloted(FakeImage, "image", 6_800_000_000),
                   video=piloted(FakeVideo, "video", 21_000_000_000), upscale=upscaler(folder, piloted, note), music=None, reclaim=reclaimer(folder), **voice_steps(folder, piloted))


def upscaler(folder: Path, piloted, note):
    """Le moteur simulé d'« Agrandir », ses morceaux de 12 images pilotés par DOSSIER/mode. None pour une version d'avant AF-35.

    Étapes « upscale » et « upscale-prepare », le modèle à la place du plan : « hold:upscale:general ». DOSSIER/tue : « milieu
    upscale », « apres upscale » (morceau calculé, pas encore gardé), « assemblage », « fini » (sortie écrite, pas enregistrée).
    DOSSIER/absents : {modèle: raison}, montrés indisponibles."""
    try:
        from animeforge.engines.fakeupscale import FakeUpscaleEngine
        from animeforge.upscaletypes import STEP
    except ImportError:
        return None

    class Chunks(FakeUpscaleEngine):
        def models(self):
            with suppress(OSError, ValueError):
                self.missing = json.loads((folder / "absents").read_text())
            return super().models()

        def run(self, job):
            if "model" not in job.params:
                return super().run(job)
            told = job.phase

            def phase(name):
                told and told(name)
                name == "assembling" and armed(folder, "assemblage") and die()
            found = super().run(replace(job, phase=phase, shot=job.params["model"]))
            job.step == STEP and armed(folder, "fini") and die()
            return found

        def play(self, job):
            note("start", self, job)
            try:
                for value in range(1, 9):
                    value == 5 and armed(folder, "milieu", job.step) and die()
                    self.wait(job, value)
            except BaseException as error:
                note("stop", self, job, error=type(error).__name__)
                raise
            note("end", self, job)

        def compute(self, source, seen, times, choice, size, first, last, out, job, progress):
            what = replace(job, prompt=f"{job.source.parent.name} {choice.model} {choice.resolution} {first}-{last}")
            found = super().compute(source, seen, times, choice, size, first, last, out, what, progress)
            armed(folder, "apres", job.step) and die()
            return found
    engine = piloted(Chunks, "upscale", 4_000_000_000, chunk=12)
    engine.model = type(engine).__name__  # le simulé garde le nom de sa classe d'origine
    return engine


VOICE_STEPS = ("analysis", "separation", "speakers", "review", "drop")


def voice_steps(folder: Path, piloted) -> dict:
    """Les étapes de la page Voix. Rien pour une version d'avant AF-43."""
    try:
        from animeforge.engines import fakevoice
    except ImportError:
        return {}
    place = folder / "moteur-voix"
    fakevoice.prepare_folder(place)
    return {step: guarded(folder, step, piloted(getattr(fakevoice, f"Fake{step.capitalize()}"), step, 4_000_000_000 if step == "separation" else 0, folder=place))
            for step in VOICE_STEPS}


def guarded(folder: Path, step: str, engine):
    """DOSSIER/protege : l'étape passe d'abord par le vrai `VoiceStep.run` (pause, coupure, annulation), autour d'un processus
    qui attend tant que `mode` contient « hold:étape ». Le moteur simulé ne fait ensuite que son résultat.
    Sans cela une coupure serait relancée seule, comme pour un film : le vrai moteur voix, lui, ne relance pas."""
    from animeforge.engines import voice

    class Protected(getattr(voice, f"{step.capitalize()}Engine")):
        needed = 0

        def __init__(self):
            self.model, self.comfy, self.tree, self.folder = f"essai-{step}", None, voice.Tree(f"essai-{step}"), folder / "moteur-voix"

        def check(self):
            pass  # pas de ComfyUI ici

        def command(self, job, report):
            return ["sh", "-c", 'while grep -q "hold:$3" "$1"; do sleep .1; done; echo \'{"status": "ok"}\' > "$2"', "sh", str(folder / "mode"), str(report), step]

    simple = engine.run

    def run(job):
        if (folder / "protege").exists():
            with open(folder / "calculs.jsonl", "a") as file:
                file.write(json.dumps({"event": "start", "step": step}) + "\n")
            Protected().run(job)
        return simple(job)
    engine.run = run
    return engine


def voice_accidents(folder: Path):
    """Coupures du dépôt et du ménage des vidéos, et place libre annoncée."""
    try:
        from animeforge import voices
    except ImportError:
        return
    write, complete, sweep, remove, free = os.write, voices.complete, voices.sweep, voices.remove_video, voices.disk_free

    def half(file, data):
        if len(data) > 100_000 and armed(folder, "morceau"):
            write(file, data[:len(data) // 2])
            die()
        return write(file, data)

    def finished(*args):
        found = complete(*args)
        armed(folder, "controle-fini") and die()
        return found

    def request(db, voice, scene, name, step, *more):
        step == "analysis" and armed(folder, "controle") and die()
        return ask(db, voice, scene, name, step, *more)

    def clean(db, settings):
        db.conn.execute("SELECT 1 FROM voice_clips WHERE analysed = 1 AND cleared = 0").fetchone() and armed(folder, "menage") and die()
        return sweep(db, settings)

    def erased(settings, clip):
        remove(settings, clip)
        clip["analysed"] and armed(folder, "menage-fini") and die()

    def room(path):
        with suppress(OSError, ValueError):
            time.sleep(float((folder / "lent").read_text()))
        try:
            return int((folder / "libre").read_text())
        except (OSError, ValueError):
            return free(path)
    ask = voices.voicejobs.request
    os.write, voices.complete, voices.sweep, voices.remove_video, voices.disk_free = half, finished, clean, erased, room
    voices.voicejobs.request = request
    with suppress(ImportError):  # absent avant AF-35
        from animeforge import upscales
        upscales.disk_free = room


def reclaimer(folder: Path):
    """DOSSIER/comfyui : adresse d'un faux ComfyUI, sur lequel tourne la vraie reprise de la carte. Sans ce fichier : rien."""
    if not (folder / "comfyui").exists():
        return lambda: None
    from animeforge.comfy import Comfy
    url = (folder / "comfyui").read_text().strip()
    assert url.startswith("http://127.0.0.1:") and not url.endswith(":8188"), "jamais le vrai ComfyUI"
    comfy = Comfy(url)
    comfy._inside = True  # protégé par la garde d'essai : ne cherche pas le vrai service systemd
    return comfy.reclaim


class Instance:
    """Lance et arrête le serveur d'essai dans son propre processus."""

    def __init__(self, folder: Path, port: int = 8743, static: Path | None = None, empty: bool = False, tls: Path | None = None,
                 source: Path | None = None):
        """`source` : dossier `src` d'une autre version du code, employée à la place de celle du dépôt."""
        self.source = source
        self.folder, self.port, self.http_port, self.url = folder, port, port - 363, f"https://{HOST}:{port}"
        self.command = [sys.executable, str(Path(__file__).resolve()), str(folder), "--port", str(port)]
        self.command += ["--static", str(static)] if static else []
        self.command += ["--empty"] if empty else []
        self.command += ["--tls", str(tls)] if tls else []
        self.process = None

    @property
    def inside(self) -> Path:
        """Le dossier tel que le serveur le voit : il peut avoir son propre petit disque."""
        return Path(f"/proc/{self.process.pid}/root{self.folder}")

    @property
    def authority(self) -> Path:
        return self.inside / "acces/tls" / AUTHORITY

    def start(self):
        for port in (self.port, self.http_port):  # sinon le serveur qui l'occupe répondrait à la place du nouveau
            with socket.socket() as probe:
                if not probe.connect_ex((HOST, port)):
                    raise RuntimeError(f"Port {port} déjà pris : un autre serveur d'essai y répond.")
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "calculs.jsonl", "a") as journal:
            journal.write('{"event": "boot"}\n')
        (self.folder / "reserve.json").exists() or self.pool(50)
        # HOME jetable : le serveur garde des sauvegardes sous ~/sauvegardes, jamais dans le vrai dossier personnel.
        (self.folder / "maison").mkdir(exist_ok=True)
        env = {**os.environ, "HOME": str(self.folder / "maison")} | ({"PYTHONPATH": str(self.source)} if self.source else {})
        env.pop("ANIMEFORGE_BACKUPS", None)
        with open(self.folder / "serveur.txt", "a") as log:
            self.process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT, env=env)
        for _ in range(600):
            if self.process.poll() is not None:
                raise RuntimeError((self.folder / "serveur.txt").read_text()[-2000:])
            try:
                self.ask("GET", "/logo.svg")
                return self
            except OSError:
                time.sleep(.1)
        self.stop()
        raise RuntimeError("Le serveur d'essai ne démarre pas.")

    def stop(self, kill: bool = False):
        if self.process and self.process.poll() is None:
            self.process.kill() if kill else self.process.terminate()
            self.process.wait(70)

    def link(self, source: str = HOST, timeout: float = 15) -> http.client.HTTPSConnection:
        """Connexion vérifiée avec l'autorité d'essai, depuis l'adresse voulue."""
        return http.client.HTTPSConnection(HOST, self.port, timeout=timeout, source_address=(source, 0),
                                           context=ssl.create_default_context(cafile=self.authority))

    def ask(self, method: str, path: str, body=None, source: str = HOST, **headers):
        """Requête brute. Un en-tête à None est retiré. Rend (code, en-têtes, corps)."""
        sent = {"Host": f"{HOST}:{self.port}", "Origin": self.url, "Content-Type": "application/json", **headers}
        if body is None and method not in ("GET", "HEAD"):
            body = {}
        data = body if body is None or isinstance(body, (bytes, str)) else json.dumps(body)
        link = self.link(source)
        try:
            link.request(method, path, data, {k: v for k, v in sent.items() if v is not None})
            reply = link.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            link.close()

    def session(self, password: str = PASSWORD, username: str = USER, remember: bool = False, **options):
        return self.ask("POST", "/api/session", {"username": username, "password": password, "remember": remember}, **options)

    def token(self, **options) -> str:
        """Ouvre une session et rend l'en-tête Cookie à renvoyer."""
        code, headers, body = self.session(**options)
        assert code == 200, (code, body)
        return headers["Set-Cookie"].split(";")[0]

    def mode(self, name: str):
        set_mode(self.folder, name)

    def die(self, *moment: str):
        """Arme une coupure brutale : die("milieu", "video", "p2"), die("load", "video"), die("montage")."""
        (self.folder / "tue.part").write_text(" ".join(moment))
        (self.folder / "tue.part").rename(self.folder / "tue")

    def cut(self, moment: str, kind: str):
        """Arme une coupure autour d'une validation : cut("avant", "débit"). Demande ANIMEFORGE_E2E_COUPE."""
        (self.folder / "coupe.part").write_text(f"{moment} {kind}")
        (self.folder / "coupe.part").rename(self.folder / "coupe")

    def occupy(self, size: int):
        """Un programme extérieur prend `size` octets sur la carte simulée ; 0 les rend."""
        try:
            before = int((self.folder / "externe").read_text())
        except OSError:
            before = 0
        (self.folder / "externe.part").write_text(str(size))
        (self.folder / "externe.part").rename(self.folder / "externe")
        used = int((self.folder / "device/mem_info_vram_used").read_text())
        set_vram(self.folder, min(TOTAL, max(0, used + size - before)))

    def computed(self) -> list[dict]:
        """Journal des moteurs, depuis le premier démarrage. Un démarrage du serveur y est noté `boot`."""
        alive = self.process and self.process.poll() is None
        path = (self.inside if alive else self.folder) / "calculs.jsonl"  # tué : plus d'espace de noms à lire
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def pool(self, data: float, meta: float = 1.2, size: float = 390e9, age: float = 0, raw: str | None = None, **changes):
        """Remplissage de la réserve de l'hôte, comme `scripts/hote/reserve.sh` l'écrit. `raw` : le texte tel quel."""
        found = {"version": 1, "time": int(time.time() - age), "size_bytes": int(size), "data_percent": data, "meta_percent": meta, **changes}
        (self.folder / "reserve.part").write_text(json.dumps(found) if raw is None else raw)
        (self.folder / "reserve.part").rename(self.folder / "reserve.json")

    def heat(self, degrees: float):
        (self.folder / "chaleur.part").write_text(str(degrees))
        (self.folder / "chaleur.part").rename(self.folder / "chaleur")

    def later(self, seconds: float):
        """Avance l'horloge du serveur."""
        (self.folder / "horloge").write_text(str(seconds))
        time.sleep(.15)

    def elapse(self, seconds: float):
        """Fait passer du temps sans changer l'heure du système."""
        (self.folder / "ecoule.part").write_text(str(seconds))
        (self.folder / "ecoule.part").rename(self.folder / "ecoule")

    def received(self, text: str = "") -> list[str]:
        """Les demandes reçues par le serveur dont la ligne contient ce texte."""
        path = self.inside / "requetes.txt"
        return [line for line in path.read_text().splitlines() if text in line] if path.exists() else []

    def rows(self, query: str, *args):
        with closing(sqlite3.connect(self.folder / "projets/animeforge.db", timeout=20)) as db:
            return db.execute(query, args).fetchall()

    __enter__ = start

    def __exit__(self, *_):
        self.stop()


def die_at(folder: Path):
    """Coupure brutale du serveur pendant une suppression automatique, à l'étape écrite dans DOSSIER/mort."""
    from animeforge.cleanup import Cleaner
    try:
        stage = (folder / "mort").read_text().strip()
    except OSError:
        return
    (folder / "mort").unlink()

    def die(*_, **__):
        os.kill(os.getpid(), signal.SIGKILL)
    if stage == "journal":
        real = Cleaner._write_journal
        Cleaner._write_journal = lambda *a, **k: (real(*a, **k), die())
    elif stage == "ligne":
        Cleaner._erase = die
    elif stage == "fin":
        Cleaner._close = die
    elif stage == "fichier":
        unlink, seen = os.unlink, []

        def second(name, **options):
            if "dir_fd" in options:
                seen.append(name)
                len(seen) > 1 and die()
            unlink(name, **options)
        os.unlink = second
    else:
        raise SystemExit(f"Étape inconnue : {stage}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--port", type=int, default=8743)
    parser.add_argument("--static", type=Path, help="autre version compilée de l'interface")
    parser.add_argument("--empty", action="store_true", help="sans aucune donnée")
    parser.add_argument("--tls", type=Path, help="dossier tls déjà créé, à recopier : une seule autorité pour tous les essais")
    args = parser.parse_args()
    folder = args.folder.resolve()
    if Path("/srv/projects") in (folder, *folder.parents) or folder == Path.home():
        raise SystemExit("Dossier refusé : une instance d'essai ne touche pas aux projets.")
    folder.mkdir(parents=True, exist_ok=True)

    shift_clock(folder)
    from animeforge import api, studio
    from animeforge.vram import read_vram
    studio.read_vram = lambda: read_vram(folder / "device")  # la phrase d'attente donne la place libre
    shift_elapsed(folder)
    config = settings(folder)
    if not config.projects_dir.exists():
        if args.tls:
            config.config_dir.mkdir(mode=0o700)
            shutil.copytree(args.tls, config.config_dir / "tls")
        prepare(config)
        set_vram(folder, 600_000_000)
        if not args.empty:
            seed(folder)
    api.CLEANUP_EVERY = float(os.environ.get("ANIMEFORGE_E2E_CLEANUP", 60))
    die_at(folder)
    die_in_montage(folder)
    voice_accidents(folder)
    if args.static:
        api.STATIC = args.static.resolve()
    if os.environ.get("ANIMEFORGE_E2E_OUVERT"):
        open_routes()
    if os.environ.get("ANIMEFORGE_E2E_COUPE"):
        die_on_money(folder)
    raise SystemExit(serve(config, engines(folder), folder / "device", args.port))


if __name__ == "__main__":
    main()
