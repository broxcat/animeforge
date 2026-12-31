"""Moteur voix : les étapes de moteur-voix/, chacune dans son propre environnement, sous la protection d'AnimeForge.

Une étape est une commande qui peut durer longtemps et créer des enfants. `protect` la surveille comme une seule unité
du gardien : limite de 272 W et VRAM contrôlées avant, débordement en RAM, pause et coupure thermiques pendant, arbre
de processus tué en entier à la fin. `scripts/check-voice-engine.py` s'en sert aussi, avec un relevé en plus.
"""

import json
import os
import re
import signal
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

from animeforge import thermal, vram
from animeforge.comfy import Comfy
from animeforge.config import Settings
from animeforge.engines.base import Cancelled, Engine, Job, Outage, Overheated, Result
from animeforge.thermal import power_cap

ANIMEFORGE = Path(__file__).resolve().parents[3]
REFUSED = 125  # commande coupée et non relancée
LEFT = 10  # secondes laissées aux enfants une fois la commande finie
SPILL = 5  # secondes de débordement en RAM tolérées
COLUMNS = ("vram_carte", "vram_programme", "deborde", "processus")
OFFLINE = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "UV_OFFLINE": "1"}
OK, FAILED, ASK = 0, 1, 3  # codes de sortie des étapes
VOICE, SCENE = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*"), re.compile(r"[0-9a-f]{64}")
STEP_DONE = re.compile(r"(\d+)/(\d+) \[")  # barre d'avancement de la séparation


def own_env() -> dict[str, str]:
    """Sans trace du Python d'AnimeForge : uv installerait dans le dossier que dit VIRTUAL_ENV."""
    env = {key: value for key, value in os.environ.items() if key not in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")}
    env["PATH"] = os.pathsep.join(part for part in env.get("PATH", os.defpath).split(os.pathsep)
                                  if Path(part) != ANIMEFORGE / ".venv/bin")
    return env | OFFLINE


class Tree:
    """La commande et tous ses descendants : par la marque qu'ils héritent, et par leur parent s'ils l'ont effacée.

    Ceux déjà vus le restent après la mort de leur parent ; l'heure de départ évite de viser un numéro repris.
    """

    def __init__(self, name: str):
        self.mark, self.main = f"{name}-{os.getpid()}", None
        self.seen: dict[int, str] = {}  # PID et heure de départ, d'après le noyau
        self.count = 0  # tous ceux qui ont existé
        self.lock = threading.Lock()  # le gardien cherche sa cible pendant que `protect` surveille

    def start(self, command: list[str], cwd: Path, out=None):
        """`out` : fichier qui reçoit tout ce que la commande affiche ; sinon, le terminal."""
        self.main = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", *command], cwd=cwd, stdin=subprocess.DEVNULL,
                                     stdout=out, stderr=out, start_new_session=True,
                                     env=own_env() | {vram.MARK: self.mark})

    def pids(self) -> list[int]:
        """Les vivants, chaque parent avant ses enfants."""
        with self.lock:
            return self._pids()

    def _pids(self) -> list[int]:
        waiting = sorted({*vram.our_processes().get(self.mark, []), *self.seen})
        if self.main and self.main.poll() is None:
            waiting.insert(0, self.main.pid)
        found = {}
        while waiting:
            pid = waiting.pop(0)
            if pid in found:
                continue
            try:
                stat = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
                if self.seen.get(pid, stat[19]) != stat[19]:
                    del self.seen[pid]
                    continue
                children = [int(child) for file in Path(f"/proc/{pid}/task").glob("*/children")
                            for child in file.read_text().split()]
            except OSError:  # terminé entre-temps
                continue
            found[pid], self.count = stat[0] not in "ZX", self.count + (pid not in self.seen)
            self.seen[pid] = stat[19]
            waiting += children
        for pid in self.seen.keys() - found.keys():
            del self.seen[pid]
        return [pid for pid, living in found.items() if living]

    @staticmethod
    def send(pids: list[int], number: int):
        for pid in pids:
            try:
                os.kill(pid, number)
            except ProcessLookupError:
                pass

    def aim(self) -> int | None:
        """Cible du gardien, qui ne tue qu'un processus par relevé et n'appelle ceci que pour couper.

        Tous les autres sont donc tués ici. Le premier est figé avant : 03_smoke_test.py lancerait le test suivant dès
        que son worker meurt.
        """
        alive = self.pids()
        self.send(alive[:1], signal.SIGSTOP)
        self.send(alive[1:], signal.SIGKILL)
        return alive[0] if alive else None

    def kill(self):
        end = time.monotonic() + 20
        while alive := self.pids():
            if time.monotonic() > end:
                raise RuntimeError(f"processus encore vivants : {alive}")
            self.send(alive[:1], signal.SIGSTOP)
            self.send(alive[1:] + alive[:1], signal.SIGKILL)
            time.sleep(0.05)


