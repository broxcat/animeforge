"""Verdicts donnés par une personne : écrits dans le manifeste, puis chaque passage est rangé à sa place.

Un passage est désigné par le nom de son WAV sans extension : début de l'empreinte de la scène, début et fin en
millisecondes. Les verdicts restent valables aux découpages suivants (`by_hand`, dans speakers.py). Refaisable sans
dommage : les mêmes verdicts donnent le même rangement.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .speakers import MANUAL, counts, learn, missing, outdated, references, test_ranges, tidy
from .voices import Voice, VoiceError

SEGMENT = re.compile(r"[0-9a-f]{8}_[0-9]{9}_[0-9]{9}")


def read(path: Path, emotions) -> dict[str, dict]:
    """Verdicts par passage, le dernier l'emporte. Une seule erreur les refuse tous : rien n'est écrit à moitié."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VoiceError(f"verdicts illisibles : {error}") from None
    if not isinstance(found, list):
        raise VoiceError("verdicts illisibles : une liste est attendue")
    kept = {}
    for number, verdict in enumerate(found, 1):
        if not isinstance(verdict, dict) or set(verdict) != {"segment", "validated", "emotion"}:
            raise VoiceError(f"verdict {number} : segment, validated et emotion sont attendus")
        name, validated, emotion = verdict["segment"], verdict["validated"], verdict["emotion"]
        if not isinstance(name, str) or not SEGMENT.fullmatch(name):
            raise VoiceError(f"verdict {number} : identifiant de passage incorrect")
        if validated is not None and not isinstance(validated, bool):
            raise VoiceError(f"verdict {number} : validated vaut true, false ou null")
        if emotion is not None and (not isinstance(emotion, str) or emotion not in emotions):
            raise VoiceError(f"verdict {number} : émotion inconnue (choix : {', '.join(emotions)})")
        kept[name] = {"validated": validated, "emotion": emotion}
    return kept


def apply(voice: Voice, verdicts: dict[str, dict], config) -> dict:
    registry = voice.registry()
    ranges, warnings = test_ranges(voice, registry)  # avant toute écriture : une réplique illisible arrête tout
    rows = voice.segments()
    named = {Path(row["file"]).stem: row for row in rows}
    for name in verdicts.keys() & named.keys():
        named[name].update(verdicts[name], validated_by=MANUAL)
    if rows:
        warnings += tidy(voice, registry, config, rows, ranges)
    learn(voice, registry, config, rows)
    clips, notes = references(voice, config)
    return {"applied": len(verdicts.keys() & named.keys()), "unknown": sorted(verdicts.keys() - named.keys()),
            "scenes": {digest: counts(rows, digest) for digest in dict.fromkeys(row.get("scene_id") for row in rows) if digest},
            "references": missing(clips, config), "recheck": outdated(voice, registry, config, clips),
            "warnings": list(dict.fromkeys(warnings + notes))}


def run(voice_id: str, verdicts: Path) -> dict:
    from .runtime import load_config
    config, voice = load_config(), Voice.open(voice_id)
    return apply(voice, read(verdicts, config["voices"]["emotion_minutes"]), config)
