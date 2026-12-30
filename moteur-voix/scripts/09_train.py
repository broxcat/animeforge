#!/usr/bin/env python3
"""Prépare le dataset, contrôle sa durée de parole et entraîne un modèle avec Applio.

Les étapes d'Applio sont appelées directement : sa ligne de commande affiche
« failed » sans renvoyer de code d'erreur. Les réglages viennent de
config/config.yaml, section training.

Usage : python scripts/09_train.py --model NOM [--dataset data/05_dataset] [--resume]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.runtime import (APPLIO, ROOT, TRAINED_MODELS, VENVS, load_config, mib, python_of,
                            run_logged, vram_cap)

RVC = APPLIO / "rvc" / "train"
NOTE = "preparation.json"  # dans le dossier du modèle : mode et empreinte de chaque fichier préparé


class TrainError(RuntimeError):
    pass


def step(name, cmd, log, extra_env=None):
    print(f"\n== {name}", flush=True)
    r = run_logged([sys.executable, *cmd], log, cwd=APPLIO, extra_env=extra_env)
    if r.cpu_fallbacks:
        raise TrainError(f"{name} : repli sur CPU détecté : {r.cpu_fallbacks[0]}")
    return r


def must_succeed(name, r):
    if r.code != 0:
        raise TrainError(f"{name} : échec (code {r.code}), voir le journal")
    return r


def train_with_fallback(launch, sizes):
    """Essaie chaque batch size ; ne passe au suivant que si la mémoire manque."""
    for i, size in enumerate(sizes):
        r = launch(size)
        if r.code == 0:
            return size, r
        if not r.out_of_memory or i == len(sizes) - 1:
            break
        print(f"\nVRAM insuffisante avec un batch de {size} : nouvel essai à {sizes[i + 1]}.")
    raise TrainError(f"entraînement interrompu (batch {size}, code {r.code}"
                     f"{', mémoire insuffisante' if r.out_of_memory else ''})")


def check_resume(voices, exp: Path, from_scratch: bool):
    """La reprise n'est pas préparée à nouveau : ce qui l'a été est recontrôlé contre les manifestes et test/."""
    again = (f"La préparation est à refaire : entraînez sous un autre nom (--model), ou retirez vous-même {exp}. "
             "Rien n'a été supprimé.")
    try:
        note = json.loads((exp / NOTE).read_text(encoding="utf-8"))
        mode, dataset, files = note["from_scratch"], Path(note["dataset"]), note["files"]
    except (OSError, ValueError, KeyError, TypeError):
        raise TrainError(f"la liste des fichiers préparés manque ou est illisible ({exp / NOTE}) : impossible de "
                         f"vérifier qu'aucune réplique de test n'y est. {again}") from None
    if mode is not from_scratch:
        how = "avec" if mode else "sans"
        raise TrainError(f"cette préparation a été faite {how} --from-scratch : reprenez {how} cette option. Pour "
                         f"changer de mode : {again}")
    try:
        voices.refuse_test_data(dataset, from_scratch, prepared=files)
    except voices.VoiceError as error:
        raise TrainError(f"{error}. {again}") from None


def pretrained_paths(sample_rate):
    folder = APPLIO / "rvc" / "models" / "pretraineds" / "hifi-gan"
    paths = [folder / f"f0{k}{sample_rate // 1000}k.pth" for k in "GD"]
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        raise TrainError(f"préentraînés absents : {', '.join(missing)}. Leur téléchargement "
                         "attend le choix de la fréquence (40 ou 48 kHz).")
    return paths


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Entraînement RVC via Applio")
    ap.add_argument("--model", required=True)
    ap.add_argument("--dataset", type=Path)
    ap.add_argument("--epochs", type=int)
    ap.add_argument("--save-every", type=int)
    ap.add_argument("--resume", action="store_true", help="reprendre un entraînement existant")
    ap.add_argument("--from-scratch", action="store_true",
                    help="sans préentraînés : test technique uniquement")
    ap.add_argument("--report", type=Path, help="résumé JSON")
    args = ap.parse_args()

    if Path(sys.prefix).resolve() != VENVS["applio"].resolve():
        python = python_of("applio")
        if not python.exists():
            print("Environnement Applio absent : lancez python scripts/02_setup.py")
            return 1
        return subprocess.run([str(python), "-X", "utf8", *sys.argv]).returncode

    from common import dataset_check, voices
    config = load_config()
    c = config["training"]
    sr = c["sample_rate"]
    dataset = (args.dataset or ROOT / config["paths"]["dataset"]).resolve()
    exp = TRAINED_MODELS / args.model
    logs = ROOT / config["paths"]["logs"] / "train" / args.model
    cores = str(min(4, os.cpu_count() or 1))
    summary = {"model": args.model, "sample_rate": sr}
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", args.model):
            raise TrainError("nom de modèle : lettres, chiffres, - et _ uniquement")
        checked = voices.refuse_test_data(dataset, args.from_scratch)  # test/ ne sert jamais à l'entraînement
        pretrained = ["", ""] if args.from_scratch else pretrained_paths(sr)
        prepared = (exp / "filelist.txt").exists()
        if exp.exists() and not args.resume:
            raise TrainError(f"{args.model} existe déjà : utilisez --resume ou un autre nom")
        if args.resume and not prepared:
            raise TrainError("rien à reprendre : la préparation n'est pas terminée")
        if args.resume:
            check_resume(voices, exp, args.from_scratch)
        if not args.resume:
            TRAINED_MODELS.mkdir(parents=True, exist_ok=True)
            must_succeed("Prétraitement", step("Prétraitement", [
                RVC / "preprocess" / "preprocess.py", exp, dataset, sr, cores,
                c["cut_preprocess"], c["process_effects"], c["chunk_length_s"],
                c["chunk_overlap_s"], c["normalization"]], logs / "preprocess.log"))
            must_succeed("Extraction", step("Extraction", [
                RVC / "extract" / "extract.py", exp, c["f0_method"], cores, "0", sr,
                c["embedder"], "None", c["include_mutes"]], logs / "extract.log"))
            voices.write_text(exp / NOTE, json.dumps(
                {"from_scratch": args.from_scratch, "dataset": str(dataset), "files": checked}, ensure_ascii=False))
        check = dataset_check.check(dataset, exp, APPLIO, sr, c["cut_preprocess"],
                                    c["chunk_overlap_s"], c["max_speech_loss"],
                                    config["segments"]["vad_threshold"],
                                    config["segments"]["min_silence_ms"])
        summary["dataset"] = check
        print("\n" + dataset_check.message(check))

        def launch(batch):
            return step(f"Entraînement (batch {batch})", [
                RVC / "train.py", args.model, args.save_every or c["save_every_epoch"],
                args.epochs or c["total_epochs"], *pretrained, "0", batch, sr,
                c["save_only_latest"], c["save_every_weights"], c["cache_dataset_in_gpu"],
                False, c["vocoder"], c["gradient_checkpointing"]], logs / f"train_b{batch}.log",
                extra_env=vram_cap(c["vram_margin_mib"]))

        batch, r = train_with_fallback(launch, [c["batch_size"], c["batch_size_fallback"]])
        summary.update(batch_size=batch, vram=r.vram)
        must_succeed("Index", step("Index", [RVC / "process" / "extract_index.py", exp, "Auto"],
                                   logs / "index.log"))
        summary["status"] = "ok"
    except (TrainError, RuntimeError) as e:
        summary.update(status="error", error=str(e))
        print(f"\nARRÊT : {e}\nJournaux : {logs}")
    if summary["status"] == "ok":
        v = summary["vram"] or {}
        print(f"\nTerminé : batch {summary['batch_size']}, "
              f"VRAM libre avant {mib(v.get('free_before_mib'))}, "
              f"pic de la carte {mib(v.get('card_peak_mib'))} sur {mib(v.get('total_mib'))}")
        if v.get("saturated"):
            print("ATTENTION : VRAM saturée, Windows a pu déborder en mémoire vive (très lent).")
        if summary["dataset"]["alert"]:
            print(dataset_check.message(summary["dataset"]))
    if args.report:
        args.report.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
    return 0 if summary["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