class Program(Engine):
    """Une commande qui passe par l'arbitre du GPU. Son modèle n'est chargé que par elle, pendant `protect`."""

    def __init__(self, name: str, needed: int, comfy: Comfy | None = None):
        self.model, self.needed, self.comfy, self.tree = name, needed, comfy, Tree(name)

    def load(self):
        self.comfy = self.comfy or Comfy()
        if self.needed:
            self.comfy.reclaim()
        self.check()

    def check(self):
        """Aucun calcul de ComfyUI, même pour une étape sur processeur : jamais une voix pendant un rendu."""
        waiting = self.comfy.json("queue")
        if waiting["queue_running"] or waiting["queue_pending"]:
            raise Outage("ComfyUI calcule déjà : l'étape voix n'est pas lancée. Attends la fin de ce calcul.")
        if self.needed:
            vram.require_vram(self.needed, self.model)

    def unload(self):
        self.tree.kill()

    def run(self, job):
        raise NotImplementedError


class Freeze:
    """Pause en cours de commande : l'arbre est figé jusqu'au refroidissement."""

    def __init__(self, guard, tree: Tree, paused=None):
        self.guard, self.tree, self.paused, self.since = guard, tree, paused, None

    def step(self, alive: list[int]):
        guard, limits = self.guard, self.guard.limits
        if self.since is None:
            if not guard.hot:
                return
            self.since, self.debut, self.before = time.monotonic(), thermal.now_text(), guard.last
            guard._tell("pause : commande figée", debut=self.debut)
        elif guard.cool_for >= limits.cool_seconds:
            guard.hot, guard.hot_since = False, None
            self.tree.send(alive[::-1], signal.SIGCONT)
            self.end(True)
            return
        elif time.monotonic() - self.since > limits.wait + limits.cool_seconds:
            raise Overheated(f"La carte graphique reste à {guard.last:.0f} °C commande figée. Vérifie son "
                             "refroidissement.")
        self.tree.send(alive, signal.SIGSTOP)  # à chaque tour : un enfant a pu naître pendant l'arrêt
        if self.paused:
            self.paused("pause", guard.last)

    def end(self, resumed: bool = False):
        if self.since is None:
            return
        spent, self.since = time.monotonic() - self.since, None
        self.guard.stopped += spent
        self.guard._tell("reprise après pause" if resumed else "pause interrompue", secondes=round(spent, 1),
                         cause="pause", debut=self.debut, avant=self.before, reprise=resumed)
        if self.paused:
            self.paused(None, self.guard.last)


def measure(alive: list[int]) -> dict[str, int]:
    clients = {ident: info for pid in alive for ident, info in vram.clients(pid).items()}.values()
    held, asked = (sum(vram._bytes(info, f"drm-{kind}-vram") for info in clients) for kind in ("resident", "total"))
    return dict(zip(COLUMNS, (vram.read_vram().used, held, asked - held, len(alive))))


class Watch:
    """Ce que `protect` raconte pendant la commande. Un banc y branche son relevé ; ici, rien n'est écrit."""

    failed: str | None = None  # une cause : le relevé est en panne, la commande est arrêtée

    def note(self, line: dict):
        """Une ligne au lancement, une à la fin."""

    def phase(self, name: str):
        """« calcul » ou « repos »."""

    def sample(self, values: dict):
        """Mesures du moment, environ 10 fois par seconde."""

    def figures(self, began: float) -> dict:
        """Mesures à ajouter au résultat, depuis cette heure."""
        return {}


