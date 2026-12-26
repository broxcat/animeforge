#!/usr/bin/env python3
"""Coupe un vrai rendu de film à plusieurs moments et prouve la reprise, par le vrai service et son API.

.venv/bin/python scripts/check-resume.py DOSSIER              vrais modèles, environ 40 min, carte prise
.venv/bin/python scripts/check-resume.py DOSSIER --simulate   moteurs simulés, moins d'une minute, sans carte
.venv/bin/python scripts/check-resume.py DOSSIER --orphan     seulement l'épreuve 9, environ 5 min de carte

DOSSIER, neuf, reçoit une instance jetable : base, compte, certificats, fichiers. Ni le site ni ses données ne sont
touchés. Le film « court » est réduit à 3 plans de 2 s, et ce script donne les accords à la place d'une personne.
Résultats dans DOSSIER/resultats.json, journal du service dans DOSSIER/service.log.
"""

import argparse
import hashlib
import http.client
import json
import os
import signal
import sqlite3
import ssl
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from mesure import board as sheet, lock, temperatures

from animeforge.accounts import Accounts
from animeforge.certs import Certificates
from animeforge.comfy import Comfy
from animeforge.config import Settings
from animeforge.vram import gb, read_vram, usage

ADDRESS, PORT, COOKIE = "127.0.0.1", 8763, "__Host-animeforge"
USER, PASSWORD = "essayeur", "reprise-jetable-7319"  # compte de l'instance jetable, qui n'écoute que cette machine
IDEA = "Une lycéenne attend sous la pluie à un arrêt de bus et partage son parapluie avec un chat errant."
TORCH = "/home/forge/ComfyUI/venv/bin/python"
INTRUDER = ("import time, torch; x = torch.ones(int(6e9), dtype=torch.uint8, device='cuda'); print('pris', flush=True); "
            "time.sleep(900)")


