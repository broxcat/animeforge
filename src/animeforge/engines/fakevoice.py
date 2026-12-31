"""Moteur voix simulé : les étapes d'un clip, avec les mêmes dossiers, fichiers, questions et rapports que le vrai.

Chaque clip dure 70 s et contient 14 passages de 5 s, dits à tour de rôle. Une personne est une note : on l'entend, et
elle est la même d'un clip à l'autre. La première personne entendue change selon le clip.

Le scénario est dans le nom du fichier du clip (`Job.params["file"]`, sinon le nom de `source`) ; plusieurs mots
peuvent s'y suivre, par exemple « episode-pistes-doutes.mkv » :

- `pistes` : deux pistes audio, la question « track » est posée ;
- `panne-analyse`, `panne-separation`, `panne-decoupage` : cette étape échoue ; avec `une-fois`, la première fois
  seulement ;
- `doutes` : presque tous les passages de la personne sont à écouter ;
- `silence` : aucun passage assez long, donc aucune question ;
- `absent` : la reconnaissance automatique ne trouve la personne nulle part ;
- `reserve` : un passage de la personne est une réplique de test.

Ces moteurs n'écrivent jamais dans le vrai moteur voix : un dossier qui contient .venv-prep est refusé. Sans dossier
donné, ils en prennent un temporaire. Ils ne calculent aucune ressemblance : ils comparent des notes.
"""

import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import tempfile
import wave
import weakref
import zlib
from array import array
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from animeforge.engines.base import Job, Result
from animeforge.engines.fake import FakeEngine

RATE, PASSAGE, MOST = 8000, 5, 14  # Hz, secondes, passages par clip
NOTES = (131, 196, 294, 440, 165, 247, 370)  # Hz, une par personne
NEEDED = 5  # références exigées pour reconnaître la personne seule
NONE = "none"
EMOTIONS = ("neutre", "colère", "cri", "chuchotement", "rire", "joie", "tristesse")  # celles de config.yaml
HEADER = ("fichier", "début", "fin", "émotion", "scene_id")


def write_text(path: Path, text: str, encoding: str = "utf-8"):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


def write_json(path: Path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_wav(path: Path, samples: array):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())


class Scratch:
    """Dossier temporaire, créé au premier usage et effacé avec les moteurs qui s'en servent."""

    def __init__(self):
        self._path = None

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = Path(tempfile.mkdtemp(prefix="animeforge-voix-"))
            weakref.finalize(self, shutil.rmtree, self._path, True)
        return self._path


@lru_cache
def tone(frequency: float) -> array:
    """Un passage : la note, coupée en syllabes, puis un court silence."""
    step = 2 * math.pi * frequency / RATE
    return array("h", (int(9000 * math.sin(step * i) * abs(math.sin(2 * math.pi * i / RATE)))
                       if i < (PASSAGE - 0.3) * RATE else 0 for i in range(PASSAGE * RATE)))


