#!/usr/bin/env python3
"""Suite de l'étape 06 : applique les verdicts donnés à l'écoute et range les fichiers. Processeur seulement.

Usage : python scripts/06_review.py --voice ID --verdicts VERDICTS.json [--report FICHIER.json]
Verdicts : [{"segment": "IDENTIFIANT", "validated": true | false | null, "emotion": "colère" | null}, ...].
Codes et rapport : ceux de common/step.py ; « scene » y est toujours vide.
"""
import argparse
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import step


def main() -> int:
    from common import review
    from common.voices import VoiceError
    parser = argparse.ArgumentParser(description="Verdicts donnés à l'écoute")
    parser.add_argument("--voice", required=True, metavar="ID")
    parser.add_argument("--verdicts", required=True, type=Path, metavar="FICHIER.json")
    parser.add_argument("--report", type=Path, metavar="FICHIER.json")
    args = parser.parse_args()
    report = {"status": "error", "voice": args.voice, "scene": None, "question": None, "error": None, "result": {}}
    try:
        report.update(result=review.run(args.voice, args.verdicts), status="ok")
        print(report["result"], flush=True)
    except Exception as error:  # tout échec doit laisser une cause lisible
        if not isinstance(error, VoiceError):
            traceback.print_exc()
        report["error"] = str(error) or type(error).__name__
        print(f"ARRÊT : {report['error']}", flush=True)
    if args.report:
        step.write_json(args.report, report)
    return step.OK if report["status"] == "ok" else step.FAILED


if __name__ == "__main__":
    step.enter()
    sys.exit(main())
