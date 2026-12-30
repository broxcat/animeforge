"""Ossature des étapes 05 et 06 : bon environnement, une scène à la fois, rapport JSON, code de sortie.

Codes : 0 fini, 1 échec, 3 question à poser. Le rapport est toujours écrit, sauf si le programme est tué :
{"status": "ok" | "question" | "error", "voice", "scene", "question", "error", "result": {"scenes": [...]}}.
Avec --scene, "result" est directement celui de la scène.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

from .runtime import ROOT, VENVS, child_env, python_of, rocm_env

OK, FAILED, ASK = 0, 1, 3


class Question(Exception):
    """Une réponse humaine est nécessaire : l'étape s'arrête sans rien décider."""

    def __init__(self, kind: str, text: str, choices=(), **more):
        super().__init__(text)
        self.content = {"kind": kind, "text": text, "choices": list(choices), **more}


def write_json(path: Path, data):
    """Écriture atomique : une interruption ne laisse pas de fichier tronqué."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path):
    """Contenu du fichier, ou None s'il manque ou s'il est illisible : l'étape est alors refaite."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def enter():
    """Passe dans .venv-prep, hors ligne. Sous Linux le processus est remplacé, sans parent qui attend."""
    if Path(sys.prefix).resolve() == VENVS["prep"].resolve():
        return
    python = python_of("prep")
    if not python.exists():
        sys.exit("Environnement .venv-prep absent : lancez python scripts/02_setup.py")
    command = [str(python), "-X", "utf8", *sys.argv]
    env = {**child_env(), **rocm_env()}
    if os.name == "nt":
        sys.exit(subprocess.run(command, env=env).returncode)
    os.execve(command[0], command, env)


def base_name(entry: dict) -> str:
    """Nom commun des fichiers d'une scène, fixé à l'extraction : il ne change pas si la scène est renommée."""
    return Path(entry["extracted"]["mix"]).stem


def run(description: str, work, options=lambda parser: None) -> int:
    """`work(voice, digest, entry, args, config)` traite une scène et rend son résultat."""
    from .runtime import load_config
    from .voices import Voice, VoiceError

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--voice", required=True, metavar="ID")
    parser.add_argument("--scene", metavar="EMPREINTE", help="clé de scenes.json ; sans elle, toutes les scènes")
    parser.add_argument("--report", type=Path, metavar="FICHIER.json")
    options(parser)
    args = parser.parse_args()
    report = {"status": "error", "voice": args.voice, "scene": args.scene, "question": None, "error": None,
              "result": {}}
    code, done = FAILED, []
    try:
        voice = Voice.open(args.voice)
        registry = voice.registry()
        if args.scene and args.scene not in registry:
            raise VoiceError(f"scène inconnue pour {voice.id} : {args.scene} (lancez voice.py add)")
        chosen = [args.scene] if args.scene else [d for d, e in registry.items() if e["state"] == "analysée"]
        if not chosen:
            raise VoiceError(f"{voice.id} n'a aucune scène analysée (lancez voice.py add)")
        for digest in chosen:
            entry = registry[digest]
            if entry["state"] != "analysée":
                raise VoiceError(f"{entry['file']} n'est pas analysée : {entry.get('question') or entry['state']}")
            report["scene"] = digest
            print(f"{entry['file']} ...", flush=True)
            done.append({"scene": digest, "file": entry["file"], **work(voice, digest, entry, args, load_config())})
            print("  " + json.dumps(done[-1], ensure_ascii=False), flush=True)
        report.update(status="ok", scene=args.scene)
        code = OK
    except Question as asked:
        report.update(status="question", question=asked.content)
        print(f"QUESTION : {asked}", flush=True)
        code = ASK
    except Exception as error:  # tout échec doit laisser une cause lisible
        if not isinstance(error, VoiceError):
            traceback.print_exc()
        report["error"] = str(error) or type(error).__name__
        print(f"ARRÊT : {report['error']}", flush=True)
    report["result"] = (done[0] if done else {}) if args.scene else {"scenes": done}
    if args.report:
        write_json(args.report, report)
    return code


def rel(path: Path) -> str:
    return Path(path).relative_to(ROOT).as_posix()
