"""Bibliothèque de voix : dossiers, registre des scènes, manifeste, garde-fou de test."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
from pathlib import Path

import yaml

from .runtime import ROOT, load_config

ID_PATTERN = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")
FOLDERS = ("scenes", "references", "dataset", "test", "models")
REFERENCES_HEADER = ("fichier", "début", "fin", "émotion")
TEST_HEADER = ("fichier", "scène", "début", "fin", "texte")


class VoiceError(RuntimeError):
    pass


def voices_root() -> Path:
    return ROOT / load_config()["paths"]["voices"]


def file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def write_text(path: Path, text: str, encoding="utf-8"):
    """Écriture atomique : une interruption ne laisse pas de fichier tronqué."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding, newline="\n")
    os.replace(tmp, path)


def seconds(text: str) -> float:
    """Accepte 192.5, 3:12.5 ou 00:03:12,5."""
    total = 0.0
    for part in text.strip().replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{k: (v or "").strip() for k, v in row.items() if k}
                for row in csv.DictReader(f, delimiter=";") if any(row.values())]


def versions(voice, registry) -> dict[str, set[str]]:
    """Toutes les empreintes connues sous chaque nom de scène : fichier remplacé ou renommé compris."""
    found: dict[str, set[str]] = {}
    for digest, entry in registry.items():
        found.setdefault(entry["file"], set()).add(digest)
    for row in voice.segments():
        for name in {row.get("scene"), *row.get("scene_names", ())} - {None}:
            if row.get("scene_id"):
                found.setdefault(name, set()).add(row["scene_id"])
    return found


class Voice:
    def __init__(self, voice_id: str):
        self.id, self.path = voice_id, voices_root() / voice_id
        if not ID_PATTERN.fullmatch(voice_id):
            raise VoiceError("identifiant : minuscules, chiffres et _ uniquement (ex. sukuna_vo)")

    @classmethod
    def create(cls, voice_id, lang, character) -> "Voice":
        voice = cls(voice_id)
        if (voice.path / "voice.yaml").exists():
            raise VoiceError(f"{voice_id} existe déjà, rien n'a été modifié")
        for name in FOLDERS:
            (voice.path / name).mkdir(parents=True, exist_ok=True)
        for name, header in (("references/references.csv", REFERENCES_HEADER),
                             ("test/repliques.csv", TEST_HEADER)):
            if not (voice.path / name).exists():
                # utf-8-sig et « ; » : ouverture directe dans Excel en français.
                write_text(voice.path / name, ";".join(header) + "\n", "utf-8-sig")
        # En dernier : une création coupée se rejoue.
        write_text(voice.path / "voice.yaml", yaml.safe_dump(
            {"format": 1, "id": voice_id, "personnage": character, "langue": lang,
             "usage": "private",
             # Fixée une fois pour toutes les versions, après mesure des aigus.
             "sample_rate": None}, allow_unicode=True, sort_keys=False))
        return voice

    @classmethod
    def open(cls, voice_id) -> "Voice":
        voice = cls(voice_id)
        if not (voice.path / "voice.yaml").exists():
            raise VoiceError(f"voix inconnue : {voice_id} (créez-la avec voice.py new)")
        voice.info = yaml.safe_load((voice.path / "voice.yaml").read_text(encoding="utf-8"))
        if voice.info.get("usage") != "private":
            raise VoiceError("voice.yaml : usage doit rester « private »")
        return voice

    # --- registre des scènes : { empreinte: {...} } --------------------------------

    @property
    def registry_path(self):
        return self.path / "scenes.json"

    def registry(self) -> dict:
        if not self.registry_path.exists():
            return {}
        return json.loads(self.registry_path.read_text(encoding="utf-8"))

    def save_registry(self, data):
        write_text(self.registry_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    # --- manifeste du dataset : un segment par ligne -------------------------------

    def segments(self) -> list[dict]:
        """Champs : file, scene, start_s, end_s, duration_s, emotion, text,
        similarity, validated (true, false ou null), f0_hz."""
        path = self.path / "dataset" / "manifest.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def test_ranges(self) -> list[tuple[str, float, float]]:
        """(nom de scène, début, fin) des répliques de test. Une ligne qu'on ne sait pas lire arrête tout :
        l'ignorer pourrait mettre la réplique dans l'entraînement."""
        registry = self.registry()
        known = versions(self, registry)
        known.update({s["scene"]: known.get(s["scene"], set()) for s in self.segments() if s.get("scene")})
        ranges, bad = [], []
        for number, row in enumerate(read_csv(self.path / "test" / "repliques.csv"), 2):
            scene, start, end = (row.get(k, "") for k in ("scène", "début", "fin"))
            if not (scene or start or end) and row.get("fichier"):
                continue  # réplique venue d'ailleurs : seule son empreinte la protège
            scene = scene.replace("\\", "/")
            try:
                a, b = seconds(start), seconds(end)
                if not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b) or "-" in start + end:
                    raise ValueError
            except ValueError:
                bad.append(f"ligne {number} : heures illisibles « {start} » à « {end} »")
                continue
            if not scene or (known and scene not in known):
                bad.append(f"ligne {number} : scène inconnue « {scene} »")
                continue
            ranges.append((scene, a, b))
            # Heure du lecteur vidéo ou de la piste extraite : les deux sont protégées, pour chaque version.
            for digest in sorted(known.get(scene, ())):
                if offset := (registry.get(digest, {}).get("track") or {}).get("offset_s"):
                    ranges.append((scene, a - offset, b - offset))
        if bad:
            raise VoiceError(f"{self.id}/test/repliques.csv à corriger : " + " ; ".join(bad))
        return ranges

    def in_test(self, segment, ranges=None) -> bool:
        ranges = self.test_ranges() if ranges is None else ranges
        # Scène renommée ou remplacée : tous les noms qu'elle a portés, et toutes les versions de chaque nom.
        known = versions(self, self.registry())
        names = {segment["scene"], *segment.get("scene_names", ())}
        return any((scene in names or segment.get("scene_id") in known.get(scene, ()))
                   and segment["start_s"] < end and segment["end_s"] > start for scene, start, end in ranges)

    def test_hashes(self) -> set[str]:
        return {file_sha256(p) for p in (self.path / "test").rglob("*")
                if p.is_file() and p.suffix.lower() != ".csv"}


