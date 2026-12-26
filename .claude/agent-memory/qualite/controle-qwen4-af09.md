---
name: controle-qwen4-af09
description: Contrôle du storyboard Qwen4 (AF-09, 26/12/2026), partie A ; pièges et grille fixée avant lecture des 10 idées
metadata:
  type: project
---

Partie A du 26/12/2026 : refusé au premier passage (réponse coupée relancée avec la même graine ; contrôles de langue, de course et de texte à trous), accepté au second. Accord final le 26/12/2026 sur storyboard.py 5ca982ad, tests e2e compris. Lot « chaleur » (30 s de suite sous 70 °C) accepté le même jour, thermal.py f7ea6dca ; la remontée au-dessus de 70 °C n'a été vue qu'avec de faux capteurs.

**Why:** les tests essayaient les mots du code, pas les formes voisines (« is running », « reads OPEN », un résumé en anglais).
**How to apply:**
- Éprouver un contrôle par mots avec des phrases à soi, dans les deux sens : refus à tort et oublis.
- Rejouer les vraies réponses déjà enregistrées (`qwen4.jsonl`) avec les nouvelles règles : c'est le meilleur révélateur de faux refus.
- Vrai CLI contre un faux llama-server lancé comme processus : port différent de 8190 et `comfy_url` détournée, sinon l'essai touche les services réels.
- Grille de la partie B, sur 5, fixée avant lecture : 5 rien à reprendre ; 4 un détail ; 3 un plan à refaire ; 2 plusieurs plans ; 1 idée manquée. Points : compréhension, rythme, variété, faisabilité AniSora, français, raccords. Moment central absent de l'image : compréhension 2 au plus.

Voir [[controle-thermique-af09]].
