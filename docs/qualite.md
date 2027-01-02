# Contrôle qualité d'un lot

Propriétaire : qualite. À suivre en entier avant tout commit de lot. Une case non vérifiée est écrite comme telle, jamais supposée bonne.

## Préparer une instance d'essai

Jamais sur les services, les projets, le compte ni les certificats de Lucas. Moteur simulé, dossier et compte jetables, ports à soi :

```
E=$(mktemp -d)
export ANIMEFORGE_PROJECTS=$E/projets ANIMEFORGE_GPU_LOCK=$E/gpu.lock ANIMEFORGE_CONFIG_DIR=$E/acces ANIMEFORGE_BACKUPS=$E/sauvegardes
.venv/bin/animeforge account create        # identifiant et mot de passe d'essai, dans un terminal
.venv/bin/animeforge cert create
.venv/bin/animeforge serve --simulate --https-port 8743 --http-port 8380
```

- L'interface doit être compilée avant l'essai : `web/` vers `src/animeforge/static/`.
- Un essai avec les vrais modèles se fait seulement quand le chef a attribué la carte graphique.
- Navigateur : Playwright 1.66.1 (dépendance de test, `.[dev]`) avec le Chromium 1260 de `~/.cache/ms-playwright/`. Les deux vont ensemble : ne pas changer l'un sans l'autre. Sur une autre machine : `.venv/bin/playwright install chromium`.

### Outils prêts à l'emploi (`tests/e2e/`)

Moteur piloté, données toujours identiques, vraie carte jamais lue ni calculée. Vrai démarrage de `serve`, en HTTPS, avec une autorité neuve que Chromium reconnaît (magasin NSS jetable) : aucun contrôle de certificat n'est coupé.

```
export ANIMEFORGE_E2E=1 ; T="nice -n 19 .venv/bin/pytest -p no:cacheprovider"
$T tests/e2e                                                             # tout, à la suite
ANIMEFORGE_E2E_PORT=8746 $T --basetemp=DOSSIER tests/e2e/test_pannes.py  # une partie ; chacune prend trois ports et son dossier
.venv/bin/python tests/e2e/captures.py DOSSIER                           # captures à 1440, 1024 et 390 px
.venv/bin/python tests/e2e/instance.py DOSSIER_JETABLE                   # instance à la main ; essayeur, essai-jetable
.venv/bin/python tests/e2e/durees.py                                     # durée des connexions refusées ; seul, machine calme
.venv/bin/python tests/e2e/durees.py 150 --etats                         # inconnu, désactivé, provisoire expiré, supprimé
.venv/bin/python tests/e2e/durees.py 150 --adresses                      # la même mesure, adresse déjà connue ou neuve
.venv/bin/python tests/e2e/durees_objets.py 150                          # objet d'un autre compte contre objet inexistant
unshare -rn .venv/bin/python tests/e2e/hors_reseau.py                    # adresses hors du réseau local, dans un réseau privé jetable
```

**Plus vite, sans sauter un test.** Environ 8 min au lieu de plus de 30 :

```
.venv/bin/python tests/e2e/lancer.py DOSSIER_JETABLE [--parts 6] [--port 8800] [--static DOSSIER] [fichier...]
```

Les gros fichiers sont découpés ; le total réussi est comparé au total collecté, et un test oublié ou sauté compte comme un échec. Le dossier de chaque part est effacé dès sa fin, même après un échec, Ctrl+C ou SIGTERM (`menage.py`) : seuls restent `PART.log` et, en cas d'échec, `PART-journaux/`. Sous 10 Go libres, rien n'est lancé. Une part prend trois ports HTTPS, et trois ports HTTP 363 plus bas.

La suite rapide, en 30 s au lieu de plus de 2 min :

```
ls tests/test_*.py | xargs -P 6 -I{} sh -c 'n=$(basename {} .py); nice .venv/bin/pytest -q -p no:cacheprovider --basetemp=DOSSIER_JETABLE/$n {} > DOSSIER_JETABLE/$n.log 2>&1; echo "$? $n"'
```

- Le premier nombre de chaque ligne doit être 0. Un échec sous charge se relance seul avant de conclure.
- Essais qui échouent parfois sous charge, et réussissent seuls. **Accepté par Lucas le 29/12/2026** : ils ne bloquent pas un commit, mais un échec se relance seul 3 fois et se rapporte.
  - `test_resolutions.py::test_la_place_revient` : « database is locked » dans la lecture faite par l'essai (`rows` d'`instance.py`), avec 8 parts ; 3 sur 3 seul.
  - `test_isolation.py::test_quota` : délai dépassé une fois.
  - `test_comptes.py::test_flux_coupe_en_trois_secondes` : 3,9 s au lieu de 3,5 avec 6 parts, le calcul du mot de passe étant compté ; 3 sur 3 seul.
  - `test_comptes_ecran.py::test_de_la_creation_a_l_usage[390]` : l'écran de connexion d'un compte désactivé, normal dans les 2 s, arrive avant le dernier clic de l'essai ; 3 sur 3 seul.
- Les mesures de temps (`durees.py`, `durees_objets.py`) restent seules, machine calme. La machine est partagée : pas plus de six à la fois.
- Un nouveau fichier d'essais tient en une minute environ, et ne dépend d'aucun autre.
- Interface en cours d'écriture : la compiler dans un dossier jetable (`vite build --outDir DOSSIER`), puis `ANIMEFORGE_E2E_STATIC=DOSSIER`. Jamais dans `src/animeforge/static` : le vrai site le sert.
- Le dossier temporaire de la session est commun aux agents : travailler dans un sous-dossier à son nom.

