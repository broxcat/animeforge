---
name: preparation-ecrans-af38
description: AF-38 lot 3 (écrans des crédits), refusé le 30/12 puis accepté le 31/12/2026 ; contour coupé à 390 px, fuites volontaires des suites au hasard, « Précédent », pièges de Playwright
metadata:
  type: project
---

Essais d'écran des crédits : `tests/e2e/test_credits_ecran.py`.

- Défaut trouvé à la préparation : à 390 px, compte activé, le contour du bouton « … » sort de l'écran à droite. Huit essais échouent pour lui seul ; ne pas les affaiblir.
- « Précédent » : le témoin échouait rarement car la page était quittée avant d'être posée (`IgnoreEventAndEvict`, lu par CDP `Page.backForwardCacheNotUsed` ; `notRestoredReasons` ne dit que « masked »).
- Interface abîmée exprès et compilée hors du dépôt (`node_modules` par lien) : neuf fautes sur dix trouvées, la dixième (« administrateur payant ») est sans effet, le serveur le déclare illimité.
- Premier contrôle (30/12/2026, web/src 814693f0) : REFUSÉ pour le seul contour coupé ; `film_removed` accepté (ancien code : événement envoyé à personne).
- Graines neuves : deux fausses alertes de « calcul gratuit ». L'essai comptait un forfait remplacé puis rendu ; les forfaits se comptent maintenant au registre.
- `tests/test_voice_engine.py` échoue avec une copie figée par `PYTHONPATH` : le lancer sans elle.
- Empreintes à relire en cours de route : `web/src` a changé pendant le contrôle.
- Deuxième contrôle (31/12/2026, web/src 97b04222) : ACCEPTÉ. Reste mineur : contour de l'onglet « Projets » de Ressources coupé à 360 et 375 px (AF-37).
- Une fuite volontaire doit vraiment calculer sans payer : la première version de (w) était rouge sans fuite (le code bloquait la vidéo). Lire la cause de l'échec, pas seulement « rouge », et comparer ancienne et nouvelle version de l'essai sur la même fuite.
- Un message qui disparaît quand le solde arrive par l'événement en direct ne se vérifie pas par sa présence : vérifier la réponse 402 et la raison sous la barre.

**Why:** un essai d'écran qui lit le montant dans la page se confirme lui-même ; ici tout montant vient des mouvements de la base.
**How to apply:** refaire les fautes volontaires si l'interface change, puis noter les captures une par une. Voir [[controle-credits-af38]] et [[controle-comptes-af36]].
