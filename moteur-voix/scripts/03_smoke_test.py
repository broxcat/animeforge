#!/usr/bin/env python3
"""Tests techniques de bout en bout, sur des signaux générés localement.

Chaque test tourne dans son propre processus et échoue si un calcul prévu sur
GPU passe sur CPU. Le modèle entraîné ici part de zéro et ne sert à rien
d'autre : il est supprimé à la fin.

Usage : python scripts/03_smoke_test.py [--only TEST ...] [--keep]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.runtime import ROOT, TRAINED_MODELS, python_of, run_logged

WORK = ROOT / "logs" / "smoke"
WORKER = ROOT / "scripts" / "common" / "smoke_worker.py"
MODEL = "_smoke_test"
# Début de ligne du journal d'audio-separator, devant un avertissement attendu ; rien d'autre n'est toléré.
LOG_PREFIX = r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} - WARNING - separator - )?"
TIMEOUT_S = 420  # par test ; l'entraînement met à lui seul environ 100 s à démarrer (réglage cuDNN)
TESTS = (  # (identifiant, environnement, test du worker, intitulé)
    ("gpu-prep", "prep", "gpu", "Calcul GPU"),
    ("gpu-applio", "applio", "gpu", "Calcul GPU"),
    ("onnx-prep", "prep", "onnx", "ONNX Runtime sur GPU"),
    ("onnx-applio", "applio", "onnx", "ONNX Runtime sur GPU"),
    ("conv1d", "applio", "conv1d", "Rétropropagation conv1d"),
    ("separation", "prep", "separation", "Séparation vocale"),
    ("applio", "applio", "applio", "Chargement d'Applio"),
    ("training", "applio", None, "Entraînement court"),
    ("inference", "applio", "inference", "Inférence"),
)
VERDICTS = {
    "séparation": ("gpu-prep", "separation"),
    "entraînement": ("gpu-applio", "conv1d", "applio", "training"),
    "inférence": ("gpu-applio", "applio", "inference"),
}
# Assez de parole pour remplir les 3 lots exigés par Applio, sans allonger le test.
SENTENCES = (
    "Le vent se lève sur la colline, et les premières étoiles apparaissent au-dessus du village endormi.",
    "Attends-moi ! Je ne peux pas courir aussi vite que toi avec ce sac rempli de vieux livres.",
    "Demain matin, nous prendrons le train de sept heures pour rejoindre la côte avant midi.",
    "Je me souviens encore de cette chanson, elle passait à la radio chaque dimanche après le repas.",
    "Personne ne savait vraiment pourquoi la porte du grenier restait toujours ouverte pendant l'hiver.",
)


def windows_speech(folder: Path) -> None:
    """Parole de test avec la synthèse vocale intégrée à Windows, hors ligne."""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(44100,'Sixteen','Mono');"
        "$i = 0; foreach ($t in [IO.File]::ReadAllLines($env:SMOKE_TEXT)) {"
        "$s.SetOutputToWaveFile((Join-Path $env:SMOKE_OUT ('{0:d2}.wav' -f $i)), $f);"
        "$s.Speak($t); $i++ }; $s.Dispose()")
    text = folder.parent / "sentences.txt"
    text.write_text("\n".join(SENTENCES), encoding="utf-8")
    env = {**os.environ, "SMOKE_TEXT": str(text), "SMOKE_OUT": str(folder)}
    code = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          env=env, capture_output=True).returncode
    if code != 0:  # le worker générera alors un signal synthétique
        for f in folder.glob("*.wav"):
            f.unlink()


def last_error(output: str) -> str:
    lines = [x.strip() for x in output.splitlines() if x.strip()]
    marked = [x for x in lines if x.startswith(("ARRÊT", "AssertionError"))]
    return (marked or lines or ["aucune sortie"])[-1][:300]


def run_worker(key, env, test):
    result_file = WORK / f"{test}.json"
    result_file.unlink(missing_ok=True)
    r = run_logged([python_of(env), WORKER, test, WORK], WORK / f"{key}.log", echo=False,
                   timeout=TIMEOUT_S)
    data = json.loads(result_file.read_text(encoding="utf-8")) if result_file.exists() else {}
    return r, data


def run_training():
    report = WORK / "training.json"
    report.unlink(missing_ok=True)
    r = run_logged([python_of("applio"), ROOT / "scripts" / "09_train.py", "--model", MODEL,
                    "--dataset", WORK / "speech", "--epochs", 1, "--save-every", 1,
                    "--from-scratch", "--report", report], WORK / "training.log", echo=False,
                   timeout=TIMEOUT_S)
    data = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
    if data.get("status") == "ok":
        d = data["dataset"]
        data["detail"] = (f"1 epoch sans préentraîné, batch {data['batch_size']}, dataset "
                          f"{d['speech_before_s']:.0f} s de parole -> {d['speech_after_s']:.0f} s "
                          f"(perte {d['speech_loss']:.1%}{', ALERTE' if d['alert'] else ''})")
        # Le pic utile est celui de l'entraînement, pas de la préparation.
        r.vram = data["vram"]
    return r, data


def judge(code: int, fallbacks: list[str], data: dict):
    """(réussi, replis retenus). None : le test ne peut pas passer sur ce backend ;
    il n'est ni réussi ni raté, et sa raison est affichée."""
    expected = [LOG_PREFIX + re.escape(w) for w in data.get("expected_warnings", [])]
    kept = [line for line in fallbacks if not any(re.fullmatch(w, line) for w in expected)]
    ok = code == 0 and not kept
    return (None if ok and data.get("not_testable") else ok), kept


