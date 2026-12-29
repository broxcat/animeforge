---
name: controle-voix-af28
description: Contrôle des mesures de voix AF-28 phase 1 (29/12/2026), refusé puis accepté ; gardien thermique aveugle pendant les sauvegardes, ablation sur processeur
metadata:
  type: project
---

Premier passage du 29/12/2026 : refusé pour la protection, faisabilité jugée prouvée. Le relevé thermique avait des trous de 6 à 23 s pendant l'entraînement, juste après des sauvegardes de 1,3 Go. `Record.write` écrit dans le fil du gardien : une écriture bloquée le rend aveugle.

**Why:** le rapport disait « chaque seconde » et donnait un maximum ; aucun des deux ne montre un trou.
**How to apply:**
- Toujours chercher les trous entre deux lignes d'un relevé, avant de croire un maximum ou une absence de pause.
- Simuler le blocage avec de faux capteurs et un fichier dont `flush` dort : coupure en 0,3 s sans blocage, 10,8 s avec 12 s de blocage.
- Un gain de voix se démontre par ablation sur processeur : modèle de base, sauvegardes successives, avec et sans index. Applio convertit une phrase en 2,5 s ainsi, `HIP_VISIBLE_DEVICES` vide.
- La ressemblance d'une voix avec elle-même chute d'un chapitre à l'autre : prendre un repère d'un autre enregistrement.

- Second passage le même jour : accepté. Reste hors du lot : en production, journal système bloqué et ComfyUI muet, coupure après 60 s (`Comfy.call` attend 60 s sans appeler `check`).
- Un essai du gardien par processus : un client resté vivant d'un essai précédent appelle `check()` sur le nouveau gardien et fausse le délai (3 s au lieu de 60).

Voir [[controle-thermique-af09]].