def protect(program: Program, command: list[str], cwd: Path, guard: thermal.Guard, watch: Watch | None = None,
            once: bool = False, out=None, cancelled=None, paused=None) -> tuple[int, dict]:
    """Exécute la commande comme une seule unité du gardien. Rend son code et ses mesures.

    `once` : après une coupure thermique, elle n'est pas relancée et le code est REFUSED.
    """
    tree, watch = program.tree, watch or Watch()
    peaks, launches, began, hottest = dict.fromkeys(COLUMNS, 0), [], time.time(), 0.0
    stopped, cuts = guard.stopped, guard.cuts

    def work() -> int:
        nonlocal hottest
        if launches and once:
            return REFUSED
        watts = power_cap()
        program.check()
        guard.check()
        launches.append(time.monotonic())
        watch.note({"lancement": len(launches), "commande": command, "power1_cap_watts": watts,
                    "vram_libre": vram.read_vram().free, "heure": thermal.now_text()})
        watch.phase("calcul")
        freeze, finished, spilling = Freeze(guard, tree, paused), None, None
        try:
            tree.start(command, cwd, out)
            while True:
                code, alive = tree.main.poll(), tree.pids()
                if code is not None and not alive:
                    break
                guard.check()  # coupure, capteur muet ou gardien bloqué
                hottest = max(hottest, guard.last)
                if watch.failed:
                    raise RuntimeError(watch.failed)
                if cancelled and cancelled():
                    raise Cancelled("demande annulée")
                freeze.step(alive)
                now = time.monotonic()
                if code is not None and freeze.since is None:
                    finished = finished or now
                    if now - finished > LEFT:
                        thermal.log.warning("commande finie, %d processus restants arrêtés", len(alive))
                        tree.kill()
                values = measure(alive)
                watch.sample(values)
                for key, value in values.items():
                    peaks[key] = max(peaks[key], value)
                if values["deborde"] <= vram.SPILL_TOLERANCE:
                    spilling = None
                elif now - (spilling := spilling or now) > SPILL:
                    raise vram.spill_shortage(values["deborde"], program.model)
                time.sleep(0.1)
            if code:
                guard.check()  # tuée par le gardien entre deux tours : ce n'est pas son propre échec
            return code
        finally:
            tree.kill()
            freeze.end()
            watch.phase("repos")

    code = guard.unit(work, lambda: tree.aim, lambda cancelled: tree.kill(), cancelled, paused)
    code = 128 - code if code < 0 else code
    result = {"code": code, "secondes": round(time.time() - began, 1), **peaks, "processus_vus": tree.count,
              "lancements": len(launches), "coupures": guard.cuts - cuts,
              "pause_secondes": round(guard.stopped - stopped, 1), "point_chaud_max": hottest or None,
              **watch.figures(began)}
    watch.note(result)
    guard.unit(lambda: None, lambda: None, lambda cancelled: None, cancelled, paused)  # carte rendue froide
    return code, result


def checked(name: str, value, rule: re.Pattern) -> str:
    if not isinstance(value, str) or not rule.fullmatch(value):
        raise ValueError(f"étape voix : « {name} » incorrect")
    return value


class VoiceStep(Program):
    """Une étape de moteur-voix/. `Job.params` : voice, scene, et ce que `answers` transmet.

    Rend le rapport JSON de l'étape dans `Result.text`, avec ses mesures dans « measures ». Une question à poser n'est
    pas un échec : status vaut « question ». Une scène déjà faite est sautée par l'étape elle-même.
    """

    script: str
    answers: tuple[str, ...] = ()  # réponses transmises à l'étape

    def __init__(self, settings: Settings, comfy: Comfy | None = None):
        super().__init__(f"voix-{Path(self.script).stem}", type(self).needed, comfy or Comfy(settings.comfy_url))
        self.folder = settings.voice_dir

    def command(self, job: Job, report: Path) -> list[str]:
        """Sans shell, et chaque valeur collée à son option : un texte libre n'est jamais pris pour une option."""
        params = job.params
        return ["python3", f"scripts/{self.script}", f"--voice={checked('voice', params['voice'], VOICE)}",
                f"--scene={checked('scene', params['scene'], SCENE)}", f"--report={report}",
                *(f"--{name}={params[name]}" for name in self.answers if params.get(name) is not None)]

    def run(self, job: Job) -> Result:
        logs = self.folder / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        report, journal = logs / f"{self.model}.json", logs / f"{self.model}.log"
        report.unlink(missing_ok=True)  # jamais le rapport d'un autre calcul
        with open(journal, "wb") as out:
            code, measures = protect(self, self.command(job, report), self.folder, thermal.guard(),
                                     Progress(journal, job), True, out, job.cancelled, job.paused)
        if measures["coupures"]:
            raise Overheated("La carte graphique a atteint la température de coupure pendant une étape voix : le calcul "
                             "est arrêté et n'est pas relancé. Vérifie son refroidissement avant de reprendre.")
        try:
            found = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            found = {}
        if code not in (OK, ASK) or found.get("status") not in ("ok", "question"):
            raise RuntimeError(found.get("error") or f"L'étape voix s'est arrêtée sans rapport (code {code}). "
                                                     f"Journal : {journal}")
        return Result(text=json.dumps(found | {"measures": measures}, ensure_ascii=False))