def remove_model():
    shutil.rmtree(TRAINED_MODELS / MODEL, ignore_errors=True)


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Tests techniques")
    ap.add_argument("--only", nargs="+", choices=[t[0] for t in TESTS])
    ap.add_argument("--keep", action="store_true", help="garder le modèle jetable")
    args = ap.parse_args()
    for env in ("prep", "applio"):
        if not python_of(env).exists():
            print(f"Environnement {env} absent : lancez python scripts/02_setup.py")
            return 1

    speech = WORK / "speech"
    shutil.rmtree(WORK, ignore_errors=True)
    speech.mkdir(parents=True)
    if os.name == "nt":
        windows_speech(speech)
    r, audio = run_worker("audio", "prep", "audio")
    if r.code != 0:
        print(f"Préparation des signaux impossible : {last_error(r.output)}")
        return 1
    print(f"Signaux de test : {audio['detail']}\n")

    results = {}
    selected = [t for t in TESTS if not args.only or t[0] in args.only]
    if any(t[0] == "training" for t in selected):
        remove_model()
    for key, env, test, title in selected:
        print(f"-- {title} ({env})", flush=True)
        r, data = run_training() if key == "training" else run_worker(key, env, test)
        ok, fallbacks = judge(r.code, r.cpu_fallbacks, data)
        if ok is None:
            detail = data["not_testable"]
        else:
            detail = data.get("detail", "") if ok else (
                f"REPLI CPU : {fallbacks[0][:250]}" if fallbacks else last_error(r.output))
        v = r.vram or {}
        print(f"   {'NON TESTABLE' if ok is None else 'OK' if ok else 'ÉCHEC'} : {detail}")
        if len(fallbacks) < len(r.cpu_fallbacks):
            print(f"   avertissement attendu sur ce backend : {data['expected_warnings'][0]}")
        if v:
            print(f"   VRAM libre avant {v['free_before_mib']} Mio | pic de la carte "
                  f"{v['card_peak_mib']} / {v['total_mib']} Mio, soit +{v['added_peak_mib']}"
                  + (f" | pic PyTorch {data['torch_peak_mib']} Mio"
                     if data.get("torch_peak_mib") else "")
                  + (" | ATTENTION : VRAM saturée" if v["saturated"] else ""))
        results[key] = {"title": title, "environment": env, "ok": ok, "detail": detail,
                        "vram": r.vram, "cpu_fallbacks": fallbacks,
                        "data": {k: x for k, x in data.items() if k != "detail"}}
    if not args.keep:
        remove_model()

    print("\nVerdicts")
    verdicts = {}
    for name, needed in VERDICTS.items():
        missing = [k for k in needed if k not in results]
        failed = [k for k in needed if k in results and results[k]["ok"] is False]
        verdicts[name] = ("ÉCHEC (" + ", ".join(failed) + ")" if failed
                          else "non évalué" if missing else "OK")
        print(f"  {name:<13} {verdicts[name]}")
    report = {"generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
              "test_audio": audio["detail"], "verdicts": verdicts, "tests": results}
    path = ROOT / "reports" / "smoke_test.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False).replace(
        str(Path.home()).replace("\\", "\\\\"), "~") + "\n", encoding="utf-8")
    print(f"\nRapport : {path}\nJournaux : {WORK}")
    skipped = [k for k, x in results.items() if x["ok"] is None]
    if skipped:
        print(f"\nNon testables sur ce backend (ni réussis ni ratés) : {', '.join(skipped)}")
    return 0 if all(x["ok"] is not False for x in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
