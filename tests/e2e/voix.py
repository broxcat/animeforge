"""Outils des essais de la page Voix (AF-43) : vrais clips fabriqués par FFmpeg, dépôt par l'API, relevé des fichiers d'une voix.

Un clip de plus de quelques Mo est un vrai MP4 suivi d'un bloc `free` : les lecteurs l'ignorent, le serveur doit tout recevoir."""

import hashlib
import json
import struct
import subprocess
from pathlib import Path

from comptes import ADMIN, Person, access
from films import wait

MB, CHUNK = 1 << 20, 8_000_000
FOLDERS = ("voices", "data/01_extracted", "data/02_separated", "data/03_segments", "data/04_speaker", "data/05_dataset")
NO_VOICE = "Cette voix n'existe plus. Reviens à la liste des voix."
NO_CLIP = "Ce clip n'existe plus. Recharge la voix."


def clip(path: Path, seed: int = 0, seconds: float = 2, tracks: int = 1, picture: bool = True) -> Path:
    """Une vraie vidéo, différente pour chaque `seed`. Le format suit l'extension du chemin."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sources = ["-f", "lavfi", "-i", f"color=c=0x{seed * 7919 % 0xffffff:06x}:s=64x36:r=5:d={seconds}"] if picture else []
    for number in range(tracks):
        sources += ["-f", "lavfi", "-i", f"sine=f={200 + 37 * seed + 90 * number}:d={seconds}:r=16000"]
    maps = [part for number in range(picture + tracks) for part in ("-map", str(number))]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *sources, *maps, "-metadata", f"title=essai {seed}", "-shortest", *(["-c:v", "mpeg4"] if picture else []),
                    "-c:a", "aac", str(path)], check=True, stdin=subprocess.DEVNULL)
    return path


def heavy(path: Path, size: int, seed: int = 0) -> Path:
    """Le même, porté à `size` octets. Le bloc ajouté est un trou du disque, sauf son début et sa fin."""
    clip(path, seed)
    start, room = path.stat().st_size, size - path.stat().st_size
    assert room > 64
    with open(path, "r+b") as file:
        file.seek(start)
        file.write(struct.pack(">I4sQ", 1, b"free", room) + f"debut {seed}".encode())
        file.seek(size - 16)
        file.write(f"{seed:016d}".encode())
    assert path.stat().st_size == size
    return path


def head_of(data: bytes) -> str:
    return hashlib.sha256(data[:MB] + data[-MB:]).hexdigest()


class Voix(Person):
    """Un compte et ses voix, par l'API. Sans précision : l'administrateur."""

    @classmethod
    def admin(cls, site):
        # Serveur sur son propre petit disque : sa base ne se lit pas d'ici, le numéro n'y sert pas.
        uid = access(site, "SELECT uid FROM accounts WHERE role = 'admin'")[0][0] if (site.folder / "acces/access.db").exists() else ""
        return cls(site, "essayeur", uid, site.token(source=ADMIN), ADMIN)

    @classmethod
    def of(cls, person: Person):
        return cls(person.site, person.name, person.uid, person.cookie, person.source)

    def new(self, name="Sukuna", lang="jpn") -> str:
        code, voice = self.call("POST", "/api/voices", {"name": name, "lang": lang})
        assert code == 201, (code, voice)
        return voice["id"]

    def open(self, voice, name, data: bytes, speakers=None, **changes):
        return self.call("POST", f"/api/voices/{voice}/clips", {"name": name, "size": len(data), "head": head_of(data), "speakers": speakers, **changes})

    def chunk(self, voice, ident, offset, data: bytes):
        return self.call("PUT", f"/api/voices/{voice}/clips/{ident}/chunk?offset={offset}", data, **{"Content-Type": "application/octet-stream"})

    def send(self, voice, path: Path, speakers=None, name=None, until: int | None = None) -> dict:
        """Dépose ce fichier en entier, ou jusqu'à `until` octets. Reprend un dépôt ouvert, comme la page."""
        data = path.read_bytes()
        code, made = self.open(voice, name or path.name, data, speakers)
        assert code in (200, 201), (code, made)
        at = made["received"]
        while at < (len(data) if until is None else until):
            code, found = self.chunk(voice, made["id"], at, data[at:min(at + CHUNK, len(data) if until is None else until)])
            assert code == 200, (code, found)
            at = found["received"]
        if until is not None:
            return self.get(voice, made["id"])
        code, found = self.call("POST", f"/api/voices/{voice}/clips/{made['id']}/complete")
        assert code == 200, (code, found)
        return found

    def voice(self, voice) -> dict:
        return self.ok("GET", f"/api/voices/{voice}")

    def get(self, voice, ident) -> dict:
        return next(c for c in self.voice(voice)["clips"] if c["id"] == ident)

    def until(self, voice, ident, state, step=None, seconds=30) -> dict:
        seen = {}

        def check():
            seen.update(self.get(voice, ident))
            return seen["state"] == state and step in (None, seen["step"])
        try:
            wait(check, seconds)
        except AssertionError as error:
            raise AssertionError(f"{error} voulu : {state} {step} ; vu : {seen}") from error
        return seen

    def answer(self, voice, ident, **said) -> dict:
        question = self.get(voice, ident)["question"]
        return self.ok("POST", f"/api/voices/{voice}/clips/{ident}/answer", {"question": question["id"], **said})

    def teach(self, voice, path: Path, people=2, **options) -> dict:
        """Un clip mené au bout : dépôt, « c'est lui » sur la première personne."""
        ident = self.send(voice, path, people, **options)["id"]
        self.until(voice, ident, "question", "speakers")
        self.answer(voice, ident, target=self.get(voice, ident)["question"]["choices"][0]["value"])
        return self.until(voice, ident, "done")

    def passages(self, voice, state="doubt") -> list[dict]:
        found, after = [], ""
        while True:
            page = self.ok("GET", f"/api/voices/{voice}/passages?state={state}&limit=200{after}")
            found += page["items"]
            if not page["next"]:
                return found
            after = f"&after={page['next']}"

    def cancel(self, voice):
        return self.call("POST", f"/api/voices/{voice}/cancel")

    def drop(self, voice):
        return self.call("DELETE", f"/api/voices/{voice}")

    def pause(self, on=True):
        self.ok("PATCH", "/api/queue", {"paused": on})

    def idle(self, seconds=30):
        """Plus rien à calculer pour aucune voix."""
        wait(lambda: not self.site.rows("SELECT 1 FROM voice_requests WHERE status IN ('queued', 'running') UNION SELECT 1 FROM voice_work WHERE status IN ('queued', 'running')"), seconds)