class FakeVoiceStep(FakeEngine):
    """Fichiers et rapports communs. `Result.text` a la forme de common/step.py."""

    size, breaks = 0, ""  # `breaks` : mot du scénario qui fait échouer l'étape

    def __init__(self, log=None, scenario=None, folder: Path | Scratch | None = None):
        super().__init__(log, scenario)
        self._folder, self.failed = folder or Scratch(), set()

    @property
    def folder(self) -> Path:
        if isinstance(self._folder, Scratch):
            return self._folder.path
        if (self._folder / ".venv-prep").exists():
            raise RuntimeError("Moteur voix simulé : ce dossier est celui du vrai moteur, rien n'y est écrit. Donne un "
                               "autre dossier avec ANIMEFORGE_VOICE_DIR.")
        return self._folder

    def run(self, job: Job) -> Result:
        # Comme les vraies étapes : seule la séparation annonce son avancement.
        return super().run(job if isinstance(self, FakeSeparation) else replace(job, progress=None))

    def report(self, job: Job, question: dict | None = None, **result) -> Result:
        return Result(text=json.dumps({
            "status": "question" if question else "ok", "voice": job.params["voice"], "scene": job.params.get("scene"),
            "question": question, "error": None, "result": result}, ensure_ascii=False))

    def story(self, job: Job) -> str:
        """Nom du clip, où le scénario est écrit. L'étape en panne échoue ici."""
        name = self.called(job).lower()
        if self.breaks and self.breaks in name and not ("une-fois" in name and job.params["scene"] in self.failed):
            self.failed.add(job.params["scene"])
            raise RuntimeError(f"Panne simulée ({self.breaks}) : le clip n'a pas pu être traité. Relance-le.")
        return name

    def called(self, job: Job) -> str:
        source = job.params.get("source")
        entry = self.entry(job)
        return str(job.params.get("file") or (Path(source).name if source else entry.get("simulation", entry["file"])))

    # --- fichiers d'une voix

    def voice(self, job: Job) -> Path:
        return self.folder / "voices" / job.params["voice"]

    def registry(self, job: Job) -> dict:
        return read_json(self.voice(job) / "scenes.json", {})

    def entry(self, job: Job) -> dict:
        """La scène de scenes.json, complétée si un essai ne l'a décrite qu'en partie."""
        scene = job.params["scene"]
        found = self.registry(job).get(scene) or {}
        base = f"data/01_extracted/{job.params['voice']}/clip-{scene[:8]}.wav"
        return {"file": f"{scene[:8]}.mkv", "extracted": {"mix": base}} | found

    def place(self, job: Job, folder: str, end: str) -> Path:
        return self.folder / "data" / folder / job.params["voice"] / (
            Path(self.entry(job)["extracted"]["mix"]).stem + end)

    def rows(self, job: Job) -> list[dict]:
        path = self.voice(job) / "dataset/manifest.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []

    def tidy(self, job: Job, rows: list[dict]):
        """Range chaque WAV selon son verdict, puis accorde le manifeste et les références."""
        ident = job.params["voice"]
        places = {True: f"voices/{ident}/dataset", None: f"data/04_speaker/{ident}", False: f"data/03_segments/{ident}"}
        for row in rows:
            if row["validated_by"] == "auto":
                row["validated"] = False if row["test"] else row["auto"]
            old, new = self.folder / row["file"], places[False if row["test"] else row["validated"]]
            row["file"] = f"{new}/{old.name}"
            if old != self.folder / row["file"] and old.is_file():
                (self.folder / new).mkdir(parents=True, exist_ok=True)
                old.replace(self.folder / row["file"])
        write_text(self.voice(job) / "dataset/manifest.jsonl",
                   "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
        self.learn(job, rows)

    # --- références

    def references(self, job: Job) -> list[dict]:
        path = self.voice(job) / "references/references.csv"
        if not path.is_file():
            return []
        with open(path, encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(file, delimiter=";"))

    def learn(self, job: Job, rows: list[dict]):
        """Cinq passages au plus par clip : ceux du groupe choisi par une personne, ou confirmés à l'écoute."""
        root, lines = self.voice(job) / "references", []
        before = {line["fichier"] for line in self.references(job)}
        for scene, entry in self.registry(job).items():
            done = read_json(self.done_path(job, scene, entry), {})
            chosen = done.get("target")
            found = [row for row in rows if row["scene_id"] == scene and row["validated"] is True and not row["test"]
                     and (row["group"] == done["target_group"] if chosen else row["validated_by"] == "manual")]
            for row in sorted(found, key=lambda row: Path(row["file"]).name not in before)[:NEEDED]:
                name = Path(row["file"]).name
                root.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes((self.folder / row["file"]).read_bytes())
                lines.append(dict(zip(HEADER, (name, "", "", row["emotion"] or "", scene))))
        out = io.StringIO()
        writer = csv.DictWriter(out, HEADER, delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows(lines)
        write_text(root / "references.csv", out.getvalue(), "utf-8-sig")
        for path in root.glob("*.wav"):
            if path.name not in {line["fichier"] for line in lines}:
                path.unlink()

    def done_path(self, job: Job, scene: str, entry: dict) -> Path:
        stem = Path((entry.get("extracted") or {}).get("mix") or f"clip-{scene[:8]}").stem
        return self.folder / "data/04_speaker" / job.params["voice"] / f"{stem}.resultat.json"

    def learned(self, job: Job) -> dict:
        """`references` et `recheck` d'un rapport."""
        now = [line["fichier"] for line in self.references(job)]
        return {"references": {"usable": len(now), "needed": NEEDED, "missing": max(0, NEEDED - len(now))},
                "recheck": [scene for scene, entry in self.registry(job).items()
                            if set(read_json(self.done_path(job, scene, entry), {}).get("clips") or []) - set(now)]}

    @staticmethod
    def counts(rows: list[dict], scene: str) -> dict:
        mine = [row for row in rows if row["scene_id"] == scene]
        ready = [row for row in mine if row["validated"] is True and not row["test"]]
        return {"segments": len(mine), "accepted": len(ready),
                "review": sum(row["validated"] is None and not row["test"] for row in mine),
                "rejected": sum(row["validated"] is False or row["test"] for row in mine),
                "held_for_test": sum(row["test"] for row in mine),
                "manual": sum(row["validated_by"] == "manual" for row in mine),
                "accepted_s": float(sum(row["duration_s"] for row in ready))}


class FakeAnalysis(FakeVoiceStep):
    breaks = "panne-analyse"

    def produce(self, job):
        params, scene = job.params, job.params["scene"]
        story, track = self.story(job), params.get("track")
        tracks = [{"id": str(i), "language": language, "codec": "aac", "channel_layout": "stereo", "title": title}
                  for i, (language, title) in enumerate((("jpn", "Principale"), ("jpn", "Commentaires")))]
        if "pistes" not in story:
            tracks = tracks[:1]
        elif track is None:
            return self.report(job, {"kind": "track", "text": "Quelle piste audio contient la voix ?", "choices": tracks})
        if int(track or 0) >= len(tracks):
            raise RuntimeError(f"piste {track} inexistante")
        folder = self.voice(job)
        if not (folder / "voice.yaml").exists():
            for name in ("scenes", "references", "dataset", "test", "models"):
                (folder / name).mkdir(parents=True, exist_ok=True)
            write_text(folder / "voice.yaml", f"format: 1\nid: {params['voice']}\n"
                       f"personnage: {json.dumps(params['name'], ensure_ascii=False)}\nlangue: {params['lang']}\n"
                       "usage: private\nsample_rate: null\n")
            write_text(folder / "references/references.csv", ";".join(HEADER) + "\n", "utf-8-sig")
            write_text(folder / "test/repliques.csv", "fichier;scène;début;fin;texte\n", "utf-8-sig")
        registry, chosen = self.registry(job), tracks[int(track or 0)]
        base, total = f"data/01_extracted/{params['voice']}/clip-{scene[:8]}.wav", MOST * PASSAGE
        write_wav(self.folder / base, sum((tone(NOTES[(i + zlib.crc32(scene.encode())) % 3]) for i in range(MOST)),
                                          array("h")))
        quiet = "silence" in story
        registry[scene] = {
            "file": Path(params["source"]).name, "simulation": self.called(job), "size": 0, "mtime_ns": 0, "missing": False,
            "duration_s": float(total), "tracks": len(tracks), "state": "analysée",
            "track": {"index": int(chosen["id"]), "audio_index": int(chosen["id"]), "language": chosen["language"],
                      "title": chosen["title"], "codec": "aac", "channels": 2, "channel_layout": "stereo",
                      "sample_rate": RATE, "is_5_1": False, "offset_s": 0.0},
            "extracted": {"mix": base}, "speech_s": 0.0 if quiet else 65.8,
            "speech": [] if quiet else [[i * PASSAGE, i * PASSAGE + 4.7] for i in range(MOST)], "cutoff": None,
            "subtitles": []}
        source = Path(params["source"])
        if source.is_file() and source.parent != folder / "scenes":  # comme la vraie étape : la vidéo suit la voix
            (folder / "scenes").mkdir(exist_ok=True)
            shutil.move(source, folder / "scenes" / source.name)
        write_json(folder / "scenes.json", registry)
        return self.report(job, skipped=False, file=registry[scene]["file"], duration_s=float(total),
                           speech_s=registry[scene]["speech_s"], tracks=len(tracks), track=chosen["id"])


class FakeSeparation(FakeVoiceStep):
    size, breaks = 4_000_000_000, "panne-separation"

    def produce(self, job):
        self.story(job)
        source, target = self.folder / self.entry(job)["extracted"]["mix"], self.place(job, "02_separated", ".voix.wav")
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_file():
            target.write_bytes(source.read_bytes())
        else:  # scène décrite par un essai, sans son
            write_wav(target, tone(NOTES[0]) * MOST)
        return self.report(job, skipped=False, output=target.relative_to(self.folder).as_posix(), track="mix",
                           duration_s=float(MOST * PASSAGE), load_s=0.0, seconds=0.0, torch_peak_mib=0)


class FakeSpeakers(FakeVoiceStep):
    """Pose les deux questions, puis reconnaît la personne seule dès cinq références."""

    breaks, most = "panne-decoupage", MOST

    def produce(self, job):
        story, scene, params = self.story(job), job.params["scene"], job.params
        count, target = params.get("speakers"), params.get("target")
        rows, done_path = self.rows(job), self.done_path(job, scene, self.entry(job))
        done = read_json(done_path, {})
        ask = bool(params.get("forget")) and target is None
        if ask:
            done_path.unlink(missing_ok=True)
            done = {}
            for row in rows:
                if row["scene_id"] == scene and row["validated_by"] == "auto" and row["auto"]:
                    row.update(auto=None, reason="personne à choisir de nouveau")
            self.tidy(job, rows)
        if "silence" in story:
            write_json(done_path, {"speakers": count, "target": target, "target_group": None, "clips": None})
            return self.finished(job, rows, None, count, False, ["aucun passage de parole assez long dans cette scène"])
        separated = self.place(job, "02_separated", ".voix.wav")
        voice_file = separated.relative_to(self.folder).as_posix()
        write_json(self.place(job, "04_speaker", ".analyse.json"), {"voice": voice_file, "speech_s": 65.8, "segments": [
            {"start_s": float(i * PASSAGE), "end_s": float((i + 1) * PASSAGE), "speech_s": 4.7} for i in range(MOST)]})
        if count is None:
            return self.report(job, {"kind": "speakers", "choices": [], "max": self.most,
                                     "text": "Combien de personnes parlent dans cette scène ?"})
        if not 1 <= count <= self.most:
            raise RuntimeError(f"{count} personnes demandées pour {self.most} segment(s) utilisable(s) : "
                               f"le nombre doit aller de 1 à {self.most}")
        token = f"{zlib.crc32(f'{scene} {count}'.encode()) & 0xFFFFFF:06x}"
        ids = [f"{k}-{token}" for k in range(1, count + 1)]
        if target is None and done.get("target") in (NONE, *ids) and done.get("speakers") == count:
            target = done["target"]  # le choix d'une personne vaut toujours
        first = zlib.crc32(scene.encode())
        note = lambda k: NOTES[(first + k) % min(count, len(NOTES))] if count > 1 else NOTES[0]
        write_wav(separated, sum((tone(note(i % count)) for i in range(MOST)), array("h")))  # ce que l'on va écouter
        cited = self.references(job)
        if target is None and (ask or len(cited) < NEEDED):
            return self.report(job, {
                "kind": "target", "text": "Quel groupe est la personne à apprendre ?",
                "audio": voice_file,
                "references": self.learned(job)["references"],
                "choices": [{"id": name, "segments": len(mine), "speech_s": 4.7 * len(mine), "examples": [
                    {"start_s": float(i * PASSAGE), "end_s": float((i + 1) * PASSAGE), "duration_s": float(PASSAGE)}
                    for i in mine[:3]]} for k, name in enumerate(ids) if (mine := range(k, MOST, count))]
                + [{"id": NONE}]})
        if target not in (None, NONE, *ids):
            raise RuntimeError(f"groupe inconnu : {target}")
        warnings, alone = [], target is None
        found = None if target == NONE else target
        if alone:  # la note apprise, si quelqu'un l'a dans ce clip
            pitches = {Path(row["file"]).name: row["f0_hz"] for row in rows}
            known = [pitches[line["fichier"]] for line in cited if line["fichier"] in pitches]
            likely = min(range(count), key=lambda k: abs(note(k) - known[0])) if known else 0
            found = ids[likely] if "absent" not in story and known and abs(note(likely) - known[0]) < 1 else None
            if found is None:
                warnings.append("aucun groupe ne ressemble aux références (au mieux 0,31)")
        kept = {Path(row["file"]).name: row for row in rows
                if row["scene_id"] == scene and row["validated_by"] == "manual"}
        fresh, seen = [], 0
        for i in range(MOST):
            start, group = i * PASSAGE, ids[i % count]
            name = f"{scene[:8]}_{start * 1000:09d}_{(start + PASSAGE) * 1000:09d}.wav"
            his = group == found
            seen += his
            doubt = his and (seen % 5 != 1 if "doutes" in story else seen == 4)
            auto = None if doubt else his
            sound = tone(note(i % count))
            row = {"file": f"data/03_segments/{params['voice']}/{name}", "scene": self.entry(job)["file"],
                   "start_s": float(start), "end_s": float(start + PASSAGE), "duration_s": float(PASSAGE),
                   "emotion": None, "text": None, "similarity": 0.52 if doubt else 0.8 if his else 0.2,
                   "similarity_min": 0.4 if his else 0.1, "validated": auto, "f0_hz": float(note(i % count)),
                   "scene_id": scene, "group": group,
                   "reason": "ressemblance moyenne (0,52)" if doubt else "" if his else "autre personne (ressemblance 0,20)",
                   "auto": auto, "validated_by": "auto", "test": "reserve" in story and his and seen == 1,
                   "silence_ratio": 0.1, "clipping_ratio": 0.0, "rt60_s": 0.2}
            if name in kept:
                row.update({key: kept[name][key] for key in ("validated", "validated_by", "emotion")})
            for old in ("data/03_segments", "data/04_speaker"):
                (self.folder / old / params["voice"] / name).unlink(missing_ok=True)
            (self.voice(job) / "dataset" / name).unlink(missing_ok=True)
            write_wav(self.folder / row["file"], sound)
            row["sha256"] = hashlib.sha256((self.folder / row["file"]).read_bytes()).hexdigest()
            fresh.append(row)
        rows = [row for row in rows if row["scene_id"] != scene] + fresh
        write_json(done_path, {"speakers": count, "target": target, "target_group": found,
                               "clips": [line["fichier"] for line in cited] if alone else None})
        self.tidy(job, rows)
        return self.finished(job, rows, found, count, alone, warnings)

    def finished(self, job, rows, found, count, alone, warnings):
        quiet = "aucun passage" in " ".join(warnings)
        return self.report(job, skipped=False, **self.counts(rows, job.params["scene"]), speech_s=0.0 if quiet else 65.8,
                           lost_s=0.0 if quiet else 6.6, too_short=0 if quiet else 5, lost_ratio=0.0 if quiet else 0.1,
                           speakers=count, target_group=found, recognized=alone, **self.learned(job), warnings=warnings)


class FakeReview(FakeVoiceStep):
    def produce(self, job):
        rows = self.rows(job)
        named, unknown = {Path(row["file"]).stem: row for row in rows}, []
        for verdict in job.params["verdicts"]:
            if not re.fullmatch(r"[0-9a-f]{8}_[0-9]{9}_[0-9]{9}", verdict["segment"]):
                raise RuntimeError("identifiant de passage incorrect")
            if verdict["emotion"] not in (None, *EMOTIONS):
                raise RuntimeError(f"émotion inconnue (choix : {', '.join(EMOTIONS)})")
            if row := named.get(verdict["segment"]):
                row.update(validated=verdict["validated"], emotion=verdict["emotion"], validated_by="manual")
            else:
                unknown.append(verdict["segment"])
        self.tidy(job, rows)
        return self.report(job, applied=len(job.params["verdicts"]) - len(unknown), unknown=unknown,
                           scenes={scene: self.counts(rows, scene) for scene in dict.fromkeys(r["scene_id"] for r in rows)},
                           **self.learned(job), warnings=[])


class FakeDrop(FakeVoiceStep):
    """Retire un clip : sa scène, ses passages, leurs sons, et ce qui en a été appris."""

    def produce(self, job):
        scene, ident = job.params["scene"], job.params["voice"]
        entry, registry, rows = self.entry(job), self.registry(job), self.rows(job)
        for row in rows:
            if row["scene_id"] == scene:
                (self.folder / row["file"]).unlink(missing_ok=True)
        for folder in ("01_extracted", "02_separated", "04_speaker"):
            for path in (self.folder / "data" / folder / ident).glob(f"{Path(entry['extracted']['mix']).stem}.*"):
                path.unlink()
        if registry.pop(scene, None):
            write_json(self.voice(job) / "scenes.json", registry)
        self.tidy(job, [row for row in rows if row["scene_id"] != scene])
        return self.report(job, **self.learned(job), warnings=[])


def prepare_folder(folder: Path):
    """La page lit ses objectifs et ses émotions dans config.yaml : celui du vrai moteur, copié s'il manque."""
    target, source = folder / "config/config.yaml", Path(__file__).resolve().parents[3] / "moteur-voix/config/config.yaml"
    if not (folder / ".venv-prep").exists() and not target.exists() and source.is_file():
        write_text(target, source.read_text(encoding="utf-8"))
