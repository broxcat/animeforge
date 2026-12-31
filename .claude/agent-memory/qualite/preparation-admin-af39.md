---
name: preparation-admin-af39
description: Essais des pages Administration et Compte (AF-39), lots 1 et 2 acceptés le 31/12/2026 ; pièges des dates, d'un nom de compte voulu, d'une pagination qui boucle
metadata:
  type: project
---

Essais : `test_admin_api.py` (lot 1), `test_admin_ecran.py` (lot 2), `mutations_credits.py --admin`.

Contrôle du 31/12/2026 : lot 1 (src 7221bc73) et lot 2 (web fd24747c) ACCEPTÉS, 977 essais sur 977.

**Why:** presque tous les premiers échecs venaient de mes essais, pas du produit.
**How to apply:**
- Au contrôle : relever les empreintes, recompiler, tout rejouer. Une série longue mêle un vieux src figé et des essais de backend récents : 46 faux échecs au témoin.
- L'activité est triée par numéro dans chaque base : des lignes d'essai doivent avoir des dates croissantes et passées.
- « Le nombre de lignes change » est vrai trop tôt si la liste se relit seule : compter juste avant le geste.
- Pause puis reprise en moins de 0,3 s : aucun événement `queue`, la page ne relit rien.
- Une faute de pagination qui répète fait boucler les essais de backend sans fin (39j, réservée aux nôtres).
- La file de l'administrateur porte `owner` : le nom du compte y est voulu, là seulement.
- Lot 1 seul avec l'ancienne interface : « Rendre illimité » n'envoie pas de mot de passe. Les essais d'écran modifiés vont avec le lot 2.
- `test_activation_en_direct[390]` échoue par moments (« Rechercher » visible à 23 %), aussi sur l'interface d'avant AF-39.
- Interface abîmée exprès : sept fautes sur sept trouvées ; Node est dans /home/forge/node/bin.
- Simuler une machine chargée : SIGSTOP puis SIGCONT sur son propre serveur d'essai. Un `sleep` dans `page.route` bloque aussi l'essai et ne prouve rien.
- Interface abîmée : vérifier qu'elle est compilée avant de compter l'échec comme une détection.
- `test_isolation_base.py` : écarter les huit essais qui copient la vraie base, pas seulement `test_dans_l_application`.

Voir [[preparation-ecrans-af38]], [[controle-credits-af38]] et [[accord-liste-fichiers]].