- L'adresse du certificat (192.168.0.128) doit être celle de la machine d'essai.
- `DOSSIER_JETABLE/horloge` avance l'heure du serveur, en secondes : durée des sessions et des attentes.
- `ANIMEFORGE_E2E_RENEW=2` : certificat vérifié toutes les 2 s au lieu de chaque jour.
- Sans `ANIMEFORGE_E2E`, `.venv/bin/pytest` ignore ces tests.
- `tests/e2e/monde.py` : trois comptes remplis (images, film, prises, personnage), et l'inventaire de ce que chacun possède, base et fichiers.
- `tests/e2e/demarrage.py` : tout ce que `serve` fait avant d'écouter, migration comprise, puis s'arrête. Le HOME de chaque serveur d'essai est `DOSSIER/maison` : ses sauvegardes n'iront jamais dans le vrai `~/sauvegardes`.
- `ANIMEFORGE_E2E_VRAIE=DOSSIER` : copie d'une vraie base à lire, seulement avec l'accord du chef. Sans elle, `test_isolation_base.py` est sauté. Il lit aussi les fichiers de `/srv/projects`, sans rien y écrire.
- « Code figé » : relever les empreintes (`sha256sum`) avant, et les comparer après. Un code changé pendant le contrôle le rend nul.
- Code en cours d'écriture par les autres : copier **`src/` seul** (3 Mo) dans un dossier jetable, et lancer depuis le dépôt avec `PYTHONPATH=COPIE/src`. Jamais le dépôt, `moteur-voix/`, `.venv` ni `web/node_modules` : ces copies ont rempli le disque le 30/12/2026.
- Avant toute série : `df -BG /`. Moins de 10 Go libres : ne rien lancer, prévenir le chef. Tout dossier d'essai s'efface à la fin, échec compris : `trap 'rm -rf DOSSIER' EXIT`.
- `tests/e2e/comptes.py` : administrateur et utilisateurs d'essai par l'API. Un utilisateur agit depuis une autre adresse (`127.0.0.x`), sinon ses échecs se mêlent à ceux de l'administrateur.
- Bouton « Précédent » : seul le Chromium complet (`channel="chromium"`) garde les pages quittées en mémoire. La version allégée, celle des autres essais, ne le fait jamais.
- `DOSSIER_JETABLE/mode` provoque les pannes : `fast`, `slow`, `hold`, `sourd` (comme `hold`, mais l'annulation n'est vue qu'au changement de mode), `comfy`, `vram`, `vram-ours` (place tenue par nos moteurs), `oom` (mémoire épuisée pendant le calcul), `lost`, `error`, `burn` (111 °C à chaque calcul).
- Un mode peut viser une étape ou un plan : `hold:video`, `error:image:p2`. Ailleurs, le moteur va vite (`flash`).
- `DOSSIER_JETABLE/calculs.jsonl` : chaque chargement et chaque calcul des moteurs, avec processus, graine, texte et VRAM. `films.faults` y cherche deux modèles ou deux processus à la fois, une VRAM non rendue, un calcul refait ; `test_films_outils.py` prouve qu'il les trouve.
- `DOSSIER_JETABLE/plans` : nombre de plans du storyboard simulé (`5`, `10 long`) ; `long` porte les textes près des limites du schéma.
- `ANIMEFORGE_E2E_FAUTIFS=DOSSIER` : une vidéo à la cadence irrégulière y est gardée ; le message donne les écarts, l'empreinte reçue et celle du disque.
- `ANIMEFORGE_E2E_CAPTURES=DOSSIER` avec `test_films_longs.py` : une capture par état et par largeur, à regarder une par une.
- `DOSSIER_JETABLE/comfyui` : adresse d'un faux ComfyUI, sur lequel tourne la vraie reprise de la carte au démarrage. Le port 8188 est refusé.
- `DOSSIER_JETABLE/externe` : octets pris par un programme extérieur. La vraie règle d'Anima selon la taille (`need`) est appliquée à la carte simulée : au-delà d'environ 0,85 Go, un 1080p 21:9 attend. `ANIMEFORGE_E2E_RETRY=1` : nouvel essai après 1 s, au lieu de 30.
- `DOSSIER_JETABLE/tue` : le serveur se tue net pendant un film, à l'étape écrite (`load video`, `milieu image p2`, `apres video p2`, `montage`).
- `.venv/bin/python tests/e2e/terminal_essai.py DOSSIER_JETABLE resume PROJET` : la commande `animeforge`, avec les moteurs simulés de l'instance. Ne jamais lancer la vraie commande sur un film d'essai : service arrêté, elle chargerait les vrais modèles.
- `DOSSIER_JETABLE/chaleur` : point chaud lu par la vraie protection thermique ; un faux processus peut être tué, `coupes.txt` le note.
- `--static DOSSIER` ou `ANIMEFORGE_E2E_STATIC` : contrôler une autre version compilée de l'interface.
- `ANIMEFORGE_E2E_IDLE=5` : modèle déchargé après 5 s sans demande, au lieu de 5 min.
- `DOSSIER_JETABLE/requetes.txt` note ce que le serveur a reçu sous `/api`. C'est la seule preuve du nombre de téléchargements : ni Playwright ni CDP n'annoncent la demande d'un lien `download` (vérifié avec un lien témoin sans cet attribut).
- **Crédits (AF-38)**, `test_credits_*.py`. `caisse.py` : `Bank` (comptes et crédits), `salvo` (demandes déjà dans le serveur, sauf leur dernier octet, puis lâchées ensemble), `second` (deuxième processus sur les mêmes bases) et `audit`, le vérificateur d'invariants, passé après chaque essai. `test_credits_outils.py` prouve qu'il trouve chaque faute.
- `Studio.accept` (`caisse.py`) fait comme la page : lire le coût du 409, puis confirmer en le renvoyant. Un `confirm` envoyé sans `cost` reçoit un 409, et un essai qui tolère les 409 passe alors pour rien.
- Un compte neuf a ses crédits de base et il est activé. `veteran` (`comptes.py`), `Bank.old` et `people(..., old=True)` donnent un compte d'avant AF-38, jamais réglé : ligne écrite dans access.db avec les seules colonnes d'10a64fc. Les essais d'AF-37 s'en servent.
- Deux séries en même temps : un `--basetemp` et des ports à chacune. Avec le même dossier, la seconde efface les bases de la première : connexions refusées (401) et lignes en trop, sans aucun défaut du produit.
- `ANIMEFORGE_E2E_GRAINES=20-39` : d'autres suites au hasard pour `test_credits_gratuits.py`, `test_credits_melange.py` et `test_credits_nouveaux.py`.
- `ANIMEFORGE_E2E_COUPE=1` et `DOSSIER_JETABLE/coupe` (« avant débit », « apres remboursement », « avant recharge ») : le serveur se tue juste avant ou juste après la validation de la transaction qui écrit ce mouvement. À la création d'un compte : « avant compte » (sa ligne d'access.db), « avant ouverture » (sa ligne de crédits), et de même « apres ».
- `.venv/bin/python tests/e2e/mutations_credits.py DOSSIER_JETABLE [--src COPIE/src] [--plus]` : code abîmé dans une copie, et qui le trouve. Environ 3 min, 30 min avec `--plus` : à lancer en arrière-plan. Copies effacées à la fin, journaux gardés. Une mutation sans effet, un témoin qui échoue ou une faute que personne ne trouve font échouer le script.
- « Précédent » : Chromium jette parfois une page quittée avant d'être posée (`IgnoreEventAndEvict`, mesuré 1 fois sur 36 après 500 ms, 5 sur 12 après 30 ms). Le témoin attend la fin du réseau et recommence, cinq fois au plus ; s'il échoue encore, le navigateur ne garde rien et l'essai ne prouverait rien.
- Playwright refuse de cliquer un bouton `aria-disabled` : `click(force=True)`, sinon l'essai attend pour rien.
- `cancel`, `retry` et `DELETE` ne lisent pas de corps : une demande dont seul le corps est retenu part avant le signal. `salvo` retient alors la fin des en-têtes.
- `ANIMEFORGE_E2E_CLEANUP=0.3` : un passage de la suppression automatique toutes les 0,3 s, au lieu de 60. `DOSSIER_JETABLE/mort` tue le serveur à l'étape écrite (`journal`, `ligne`, `fichier`, `fin`).
- Pour voir une suppression : vieillir `media.created`, ajouter 7 jours à `cleanup.counter`, et redonner un seul lien physique aux images d'exemple. Rien ne part tant que le modèle est chargé : raccourcir aussi `ANIMEFORGE_E2E_IDLE` après une création.
- « Trop de parts » : le lanceur en accepte 121, la suite entière en compte davantage. La lancer en deux moitiés de fichiers, `lancer.py DOSSIER FICHIERS`.
- Chaque partie prend aussi trois ports HTTP, 363 plus bas. « address already in use » : un autre essai les occupe, changer `ANIMEFORGE_E2E_PORT`.
- Disque plein : petit disque en mémoire de 24 Mo, visible du seul serveur d'essai (`unshare`).

## 1. Carte

- [ ] Chaque critère d'acceptation est vérifié un par un, avec sa preuve.
- [ ] Chaque condition de la DoD est remplie.
- [ ] Rien d'annoncé n'est absent. Les fonctions futures sont grisées « À venir ».
- [ ] `docs/api.md` et `docs/design.md` décrivent ce qui est livré.

## 2. Parcours, dans un vrai navigateur

