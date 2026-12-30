"""Séparation de la voix par BS-RoFormer (audio-separator), sur la carte graphique seulement."""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from .runtime import CPU_FALLBACK, ROOT, SEPARATION_MODELS
from .step import base_name, read_json, rel, write_json
from .voices import VoiceError, file_sha256

RATE = 44100  # fréquence du modèle
# Écrit par audio-separator quand ONNX Runtime n'a pas CUDA. Sans effet ici : RoFormer calcule avec PyTorch.
ORT_WARNING = "CUDAExecutionProvider not available in ONNXruntime, so acceleration will NOT be enabled"


def folder(voice, config) -> Path:
    return ROOT / config["paths"]["separated"] / voice.id


def track(entry: dict) -> tuple[str, Path]:
    """Le canal central d'un 5.1 contient les dialogues presque seuls ; sinon le mixage."""
    kind = "center" if "center" in entry["extracted"] else "mix"
    path = ROOT / entry["extracted"][kind]
    if not path.is_file():
        raise VoiceError(f"piste extraite absente : {entry['extracted'][kind]} (relancez voice.py add)")
    return kind, path


def request(entry: dict, config) -> dict:
    """Tout ce qui change le résultat : la piste, le modèle et ses réglages."""
    kind, path = track(entry)
    model = SEPARATION_MODELS / config["separation"]["model"]
    return {"track": kind, "input_sha256": file_sha256(path), "settings": config["separation"],
            "model_bytes": model.stat().st_size if model.is_file() else None}


def finished(voice, entry: dict, config, wanted: dict | None = None) -> dict | None:
    """Résultat déjà enregistré pour cette piste et ces réglages, ou None."""
    state = read_json(folder(voice, config) / f"{base_name(entry)}.json")
    if not state or state["request"] != (wanted or request(entry, config)):
        return None
    output = ROOT / state["output"]
    return state if output.is_file() and output.stat().st_size == state["output_bytes"] else None


class Messages(logging.Handler):
    """Garde les messages qui annoncent un repli sur le processeur."""

    def __init__(self, expected=()):
        super().__init__()
        self.expected, self.fallbacks = expected, []

    def emit(self, record):
        text = record.getMessage()
        if CPU_FALLBACK.search(text) and text.strip() not in self.expected:
            self.fallbacks.append(text.strip())


def separate(source: Path, work: Path, settings: dict) -> tuple[Path, dict]:
    import soundfile as sf
    import torch
    from audio_separator.separator import Separator

    if not (SEPARATION_MODELS / settings["model"]).is_file():
        raise VoiceError(f"modèle absent : {settings['model']} (lancez 02_setup.py)")
    if not torch.cuda.is_available():
        raise VoiceError("carte graphique inaccessible : la séparation ne se fait jamais sur le processeur")
    messages = Messages([ORT_WARNING] if torch.version.hip else [])
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s - %(message)s")
    logging.getLogger().addHandler(messages)
    try:
        began = time.monotonic()
        machine = Separator(
            log_level=logging.INFO, model_file_dir=str(SEPARATION_MODELS), output_dir=str(work),
            output_format=settings["output_format"], output_single_stem=settings["stem"],
            normalization_threshold=1.0,  # niveau d'origine gardé, sauf si la sortie saturait
            use_soundfile=True,  # garde les 24 bits ; l'autre chemin réduit à 16
            mdxc_params={"segment_size": 256, "override_model_segment_size": False,
                         "batch_size": settings["batch_size"], "overlap": None, "pitch_shift": 0})
        machine.load_model(settings["model"])

        def on_card():
            places = {p.device.type for p in machine.model_instance.model_run.parameters()}
            if places != {"cuda"} or messages.fallbacks:
                raise VoiceError("la séparation est passée sur le processeur : "
                                 + (messages.fallbacks[0] if messages.fallbacks else ", ".join(sorted(places))))
        on_card()
        loading = time.monotonic() - began
        torch.cuda.reset_peak_memory_stats()
        weights = torch.cuda.memory_allocated()
        began = time.monotonic()
        files = machine.separate(str(source), {settings["stem"]: "voix"})
        seconds = time.monotonic() - began
        on_card()
        peak = torch.cuda.max_memory_allocated()
        if peak < 1.5 * weights:  # le calcul occupe bien plus que les poids seuls
            raise VoiceError("la carte graphique n'a pas servi pendant la séparation")
    finally:
        logging.getLogger().removeHandler(messages)
    if len(files) != 1 or not (work / files[0]).is_file():
        raise VoiceError(f"sortie inattendue de la séparation : {files}")
    found = work / files[0]
    want, got = sf.info(str(source)).duration, sf.info(str(found))
    if abs(got.duration - want) > 0.05:
        raise VoiceError(f"voix séparée de {got.duration:.2f} s pour une piste de {want:.2f} s")
    return found, {"duration_s": round(want, 2), "load_s": round(loading, 1), "seconds": round(seconds, 1),
                   "torch_peak_mib": torch.cuda.max_memory_reserved() // 2 ** 20}


def process(voice, digest, entry, args, config) -> dict:
    wanted = request(entry, config)
    if state := finished(voice, entry, config, wanted):
        return {"skipped": True, "output": state["output"], "track": wanted["track"], **state["measures"]}
    out, name = folder(voice, config), base_name(entry)
    work = out / f".encours-{name}"
    shutil.rmtree(work, ignore_errors=True)  # reste d'un essai coupé
    work.mkdir(parents=True)
    try:
        found, measures = separate(track(entry)[1], work, config["separation"])
        target = out / f"{name}.voix{found.suffix.lower()}"
        (out / f"{name}.json").unlink(missing_ok=True)  # l'état ne décrit jamais un autre fichier
        found.replace(target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    write_json(out / f"{name}.json", {"request": wanted, "output": rel(target), "output_bytes": target.stat().st_size,
                                      "output_sha256": file_sha256(target), "measures": measures})
    return {"skipped": False, "output": rel(target), "track": wanted["track"], **measures}
