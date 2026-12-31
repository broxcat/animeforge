---
name: seuils-thermiques-banc
description: Règle thermique de Lucas pour TOUS les calculs (109 °C sur 3 relevés = coupure, 106 °C 30 s = pause, reprise après 30 s DE SUITE sous 70 °C)
metadata:
  type: feedback
---

Tous les calculs d'AnimeForge, pas seulement le banc : point chaud à 109 °C ou plus sur 3 relevés de suite (10 Hz), tuer tout de suite ComfyUI ou llama-server, puis reprendre après refroidissement ; 106 °C ou plus pendant 30 s, pause entre deux unités ; reprise après 30 s DE SUITE sous 70 °C. Ne changer ni limite de puissance, ni fréquence, ni ventilateur : Lucas règle la limite depuis l'hôte (272 W le 26/12/2026).

**Why:** Lucas veut protéger la carte (limite critique du pilote : 110 °C) ; le point chaud retombe en 1 à 2 s alors que le radiateur reste chaud, d'où les 30 s ; l'annulation propre de ComfyUI prenait 31 s. L'ordre de tuer ComfyUI ne vaut que dans ce cas.
**How to apply:** tout nouveau moteur doit passer par `thermal.guard().unit` ; épreuve réelle : `scripts/check-thermal.py`. Voir [[format-video-choisi]], [[epreuves-comfyui-cache]].