- [ ] Se connecter, se déconnecter, se tromper, attendre après trop d'essais, avec et sans « Rester connecté ».
- [ ] Compte : changer le mot de passe, fermer une session, fermer toutes les autres.
- [ ] Comptes (`test_comptes_ecran.py`) : créer, copier et donner le provisoire, première connexion, désactiver, réactiver, redonner, supprimer ; liste vide, longue, noms de 32 signes ; chaque refus sous son champ ; tout au clavier.
- [ ] Utilisateur activé (`test_isolation_ecran.py`) : Accueil, Générer, Films et Ressources dans la barre, Compte dans le menu « … » ; Canvas ramène à l'Accueil ; jamais « Bientôt ». Compte d'avant AF-38, pas encore activé : Ressources et Compte seulement, toute autre adresse y ramène ; Générer et Films « Bientôt », sans rien à ouvrir. Pour les deux : ni carte graphique, ni Canvas, ni réglage de l'administrateur ; aucune demande hors de ses routes, aucun 403, aucun mot d'un autre compte à l'écran.
- [ ] Administration et Compte (`test_admin_ecran.py`) : page introuvable pour un utilisateur, même tapée, et aucune requête interdite de son navigateur ; inviter, régler, rendre illimité, désactiver, supprimer sans recharger ; activité jusqu'au bout ; une carte en panne ne cache pas les autres ; clavier ; 1440, 1024, 390, 375 et 360 px. `ANIMEFORGE_E2E_GESTION=/compte` : pour lancer les essais sur l'interface d'avant.
- [ ] Changer de compte dans le même onglet, dans deux onglets et avec « Précédent », après une déconnexion et après une session fermée ailleurs : rien de l'autre compte à l'écran, dans le stockage, ni dans le cache du navigateur (lecture `only-if-cached`).
- [ ] Espace d'un autre compte : mot de passe, bandeau toujours visible, temps restant, aucune action, « Quitter » et « Précédent » ferment ; à 15 min les images quittent l'écran.
- [ ] Session finie pendant qu'on écrit : reconnexion au même endroit, aucun texte perdu, pas de fausse « Connexion perdue ».
- [ ] Créer depuis l'Accueil et depuis Générer ; recharger la page pendant et après le calcul.
- [ ] Grille, liste, vue agrandie, favori, téléchargement, variante, même graine.
- [ ] Téléchargement, d'une image et de plusieurs : une seule demande, rien d'ajouté à la page, flux direct intact, aucun `zip-*` restant dans `media/`.
- [ ] Temps annoncé : chargement compté seulement si le modèle n'est pas chargé, puis recompté après son déchargement.
- [ ] Résolutions : les 24 tailles et temps à trois largeurs, puis en 1080p créer, recharger, refaire, varier, Modifier, Réutiliser, ZIP ; ancien brouillon ; conseil au clavier et au toucher (`test_resolutions.py`).
- [ ] Projets : créer, renommer, déplacer une image, supprimer.
- [ ] Ressources : chaque onglet, recherche, filtres, sélection multiple, import.
- [ ] Personnages : créer, citer avec @, modifier, supprimer.
- [ ] Crédits (`test_credits_ecran.py`), montants lus dans la base, prix tous différents :
  - à zéro, bouton grisé mais atteignable, raison écrite, rien d'envoyé, texte gardé ; recharge faite à l'écran de l'administrateur, tout s'ouvre sans recharger la page ;
  - coût affiché égal au débit : une à quatre images, Varier, même graine, film court et normal, réécriture, 3 de plus, vidéo refaite, image changée (payée à la validation), correction qui écarte ;
  - prix monté entre l'affichage et le clic : images, variante, film, correction, réécriture ; rien ne part, les deux coûts sont dits, la saisie reste ; prix baissé : le plus bas est pris ;
  - illimité et administrateur : aucun coût, aucun « Gratuit » ; échec : réessayer à zéro, supprimer rend ;
  - « Mes demandes » : les siennes seulement, place, pause, annulation remboursée ; aucun mot des autres comptes dans la page ;
  - administrateur : recharger, fixer, illimité, limite, crédits de base, prix, champs refusés, réponse perdue puis renvoyée ;
  - compte ancien activé page ouverte : la saisie reste, rien ne se recharge ; clavier seul ; un million de crédits ; 1440, 1024 et 390 px, et la barre à 360 et 375 px. Dans Ressources, sous 390 px : un bouton qui dépasse de 1 px à 360 px, accepté pour AF-38 ; le contour de l'onglet « Projets » coupé de 3 à 4 px, présent depuis AF-37, défaut mineur connu.
- [ ] Les parcours ajoutés par le lot.

## 3. Pannes

