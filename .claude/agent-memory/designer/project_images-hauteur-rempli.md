---
name: images-hauteur-rempli
description: Décision de Lucas - dans la grille, une image en hauteur est toujours montrée entière, même en « Rempli »
metadata:
  type: project
---
Lucas a tranché (AF-09, 26/12/2026) : en grille, les images en hauteur sont affichées entières sur fond neutre, y compris en « Rempli ». Les autres formats gardent leur comportement.
**Why:** en « Rempli », une image 9:16 était rognée aux deux tiers.
**How to apply:** ne pas revenir au recadrage ; garder la règle pour toute nouvelle grille (vidéos comprises). Détail dans docs/design.md, « Cadrage ».
