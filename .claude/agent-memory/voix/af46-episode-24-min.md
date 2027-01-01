---
name: af46-episode-24-min
description: AF-46 partie A (31/12/2026) - un épisode de 24 min passe ; panne quand ComfyUI garde un modèle qu'il n'a pas reçu de la file ; recette d'instance jetable avec les vrais moteurs
metadata:
  type: project
---

Un épisode fabriqué de 24 min passe par la vraie API, en stéréo et en 5.1, environ 12 min chacun. Scripts et relevés dans `/srv/projects/af46-essai`.

- Panne trouvée : si ComfyUI garde un modèle chargé par un programme autre que le site (script, banc), la séparation qui suit l'analyse est refusée et la file s'arrête. « Relancer la file » suffit, sans redémarrage. Correction d'une ligne proposée, pas appliquée : vérifier si Lucas l'a acceptée.
- Un nombre de personnes faux ne se corrige pas par « Refaire » : il faut supprimer le clip et le redéposer. Case vide : le son est séparé avant la question, rien n'est perdu.
- Le moteur calcule sa racine avec `resolve()` : un lien vers `scripts/` écrirait dans le vrai `moteur-voix/`. Copier `scripts/`, `config/` et `external/caches`, et lier le reste.
- Le verrou jetable ne protège pas un rendu du vrai site : `Comfy.reclaim` annulerait son calcul. L'instance doit regarder le vrai site avant de charger.

**Why:** rien de cela ne se voit en lisant une seule partie du code.
**How to apply:** relire avant un essai avec les vrais moteurs ou avant la partie B. Voir [[af43-moteur-voix-pilotable]].