class Progress(Watch):
    """Avancement lu dans le journal de l'étape, une fois par seconde."""

    def __init__(self, journal: Path, job: Job):
        self.journal, self.job, self.due, self.seen = journal, job, 0.0, None

    def sample(self, values: dict):
        if not self.job.progress or time.monotonic() < self.due:
            return
        self.due = time.monotonic() + 1
        with open(self.journal, "rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - 2000))
            found = STEP_DONE.findall(file.read().decode("utf-8", "replace"))
        if found and found[-1] != self.seen:
            self.seen = found[-1]
            self.job.progress(*map(int, self.seen))


class AnalysisEngine(VoiceStep):
    """Piste, extraction du son et zones de parole d'un clip déposé. Processeur seulement, sous le verrou de la carte.

    `Job.params` : voice, lang, name (texte libre), source, scene, et track quand la question a été posée.
    """

    script = "voice.py"

    def command(self, job, report):
        params = job.params
        name, source = params["name"], str(Path(params["source"]).absolute())
        if not isinstance(name, str) or any(unicodedata.category(char) == "Cc" for char in name):
            raise ValueError("étape voix : le nom contient un caractère interdit")
        track = params.get("track")
        return ["python3", f"scripts/{self.script}", "take", checked("voice", params["voice"], VOICE),
                f"--lang={checked('lang', params['lang'], re.compile('[a-z]{3}'))}", f"--character={name}",
                f"--source={source}", f"--digest={checked('scene', params['scene'], SCENE)}",
                *([] if track is None else [f"--track={int(track)}"]), f"--report={report}"]


class SeparationEngine(VoiceStep):
    script = "05_separate.py"
    needed = 8_000_000_000  # mesuré : 4,2 Go sur la carte à 2 min, 15 min et 45 min (AF-43)


class SpeakersEngine(VoiceStep):
    """Sur processeur, donc sans VRAM exigée ; elle garde quand même le verrou de la carte.

    `target` ne vient que d'une personne : l'étape en apprend les références. `forget` : oublier ce choix et le reposer.
    """

    script = "06_segment.py"
    answers = ("speakers", "target")

    def command(self, job, report):
        return super().command(job, report) + (["--forget"] if job.params.get("forget") else [])


class ReviewEngine(VoiceStep):
    """Verdicts donnés à l'écoute. `Job.params` : voice, verdicts [{segment, validated, emotion}]."""

    script = "06_review.py"

    def command(self, job, report):
        voice = checked("voice", job.params["voice"], VOICE)
        verdicts = report.with_suffix(".verdicts.json")
        verdicts.write_text(json.dumps(job.params["verdicts"], ensure_ascii=False), encoding="utf-8")
        return ["python3", f"scripts/{self.script}", f"--voice={voice}", f"--verdicts={verdicts}", f"--report={report}"]


class DropEngine(VoiceStep):
    """Retire un clip d'une voix, avec ses passages et ses références. `Job.params` : voice, scene."""

    script = "voice.py"

    def command(self, job, report):
        return ["python3", f"scripts/{self.script}", "drop", checked("voice", job.params["voice"], VOICE),
                f"--digest={checked('scene', job.params['scene'], SCENE)}", f"--report={report}"]
