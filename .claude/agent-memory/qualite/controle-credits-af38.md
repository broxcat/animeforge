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

Pour le lot 2 (lot 1 commité en ad2ac8a) :
- `test_terminal_refait_un_plan` n'accepte plus que `bank.admin.uid` (correction de `redo` rendue le 30/12).
- Essais prêts le 30/12/2026, passés sur un src/ encore en cours d'écriture : à rejouer. ANIMEFORGE_E2E_LOT1 et `--lot1` n'existent plus : `Bank` active ses comptes en réglant leurs crédits.
- `FOR_USERS` : compte jamais réglé ; `FOR_ACTIVATED` : ce qu'un compte activé a en plus.
- `test_imports_lents_ou_abandonnes` échouait par une course de l'essai (envoi arrivé avant la 4e connexion lente), pas par une régression : une mesure de 12 vagues ne suffisait pas à la voir, 25 oui.
- `test_credits_melange.py` mêle images hors film, illimité, prix changés et pannes. Graines déjà vues : 0 à 111 au plus ; en prendre d'autres.
- Le terminal ne voit que les projets de l'administrateur : le film d'un autre y est « inconnu ». Mineur ouvert : `redo` y trace ses débits à 0 sans compte, `write` au nom de l'administrateur.
- Témoin avant activation : 25 routes de calcul et de réglage, 403 pour un compte à 100 crédits et un illimité. À refaire après, compte activé contre compte jamais réglé.
- Backend travaille déjà sur la suite dès le commit : contrôler sur la copie figée, et comparer à l'empreinte du commit.

Règles de Lucas du 30/12/2026 au soir (cahier, paragraphe 10) : essais prêts, pas de verdict.
- `test_credits_nouveaux.py`. Compte d'avant AF-38 : `veteran` / `Bank.old`. Ne plus supposer qu'un compte neuf est fermé.
- Plus de cinq mots de passe confirmés à la fois : 429, même justes. Créer les comptes par vagues de quatre.
- Disque plein dans un tmpfs : SQLite n'ouvre pas la base par /proc/PID/root (il résout le lien). Tout lire par les routes.
- Dix fautes injectées, toutes trouvées. Une faute qui « ne fait que retarder » un remboursement se prouve : comparer le solde juste après l'action, pas seulement à la fin.
- Base des crédits occupée : la création d'un compte attend environ 30 s, puis réussit ; les crédits viennent à la première demande.
- Port de `lancer.py` : HTTP = HTTPS - 363. Au-delà de 35 parts depuis 9000, on tombe sur 8743 à 8745, souvent pris par un collègue : partir de 9200.

Lot 2, contrôle 1 (30/12/2026, empreinte 92e670bd…) :
- Graines vues jusqu'à 165 : en prendre d'autres au lot 3.
- Un échec sur cent passages compte : il a mené à un vrai défaut mineur, `film_removed` envoyé à personne quand la suppression tombe pendant un relevé d'`Announcer.snapshot` (films lus, puis propriétaires, sans transaction commune). `test_evenements_a_leur_seul_proprietaire` peut donc échouer une fois sur deux cents environ tant que ce n'est pas corrigé.
- Dans une course, le témoin « les deux côtés vus » doit avoir un départ sûr (1,5 s d'avance) : sous charge, 0,15 s ne suffit pas.
- Faux échecs de deux séries mêlées : même `--basetemp`, pas seulement les mêmes ports (autorités différentes, le second serveur est refusé).
- `mutations_credits.py` : le premier port par défaut est 10200 ; HTTP = HTTPS - 363, garder les plages disjointes, et loin de 9700 à 9799 (designer).
