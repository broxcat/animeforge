---
name: af43-moteur-voix-pilotable
description: AF-43 (31/12/2026) - VRAM de la séparation constante jusqu'à 45 min, ce qui reste à prouver sur un vrai extrait, piège du choix humain et des références
metadata:
  type: project
---

Étapes analysis, separation, speakers, review, drop prouvées par les vrais moteurs le 31/12/2026, sur extrait fabriqué. Contrat dans `docs/moteurs.md`, chiffres dans `docs/mesures.md`.

- La séparation prend 4,2 Go à 2, 15 et 45 min : la croissance de 1,4 Mo/s notée en AF-42 était fausse, jamais vérifiée sur un long clip.
- Le résultat d'un clip choisi par une personne ne doit pas dépendre des références : sinon apprendre de ce clip le rendrait aussitôt périmé.
- Reste à faire dès que Lucas fournit un vrai extrait et le nombre de personnes : `scripts/calibrate-voice.py`, puis lui faire écouter. Sur l'extrait fabriqué, un silence plus long mélange deux personnes ; une durée minimale plus courte perd moins.

**Why:** aucun vrai anime n'a été essayé ; reconnaître quelqu'un d'un épisode à l'autre n'est pas prouvé.
**How to apply:** ne changer aucun seuil sans mesure sur un vrai extrait et accord de Lucas. Voir [[af42-etapes-05-06]].
