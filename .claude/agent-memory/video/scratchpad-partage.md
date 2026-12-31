---
name: scratchpad-partage
description: Le répertoire temporaire de session est partagé par toute l'équipe - toujours un sous-dossier à soi pour pytest --basetemp
metadata:
  type: project
---

Les agents d'une équipe partagent le même scratchpad. `pytest --basetemp` efface le dossier donné : deux agents sur `t1` se détruisent leurs fichiers en plein test.

**Why:** le 26/12/2026, un test de llama a échoué (journal disparu) puis réussi 3 fois ; un autre agent utilisait les mêmes noms `t0`, `t1`.
**How to apply:** travailler dans un sous-dossier à son nom, `scratchpad/voix/` ou `scratchpad/video/`. Devant un échec inexpliqué « fichier disparu », vérifier cela avant le code. Voir [[epreuves-comfyui-cache]].
