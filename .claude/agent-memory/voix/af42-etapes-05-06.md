---
name: af42-etapes-05-06
description: AF-42 étapes 05 et 06 du moteur voix, 30/12/2026 - ce qui est prouvé, pièges d'ECAPA et du suivi de processus, points à revoir sur de vrais extraits
metadata:
  type: project
---

Séparation et découpage écrits et passés par la vraie file le 30/12/2026, sur un extrait fabriqué seulement (LibriSpeech et musique). Chiffres dans `docs/mesures.md`, outils et extrait dans `/srv/projects/af42-essai/outils`.

- ECAPA avec 24 fils est 30 fois plus lent qu'avec 8 dès qu'un autre programme tourne : toujours limiter les fils.
- La ressemblance moyenne d'un segment ne voit pas une seconde voix de 1 à 1,5 s : regarder aussi des fenêtres de 1,5 s.
- Un enfant qui efface son environnement et dont le parent meurt échappe à la marque : garder les PID déjà vus, avec leur heure de départ.
- `power1_average` lu 5 fois par seconde monte à 367 W avec une limite de 272 W ; le relevé par seconde le cache en partie.
- À recalibrer sur un vrai extrait d'anime : silence (30 % trop serré), ressemblance 0,60 et 0,45, seconde voix 0,30.

**Why:** tous les seuils viennent de voix lues calmement ; cris, murmures et voix superposées n'ont jamais été essayés.
**How to apply:** au premier extrait réel de Lucas, refaire ces mesures avant de croire les verdicts. Voir [[af28-page-voix]], [[af42-uv-torch-telechargement]].
