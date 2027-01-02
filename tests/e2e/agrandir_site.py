"""« Agrandir » par l'API, comme la page (AF-35). Écrit d'après docs/api.md."""

import hashlib
from pathlib import Path

from comptes import ADMIN, Person, access
from films import wait

MB, CHUNK = 1 << 20, 8_000_000
ANIME = ("animevideov3", "x4plus-anime", "v2-xsx2", "v2-xsx4")
REAL = ("general", "x4plus", "x2plus")
OVER = ("done", "failed", "cancelled")


class Upscaler(Person):
    @classmethod
    def of(cls, person: Person):
        return cls(person.site, person.name, person.uid, person.cookie, person.source)

    @classmethod
    def admin(cls, site):
        uid = access(site, "SELECT uid FROM accounts WHERE role = 'admin'")[0][0]
        return cls(site, "essayeur", uid, site.token(source=ADMIN), ADMIN)

    def open(self, name, data: bytes, **more):
        return self.call("POST", "/api/upscales", {"name": name, "size": len(data), "head": hashlib.sha256(data[:MB] + data[-MB:]).hexdigest(), **more})

    def chunk(self, video, offset, data: bytes):
        return self.call("PUT", f"/api/upscales/{video}/chunk?offset={offset}", data, **{"Content-Type": "application/octet-stream"})

    def drop(self, path: Path, name=None) -> dict:
        """Dépose ce fichier ; rend la vidéo contrôlée, prête ou refusée."""
        data = path.read_bytes()
        code, made = self.open(name or path.name, data)
        assert code in (200, 201), (code, made)
        at = made["received"]
        while at < len(data):
            code, found = self.chunk(made["id"], at, data[at:at + CHUNK])
            assert code == 200, (code, found)
            at = found["received"]
        self.ok("POST", f"/api/upscales/{made['id']}/complete")
        return self.checked(made["id"])

    def checked(self, video) -> dict:
        return wait(lambda: (v := self.video(video))["state"] in ("ready", "refused") and v, 60, "contrôle du fichier")

    def ready(self, path: Path, name=None) -> dict:
        found = self.drop(path, name)
        assert found["state"] == "ready", (path.name, found["code"], found["error"])
        return found

    def video(self, video) -> dict:
        return self.ok("GET", f"/api/upscales/{video}")

    def estimate(self, video, resolution="1080p", **more) -> dict:
        return self.ok("POST", f"/api/upscales/{video}/estimate", {"resolution": resolution, **more})

    def ask(self, video, model="animevideov3", resolution="1080p", **more):
        return self.call("POST", f"/api/upscales/{video}/renders", {"model": model, "resolution": resolution, **more})

    def launch(self, *args, **more) -> dict:
        code, job = self.ask(*args, **more)
        assert code == 201, (code, job)
        return job

    def act(self, job, action, query=""):
        return self.call("POST", f"/api/upscales/jobs/{job['id']}/{action}{query}")

    def job(self, job) -> dict | None:
        return next((j for j in self.video(job["video"])["renders"] if j["id"] == job["id"]), None)

    def until(self, job, *states, phase=None, seconds=60) -> dict:
        seen = {}

        def check():
            seen.update(self.job(job))
            assert seen["state"] in states or seen["state"] not in OVER, (states, seen["state"], seen["error"])
            return seen["state"] in states and phase in (None, seen["phase"])
        wait(check, seconds, f"voulu : {states} {phase}")
        return seen

    def fetch(self, job, folder: Path, side=None) -> Path:
        path = f"/api/upscales/jobs/{job['id']}/file?download=1" if side is None else f"/api/upscales/samples/{job['id']}/{side}"
        code, _, data = self.raw("GET", path)
        assert code == 200, (code, data[:300])
        out = folder / f"{job['id']}-{side or 'sortie'}.{job.get('container', 'mp4')}"
        out.write_bytes(data)
        return out

    def sample(self, video, *models, resolution="1080p", start_s=0, **more):
        return self.call("POST", f"/api/upscales/{video}/samples", {"models": list(models), "resolution": resolution, "start_s": start_s, **more})

    def sampled(self, video, seconds=60) -> dict:
        def check():
            found = self.video(video)["sample"]
            return all(i["state"] in OVER for i in (found["original"], *found["items"])) and found
        return wait(check, seconds, "essai jamais fini")


def home(site) -> Path:
    return site.folder / "projets/upscales"


def kept(site, *parts) -> dict[str, str]:
    """Empreinte de chaque fichier d'« Agrandir », ou de ceux d'une vidéo."""
    base = home(site).joinpath(*parts)
    return {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.rglob("*")) if p.is_file()}


def chunks(site, *models) -> list[str]:
    """Morceaux finis par le moteur, dans l'ordre : « vidéo modèle résolution première-dernière »."""
    return [line["prompt"] for line in site.computed() if line["event"] == "end" and line.get("step") == "upscale" and (not models or line["shot"] in models)]
