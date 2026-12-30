---
name: controle-credits-af38
description: Contrôle du lot 1 des crédits (AF-38, 30/12/2026) - refusé puis accepté ; comparer les calculs finis aux paiements trouve ce que les essais par action ne voient pas
metadata:
  type: project
---

Lot 1 refusé le 30/12/2026 : soldes, courses, coupures et retour arrière bons, mais des calculs de films gratuits.

**Why:** 137 essais verts vérifiaient chaque action seule. Le journal des moteurs comparé au registre a trouvé les fuites en quelques minutes : payer se décide à la demande, alors que les calculs et les prises changent entre la demande et sa fin.
**How to apply:**
- Au recontrôle, lancer d'abord `test_credits_gratuits.py`, avec d'autres graines que 0 à 5 et 10 à 15.
- Chercher là où la demande précède ses prises : calcul en cours, file en pause, demande en échec reprise plus tard, réglage « sans arrêt » changé.
- Au hasard, « payé plus » n'est pas toujours une faute : forfait remplacé avant d'être épuisé, prise en échec encore à reprendre.
- Lancer les essais depuis le dépôt avec PYTHONPATH vers la copie, et `--static` : une copie sans git ni interface compilée fait échouer 13 essais de base et tous ceux d'écran pour rien.
- `test_isolation_base.py::test_dans_l_application` lit /srv/projects : l'écarter quand le chef l'interdit.
- Le chef interdit toute copie de la vraie base (30/12/2026) : remplir une base d'essai avec l'ancien code tiré de git. `test_isolation_base.py` en copie encore une.

Voir [[preparation-credits-af38]] et [[controle-isolement-af37]].

Préparation du recontrôle (30/12/2026, sans verdict) : règle de `cost` tranchée par le chef, essais adaptés.

- Les suites au hasard toléraient le 409 : `confirm` sans `cost` y était refusé en silence, aucune correction n'était exercée. Une suite au hasard doit exiger qu'au moins une correction payante passe.
- Dès qu'elles ont vraiment corrigé, la graine 5 a trouvé un film bloqué : droit vidéo rendu par `choose` alors qu'une réécriture en attente comptait dessus. Rejouer d'abord `test_revenir_a_l_ancienne_image_pendant_une_reecriture`.
- Une réécriture en échec devient caduque et est rendue quand le film avance : ne pas attendre son paiement.
- `test_credits_isolation.py` attend le lot 2 ; `test_isolation_base.py` est écarté.
- Lanceurs : copie figée de `src/` seulement, ménage par `menage.py`, éprouvé par SIGTERM. Le disque plein est venu de copies entières.

Contrôle 2 (30/12/2026, 18:30) : lot 1 accepté, graines 40 à 99 comprises.

- « src/ est figé » était annoncé une minute avant la dernière correction : tout un passage perdu. Relever les empreintes, et comparer les dates au message avant de conclure à un défaut non corrigé.
- `PYTHONPATH` fait échouer `test_voice_engine.py` pour rien : le lancer sans.
- Au lot 2 : lancer `test_credits_isolation.py`, sans ANIMEFORGE_E2E_LOT1. Au lot 3 : essais d'écran à écrire.
