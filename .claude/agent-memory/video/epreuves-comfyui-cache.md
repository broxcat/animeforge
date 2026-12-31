---
name: epreuves-comfyui-cache
description: Pièges des mesures sur la carte - cache de résultats de ComfyUI, verrou gardé par le service web de Lucas
metadata:
  type: project
---

ComfyUI rend sans calculer une demande identique à la précédente : une mesure ou une épreuve sur la même graine ne chauffe pas la carte. Décharger tout (`arbiter.release()`) ou changer de graine entre deux passages.

**Why:** le 26/12/2026, une épreuve thermique a tourné à vide plusieurs minutes pour cette raison.
**How to apply:** le service web garde aussi le verrou 5 min après la dernière image de Lucas : prendre le verrou avec une attente longue (`lock(..., minutes=240)`) et lancer en arrière-plan. Voir [[seuils-thermiques-banc]].
