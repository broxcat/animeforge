---
name: controle-doc-af30
description: Contrôle de la documentation AF-30 (26/12/2026), accepté après corrections ; méthode et pièges pour rejouer des documents
metadata:
  type: project
---

Contrôle du 26/12/2026 : accepté au second passage. Trois erreurs trouvées : ordre de copie contredit par le bloc (sauvegarde), chiffre pris à une seule série (historique), démarrage rapide qui écrivait dans les vrais projets.

**Why:** les commandes marchaient toutes ; les défauts étaient dans les phrases autour. Rejouer les blocs ne suffit pas, il faut comparer chaque phrase au bloc et au chiffre d'origine.
**How to apply:**
- Extraire les blocs du fichier par script pour les rejouer tels quels, en ne changeant que les variables.
- Ne jamais lancer `--help` sur `scripts/check-*.py` ou `bench-video.py` pour « voir » : certains n'analysent pas leurs options et partiraient en calcul sur la carte. Lire leur en-tête.
- Chercher chaque message de dépannage dans le code, puis provoquer ceux qui sont faciles : un port HTTPS pris n'a pas le même message qu'un port HTTP pris.
- Ne pas nommer un script d'essai comme un module Python (`tty.py`).

Voir [[controle-acces-af29]] et [[controle-af09-interface]].
