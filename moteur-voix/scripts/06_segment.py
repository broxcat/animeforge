#!/usr/bin/env python3
"""Étape 06 : découpe la voix séparée, regroupe par personne et remplit le dataset. Processeur seulement.

Usage : python scripts/06_segment.py --voice ID [--scene EMPREINTE] [--speakers N] [--target GROUPE]
                                     [--report FICHIER.json]
Code 3 : une réponse est nécessaire (nombre de personnes, ou groupe de la personne cible) ; elle est dans le rapport.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import step

if __name__ == "__main__":
    step.enter()
    from common.speakers import options, process
    sys.exit(step.run("Découpage, locuteurs et contrôle", process, options))
