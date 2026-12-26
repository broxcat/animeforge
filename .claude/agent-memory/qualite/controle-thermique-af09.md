---
name: controle-thermique-af09
description: Contrôle de la protection thermique AF-09 (26/12/2026), accepté au second passage ; façons de la prendre en défaut
metadata:
  type: project
---

Second passage du 26/12/2026 : accepté. Premier passage : refusé. Course entre deux fils dans `Guard._kill`, et llama-server lancé après la décision de coupure qui calcule sans protection.

**Why:** les tests de moteurs passaient tous : ils essayaient chaque panne seule, jamais deux à la fois ni une panne entre deux étapes.
**How to apply:**
- Pour une protection, chercher les instants où la cible n'existe pas encore ou plus, et les appels venus de deux fils.
- Une course rare se prouve en ralentissant l'appel système du milieu ou en réduisant `sys.setswitchinterval`. Dire que la fenêtre a été élargie.
- Tant que moteurs mesure, tout se fait avec de faux capteurs ; 109 °C n'a jamais été atteint en vrai, seulement un seuil abaissé.
- Tuer « toute cible vivante tant que la coupure est posée » retue un ComfyUI relancé sur carte froide si la fin de l'unité dure plus de 5 s (mineur, vu en simulation). À revérifier à chaque retouche de la coupure.

Voir [[controle-af09-interface]].
