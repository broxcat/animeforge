---
name: seuils-thermiques-banc
description: Seuils thermiques fixés par Lucas pour les longs calculs sur la carte (106 °C 30 s, 109 °C, reprise sous 70 °C)
metadata:
  type: feedback
---

Long calcul : point chaud à 106 °C ou plus pendant 30 s, pause après le plan en cours jusqu'à repasser sous 70 °C ; 109 °C ou plus, arrêt propre sans redémarrage automatique. Images clés comprises. Ne changer ni limite de puissance, ni fréquence, ni ventilateur.

**Why:** Lucas veut protéger la carte (limite critique du pilote : 110 °C) ; le 26/12/2026, 54 s d'Anima l'ont portée à 104 °C.
**How to apply:** réutiliser `scripts/thermique.py` pour toute série longue. Voir [[format-video-choisi]].