class Api:
    def __init__(self, authority: Path):
        self.context, self.cookie = ssl.create_default_context(cafile=str(authority)), None

    def __call__(self, method, path, body=None):
        connection = http.client.HTTPSConnection(ADDRESS, PORT, timeout=60, context=self.context)
        headers = {"Origin": f"https://{ADDRESS}:{PORT}", "Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        with closing(connection):
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            answer = connection.getresponse()
            data = json.loads(answer.read() or "null")
            if given := answer.getheader("Set-Cookie"):
                self.cookie = given.split(";")[0]
        if answer.status >= 400:
            raise RuntimeError(f"{method} {path} : {answer.status} {data}")
        return data


class Trial:
    def __init__(self, folder: Path, simulate: bool):
        self.folder, self.simulate, self.cases, self.server = folder, simulate, [], None
        os.environ.update(ANIMEFORGE_PROJECTS=str(folder / "projets"), ANIMEFORGE_CONFIG_DIR=str(folder / "acces"),
                          ANIMEFORGE_ADDRESS=ADDRESS)
        if simulate:
            os.environ["ANIMEFORGE_GPU_LOCK"] = str(folder / "gpu.lock")
        self.settings = Settings()
        Accounts(self.settings.config_dir).create(USER, PASSWORD)
        certificates = Certificates(self.settings.tls_dir, self.settings.address, self.settings.name)
        certificates.create_authority()
        certificates.renew_if_due()
        self.api, self.comfy, self.film = Api(certificates.ca), Comfy(self.settings.comfy_url), None
        self.mark = self.last_prompt()

    # --- service

    def start(self) -> float:
        """Lance le vrai service et rend les secondes avant sa première réponse."""
        command = [Path(sys.executable).with_name("animeforge"), "serve", "--host", ADDRESS, "--https-port", PORT,
                   "--http-port", PORT + 1, *(["--simulate", "--simulate-seconds", 1] if self.simulate else [])]
        started = time.monotonic()
        with open(self.folder / "service.log", "ab") as log:
            self.server = subprocess.Popen([str(part) for part in command], stdout=log, stderr=log)
        while time.monotonic() - started < 60:
            if self.server.poll() is not None:
                raise SystemExit(f"le service s'est arrêté : {self.folder / 'service.log'}")
            try:
                if self.api.cookie:
                    self.api("GET", "/api/session")
                else:
                    self.api("POST", "/api/session", {"username": USER, "password": PASSWORD})
                return time.monotonic() - started
            except OSError:
                time.sleep(0.05)
        raise SystemExit("le service ne répond pas")

    def stop(self, how=signal.SIGTERM) -> float:
        started = time.monotonic()
        if self.server and self.server.poll() is None:
            self.server.send_signal(how)
            self.server.wait(180)
        return time.monotonic() - started

    # --- lecture

    def state(self) -> dict:
        return self.api("GET", f"/api/films/{self.film}")

    def until(self, what: str, condition, seconds: float = 1800, step: float = 0.1):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            film = self.state()
            if condition(film):
                return film
            if error := self.api("GET", "/api/queue")["error"]:
                raise RuntimeError(f"en attendant « {what} », la file s'est arrêtée : {error}")
            time.sleep(step)
        raise RuntimeError(f"« {what} » n'est pas arrivé en {seconds:g} s : {film['stage']}, {film['state']}, {film['live']}")

    def files(self) -> dict:
        """Prises finies d'après la base, avec l'empreinte et la date de leur fichier."""
        with closing(sqlite3.connect(self.settings.db_path)) as db:
            rows = db.execute("SELECT step, shot, number, seed, path, seconds FROM takes WHERE project = ? ORDER BY id",
                              (self.film,)).fetchall()
        found = {}
        for step, shot, number, seed, path, seconds in rows:
            file = self.settings.projects_dir / self.film / path
            found[f"{step} {shot} {number}".replace("  ", " ")] = {
                "seed": seed, "sha256": hashlib.sha256(file.read_bytes()).hexdigest(), "date": file.stat().st_mtime_ns,
                "path": path, "seconds": round(seconds, 1)}
        return found

    def last_prompt(self) -> int:
        if self.simulate:
            return 0
        return max((entry["prompt"][0] for entry in self.comfy.json("history?max_items=1").values()), default=-1)

    def prompts(self) -> list[dict]:
        """Calculs que ComfyUI a finis, réussis ou arrêtés, depuis le dernier appel."""
        if self.simulate:
            return []
        new = []
        for entry in self.comfy.json("history?max_items=200").values():
            number, _, workflow, _, targets = entry["prompt"][:5]
            if number > self.mark:
                image = "sampler" in workflow
                new.append({"numero": number, "etape": "image" if image else f"video {targets[0]}",
                            "graine": workflow["sampler" if image else "high"]["inputs"]["seed" if image else "noise_seed"],
                            "fin": entry["status"]["status_str"]})
        self.mark = max([self.mark, *(one["numero"] for one in new)])
        return sorted(new, key=lambda one: one["numero"])

    def card(self) -> dict:
        if self.simulate:
            return {}
        found = usage()
        return {"occupee": found.used, "nos_moteurs": found.ours, "exterieur": found.external}

    # --- épreuves

    def note(self, case: str, expected: str, seen: str, good: bool, **proof):
        self.cases.append({"cas": case, "attendu": expected, "constate": seen, "reussi": good, "preuve": proof})
        (self.folder / "resultats.json").write_text(json.dumps(self.cases, ensure_ascii=False, indent=1) + "\n")
        print(f"\n[{'OK' if good else 'ÉCHEC'}] {case}\n  attendu : {expected}\n  constaté : {seen}", flush=True)

    def cut(self, case: str, kind: str, how=signal.SIGKILL, before_restart=None, after_restart=None):
        """Coupe, relance, attend que la prise coupée soit refaite, et compare."""
        self.prompts()
        live = self.state()["live"] or {}
        before, target = self.files(), f"{kind} {live.get('shot')} {live.get('number')}"
        stopping = self.stop(how)
        held = self.card()
        if before_restart:
            before_restart()
        up, started = self.start(), time.monotonic()
        if after_restart:
            after_restart()
        first = None
        while target not in (after := self.files()):
            film = self.until("reprise", lambda film: True)
            first = first or (time.monotonic() - started if (film["live"] or {}).get("value") else None)
            if film["error"] or time.monotonic() - started > 1200:
                break
            time.sleep(0.1)
        again, done = time.monotonic() - started, self.prompts()
        same = all(after.get(name) == values for name, values in before.items())
        finished = {values["seed"] for values in before.values()}
        redone = [one for one in done if one["graine"] in finished]
        seed = after.get(target, {}).get("seed")
        mine = [one for one in done if one["graine"] == seed]
        full = 1 if kind == "image" else 4
        # Les calculs de la prise refaite sont les derniers ; ceux du mort portent la même graine.
        good = same and target in after and not redone and (self.simulate or len(mine) > full
                                                            and all(o["fin"] == "success" for o in mine[-full:]))
        text = (f"{len(before)} fichiers finis {'inchangés' if same else 'CHANGÉS'} ; {target} refait, graine {seed} ; "
                f"arrêt {stopping:.1f} s, service prêt en {up:.1f} s, calcul reparti en {first or again:.1f} s, "
                f"prise finie en {again:.1f} s")
        if not self.simulate:
            text += (f" ; ComfyUI : {len(mine)} calculs avec cette graine dont {full} pour la refaire, {len(redone)} pour une "
                     f"prise déjà finie ; VRAM laissée {gb(held['occupee'])}, dont nos moteurs "
                     f"{gb(sum(held['nos_moteurs'].values()))} et extérieur {gb(held['exterieur'])}")
        self.note(case, "rien de fini n'est refait ; prise coupée refaite avec la même graine", text, good,
                  avant=before, apres=after, calculs=done, carte_apres_arret=held)
        return target

    def prepare(self, shots: int = 3, seconds: float = 2):
        self.start()
        self.film = self.api("POST", "/api/films", {"idea": IDEA, "length": "short"})["id"]
        film = self.until("storyboard", lambda film: film["state"] in ("waiting", "blocked"), 600)
        if film["state"] == "blocked":
            raise SystemExit(f"storyboard refusé : {film['error']}")
        for plan in film["plans"][shots:]:
            film = self.api("DELETE", f"/api/films/{self.film}/shots/{plan['id']}?revision={film['revision']}")
        for plan in film["plans"]:
            film = self.api("PATCH", f"/api/films/{self.film}/shots/{plan['id']}",
                            {"revision": film["revision"], "duration": seconds, "lines": []})
        self.shots = [plan["id"] for plan in film["plans"]]
        print(f"film {self.film}, plans {', '.join(self.shots)} de {seconds:g} s", flush=True)
        self.api("POST", f"/api/films/{self.film}/approve", {"stage": "storyboard", "revision": film["revision"]})

    @staticmethod
    def running(kind: str, done: int, value: int = 2):
        def check(film):
            live, takes = film["live"] or {}, sum(len(plan[f"{kind}s"]) for plan in film["plans"])
            return live.get("kind") == kind and live["value"] >= value and live["value"] < live["max"] and takes >= done
        return check

    def run(self):
        self.prepare()
        self.until("3e image commencée", self.running("image", 2), step=0.03)
        cut_image = self.cut("1. kill -9 pendant une image", "image")

        self.until("images finies", lambda film: film["stage"] == "images" and film["state"] == "waiting")
        self.between()
        self.until("2e vidéo commencée", self.running("video", 1))
        cut_video = self.cut("2. kill -9 pendant une vidéo", "video")
        self.failed_shot()
        self.until("3e vidéo dans le modèle LOW", self.running("video", 2, 4))
        self.cut("4. SIGTERM pendant une vidéo", "video", signal.SIGTERM)
        film = self.until("film monté", lambda film: film["state"] in ("done", "blocked"))
        self.finished(film)
        if not self.simulate:
            self.intruder()
        self.api("POST", f"/api/films/{self.film}/shots/{self.shots[0]}/takes", {"kind": "video"})
        self.orphan()
        self.stop()
        if not self.simulate:
            self.same_without_cut(cut_image, cut_video)

    def run_orphan(self):
        """Un seul plan, de 5 s : l'étape la plus longue, donc l'arrêt le plus lent."""
        self.prepare(1, 5)
        film = self.until("images finies", lambda film: film["stage"] == "images" and film["state"] == "waiting")
        self.api("POST", f"/api/takes/{film['plans'][0]['images'][0]['id']}/choose")
        self.api("POST", f"/api/films/{self.film}/approve", {"stage": "images", "revision": film["revision"]})
        self.orphan()
        self.stop()

    def orphan(self):
        """File en pause, AnimeForge tué pendant une vidéo : le calcul resté dans ComfyUI est arrêté dès la relance."""
        self.until("vidéo en cours", self.running("video", 0, 1))
        self.api("PATCH", "/api/queue", {"paused": True})
        before, journal = self.files(), self.folder / "service.log"
        self.stop(signal.SIGKILL)
        killed, size = time.monotonic(), journal.stat().st_size
        left = [] if self.simulate else self.comfy._orphans()
        held, up = self.card(), self.start()
        ready, watched, stopped, hottest = time.monotonic() - killed, None, None, 0.0
        while not self.simulate and stopped is None and time.monotonic() - killed < 300:
            hottest = max(hottest, temperatures()["junction"])
            if watched is None and "température surveillée" in journal.read_bytes()[size:].decode(errors="replace"):
                watched = time.monotonic() - killed
            if not self.comfy._orphans():
                stopped = time.monotonic() - killed
            time.sleep(0.05)
        time.sleep(3)  # la file doit rester en pause
        freed = self.card()
        while not self.simulate and freed["occupee"] > 1.5e9 and time.monotonic() - killed < 300:
            time.sleep(0.1)
            freed = self.card()
        back = time.monotonic() - killed  # déchargement compris
        queue, film = self.api("GET", "/api/queue"), self.state()
        good = queue["paused"] and not queue["error"] and film["live"] is None and self.files() == before
        text = f"service prêt {ready:.1f} s après la mort ; file toujours en pause, rien de recalculé : {'oui' if good else 'NON'}"
        if not self.simulate:
            good = (good and len(left) == 1 and watched is not None and stopped is not None
                    and freed["occupee"] < 1.5e9)
            seen = [f"{value:.1f} s" if value is not None else "JAMAIS" for value in (watched, stopped)]
            text += (f" ; {len(left)} calcul orphelin ; température de nouveau surveillée {seen[0]} après la mort, calcul "
                     f"arrêté {seen[1]} après ; point chaud {hottest:.0f} °C au plus ; VRAM {gb(held['occupee'])} puis "
                     f"{gb(freed['occupee'])}, rendue {back:.1f} s après la mort")
        self.note("9. kill -9 pendant une vidéo, file en pause", "le calcul orphelin est arrêté sans reprendre la file",
                  text, good, carte_apres_mort=held, carte_a_la_fin=freed)

    def between(self):
        """Les images finies, les vidéos approuvées, aucune commencée. L'image du 3e plan est abîmée au passage."""
        film = self.state()
        for plan in film["plans"]:
            self.api("POST", f"/api/takes/{plan['images'][0]['id']}/choose")
        self.prompts()
        before = self.files()
        self.api("POST", f"/api/films/{self.film}/approve", {"stage": "images", "revision": film["revision"]})
        self.stop(signal.SIGKILL)
        held = self.card()
        self.broken = self.settings.projects_dir / self.film / before[f"image {self.shots[2]} 1"]["path"]
        self.healthy = self.broken.read_bytes()
        after = self.files()
        up, started = self.start(), time.monotonic()
        film = self.until("première vidéo", self.running("video", 0, 1))
        first, done = time.monotonic() - started, self.prompts()
        self.broken.write_bytes(b"image abimee pour l'essai")
        images = [one for one in done if one["etape"] == "image"]
        good = before == after and not images and film["live"]["shot"] == self.shots[0]
        text = (f"{len(before)} images {'inchangées' if before == after else 'CHANGÉES'} ; première vidéo "
                f"({film['live']['shot']}) au calcul {first:.1f} s après le démarrage du service ({up:.1f} s)")
        if not self.simulate:
            text += (f" ; ComfyUI : {len(images)} image recalculée ; VRAM laissée {gb(held['occupee'])}, extérieur "
                     f"{gb(held['exterieur'])}")
        self.note("3. kill -9 entre les images et les vidéos", "aucune image refaite, les vidéos commencent", text, good,
                  avant=before, apres=after, calculs=done, carte_apres_arret=held)

    def failed_shot(self):
        """Le 3e plan a une image illisible : lui seul échoue, puis lui seul est repris."""
        film = self.until("film bloqué", lambda film: film["state"] == "blocked")
        before, wrong = self.files(), [plan["id"] for plan in film["plans"] if plan["error"]]
        videos = [name for name in before if name.startswith("video")]
        self.prompts()
        self.broken.write_bytes(self.healthy)
        self.api("POST", f"/api/films/{self.film}/resume")
        film = self.until("reprise du plan", self.running("video", 2, 1))
        after = self.files()
        good = (wrong == [self.shots[2]] and len(videos) == 2 and film["live"]["shot"] == self.shots[2]
                and all(before[name] == after[name] for name in videos))
        self.note("5. Un plan en échec", "les autres vidéos se font ; « reprendre » ne refait que lui",
                  f"en échec : {', '.join(wrong)} ; {len(videos)} vidéos finies malgré lui ; repris : "
                  f"{film['live']['shot']} seul", good, avant=before, apres=after, erreur=film["error"])

    def finished(self, film):
        if film["state"] != "done":
            return self.note("7. Film final", "monté", f"{film['state']} : {film['error']}", False)
        files = self.files()
        path = self.settings.projects_dir / self.film / files["film 1"]["path"]
        probe = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-show_entries",
             "frame=pts_time", "-of", "json", path], capture_output=True, text=True, check=True).stdout)
        streams, times = probe["streams"], [float(frame["pts_time"]) for frame in probe["frames"]]
        gaps = {round(b - a, 4) for a, b in zip(times, times[1:])}
        video, seconds = streams[0], float(probe["format"]["duration"])
        wanted = sum(plan["videos"][-1]["duration"] for plan in film["plans"])
        good = ([s["codec_type"] for s in streams] == ["video"] and (video["width"], video["height"]) == (832, 480)
                and video["avg_frame_rate"] == video["r_frame_rate"] == "16/1" and gaps == {0.0625}
                and abs(seconds - wanted) < 0.01)
        self.note("7. Film final", "832x480, 16 images/s constantes, sans audio, durée = somme des plans",
                  f"{video['width']}x{video['height']}, {video['r_frame_rate']} images/s, écarts entre images {gaps}, "
                  f"pistes {[s['codec_type'] for s in streams]}, {len(times)} images, {seconds:.4f} s pour {wanted:.4f} "
                  f"attendues", good, fichier=str(path), prises=files)
        sheet(path, self.folder / "planche-film.png", len(times))

    def intruder(self):
        """Un programme extérieur prend 6 Go : la file attend, puis repart seule quand il s'arrête."""
        other = subprocess.Popen([TORCH, "-c", INTRUDER], stdout=subprocess.PIPE)
        try:
            other.stdout.readline()
            self.until("carte rendue par nos moteurs", lambda film: True)
            asked = time.monotonic()
            before = len(self.files())
            self.api("POST", f"/api/films/{self.film}/shots/{self.shots[0]}/takes", {"kind": "video"})
            queue = {}
            while not queue.get("waiting") and time.monotonic() - asked < 120:
                queue = self.api("GET", "/api/queue")
                time.sleep(0.1)
            waited, held = time.monotonic() - asked, self.card()
            time.sleep(40)  # au moins un nouvel essai, toutes les 30 s
            still, film = self.api("GET", "/api/queue"), self.state()
            patient = bool(still["waiting"]) and not still["error"] and not film["error"]
        finally:
            other.kill()
            other.wait()
        freed = time.monotonic()
        self.until("vidéo repartie seule", self.running("video", 3, 1))
        again = time.monotonic() - freed
        self.until("vidéo finie", lambda film: film["state"] == "done")
        good = patient and "programme" in (queue["waiting"] or "") and len(self.files()) == before + 1
        self.note("6. Programme extérieur", "la file attend et le dit, puis repart seule",
                  f"« {queue['waiting']} » après {waited:.1f} s ; toujours en attente 40 s plus tard : "
                  f"{'oui' if patient else 'NON'} ; extérieur mesuré {gb(held['exterieur'])} ; premier pas de calcul "
                  f"{again:.1f} s après la fin du programme, sans aucune action", good, carte=held)

    def same_without_cut(self, *targets):
        """Les prises coupées puis refaites, recalculées ici d'une traite avec la même graine."""
        from animeforge.engines.base import Job
        from animeforge.engines.real import real_engines

        files, engines, lines, good = self.files(), real_engines(self.settings), [], True
        arbiter = lock(self.settings.gpu_lock, minutes=60)
        try:
            for target in targets:
                kind, shot, number = target.split()
                with closing(sqlite3.connect(self.settings.db_path)) as db:
                    db.row_factory = sqlite3.Row
                    take = db.execute("SELECT * FROM takes WHERE project = ? AND step = ? AND shot = ? AND number = ?",
                                      (self.film, kind, shot, number)).fetchone()
                    source = db.execute("SELECT path FROM takes WHERE id = ?", (take["source"],)).fetchone()
                used = json.loads(take["settings"])
                out = self.folder / f"sans-coupure{Path(take['path']).suffix}"
                arbiter.use(getattr(engines, kind)).run(Job(
                    kind, take["prompt"], take["seed"], out,
                    source and self.settings.projects_dir / self.film / source["path"],
                    params={key: used[key] for key in ("width", "height", "frames") if key in used}))
                same = hashlib.sha256(out.read_bytes()).hexdigest() == files[target]["sha256"]
                good &= same
                lines.append(f"{target} : {'identique' if same else 'DIFFÉRENT'} ({files[target]['sha256'][:16]})")
        finally:
            arbiter.__exit__(None, None, None)
        self.note("8. Prise coupée puis refaite", "même fichier, à l'octet, que la même graine sans coupure",
                  " ; ".join(lines), good)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, metavar="dossier")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--orphan", action="store_true")
    args = parser.parse_args()
    args.folder = args.folder.resolve()
    if args.folder.exists() and any(args.folder.iterdir()):
        parser.error("DOSSIER doit être neuf ou vide")
    args.folder.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("interrompu"))  # arrête aussi le service d'essai
    trial = Trial(args.folder, args.simulate)
    if not args.simulate:
        print(f"VRAM au départ : {gb(read_vram().used)}", flush=True)
    try:
        trial.run_orphan() if args.orphan else trial.run()
    finally:
        trial.stop()
    failed = [case["cas"] for case in trial.cases if not case["reussi"]]
    print(f"\n{len(trial.cases) - len(failed)} cas réussis sur {len(trial.cases)}")
    if failed:
        raise SystemExit("en échec : " + ", ".join(failed))


if __name__ == "__main__":
    main()
