---
name: decisions-lucas-af09
description: Décisions de Lucas du 26/12/2026, transmises par le chef - série C donnée telle quelle, reprise après surchauffe après 30 s sous 70 °C
metadata:
  type: project
---

Le 26/12/2026, le chef a transmis deux décisions de Lucas :
- Si la série C de Qwen4 fait échouer une idée, le résultat est donné tel quel, sans assouplir de règle.
- La reprise après surchauffe se fera après 30 s de suite sous 70 °C, et non dès le passage sous 70 °C.

**Why:** le point chaud retombe en une seconde environ alors que le radiateur reste chaud (docs/mesures.md) : l'attente était presque nulle.
**How to apply:** contrôler la règle de chaleur comme un petit lot séparé, après le commit du storyboard, texte d'attente de l'interface compris. Cas à éprouver : remontée au-dessus de 70 °C avant 30 s (le compte repart de zéro), capteurs muets, annulation et arrêt du service pendant l'attente. Voir [[controle-thermique-af09]] et [[controle-qwen4-af09]].
