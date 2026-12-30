#!/usr/bin/env python3
"""Étape 05 : isole la voix d'une scène, sur la carte graphique.

Usage : python scripts/05_separate.py --voice ID [--scene EMPREINTE] [--report FICHIER.json]
Sortie : data/02_separated/ID/, WAV à la fréquence du modèle. Une scène déjà faite est sautée.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import step

if __name__ == "__main__":
    step.enter()
    from common.separation import process
    sys.exit(step.run("Séparation de la voix", process))
