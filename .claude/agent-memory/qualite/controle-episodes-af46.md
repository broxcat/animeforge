---
name: controle-episodes-af46
description: AF-46 partie A (01/01/2027), trois épisodes de 24 min par la page Voix avec le vrai moteur ; 36 min 32 en tout ; oublis du mode d'emploi et pièges d'essai
metadata:
  type: project
---

Trois épisodes déposés d'un coup, page fermée : 36 min 32, 2,6 Go gardés, audio complet sur disque. Relevés et scripts dans `/srv/projects/af46-essai/qualite`.

- Piste sans étiquette, ou deux pistes japonaises : le clip attend « Quelle piste audio utiliser ? » avant toute extraction. Le mode d'emploi disait de ne rien répondre.
- Une image demandée pendant les calculs attend la fin de toutes les étapes de la voix.
- Correction proposée pour `engines/voice.py` : avec un calcul étranger dans ComfyUI, le clip passe en échec au lieu d'arrêter la file. Refuser d'abord ce calcul, puis reprendre la carte.
- Le vrai `moteur-voix/` est sur le disque `/`, pas sur `/srv/projects`.

**Why:** chaque point change ce que Lucas doit faire, et aucun ne se voyait dans le compte rendu de voix.
**How to apply:** essais en série sur une instance : vérifier que sa propre file est vide avant de laisser un modèle dans ComfyUI (j'ai fait tourner une image pendant une séparation), donner un nom neuf à chaque voix, et tuer aussi le shell qui enchaîne. Voir [[controle-page-voix-af43]].
