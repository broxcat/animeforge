"""Bibliothèque de voix : dossiers, registre des scènes, manifeste, garde-fou de test."""
from __future__ import annotations

import csv
import hashlib
import json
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


class Voice:
    def __init__(self, voice_id: str):
        self.id, self.path = voice_id, voices_root() / voice_id
        if not ID_PATTERN.fullmatch(voice_id):
            raise VoiceError("identifiant : minuscules, chiffres et _ uniquement (ex. sukuna_vo)")

    @classmethod
    def create(cls, voice_id, lang, character) -> "Voice":
        voice = cls(voice_id)
        if voice.path.exists():
            raise VoiceError(f"{voice_id} existe déjà, rien n'a été modifié")
        for name in FOLDERS:
            (voice.path / name).mkdir(parents=True)
        write_text(voice.path / "voice.yaml", yaml.safe_dump(
            {"format": 1, "id": voice_id, "personnage": character, "langue": lang,
             "usage": "private",
             # Fixée une fois pour toutes les versions, après mesure des aigus.
             "sample_rate": None}, allow_unicode=True, sort_keys=False))
        for name, header in (("references/references.csv", REFERENCES_HEADER),
                             ("test/repliques.csv", TEST_HEADER)):
            # utf-8-sig et « ; » : ouverture directe dans Excel en français.
            write_text(voice.path / name, ";".join(header) + "\n", "utf-8-sig")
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
        out = []
        for row in read_csv(self.path / "test" / "repliques.csv"):
            if row.get("scène") and row.get("début") and row.get("fin"):
                out.append((row["scène"], seconds(row["début"]), seconds(row["fin"])))
        return out

    def in_test(self, segment, ranges=None) -> bool:
        ranges = self.test_ranges() if ranges is None else ranges
        return any(segment["scene"] == scene and segment["start_s"] < end
                   and segment["end_s"] > start for scene, start, end in ranges)

    def test_hashes(self) -> set[str]:
        return {file_sha256(p) for p in (self.path / "test").rglob("*")
                if p.is_file() and p.suffix.lower() != ".csv"}


def refuse_test_data(dataset: Path):
    """Interdit tout entraînement sur des répliques de test."""
    dataset, root = dataset.resolve(), voices_root().resolve()
    voices = [Voice.open(p.parent.name) for p in root.glob("*/voice.yaml")] if root.exists() else []
    for voice in voices:
        if dataset.is_relative_to(voice.path.resolve() / "test"):
            raise VoiceError(f"{voice.id}/test ne doit jamais servir à l'entraînement")
    if dataset == root:
        raise VoiceError("choisissez le dataset d'une voix, pas toute la bibliothèque")
    files = [p for p in dataset.rglob("*") if p.is_file()]
    tested = {h: v.id for v in voices for h in v.test_hashes()}
    if tested:
        for p in files:
            owner = tested.get(file_sha256(p))
            if owner:
                raise VoiceError(f"{p.name} est une réplique de test de {owner}")
    for voice in voices:
        ranges = voice.test_ranges()
        names = {p.name for p in files} if dataset.is_relative_to(voice.path.resolve()) else set()
        for s in voice.segments() if ranges and names else ():
            if Path(s["file"]).name in names and voice.in_test(s, ranges):
                raise VoiceError(f"{s['file']} recouvre une réplique de test de {voice.id}")