def root(site) -> Path:
    return site.folder / "moteur-voix"


def tree(site, *parts) -> dict[str, str]:
    """Empreinte de chaque fichier du moteur voix d'essai, ou d'un de ses dossiers."""
    base = root(site)
    return {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.joinpath(*parts).rglob("*")) if p.is_file() and not p.is_symlink()}


def videos(site) -> list[str]:
    """Les vidéos encore sur le serveur : dépôts, et scenes/ où le moteur les déplace."""
    return [name for name in tree(site) if name.endswith((".mp4", ".mkv", ".mov"))]


def remains(site, voice, *clips) -> list[str]:
    """Tout ce qui reste d'une voix : dossiers même vides, dépôts de ces clips, lignes de la base."""
    base = root(site)
    found = [str(p) for folder in FOLDERS for p in [base / folder / voice] if p.exists() or p.is_symlink()]
    found += [str(p) for ident in clips for p in (base / "data/00_depots").glob(f"{ident}*")]
    for table, column in (("voices", "id"), ("voice_clips", "voice"), ("voice_work", "voice"), ("voice_answers", "voice"), ("voice_requests", "voice"), ("queue", "ref")):
        found += [f"{table} : {row}" for row in site.rows(f"SELECT * FROM {table} WHERE {column} = ?", voice)]
    return found


def calls(site, *steps) -> list[tuple[str, str]]:
    """(étape, fichier ou scène) finies par le moteur, dans l'ordre."""
    return [(line["step"], line.get("file") or line.get("scene", "")) for line in site.computed()
            if line["event"] == "end" and line["step"] in (steps or ("analysis", "separation", "speakers", "review", "drop"))]


def running(site, step) -> bool:
    """Cette étape a commencé et n'est ni finie ni arrêtée."""
    lines = [line["event"] for line in site.computed() if line.get("step") == step or line["event"] == "boot"]
    return bool(lines) and lines[-1] == "start"


def said(data) -> str:
    return data["detail"] if isinstance(data, dict) else json.dumps(data)
