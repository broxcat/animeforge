---
name: af10-points-mineurs
description: Points mineurs laissés ouverts au gel d'AF-10 (26/12), à reprendre quand on retouche la file ou les films
metadata:
  type: project
---

Laissés tels quels au gel définitif d'AF-10 (26/12) :

- Carte prise par un autre : `waiting` est écrit avant que le calcul repasse en attente (même famille que la course corrigée pour les pannes générales). Effet bref, sans perte.
- ComfyUI arrêté au démarrage du service : la file attend environ 10 s (reprise de la carte, 5 essais) avant de traiter la première demande.
- Terminal : `follow` sort sur une file en pause avant de reprendre la carte ; c'est le service qui s'en charge.
- Temps estimé sous 33 images : au prorata, jamais mesuré.

**Why:** aucun n'est bloquant, et le chef a gelé le lot.
**How to apply:** les traiter à la prochaine carte qui touche `studio.py` ou `films.py`, après vérification dans le code.
