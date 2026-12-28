---
name: controle-etape2-af15
description: AF-15 étape 2 (28/12/2026) - personnages ajoutés dans la pièce refusés à l'aveugle (0/5 et 0/5 choisis, 1/30 essais), défauts que le code ne voit pas, garde-fous éprouvés
metadata:
  type: project
---

Notes à l'aveugle : automatique 0 essai accepté sur 15, un rectangle par personnage 1 sur 15, aucune image choisie par le code. Pièce : 2 puis 4 sur 5. Le code ne rejette jamais à tort, mais garde 15 mauvais essais sur 16.

À agrandir d'abord : chignon, bottes, col, grain de beauté (absent, double, blanc), haut des cheveux au bord de la découpe, dessous de la soucoupe, ombre sur le mur, sens du corps.

**Why:** ces défauts décident du verdict et aucune mesure ne les signale.
**How to apply:** noter chaque image seule, puis écrire le complément dans un fichier à part, pour garder l'empreinte des notes. En simulation, `require_vram` n'est pas appelé : éprouver `EditEngine` avec un faux ComfyUI. Le compte de temps de `etape2.py` se perd si deux séries se croisent. Voir [[controle-images-af15]].
