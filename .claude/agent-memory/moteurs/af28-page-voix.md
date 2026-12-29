---
name: af28-page-voix
description: AF-28 page Voix, essai du 29/12/2026 - composants de voix prouvés sur la carte, pièges pour la suite
metadata:
  type: project
---

Phase 1 faite le 29/12/2026 : séparation, entraînement Applio et conversion tournent sur la carte. Arrêt demandé avant la phase 2. Chiffres dans `docs/mesures.md`, installation dans `~/voix/INSTALLE.md`.

- ECAPA et silero-vad : les laisser sur processeur, la carte est plus lente et monte à 107 °C.
- L'entraînement d'Applio prend presque toute la VRAM pendant moins d'une seconde par tranche, alors que la médiane est autour de 8 Go : ne pas se fier à la médiane.
- Rien dans le fil du gardien ne doit écrire (disque ou journal) : une sauvegarde de 1,3 Go a rendu le gardien aveugle 23 s. Chercher les trous dans `thermique.csv` avant de citer un maximum.
- Une reprise ratée d'Applio repart du modèle préentraîné sans erreur : vérifier l'époque dans le journal.
- Le code propre de Lucas (ML-Anime-Voice) n'était pas sur la machine : rien n'est prouvé pour lui.

**Why:** ces points ne se voient pas en lisant le code.
**How to apply:** les relire avant toute intégration des voix. Voir [[seuils-thermiques-banc]].
