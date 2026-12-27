---
name: controle-images-af15
description: AF-15 étape 1 (27/12/2026) - images refusées, lot accepté au second contrôle, et le faux échec « cadence irrégulière » de mes propres essais
metadata:
  type: project
---

Images clés collées : 0 sur 5 acceptée à l'aveugle, alors que le code les acceptait toutes. Lot de scripts : refusé d'abord, car la limite de 272 W se contournait (script de base lancé seul, limite changée pendant l'attente de la file du site), puis **accepté** le même jour. Les 23 lancements directs refusent à 303 W et avec une limite illisible ou absente.

Faux échec encore présent : `probe` (`tests/e2e/films.py`) lit la vidéo par un tuyau. Vu deux fois, sur des fichiers de 70 et 74 ko dont l'index est à la fin : ffprobe rend zéro image, « temps [] ». La vidéo est bonne. Correction hors du lot, signalée à Lucas par le chef : passer par un fichier.

**Why:** un garde posé dans une sous-classe ne protège pas le script de base.
**How to apply:** lancer chaque point d'entrée avec de faux capteurs, verrou et ComfyUI remplacés par des témoins. Devant « temps [] », relire le fichier gardé avec ffprobe avant de conclure. Voir [[controle-video-pieges]], [[controle-films-af10]].