- [ ] Serveur coupé pendant un calcul, puis relancé : message, puis reprise sans perte ni doublon.
- [ ] Page fermée pendant un calcul : la création se termine.
- [ ] Disque plein (petit système de fichiers d'essai) : message clair, rien ne reste bloqué.
- [ ] ComfyUI injoignable (adresse d'essai) : message clair, « Réessayer » aboutit ensuite.
- [ ] VRAM prise ou verrou de la carte pris : message clair, « Réessayer » aboutit ensuite.
- [ ] Annuler à chaque moment (`test_annulation.py`) : en attente de la carte, pendant un essai, à la dernière seconde, pendant une panne générale ; image seule, plusieurs images, film. Ni phrase, ni ligne, ni fichier qui reste ; la suite part sans attendre 30 s ; une panne générale garde la file arrêtée.
  Défaut mineur connu, présent avant AF-32 : `cancel_one` annonce l'image après avoir rendu le verrou. Si le calcul finit dans les mêmes millisecondes, une tuile « En attente » reste affichée jusqu'au rechargement. La base et les fichiers sont justes.
- [ ] Place insuffisante pour une grande image, avec et sans programme extérieur : le message dit ce qui manque et comment s'en sortir ; annuler libère la file (`test_resolutions.py`).
- [ ] Carte trop chaude, avec de faux capteurs : pause, coupure, trois coupures de suite, annulation et arrêt du service pendant l'attente (`tests/e2e/test_thermique.py`).
- [ ] Protection thermique : relevé bloqué puis débloqué, capteurs muets, 109 °C atteint avant que le moteur soit lancé, jamais un autre processus tué.
- [ ] Renouvellement du certificat raté : l'ancien reste servi, alerte dans l'app et dans le journal.
- [ ] Transformation de la base des comptes (`test_comptes.py`) : base écrite par le vrai ancien code, processus tué à chaque écriture du disque, plusieurs démarrages à la fois, retour arrière de `docs/depannage.md` suivi à la lettre. Une session ouverte avant reste valable.
- [ ] Passage à l'isolement (`test_isolation_base.py`), sur une copie de la vraie base : 5 projets, 127 images, 62 prises, 2 films, mêmes lignes et mêmes fichiers ; tué à chaque écriture, plusieurs démarrages à la fois, sauvegarde impossible, disque plein, base occupée ; ancien code sur la base migrée, retour de `docs/depannage.md` à la lettre, `account adopt`.
- [ ] Fichier importé faux, trop lourd ou trop grand : refus expliqué.
- [ ] Suppression automatique (`tests/e2e/test_nettoyage.py`) : empreintes d'une arborescence témoin avant et après ; serveur tué à chaque étape, heure avancée et reculée en marche et à l'arrêt, base verrouillée, disque plein, calcul en cours, jeton rejoué, liste changée dans un autre onglet. Au doute, elle garde.

## 4. Sécurité

- [ ] Chaque route répond 401 sans session. La liste vient de l'application, jamais recopiée.
- [ ] Rôles (`test_comptes.py`) : chaque route tirée de l'application répond 403 à un utilisateur et à un compte provisoire, sauf la liste de `docs/api.md` ; adresses, méthodes et en-têtes déguisés ; champs `role`, `uid`, `admin`, `disabled` ajoutés partout ; vrais fichiers, vignettes, prises et ZIP de l'administrateur. Bases et fichiers identiques après.
- [ ] Accès croisé (`test_isolation.py`), utilisateur vers utilisateur, vers l'administrateur et l'inverse : chaque route à identifiant répond, octet pour octet, comme pour un objet inexistant ; une route oubliée fait échouer l'essai. Listes mélangées, projet de destination, curseur, portrait, personnage cité, prises qui se suivent, jeton de ZIP, HEAD, `Range`, `If-None-Match`. Base et fichiers des victimes identiques après.
- [ ] Imports en masse (`test_imports_en_masse_ne_figent_pas_le_site`) : cent envois à la fois d'un compte, et les autres lisent, se connectent, importent ; l'administrateur le désactive ; chaque réponse en moins de 5 s (0,1 s mesurée le 29/12/2026, plus de 15 s avant la correction). Corps goutte à goutte, client parti, refus : places rendues, rien sur le disque (`test_imports_lents_ou_abandonnes`). Un lot par l'interface, dans deux onglets, ne rencontre jamais le 429 (`test_lot_importe_par_l_interface`).
- [ ] Partage de la machine entre comptes (`test_isolation.py`) : douze grandes images à la fois, 201 ou 429 avec sa phrase, rien en trop sur le disque ; un seul ZIP prêt par utilisateur, même après huit demandes simultanées (essai à répéter six fois : la course est intermittente).
- [ ] Crédits, courses (`test_credits_courses.py`) sur un puis deux processus : vingt lancements de quoi en payer un, deux comptes, recharge, prix changé, annulation contre début du calcul (les deux issues doivent être vues), double Réessayer, double annulation, recharge rejouée.
- [ ] Crédits, coupures (`test_credits_coupures.py`, `test_credits_coupures_calcul.py`) : tué avant et après la validation d'un débit, d'un remboursement et d'une recharge ; pendant un calcul ; relève par un autre processus ; base occupée.
- [ ] Crédits, prix et remboursements (`test_credits_prix.py`, `test_credits_corrections.py`, `test_credits_remboursements.py`) : chaque ligne des deux tableaux du cahier, annonce égale au débit, et chaque refus laisse base, file et films identiques.
- [ ] Crédits, calculs gratuits (`test_credits_gratuits.py`) : ce que les moteurs ont fini, comparé à ce qui est payé ; ruses connues, suites d'actions au hasard (graines neuves à chaque contrôle), suppression en route, calcul coupé puis réécrit, en échec ou supprimé, image changée pendant une réécriture.
- [ ] Crédits, tout mêlé (`test_credits_melange.py`) : images hors film, illimité, prix changés et pannes générales dans une même suite au hasard ; terminal ; phrases et champs de `docs/api.md`.
- [ ] Crédits, coupures sans résultat, terminal, suppression automatique, agrandissement, coût accepté (`test_credits_coupes.py`).
- [ ] Crédits, retour arrière (`test_credits_base.py`) : base d'essai remplie par 10a64fc, ouverte par cette version, par 10a64fc, puis de nouveau par cette version ; et l'inverse, avec des comptes créés par chacune.
- Limite acceptée pour AF-38 (30/12/2026) : les numéros de prises (`/api/takes/N`) sont communs à tous les comptes, depuis AF-37 ; un utilisateur peut en déduire l'activité des autres. Les changer est un travail à part.
- `test_isolation_base.py` lit une sauvegarde de la vraie base et `/srv/projects` : écarté de la suite pour AF-38, à écrire dans le rendu.
- [ ] Crédits, droits (`test_credits_droits.py`) : ses crédits, ceux d'un autre, prix, pause et ordre de la file, adresses et méthodes déguisées, champs ajoutés aux corps.
- [ ] Crédits, isolation (`test_credits_isolation.py`) : activation compte par compte, file et événements sans rien des autres, pannes sans commande système, quota, compte désactivé ou supprimé, coupure entre les deux bases.
- [ ] Crédits de base (`test_credits_nouveaux.py`) : compte neuf à 100 crédits et activé, compte ancien toujours fermé, nombre réglé par l'administrateur seul et pour les suivants seulement, coupure ou base occupée entre les deux bases, créations et premières visites simultanées sur deux processus : un cadeau, jamais zéro ni deux.
- [ ] « Court » passé à « normal » (même fichier) : différence rendue si aucune image du « normal » n'est calculée, gardée sinon ; douze suites au hasard où l'histoire vraiment écrite est comparée au forfait payé.
- [ ] Base des crédits occupée (même fichier) : le site continue de répondre, un lancement attend 30 s au plus, puis passe ou est refusé en entier.
- [ ] Disque plein, panne gardée en mémoire (même fichier) : « Reprendre », répété par un utilisateur pendant que la place revient, ne relance rien.
- [ ] Administration (`test_admin_api.py`, AF-39) : liste des routes de l'administrateur tirée de l'application et comparée à celle du contrat ; chacune refusée sans session, session fermée, compte désactivé ou supprimé (401), et à un utilisateur, activé ou provisoire (403, `test_comptes.py`) ; mot de passe pour l'illimité et la suppression, absent, faux, répété, simultané, et introuvable dans les réponses et les fichiers ; activité égale aux deux bases, sans aucun texte ni identifiant de création, page par page avec des dates égales ; nom du compte dans la file de l'administrateur seulement.
- [ ] Administration, fautes volontaires (`mutations_credits.py --admin`, 30 min environ, src figé) : les quatorze trouvées par nos essais, témoin vert.
- [ ] Crédits, mutations (`mutations_credits.py --plus`) : (a), (b) et (c) trouvées chez backend et chez qualite, les autres (d à y) par l'un des deux au moins, témoin vert. (w), (x) et (y) sont des calculs gratuits, cherchés par les suites au hasard : à rejouer si leur calcul change.
- [ ] Durée des réponses (`durees_objets.py`) : aucun « ÉCART » entre l'objet d'un autre et un objet inexistant, quinze routes. Exception acceptée par Lucas le 29/12/2026 : environ 0,01 ms sur 4 routes (`GET .../file`, `PATCH /api/media/{id}`, `POST /api/media/downloads`, `GET /api/projects/{id}`), trop peu pour s'en servir.
- [ ] Changement de compte (`test_comptes_ecran.py`) : à chaque image affichée, aucune tuile de l'ancien compte hors de la Connexion.
- [ ] Trois flux ouverts à la fois : aucun signe de l'activité d'un autre, pas même un événement vide. File : les demandes des autres sans nom, texte ni film.
- [ ] Aucun calcul pour un utilisateur, même si la liste fermée laissait passer (`ANIMEFORGE_E2E_OUVERT`). Quota de 1 Go avec des imports simultanés : jamais un octet de plus, aucun fichier d'un import refusé.
- [ ] Espace d'un autre (`test_isolation_admin.py`) : sans mot de passe, avec un faux, trace impossible à écrire, 15 min, autre session, déconnexion, redémarrage, compte supprimé ; aucune écriture par cette porte.
- [ ] Aucune action ne vise l'administrateur ; un utilisateur ne voit et ne ferme que ses sessions.
- [ ] Essais contre un compte : pas plus en une heure avec une ruse (connexion à soi, changement de mot de passe, provisoire redonné, noms mêlés) que sans. Relevé : 12 au plus.
- [ ] Désactiver, supprimer ou redonner pendant une connexion ou un changement de mot de passe, à dix moments : aucune session ne survit.
- [ ] Provisoire : 7 jours, session ouverte comprise ; absent des bases, des journaux, du stockage et de la mémoire de la page après fermeture (avec un témoin qui le trouve avant).
- [ ] Inconnu, désactivé, provisoire expiré, supprimé : même réponse et même durée. Limite connue, conséquence des adresses connues par compte, et pas plus loin : après dix échecs venus d'ailleurs, une adresse connue d'un compte utilisable y répond 401, et 429 partout ailleurs (`test_ce_que_dit_une_adresse_connue`).
- [ ] `Host` et `Origin` étrangers, absents, en HTTP ou avec un autre port refusés. Adresse hors du réseau local refusée.
- [ ] Mots de passe essayés à la suite : attente croissante par adresse et par compte, 15 min au plus, jamais définitive, gardée au redémarrage.
- [ ] Identifiant connu, inconnu ou malformé : même code, même corps, mêmes en-têtes, même durée (médianes et dispersion notées).
- [ ] Session fermée ou mot de passe changé : l'ancien jeton est refusé aussitôt, flux SSE coupé en quelques secondes.
- [ ] Cookie `__Host-`, Secure, HttpOnly, SameSite=Strict ; faux, vide, très long ou en double sans effet. 12 h ou 30 jours.
- [ ] Port HTTP : redirige seulement, aucune route, aucun cookie, aucune adresse étrangère. TLS 1.2 au moins.
- [ ] Autorité limitée à nos deux noms, clés en 0600, dossiers en 0700.
- [ ] Sauvegarde, restauration (`docs/sauvegarde.md`) et changement d'autorité (`docs/securite.md`) suivis à la lettre sur des dossiers d'essai : jamais bloqué dehors.
- [ ] Le navigateur n'envoie que des identifiants ; un chemin à la place est refusé.
- [ ] ZIP préparé : 401 sans session et 403 depuis un autre site, sans consommer le jeton ; jeton faux, expiré ou rejoué, chemin à la place : 404 ou 422.
- [ ] Un texte contenant du HTML s'affiche tel quel.
- [ ] Aucune requête vers Internet. ComfyUI et llama-server n'écoutent que sur 127.0.0.1.
- [ ] Aucun secret dans le code, l'historique git, les journaux, les bases, les réponses d'erreur, le stockage du navigateur, `.claude/` ni les mémoires des agents.
- [ ] Aucun modèle, rendu ou image dans git, hors `web/public/vignettes/` et `docs/captures/`.

## 5. Visuel

À 1440, 1024 et 390 px, pour chaque écran modifié :
- [ ] Alignements, espaces, coupures : rien ne déborde, rien ne se chevauche.
- [ ] États de `docs/design.md` : vide, chargement, en cours, terminé, erreur, connexion perdue, sans résultat, très longue liste, texte très long.
- [ ] Grille « Rempli » : images en hauteur entières, autres formats recadrés, tuile toujours en 16:9.
- [ ] Aucune nouvelle valeur de style hors de `variables.css`.
- [ ] Contraste de 4,5:1 au moins, mesuré.
- [ ] Boutons rouges des confirmations : toujours rouges et lisibles au survol, dans les comptes, projets, images, personnages, plans et films (`test_boutons_rouges_au_survol`).

## 6. Clavier et mouvement

- [ ] Parcours complet sans souris. Focus toujours visible, rendu à la bonne place après un panneau ou une boîte.
- [ ] Contour à chaque arrêt de Tab : 2 px, arrondi comme l'élément, non rogné, jamais sous une barre fixe (`tests/e2e/test_focus.py`).
- [ ] Échap ferme ce qui est ouvert au-dessus, et rien d'autre.
- [ ] Animations d'interface de 150 à 200 ms, coupées si le système le demande.

## 7. Moteurs, si le lot les touche

- [ ] Scripts qui prennent la carte : chaque point d'entrée lancé avec un faux capteur (303 W, illisible, absent, 272 W, puis limite changée en cours) et un verrou témoin ; VRAM prise ; temps de carte compté même en échec, et avec deux séries à la fois.
- [ ] Images notées à l'aveugle : grille figée avant la première image, tous les essais remis sous un nom tiré au hasard, notes et empreinte données avant la correspondance. Compter à part les images choisies par le code, les essais acceptés et ses erreurs de choix.
- [ ] Temps, pic de VRAM et mémoire débordée mesurés et notés dans `docs/mesures.md`.
- [ ] Même graine, même fichier. Calculer une autre image entre les deux : sinon ComfyUI rend son résultat gardé, en moins d'une seconde, et rien n'est prouvé.
- [ ] Résultats regardés : visage, mains, couleurs, scintillement. Vidéo ou image modifiée : comparaison côte à côte avec la source ou l'ancien réglage.
- [ ] Son : mesures refaites par qualite, puis extraits sous un nom tiré au hasard, pour une écoute en aveugle par Lucas. Un agent n'écoute pas : sans cette écoute, écrire « non écouté ».
- [ ] `engines/base.py`, `thermal.py`, `vram.py` ou `gpu.py` changé, ou `montage.py` pour le son : tests du moteur voix relancés (liste dans `CLAUDE.md`).
- [ ] VRAM rendue après déchargement.
- [ ] Script de mesure : avec de faux capteurs au-dessus de la limite de puissance exigée, chaque point d'entrée refuse de calculer, y compris le script lancé directement, et si la limite change pendant l'attente de la file du site.
- [ ] Image produite par un collage : regarder à l'œil visage, bras, mains et contours. Un contrôle par le code (teint, pièce gardée) accepte un visage troué.

## 8. Tests

- [ ] `.venv/bin/pytest` entièrement vert.
- [ ] Un test pour chaque comportement et chaque panne ajoutés.

## 9. Films (AF-10)

Une case par exigence de Lucas. « Simulé » : moteurs et carte simulés, preuve rejouable. « Carte » : à voir aussi avec les vrais moteurs, la carte graphique attribuée par le chef ; une réussite simulée ne la coche pas.

| | Exigence | Preuve attendue |
|---|---|---|
| [ ] | Tous les plans d'une étape avant de changer de modèle | Simulé : trois chargements pour un film (`test_films_parcours.py`). Carte : `handovers` et journal du service |
| [ ] | Un seul gros modèle à la fois, un seul processus qui calcule | Simulé : `films.faults` vide dans tous les essais. Carte : VRAM relevée pendant tout le film |
| [ ] | VRAM rendue et mesurée entre deux modèles | Simulé : rien de tenu avant chaque chargement. Carte : `before`, `peak`, `after` de chaque passage, notés dans `docs/mesures.md` |
| [ ] | Programme extérieur distingué de nos moteurs | Simulé : phrase d'attente, aucun échec, reprise seule (`test_films_pannes.py`). Carte : la phrase nomme le bon responsable ; aucun processus étranger arrêté |
| [ ] | Protection thermique à chaque étape | Simulé : coupure pendant storyboard, image et vidéo, puis reprise. Carte : point chaud relevé pendant tout le film |
| [ ] | Une seule file pour le site et le terminal | `test_films_terminal.py` : service en marche, arrêté, relancé pendant un calcul, terminal tué |
| [ ] | Plusieurs projets, ordre modifiable, pause, annulation | `test_films_file.py` : ordre et pause gardés après un arrêt brutal ; annulation en moins de 5 s ; images de Générer et films mêlés |
| [ ] | Arrêt après le storyboard, puis après les images | Rien ne se calcule sans accord ; 409 avec la liste des plans sans choix ; `resume` garde les arrêts, seul `--auto` les enlève |
| [ ] | Corriger, ou refaire un plan seul | Prises écartées annoncées avant, jamais effacées ; empreintes des autres plans identiques ; seul le plan touché est calculé |
| [ ] | Trois images par plan, à choisir | Neuf images pour trois plans, choix gardé après de nouvelles prises, comparateur au clavier (`test_films_ecran.py`) |
| [ ] | Option « sans arrêt » | Film fini sans aucune demande ; choix marqués `auto`, jamais présentés comme un jugement |
| [ ] | Chaque prise garde texte, graine, modèle, réglages et durée | Texte et graine comparés à ce que le moteur a reçu. Carte : même graine, même image |
| [ ] | Film muet, 832x480, cadence constante | `ffprobe` : une seule piste, 16 images/s, écart constant, autant d'images que la somme des plans. Carte : film regardé en entier |
| [ ] | Coupure pendant une image, une vidéo, entre deux étapes | `test_films_coupures.py` : douze moments, cinq coupures de suite ; nombre de calculs et empreintes comparés, même graine pour le calcul coupé |
| [ ] | Un plan en échec n'arrête pas les autres | Les autres vont jusqu'à la vidéo, aucun film incomplet, reprise du seul plan manquant |
| [ ] | Panne générale : la file s'arrête, rien n'échoue | ComfyUI arrêté, carte perdue, disque plein : phrase affichée, « Relancer la file » aboutit, ni perte ni doublon |
| [ ] | Tout depuis le site, sans terminal | `test_films_site.py` à 1440, 1024 et 390 px, de l'idée au téléchargement. Carte : le même parcours, fait à la main |
| [ ] | Dans le style de l'application | Captures de chaque état du tableau « Un film » de `docs/design.md`, à trois largeurs, regardées une par une |

Aussi, propres aux films :
- [ ] Deux onglets, `revision` périmée, dix approbations ou corrections simultanées, double clic : jamais un second lot de calculs (`test_films_securite.py`).
- [ ] Lecture partielle (`Range`), identifiant faux ou chemin, HTML dans l'idée, le nom, un résumé et la consigne.
- [ ] Parcours de Lucas en entier au navigateur, une boîte de correction ouverte pendant qu'un autre onglet corrige (`test_films_lucas.py`).
- [ ] Films de 5, 6 et 10 plans, textes au maximum, chaque état à trois largeurs : débordement, contraste, focus (`test_films_longs.py`).
- [ ] Nombreux films : 50 films de 10 plans, la page Films reste vive pendant un calcul.
- [ ] Temps écrits à l'écran comparés à `docs/mesures.md`, chargement du modèle compris.
- [ ] Reprise au démarrage : calcul laissé dans ComfyUI par un AnimeForge tué net arrêté, file vide, en pause ou arrêtée ; calcul d'un autre programme jamais annulé ; ComfyUI arrêté, le site répond tout de suite (`test_films_reprise.py`, faux ComfyUI).
- [ ] Suppression automatique : un film en file, en attente, annulé ou en échec garde toutes ses prises, pendant qu'une création témoin part (`test_films_base.py`).
- [ ] Base d'AF-31 (`tests/e2e/base-af31.sql`, figée) : migrée sans perte, rouverte, et encore utilisable par la version précédente.

## 10. Voix (AF-42)

- [ ] Vraie étape 06, sur une copie jetable de `moteur-voix/` et un faux ComfyUI : tuée net et par SIGTERM à plusieurs moments, manifeste identique après reprise, aucun processus ni fichier `.tmp` restant.
- [ ] Verrou de la carte tenu pendant 06 ; aucun processus voix pendant un rendu.
- [ ] Sans N, sans références, N absurde, réponse périmée ou d'une autre scène : une question ou un refus, jamais un choix.
- [ ] Réplique de test : 1 ms de recouvrement, scène renommée ou remplacée, copie renommée, ligne ajoutée après coup. `09_train.py` est lancé pour de vrai, avec et sans `--dataset`. Aussi : ancien manifeste sans empreinte, fichier substitué avant leur ajout, `--resume` après une réplique réservée, note absente ou modifiée.
- [ ] Regroupement et parole perdue mesurés sur d'autres personnes que celles de l'essai, avec 2, 3 et 4 personnes.
- [ ] Base ouverte par la version précédente, puis de nouveau par la nouvelle : images calculées, demandes de voix intactes.

## 11. Page Voix (AF-43)

Essais : `test_voix_depot.py`, `test_voix_isolation.py`, `test_voix_ecran.py` (outils dans `voix.py`), moteurs simulés. L'instance pose un dossier `moteur-voix/` à elle : jamais celui de Lucas.

- [ ] Parcours par la page à 1440, 1024 et 390 px : créer (VO ou VF), déposer, donner le nombre de personnes, « C'est lui », second clip reconnu seul, doutes, passages, statistiques, renommer, supprimer sans reste.
- [ ] Dépôt : fichier corrompu, tronqué, faux, sans son ou playlist au milieu de bons ; autre contenu à la reprise ; morceau rejoué, décalé, trop gros ; quatre envois simultanés du même fichier ; deux onglets.
- [ ] Serveur tué pendant un morceau, pendant la vérification, à chaque étape, et entre la fin de l'analyse et l'effacement de la vidéo : tout reprend, rien n'est compté deux fois.
- [ ] Disque : 10 Go toujours libres, place pour un dépôt mais pas pour deux, place perdue en cours d'envoi, disque réellement plein (petit disque en mémoire). Vidéo effacée dès que l'audio est extrait, aucune image de vidéo écrite.
- [ ] Annuler depuis la page, la file et le terminal, voix du terminal comprise : le calcul s'arrête. Supprimer la voix ou le clip pendant que l'arrêt n'est pas fini (`mode` `tetu` : l'étape finit et écrit quand même) : aucun fichier sans maître.
- [ ] Suppression : jamais hors de la voix, avec un lien à la place d'un dossier, d'un fichier, ou d'un dossier parent. Les voix du terminal restent intactes.
- [ ] Accès : liste des routes tirée de l'application ; chaque route à identifiant répond comme pour une voix inexistante, octet pour octet, dans les trois sens, liste fermée ouverte (`ANIMEFORGE_E2E_OUVERT`). File, espace et événements compris.
- [ ] Émotion et réponses comptées aussitôt, file en pause, dans la page. Une émotion seule sur un passage douteux ne compte pas : c'est le contrat.
- [ ] Carte trop chaude pendant chaque étape de voix, par la vraie protection (`DOSSIER_JETABLE/protege`) : pause dite sur le clip, ou dans l'en-tête pour `review` et `drop` ; à 109 °C la file s'arrête et le dit, rien en échec, rien relancé sans accord. Sans `protege`, l'instance relance seule après une coupure, comme pour un film : ne rien conclure.
- [ ] Gros fichier, sauté par défaut (2,2 Go de disque, rendus à la fin) ; à lancer une fois par lot : `ANIMEFORGE_E2E=1 ANIMEFORGE_E2E_GROS=1 .venv/bin/pytest -s -p no:cacheprovider --basetemp=DOSSIER tests/e2e/test_voix_ecran.py -k gros_fichier`. Mémoire du serveur et du navigateur affichée, site vif.
- [ ] Retour arrière, `ANIMEFORGE_E2E_ANCIEN=DOSSIER/src` (code de la version d'avant) : nouvelle, ancienne, nouvelle, sans boucle dans la file.
- [ ] Fautes volontaires, `mutations_voix.py DOSSIER_JETABLE --src COPIE/src` : les dix-sept trouvées, témoin vert. Environ 1 min.
- [ ] Vrai moteur, la carte graphique attribuée par le chef : deux clips par la page, annulation pendant une vraie séparation, processus mort et VRAM rendue.

Dans l'instance : `DOSSIER_JETABLE/libre` (octets libres annoncés), `lent` (disque lent), `ANIMEFORGE_E2E_RESERVE` (réserve en octets), `tue` avec `morceau`, `controle`, `controle-fini`, `menage`, `menage-fini` ou une étape. Tout essai se fait sur une copie figée de `src/` (`PYTHONPATH=COPIE/src`) : un fichier modifié pendant la série donne de faux échecs.

## 12. Agrandir (AF-35)

Critères figés le 01/01/2027, avant le premier contrôle. « Simulé » : sans carte, preuve rejouable. « Carte » : vrai moteur, carte attribuée par le chef ; une réussite simulée ne la coche pas.

Outils : `agrandir.py fabriquer DOSSIER` (44 fichiers, 15 Mo), `verifier SOURCE SORTIE`, `suivre SOURCE SORTIE` (vraie vidéo, image par image). Chaque image porte son numéro et son inverse. `test_agrandir_outils.py` prouve que le vérificateur accepte une sortie juste et trouve 26 fautes volontaires, un son décalé et une plage changée. Dossier d'une instance : jamais sous `/srv/projects`, elle le refuse.

Essais simulés, 30 min environ en tout : `test_agrandir_fichiers.py` (formats, refus, 4 modèles × 3 tailles), `test_agrandir_file.py` (pause, arrêts brutaux, priorité, place, crédits), `test_agrandir_comptes.py` (isolement), `test_agrandir_ecran.py` (page, aux trois largeurs), `test_agrandir_carte_prise.py`. Instance : `DOSSIER/absents` rend un modèle indisponible, `DOSSIER/tue` arrête net à un moment choisi, `ANIMEFORGE_E2E_RESERVE` et `ANIMEFORGE_E2E_PLACE` règlent la réserve et la place par compte. `mutations_agrandir.py DOSSIER_JETABLE` abîme une copie du code de 14 façons : chacune doit être trouvée, le témoin doit réussir.

| | Exigence | Réussi si |
|---|---|---|
| [ ] | Carte prise, même par un autre programme (lot 1, `test_agrandir_carte_prise.py`) | Simulé, vrai verrou : image, film, voix attendent 4 s et plusieurs essais, l'attente est écrite à l'écran et au journal, ni « en échec » ni trace ; arrêt brutal pendant l'attente ; reprise sans clic ; un débit, un calcul. Annuler rend les crédits d'une image ; un film annulé reste payé jusqu'à sa suppression (AF-38). Échoue sur le code d'avant |
| [ ] | Cadence et images : 16, 24000/1001, 24, 25, variable, en .mp4, .mkv et .mov | `verifier` ne dit rien : même nombre, même ordre, aucun numéro sauté, doublé ou mêlé, `r_frame_rate` égale en fraction, chaque horodatage à 2,1 ms près (arrondi du .mkv) |
| [ ] | `complet.mkv` : 2 sons, 2 sous-titres, 2 polices, chapitres, titre | Paquets, polices, langues, titres, pistes « par défaut » et « forcé » identiques. Un sous-titre ne devient pas « par défaut » (ce que fait FFmpeg sans `-disposition`) |
| [ ] | Son calé : départ de l'image à 0,5 s, du son à 0,7 s, de tout à 5 s, AAC à 23,976, son plus long | Écart de moins d'une image, par les paquets et par les bips décodés ; première image présente, aussi dans l'extrait de 10 s |
| [ ] | Affiche jointe, vidéo sans son, d'une seule image, immobile, debout, tournée par étiquette, dimensions impaires, 10 bits, 4:4:4 | Acceptée et juste, ou refusée avant le lancement par une phrase claire ; jamais une erreur en cours de calcul |
| [ ] | Proportions | Écart de 2 px au plus sur la largeur affichée, pixels non carrés compris ; 832x480 donne 1872x1080 ; aucune bande, lue dans le fichier et dans Chromium |
| [ ] | Couleurs | Étiquettes identiques. Conversion seule, sans modèle (matrice, plage, primaires) : 2 niveaux au plus en Y, U et V (`verifier SOURCE SORTIE 2`). Avec modèle, sur la mire : 8 au plus ; au-delà, vérifier sur de vraies images avant de parler de défaut, car les aplats fabriqués exagèrent (19 vus en phase A, 0 à 4 sur de vraies images) |
| [ ] | HDR10, HLG | Signalés et refusés avant tout débit |
| [ ] | Entrelacé, déjà à la taille ou au-dessus | Signalés avant de lancer |
| [ ] | Tronqué, abîmé au milieu, sans index, vide, texte, playlist, `ffconcat`, son seul | Refus clair au dépôt, ou échec clair et remboursé ; jamais une sortie annoncée bonne. Aucun fichier local lu. Nom avec `'`, `;`, `$(...)` : rien d'exécuté |
| [ ] | L'original | Empreinte et date identiques après réussite, échec, annulation et arrêt brutal ; un film du site aussi |
| [ ] | Tué net pendant un morceau, entre deux, pendant l'assemblage, puis relancé | `verifier` ne dit rien ; les morceaux finis ne sont pas recalculés (journal) ; un seul débit ; aucun fichier orphelin |
| [ ] | Pause, reprise, annulation | Pause affichée en 5 s au plus après le clic ; carte libérée à la fin du morceau en cours. Carte : ce temps mesuré pour un modèle léger et un lent ; au-dessus de 60 s, défaut (décision du chef, 01/01/2027). Annulation en 5 s au plus : processus mort, VRAM rendue, morceaux effacés, crédits selon le contrat, une seule fois |
| [ ] | Rendu demandé pendant un agrandissement | Passe au prochain morceau, 60 s au plus, mesuré sur la carte comme la pause ; l'agrandissement reprend seul ; jamais deux modèles à la fois |
| [ ] | Disque | Jamais moins de 10 Go libres, demandes simultanées comprises ; place perdue en route : arrêt clair, repris quand elle revient. Jamais toutes les images sur le disque : dossier de travail relevé chaque seconde |
| [ ] | Site pendant l'assemblage d'un gros fichier | Carte : page et enregistrement en moins de 5 s pendant tout l'assemblage de 8 Go. Simulé sans carte : un gros fichier écrit puis vidé, base relevée |
| [ ] | Mémoire graphique insuffisante | Tuiles plus petites, puis échec clair et remboursé ; aucune image sautée. Carte : avec et sans tuiles, aucun raccord visible |
| [ ] | Chaleur | Simulé : pause, puis coupure à 109 °C, reprise au même morceau. Carte : point chaud relevé toutes les 2 s, seuils inchangés |
| [ ] | Comptes | Chaque route tirée de l'application : l'objet d'un autre répond comme un objet inexistant ; file, événements, fichiers, extraits et téléchargement compris ; le même fichier déposé par deux comptes donne deux dépôts |
| [ ] | Crédits | Annonce égale au débit ; prix changé avant l'accord ; double lancement, double annulation ; échec remboursé une fois ; `audit` vide |
| [ ] | Les 7 modèles dans la page, 2 groupes, défauts signalés, « à confirmer » | Textes comparés à `docs/agrandissement.md`. Modèle indisponible affiché avec sa raison, non lançable, même par l'API |
| [ ] | Les 4 modèles d'anime, depuis la page | Carte : lancés au clic dans Chromium, `verifier` muet pour chacun, modèle noté sur le résultat ; quatre sorties différentes |
| [ ] | Comparaison de 1 à 4 modèles sur 10 s, curseur | Même image des deux côtés à chaque position (numéro lu à l'écran) ; souris, clavier et toucher |
| [ ] | « Garder les couleurs d'origine » | Désactivée au départ. Activée : U et V à 2 niveaux au plus de la source agrandie classiquement |
| [ ] | Temps annoncé | Carte : temps réel entre 60 et 100 % de l'annonce (marge de 25 % et préparation comprises). Hors de cette plage : le chiffre et la cause ; au-dessus de 100 %, un défaut. Taille : réelle au plus égale à l'annonce. « Préparation de la carte » dite la première fois, absente après un redémarrage |
| [ ] | 24 min du début à la fin | Carte : 34 526 images, à recompter dans la source ; `verifier` sans numéro et `suivre` muets ; son au début, au milieu et à la fin ; temps, point chaud, VRAM et taille notés ; regardée par extraits |
| [ ] | Scintillement, lignes, visages | Carte : côte à côte avec la source, grille figée avant, modèles sous un nom tiré au hasard. Lucas juge en mouvement |
| [ ] | Écrans | Vide, dépôt, analyse, refus, choix, extrait, attente, calcul, pause, échec, fini, à 1440, 1024 et 390 px ; clavier seul ; aucun débordement ; contraste de 4,5:1 ; notes de 4 au moins |
| [ ] | Fautes volontaires dans le code livré | Chacune trouvée, témoin vert : image perdue au raccord, morceau refait en double, débit en double, original ouvert en écriture, filtre de compte retiré |

Contrôle sur la carte du 02/01/2027, à refaire à tout changement du moteur : reprise après une vraie coupure de la machine (38 morceaux gardés sur 39, 34 526 images justes), carte rendue en 33 à 48 s au pire, 4 modèles d'anime au clic, 32 fichiers de formats, mémoire prise par un autre programme.

Pièges de ces mesures :
- Un disque occupé par un autre agent fait passer le même calcul de 19 à 32 s. Attendre `/proc/pressure/io` sous 2 % avant chaque temps.
- Comparer à l'annonce redemandée à la version contrôlée, jamais à celle gardée dans un ancien relevé.
- `suivre` réduit l'image à 32x18 : sur une image presque immobile, il peut désigner la précédente à tort. Remesurer de près avant de parler de défaut.
- `df` ne dit pas si le stockage de l'hôte est plein : `fsync` peut répondre « plus de place » avec 73 Go libres. Les séries simulées se lancent alors dans `/dev/shm`.
- Deux séries en même temps : un `ANIMEFORGE_E2E_PORT` différent pour chacune, à 20 d'écart.

Non couvert par les fichiers d'essai : sous-titres en images (PGS, DVD), FFmpeg ne sait pas en fabriquer depuis un texte ; vraies prises de vues ; Dolby Vision.

## 13. Réserve disque de l'hôte (AF-44)

`df` ne voit pas la réserve commune de l'hôte. Contrat : `docs/api.md`. Essais simulés, 5 min : `test_reserve_hote.py` ; `Instance.pool(data, meta, size, age)` écrit le relevé. Fautes volontaires p à w de `mutations_agrandir.py`.

| | Exigence | Réussi si |
|---|---|---|
| [ ] | Seuils 79, 80, 87,9 et 88 %, données et métadonnées | `ok`, `warn`, `warn`, `full` ; à 88 %, image, film, voix, dépôt, essai, agrandissement et réessai répondent 507, sans débit ni ligne en base ; supprimer reste permis |
| [ ] | Place promise | Le calcul demandé, ceux en file (tous comptes, demandes simultanées) et les dépôts ouverts comptent ; annuler rend la place |
| [ ] | Chiffre absent, abîmé, du futur ou vieux de plus de 2 h | Averti ; petit calcul accepté, calcul de plus de 1 Go refusé ; jamais une erreur du serveur |
| [ ] | Réserve remplie entre l'accord et le départ | La file attend et le dit, arrêt brutal compris ; repart seule ; un seul débit ; annuler rembourse |
| [ ] | Moins de 10 Go pendant un agrandissement | Arrêt après le morceau, gardé ; reprise sans rien refaire |
| [ ] | Page | Bandeau sur Générer, Films, Agrandir et Voix, aux trois largeurs ; les chiffres à l'administrateur seul |
| [ ] | Script de l'hôte, faux `pct` et `lvs` | Le chiffre juste, lisible par le site. `lvs`, `pct push` ou `mv` en échec, réponse inattendue : l'ancien relevé reste, code de sortie non nul. `--essai` n'écrit rien |
| [ ] | Vrai hôte | Par Lucas seulement : le script n'a jamais tourné sur un vrai Proxmox |

## Notes

De 1 à 5, avec une phrase de justification. **En dessous de 4 sur un point, le lot est refusé.**

| Point | Question |
|---|---|
| Clarté | Comprend-on quoi faire sans explication ? |
| Cohérence | Tout suit-il `docs/design.md` ? |
| Finition | Voit-on un défaut en regardant de près ? |
| Rapidité | L'interface répond-elle aussitôt, même pendant un calcul ? |
| Ressemblance d'usage avec Kling | Retrouve-t-on les mêmes parcours, sans rien copier d'interdit ? |

## Défauts

| Gravité | Sens |
|---|---|
| Bloquant | perte de données, faille, parcours impossible |
| Majeur | fonction fausse ou pénible, critère de la carte non rempli |
| Mineur | défaut visible sans conséquence |

Pour chacun : gravité, étapes pour le reproduire, preuve (capture, journal ou commande), propriétaire du fichier.

## Verdict

**ACCEPTÉ** ou **REFUSÉ**, les notes, les défauts, puis ce qui n'a pas pu être vérifié. Un défaut bloquant ou majeur ouvert entraîne un refus, comme tout défaut de sécurité, même mineur.

## Commandes de la documentation (AF-30, 26/12/2026)

« Essayée » : lancée par qualite, sur des dossiers jetables ou en lecture seule. « Non essayée » : raison donnée ; ce que dit un autre document n'est pas une preuve d'ici.

| Commandes | Où | État |
|---|---|---|
| `python3 -m venv`, `pip install -e '.[dev]'`, `pytest`, `demo` (dossier jetable) | README, installation, CLAUDE | essayées dans une copie neuve : 571 tests réussis sans interface compilée, film factice en 3 s |
| `write --simulate`, `read`, `shorten`, `split`, `resume`, `redo --from voice, image, video`, `status` | CLAUDE, utilisation, dépannage | essayées, moteurs simulés |
| `write` avec Qwen4 | README, installation, CLAUDE | non essayée ici : carte réservée à moteurs. Mesurée par moteurs (AF-09) |
| `account create, password, reset, rename, show`, `cert create, show, renew` | sécurité, installation, CLAUDE | essayées dans un pseudo-terminal, compte jetable |
| `mv …/tls …/tls.ancien` puis `cert create` | sécurité | essayée sur un dossier jetable, sans le redémarrage du service |
| `serve --simulate` | CLAUDE, qualité | essayée. Aussi : sans compte (code 78), port 8080 pris, port 8443 pris |
| `serve` sans `--simulate` | CLAUDE | non essayée : c'est le site de Lucas |
| Blocs « Sauvegarder », « Vérifier », « Restaurer » | sauvegarde | essayés tels quels, serveur en marche pendant la copie ; seuls `PROJETS`, `CONF` et `SAUVE` changent. Fichier abîmé ou absent : détecté |
| `sudo systemctl start, stop, restart` | sauvegarde, sécurité, dépannage | non essayées : service de Lucas |
| `install-web.sh --verifier`, `--unite` | dépannage, CLAUDE | essayées dans la copie. L'unité affichée est celle posée |
| `install-web.sh` | installation, dépannage, CLAUDE | non essayée : redémarre le site. `npm ci` et la compilation, essayées dans la copie, donnent les mêmes fichiers que le site |
| `git status --short`, `git log`, `git switch --detach a7bc369`, `git switch main` | dépannage | essayées dans un clone, avec compilation et `--verifier` de l'ancien commit. Son `install-web.sh --sans-retour` : non essayé, lu seulement |
| `id`, `ls -l /dev/…`, `cat …vram_total`, `systemctl status, is-active, is-enabled`, `journalctl`, `curl …/system_stats`, `llama-server --list-devices`, `vulkaninfo --summary`, `df -h`, `ss -ltnp` | installation, dépannage, README | essayées en lecture seule |
| `download-models.py status` | installation, dépannage, CLAUDE | essayée |
| `download-models.py start, stop, verify` | installation, dépannage, CLAUDE | non essayées : téléchargement interdit ; `verify` relit tous les modèles |
| `install-comfyui.sh`, `install-llamacpp.sh` | installation, dépannage, CLAUDE | non essayées : vraie installation |
| `check-*.py`, `bench-video.py`, `compare-video.py`, `make-keyframes.py` | mesures, CLAUDE | non essayées : elles calculent sur la carte. Lancées par moteurs, d'après `docs/mesures.md` |
| `adduser`, `usermod`, `chown`, `apt`, `git clone` depuis GitHub, réglage de Proxmox | README, installation, dépannage | non essayées : elles changent le système, ou demandent une machine neuve |
| `scp`, `certutil`, menus Android, iPhone et Firefox | sécurité | non essayées : aucun appareil réel |
| Outils de `tests/e2e/` : tests, `captures.py`, `durees.py`, `hors_reseau.py` | qualité | essayés : 275 tests réussis en trois parties |
| `durees.py 150 --adresses`, `instance.py` à la main, `playwright install chromium` | qualité | non essayés ce jour. Les tests lancent eux-mêmes `instance.py` ; Chromium est déjà là |
