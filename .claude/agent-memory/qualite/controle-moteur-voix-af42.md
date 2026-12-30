---
name: controle-moteur-voix-af42
description: Contrôle AF-42 phase 1 (moteur-voix sous ROCm) du 30/12/2026 - accepté avec défauts mineurs ; pièges de vérification sans carte
metadata:
  type: project
---

Phase 1 acceptée le 30/12/2026, sans défaut bloquant. Mineurs envoyés à moteurs : pic de VRAM de la conversion sous-estimé dans `docs/mesures.md`, tests manquants du lanceur.

Pièges à retenir :
- Le dossier temporaire a été vidé par un redémarrage du container à 09:26 : la référence de `.venv` et ComfyUI et les outils ont disparu. Repli : `find -newerct` (date de changement, pas de modification : uv garde les vieilles dates) et inodes partagés.
- `junction_max` d'une ligne couvre la seconde d'avant : un test court hérite de la chaleur du précédent.
- `card_peak_mib` du moteur voix (relevé toutes les 0,2 s) rate des pics que `vram_carte` du lanceur voit : comparer les deux.
- Un essai de défaut volontaire copié dans un dossier qui ne s'appelle pas `animeforge` donne un faux « survit » pour `test_environment_of_animeforge_is_hidden`.
- Triton : 7 fichiers diffèrent de RECORD, mais pareil dans ComfyUI (vérifié sur `libtriton.so`) : défaut de la roue.

**Why:** le contrôle précédent avait été interrompu et ses preuves perdues.
**How to apply:** garder les références durables hors de `/tmp` ; refaire ces comparaisons en phase 2. Voir [[controle-voix-af28]].
