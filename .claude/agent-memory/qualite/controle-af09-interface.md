---
name: controle-af09-interface
description: Premier contrôle AF-09 de l'interface et du ZIP (26/12/2026), accepté après correction du focus caché ; pièges de mesure
metadata:
  type: project
---

Contrôle du 26/12/2026, interface et ZIP seulement : accepté à titre provisoire au second passage, notes 4, 4, 4, 4, 4 (clarté, cohérence, finition, rapidité, usage Kling). Premier passage refusé : avec Tab, l'élément qui a le focus passe sous la barre de création (Liste) ou sous la barre du bas (390 px).

**Why:** regarder seulement le style du contour (2 px, arrondi) aurait laissé passer le défaut : il faut mesurer la part visible de l'élément.
**How to apply:**
- Quand plusieurs agents modifient le même dossier, contrôler une copie figée de `src/` par `PYTHONPATH`, et vérifier que `static/` correspond à une compilation neuve de `web/`.
- Une fausse réponse 401 posée par le navigateur ne vaut pas une session fermée : la page redemande au serveur et se rouvre. Fermer la vraie session d'essai.
- Chromium ignore `border-radius` sur une case à cocher native (`appearance: auto`) : contour de focus carré. Mesurer la cause avant de l'annoncer au propriétaire.
- Un seul sens de Tab ne suffit pas, ni 70 arrêts en Liste : le rail de miniatures, en fin de parcours, avait un contour rogné que je n'avais pas vu.

Voir [[audit-af27-depart]] et [[controle-acces-af29]].
