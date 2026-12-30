---
name: preparation-credits-af38
description: Essais des crédits (AF-38, préparés le 30/12/2026, sans verdict) - pièges de simultanéité, fautes en cascade, trous du cahier trouvés
metadata:
  type: project
---

Phase de préparation du 30/12/2026 : 137 essais du lot 1 et 16 du lot 2, éprouvés sur copies figées. Pas de verdict.

**Why:** plusieurs essais étaient verts ou rouges pour une mauvaise raison.
**How to apply:**
- Une route sans corps (`cancel`, `retry`, DELETE) s'exécute dès les en-têtes : retenir le dernier octet du corps ne la retient pas. Une course dont une seule issue est vue ne prouve rien : exiger les deux.
- Site partagé entre essais : une faute se répète dans toutes les vérifications suivantes (29 échecs affichés pour 12 vrais). Ne dire chaque faute qu'une fois.
- Un essai « rien ne reste » passe pour rien quand tout est refusé (403) : toujours un témoin qui réussit d'abord.
- Le mode `error` vise aussi le chargement, donc une panne générale ; `error:image:` ne vise que le calcul.
- Prix changé entre l'annonce et l'accord : annoncé 3, payé 18. Signalé au chef, à revérifier.
- Au lot 2 : mettre à jour `FOR_USERS` de `comptes.py` et `test_aucun_calcul`, ne plus employer ANIMEFORGE_E2E_LOT1.

Voir [[controle-isolement-af37]] et [[controle-voix-phase2-af42]].