READ_BY_APPLIO = (".wav", ".mp3", ".flac", ".ogg")  # ce qu'Applio lit dans un dataset, sous-dossiers compris


def refuse_test_data(dataset: Path, from_scratch: bool = False, prepared=None) -> list[list[str]]:
    """Interdit tout entraînement sur des répliques de test, quels que soient le dossier et le nom.

    Un fichier audio n'est accepté que si son contenu est celui d'un segment validé d'un manifeste, qui ne
    recouvre aucune réplique de test. `from_scratch` (essai technique, sur une parole fabriquée) admet les
    fichiers inconnus, jamais une réplique de test reconnue.

    Rend [nom, SHA-256] de chaque fichier contrôlé. `prepared` : cette liste, notée à la préparation, à
    recontrôler à la place du contenu actuel du dossier (reprise d'un entraînement).
    """
    dataset, root = dataset.resolve(), voices_root().resolve()
    voices = [Voice.open(p.parent.name) for p in sorted(root.glob("*/voice.yaml"))] if root.exists() else []
    for voice in voices:
        if dataset.is_relative_to(voice.path.resolve() / "test"):
            raise VoiceError(f"{voice.id}/test ne doit jamais servir à l'entraînement")
    if dataset == root:
        raise VoiceError("choisissez le dataset d'une voix, pas toute la bibliothèque")
    tested = {h: v.id for v in voices for h in v.test_hashes()}
    ranges = {voice.id: voice.test_ranges() for voice in voices}
    held_times = []  # (empreinte de scène, début, fin) : une même scène peut servir à deux voix
    for voice in voices:
        known = versions(voice, voice.registry())
        held_times += [(digest, a, b) for scene, a, b in ranges[voice.id] for digest in known.get(scene, ())]
    # Dans le dossier d'une voix, seul son manifeste fait foi : une autre voix de la même scène a les mêmes octets.
    owner_of = [v for v in voices if dataset.is_relative_to(v.path.resolve())]
    accepted, held, held_names, unstamped = set(), {}, {}, {}
    for voice in voices:
        for s in voice.segments():
            name = Path(s["file"]).name
            if voice.in_test(s, ranges[voice.id]) or any(
                    s.get("scene_id") == digest and s["start_s"] < b and s["end_s"] > a for digest, a, b in held_times):
                held_names[name] = voice.id
                if s.get("sha256"):
                    held[s["sha256"]] = voice.id
            elif s["validated"] is True and (not owner_of or voice in owner_of):
                if s.get("sha256"):
                    accepted.add(s["sha256"])
                else:
                    unstamped[name] = voice.id
    if prepared is None:
        prepared = [[p.name, file_sha256(p)] for folder, _, names in os.walk(dataset)  # comme Applio
                    for p in sorted(Path(folder) / n for n in names if n.lower().endswith(READ_BY_APPLIO))]
    for name, digest in prepared:
        if digest in tested:
            raise VoiceError(f"{name} est une réplique de test de {tested[digest]}")
        if owner := held.get(digest) or held_names.get(name):
            raise VoiceError(f"{name} recouvre une réplique de test de {owner}")
        if from_scratch or digest in accepted:
            continue
        if owner := unstamped.get(name):
            raise VoiceError(f"{name} : le manifeste de {owner} ne porte pas encore l'empreinte de ses segments. "
                             f"Lancez « python scripts/06_segment.py --voice {owner} », puis relancez l'entraînement")
        raise VoiceError(f"{name} n'est pas un segment accepté d'une voix (contenu absent des manifestes) : "
                         "retirez-le du dataset, ou préparez-le avec 05_separate.py puis 06_segment.py")
    return prepared
