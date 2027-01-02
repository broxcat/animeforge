# API de l'interface web

Propriétaire : backend. Ce document décrit ce que le code fait (`src/animeforge/api.py`, `studio.py`, `auth.py`). Il change avant le code, et designer, qualite, voix et video sont prévenus s'ils participent. Le compte, le HTTPS et les essais répétés sont décrits dans [securite.md](securite.md) ; les messages et leurs solutions dans [depannage.md](depannage.md).

## Règles communes

- Tout est sous `/api`, en JSON, sauf les fichiers et `POST /api/imports` (contenu brut du fichier).
- HTTPS seulement, port 8443. Le port 8080 ne fait que rediriger (308) les GET et HEAD ; aucune route de l'API n'y répond.
- Session : cookie `__Host-animeforge`, Secure, HttpOnly, SameSite=Strict, Path=/. Toute route la demande, sauf `POST /api/session`. Voir « Connexion et compte ».
- Deux rôles : un seul **administrateur**, et des **utilisateurs**. Un utilisateur a sa session, son compte et ses créations (projets, images, personnages), sans calcul : tout le reste lui répond 403. Voir « Rôles » et « À qui sont les créations ».
- Une erreur rend `{"detail": "phrase à afficher"}`. Exception : un champ ou un paramètre hors des limites rend 422 avec une liste dans `detail` ; l'interface affiche alors une phrase générale. Sur la connexion et le mot de passe, un corps mal formé est traité comme des champs vides.
- Le corps JSON s'envoie avec `Content-Type: application/json`.
- Le navigateur n'envoie que des identifiants (`^[0-9a-z-]{1,40}$`), jamais de chemin.
- Les dates sont en secondes Unix, sauf dans les prises d'un rendu (texte de SQLite).

Disque des projets plein (`ENOSPC`, quota, ou « database or disk is full » de SQLite) : toute route qui écrit rend **507** avec `{"detail": "Le disque des projets est plein. Supprime des créations, puis réessaie."}`. Rien n'est gardé à moitié : ni fichier partiel, ni média sans fichier. `POST /api/media/delete` reste possible : si la base ne peut plus écrire, les fichiers demandés sont effacés d'abord pour lui rendre la place. Exception : le compte et les sessions sont sur le disque du container, pas dans les projets ; `/api/session` et `/api/account…` rendent alors « Le disque du container est plein. Libère de la place, puis réessaie. » Les autres pannes internes rendent 500 et leur message général.

Contrôles faits avant toute route :

| Code | Cause |
|---|---|
| 403 | adresse hors du réseau local, requête sans HTTPS, `Origin` absent (hors GET et HEAD) ou différent de `https://<Host>` |
| 421 | `Host` autre que `192.168.0.128` ou `animeforge.local` avec le port HTTPS |
| 411, 413 | hors GET et HEAD : taille inconnue (`Transfer-Encoding`), ou trop grande : 64 Ko, 20 Mo pour un import, 8 Mo pour un morceau de clip (AF-43) |
| 401 | pas de session valable, sur toute adresse sous `/api` sauf `POST /api/session` |
| 403 | session valable, mais le mot de passe est provisoire, ou le compte n'est pas administrateur (voir « Rôles ») |

Dans cet ordre, les contrôles passent avant le 404 : une adresse inconnue sous `/api` rend 401 sans session. Les réponses de l'API portent `Cache-Control: no-store` (fichiers compris : images, vignettes, prises et ZIP portent `no-store`, rien ne reste dans le cache pour le compte suivant), et toutes les réponses une politique de sécurité (`Content-Security-Policy`).

## Connexion et compte

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `POST /api/session` | `username`, `password`, `remember` (booléen) | 200 `{ok, username}` et cookie ; 401 `{detail}` ; 429 `{detail, retry_after}` |
| `GET /api/session` | | `{ok, uid, username, expires, remember, admin, must_change_password}` ; `uid` est celui du compte connecté ; 401 sinon |
| `DELETE /api/session` | | `{ok}` ; ferme la session et efface le cookie |
| `GET /api/account` | | `{username, password_changed, sessions, certificate}` |
| `POST /api/account/password` | `current`, `new` | 200 `{ok}` et nouveau cookie, toutes les autres sessions fermées ; 403 `{detail}` si l'ancien est faux ; 422 `{detail}` (une phrase) si le nouveau est refusé ; 429 comme la connexion |
| `DELETE /api/account/sessions/{id}` | | `{ok}` ; 404 si inconnue ou d'un autre compte. Fermer la sienne efface aussi le cookie |
| `POST /api/account/sessions/close-others` | | `{closed}` (nombre) |

- **401** : « Identifiant ou mot de passe incorrect. » dans tous les cas : identifiant inconnu, mot de passe faux, compte désactivé, mot de passe provisoire expiré, corps mal formé. La saisie n'est jamais renvoyée. Un 401 ailleurs que sur `POST /api/session` veut toujours dire « session perdue » : un mauvais mot de passe actuel rend **403**.
- **429** : en-tête `Retry-After` et champ `retry_after`, en secondes. Les seuils sont dans [securite.md](securite.md). Un serveur trop occupé à vérifier des mots de passe répond aussi 429.
- `admin` et `must_change_password` (booléens) ne parlent que de soi. Ils servent à choisir ce que l'écran montre ; le serveur vérifie les droits lui-même à chaque requête. La réponse de `POST /api/session` ne les donne pas : lire ensuite `GET /api/session`.
- `remember` vrai : 30 jours, cookie avec `Max-Age`. Sinon 12 h côté serveur et cookie de session (sans `Max-Age`). Seul `true` compte comme vrai.
- Identifiant : sans tenir compte de la casse ni des espaces autour. Les règles du mot de passe sont dans [securite.md](securite.md).
- `password_changed`, `expires`, `created`, `last_seen` : secondes Unix.
- Une session de `sessions` : `{id, device, address, created, last_seen, expires, current}`. `id` est tiré au hasard, ni jeton ni empreinte. `device` est une phrase comme « Chrome sur Windows » ou « Appareil inconnu ». `last_seen` change une fois par minute au plus. La liste est triée : la session courante, puis les plus récentes. Elle ne contient que les sessions de son propre compte.
- `certificate` : `{expires, error}`. `expires` vaut `null` s'il n'y a pas de certificat à lire ; `error` est une phrase à afficher ou `null`.
- Une session fermée (ou expirée), un compte désactivé ou supprimé coupent le flux SSE en 3 s au plus.

## Rôles

| Qui | Routes permises sous `/api` |
|---|---|
| sans session | `POST /api/session` |
| mot de passe provisoire | `GET` et `DELETE /api/session`, `POST /api/account/password` |
| utilisateur | session et compte : `GET` et `DELETE /api/session`, `GET /api/account`, `POST /api/account/password`, `DELETE /api/account/sessions/{id}`, `POST /api/account/sessions/close-others` ; `GET /api/studio`, `GET /api/events` ; les cinq routes `/api/projects` ; `GET /api/media`, `POST /api/imports`, `POST /api/media/move`, `/delete`, `/downloads`, `GET /api/media/archive/{jeton}`, `GET` et `PATCH /api/media/{id}`, `GET .../file` et `.../thumb` ; les quatre routes `/api/characters` |
| utilisateur activé (crédits réglés une première fois, voir [Crédits](#crédits-af-38)) | en plus : `POST /api/creations`, `POST /api/media/{id}/redo`, `/retry`, `/cancel`, toutes les routes `/api/films…` et `/api/takes…`, `GET /api/queue` |
| administrateur | toutes |

La liste est fermée : une route absente de ce tableau, même nouvelle ou inconnue, est refusée. Les refus rendent **403** :

- « Choisis d'abord un nouveau mot de passe : celui-ci est provisoire. » ;
- « La création arrive bientôt pour ton compte. » (compte pas encore activé, pour tout ce qui calcule : `POST /api/creations`, `redo`, `retry`, `cancel`, `/api/films…`, `/api/takes…`) ;
- « Cette page est réservée à l'administrateur. » (le reste : file, suppression automatique, comptes, espaces).

Aucune route ne prend le rôle ni le compte de l'appelant dans la demande : ils viennent de la session, relue dans la base à chaque requête. Des champs `role`, `uid`, `admin` ou `disabled` ajoutés à un corps ou à une adresse n'ont aucun effet.

**Mot de passe provisoire.** Après la connexion, `GET /api/session` rend `must_change_password: true` : l'écran ne propose que de changer le mot de passe (`current` = le provisoire) et de se déconnecter. Le nouveau doit différer du provisoire (422 « Choisis un mot de passe différent du provisoire. »). Passé 7 jours, le provisoire ne permet plus de se connecter, et la session ouverte avec rend 401.

## Comptes (administrateur)

Ces routes ne voient que les comptes **utilisateurs**. Le compte administrateur n'est ni listé ni modifiable ici : le viser rend 404, comme un compte inconnu. `{uid}` est l'identifiant technique du compte (32 caractères), jamais réutilisé.

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/accounts` | | liste de comptes, par identifiant |
| `POST /api/accounts` | `username`, `password` (celui de l'administrateur) | 201 `{account, temporary_password}` ; 409 identifiant déjà pris ; 422 identifiant refusé |
| `POST /api/accounts/{uid}/password` | `password` (administrateur) | 200 `{account, temporary_password}` ; ferme les sessions du compte |
| `POST /api/accounts/{uid}/disable` | | 200, compte ; ferme ses sessions |
| `POST /api/accounts/{uid}/enable` | | 200, compte |
| `DELETE /api/accounts/{uid}` | `password` (administrateur), `confirm` (l'identifiant du compte) | 200 `{ok}` ; 422 si `confirm` ne correspond pas |

**Compte** : `{uid, username, created, disabled, password_changed, must_change_password, password_expires, password_expired}`. `password_expires` vaut `null` si le mot de passe n'est pas provisoire. `password_expired` vrai : le compte ne peut plus se connecter, il faut lui redonner un mot de passe.

- `temporary_password` : tiré par le serveur, de la forme `xxxxx-xxxxx-xxxxx-xxxxx` (les tirets en font partie), valable 7 jours. **Il n'est rendu que dans cette réponse** : l'écran doit l'afficher une fois, avec de quoi le copier. Perdu : en redonner un.
- Mot de passe administrateur faux : **403** « Ton mot de passe est incorrect. » Ces essais sont limités comme la connexion : **429** `{detail, retry_after}`.
- 404 « Ce compte n'existe plus. »
- Désactiver ou supprimer un compte ne touche à aucune création : elles sont gardées (voir « Espace d'un autre compte »).
- Corps JSON, y compris pour `DELETE`. Un corps mal formé est traité comme des champs vides.
- Chaque action est tracée dans la base (date, auteur, action, compte visé, adresse), sans secret. [`GET /api/activity`](#activité-administrateur-lecture-seule-af-39) la lit.

### Activité (administrateur, lecture seule, AF-39)

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/activity` | `limit` (1 à 200, 50 par défaut), `after` (le `next` de la page précédente) | 200 `{items, next}` ; 422 si `limit` ou `after` est mal formé |

`items` va du plus récent au plus ancien. `next` vaut `null` à la fin ; sinon c'est une chaîne opaque à renvoyer telle quelle dans `after`. La pagination ne perd ni ne répète rien, même à dates égales. Ce qui arrive après la première page n'apparaît pas dans les suivantes : relire sans `after` pour le voir. Rien n'est poussé en direct (aucun événement).

Une entrée a **toujours** ces neuf champs, `null` quand ils ne s'appliquent pas :

| Champ | Contenu |
|---|---|
| `id` | chaîne unique et stable (clé de liste) |
| `at` | secondes Unix |
| `type` | voir ci-dessous |
| `account` | compte visé : `{uid, username, deleted}`, ou `null`. `deleted` vrai : compte supprimé ; `username` est alors son dernier nom connu, ou `null` s'il est perdu |
| `by` | l'administrateur qui a agi, même forme ; `null` pour `debit` et `refund` |
| `amount` | crédits, signés : négatif pour `debit`, positif pour `refund` ; pour `credits_set`, l'écart avec l'ancien solde |
| `balance` | solde du compte après le mouvement |
| `item` | clé de [prix](#prix) (`image`, `writing`, `video`, `upscale`, `film_short`, `film_normal`) pour `debit`, `refund`, `price_changed` |
| `value` | le nouveau prix (`price_changed`) ou le nouveau nombre de base (`base_changed`) |

| `type` | Sens | Champs remplis, en plus de `id`, `at`, `type` |
|---|---|---|
| `account_created` | compte créé | `account`, `by` |
| `password_reset` | nouveau mot de passe provisoire | `account`, `by` |
| `account_disabled`, `account_enabled` | désactivé, réactivé | `account`, `by` |
| `account_deleted` | supprimé | `account`, `by` |
| `space_opened` | espace du compte ouvert | `account`, `by` |
| `credits_base` | crédits de base reçus à la création | `account`, `by`, `amount`, `balance` |
| `credits_set`, `credits_added` | solde fixé, rechargé | `account`, `by`, `amount`, `balance` |
| `credits_unlimited`, `credits_limited` | rendu illimité, limité | `account`, `by`, `balance` |
| `price_changed` | prix changé | `by`, `item`, `value` |
| `base_changed` | nombre de base changé | `by`, `value` |
| `debit`, `refund` | calcul payé, remboursé | `account`, `amount`, `balance`, `item` |

- Un `type` inconnu de l'écran doit s'afficher de façon neutre, pas faire échouer la liste.
- Un `debit` à 0 est celui d'un compte illimité ou d'un prix à 0. Un lot de 4 images fait 4 lignes.
- **Absents** : les débits et remboursements de l'administrateur et du terminal (toujours à 0) ; les connexions (le journal des connexions ne note que date, adresse et résultat, jamais le compte : on ne peut les rattacher à personne) ; les actions du terminal qui ne sont pas tracées (`account reset`, `rename`, `adopt`).
- **Isolation** : aucun titre, texte, nom de projet, identifiant de création ni de demande, aucune adresse, aucun jeton.
- Les actions sur les comptes ne sont gardées que pour les 1000 dernières ; le registre des crédits est gardé en entier.

## À qui sont les créations (AF-37)

Chaque projet et chaque personnage appartient à un compte. Images, films et prises sont à celui de leur projet. **Sur les routes ordinaires, chacun, administrateur compris, ne voit, ne change et ne supprime que les siens.**

- L'identité vient de la session, jamais de la demande.
- L'objet d'un autre compte répond **exactement** comme un objet inexistant : même code, même corps. Dans une liste d'`ids`, un identifiant d'un autre est ignoré comme un inconnu. Il en va de même du projet de destination (`move`, import), du curseur `after`, d'un portrait, d'un personnage cité dans un texte, et d'un jeton de ZIP.
- Une session sans identifiant de compte (`uid` vide) est refusée en 403 : « Ton compte n'est pas reconnu… ». Elle ne voit jamais les lignes sans propriétaire.
- **Projet par défaut** : `defaut` pour l'administrateur, `defaut-<uid>` pour un autre compte, créé à sa première visite (`GET /api/projects` ou import sans `project`), et protégé de la suppression. L'interface se fie au champ `default`, pas à l'identifiant. `project` omis (import, création) : le projet par défaut du compte.
- **Calculs** : réservés à l'administrateur, et contrôlés une seconde fois au moment de mettre en file.
- **Quota** d'un utilisateur : 1 000 000 000 octets (images et vignettes), vérifié à chaque import. Dépassement : **413** `{detail: « Ton espace est plein (1 Go au plus). Supprime des images, puis réessaie. », quota: true}`. Un fichier trop lourd rend aussi 413, sans `quota`. L'administrateur n'a pas de quota.
- **Import** : deux décodages d'image à la fois au plus, un seul par compte. Un compte a au plus 4 imports reçus ou en attente (administrateur compris) : au-delà, **429** « Trop d'images à la fois. Réessaie dans un instant. » aussitôt, sans que le fichier soit lu. La même réponse vient après 30 s d'attente d'une place. L'interface envoie les images une par une.
- **ZIP** : lié au compte qui l'a préparé, sinon 404 comme un jeton inconnu. Un utilisateur n'en a qu'un prêt à la fois : en préparer un autre efface le précédent. Les préparations d'un même compte passent une à une, même demandées ensemble : il n'en reste qu'un.

`GET /api/studio` ajoute :

- `can_render` (booléen) : faux, l'interface ne propose aucun calcul (« Bientôt ») ;
- `space` : `{used_bytes, quota_bytes}` ; `quota_bytes` vaut `null` pour l'administrateur.

Pour un utilisateur, la réponse **n'a pas de champ `gpu`**.

### Espace d'un autre compte (administrateur, lecture seule)

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `POST /api/accounts/{uid}/space` | `password` (administrateur) | 200 `{uid, username, expires, left}` ; 403 « Ton mot de passe est incorrect. » ; 429 comme la connexion ; 404 « Ce compte n'existe plus. » |
| `DELETE /api/accounts/{uid}/space` | | `{ok}` ; ferme, même s'il n'était pas ouvert |
| `GET /api/spaces/{uid}` | | `{uid, username, expires, left, projects, characters, used_bytes}` ; `projects` et `characters` comme leurs listes |
| `GET /api/spaces/{uid}/media` | les paramètres de `GET /api/media` | `{items, next}` |
| `GET /api/spaces/{uid}/media/{id}/file` | `download=1` | image |
| `GET /api/spaces/{uid}/media/{id}/thumb` | | vignette |
| `GET /api/accounts/deleted` | | `[{uid, username, count}]` : comptes supprimés qui ont encore des créations |

- L'ouverture vaut **15 minutes**, comptées à l'horloge monotone : `left` (secondes restantes) fait foi, `expires` (secondes Unix) n'est qu'indicatif. Pour cette session seulement, et s'oublie au redémarrage du service. Elle est écrite dans le journal des actions avant de valoir : pas de trace, pas d'accès.
- Sans ouverture valable, `GET /api/spaces/…` rend **403** « Ouvre d'abord cet espace. »
- Rien ne s'y modifie.
- `count` : images, personnages et projets (projet par défaut non compté). `username` d'un compte supprimé : celui noté au journal, sinon « compte supprimé ».
- Le compte de l'administrateur n'a pas d'espace à ouvrir : 404.

### Base, ancienne version et terminal

- Colonne `owner` (uid du compte) sur `projects` et `characters`. Elle est ajoutée, et tout l'existant attribué à l'administrateur, au démarrage du service avant qu'il écoute, ou par la première commande du terminal ; les deux bases sont d'abord copiées (voir [sauvegarde](sauvegarde.md)). En cas d'échec, rien n'est changé et le service refuse de démarrer.
- Une ligne sans propriétaire (ancienne version, `scripts/make-keyframes.py`) est invisible par le web, puis attribuée à l'administrateur au démarrage suivant.
- Le terminal crée pour l'administrateur et ne lit que ses projets.
- `animeforge account adopt` liste les propriétaires qui n'ont plus de compte ; `account adopt UID` rattache leurs créations à l'administrateur ([dépannage](depannage.md)).

## Crédits (AF-38)

### Prix

Entiers de 0 à 1 000 000, réglables par l'administrateur. Une image coûte pareil en 480p, 720p et 1080p.

| Clé | Défaut | Ce qui la paie |
|---|---|---|
| `image` | 1 | une image (page Générer, ou prise d'image d'un plan) |
| `writing` | 1 | une réécriture par Qwen4 (plan ou storyboard) |
| `video` | 5 | une vidéo d'un plan |
| `upscale`, `upscale_1440`, `upscale_4k` | 1, 1, 2 | minute de vidéo commencée, vers 1080p, 1440p, 4K : [Agrandir](#agrandir-af-35) |
| `film_short` | 20 | un film court |
| `film_normal` | 40 | un film normal |

L'administrateur est toujours illimité, le terminal agit pour lui. Un compte illimité ne paie rien : tous les coûts annoncés pour lui valent 0, et son solde est gardé.

### Ce qui se paie

| Action | Coût |
|---|---|
| `POST /api/creations`, `.../redo` | `image` par image ; le lot passe en entier ou pas du tout |
| `POST /api/films` | `film_short` ou `film_normal` : storyboard, 3 images et 1 vidéo par plan, montage |
| `.../shots/{shot}/takes` | `image` ou `video` par prise demandée ; remplacer une prise en échec (ou déjà payée par une correction) est gratuit : voir `free` sur le plan |
| Corriger un plan, personnage, décor, objet | ce qui est écarté et sera recalculé (3 images au plus et 1 vidéo par plan), au plus le prix du film ; rien d'écarté : 0 |
| `DELETE .../shots/{shot}` | 0 |
| `.../shots/{shot}/rewrite` | `writing` + ce qui est écarté (au plus le prix du film) ; si la réécriture ne change finalement rien, la part « écarté » est rendue |
| `.../storyboard/rewrite` | `writing`, plus le prix du film (de la durée demandée) si des prises ont déjà été calculées. Sinon, pour passer de « court » à « normal » : plus la différence des deux forfaits (prix du jour, jamais négative), rendue si « normal » est abandonné (voir plus bas) |
| Changer l'image d'un plan qui a une vidéo | `video` : à `approve` des images, ou dès `choose` si le film est « sans arrêt » (aussi au passage de `auto` à vrai) ; rien si l'image choisie a déjà sa vidéo. Une réécriture encore attendue n'y change rien : si elle écarte ensuite cette image, la vidéo payée en trop est rendue. Reprendre l'image qui a déjà sa vidéo rend ce qui était payé pour l'autre, mais seulement une fois la réécriture du plan faite ou retirée (son prix a compté ce droit) |
| `retry` d'une image, `resume`, `assemble` | 0 (une image d'avant AF-38, jamais payée, est débitée à son `retry`) |

Remboursements, automatiques, à celui qui a payé, du montant payé : image ou prise payée retirée avant son calcul (annulation, suppression, correction) ; image ou prise en échec supprimée ; réécriture en échec retirée (`writing` et la part « écarté ») ; film supprimé avant que quoi que ce soit n'ait été calculé, coupé par une panne ou un arrêt du service compris. Pas de remboursement d'un calcul interrompu par son propriétaire, ni d'un film annulé puis repris.
**« Court » passé à « normal » puis abandonné.** La différence est rendue, du montant payé et à celui qui l'a payée, tant qu'aucune image ni vidéo du storyboard « normal » n'a été calculée (un calcul coupé par son propriétaire compte comme calculé) :

- retour à « court » avant que le storyboard « normal » soit écrit : rendue dès la demande (qui coûte `writing`, rendu aussi pour la réécriture retirée avant son calcul) ;
- retour à « court » après qu'il est écrit : rendue quand le storyboard « court » est écrit ;
- réécriture « normal » en échec puis devenue caduque (l'ancien storyboard est approuvé ou calculé) : rendue, et `length` redevient `short` ;
- film supprimé : rendue.

Le forfait redevient « court » : repasser à « normal » se repaie. Dans tous les autres cas, la différence est gardée.

**Rendu en échec.** « Réessayer » est gratuit, même avec un solde de zéro. Les crédits reviennent quand l'échec est **supprimé** (l'image, la prise ou la réécriture en échec), pas au moment où il survient. Une panne générale (surchauffe, disque plein, moteur arrêté) garde la demande en file : elle se calcule à la reprise sans être repayée.

Un calcul coupé par son propriétaire puis repris garde son droit : une réécriture ne le retire pas de la file ; s'il échoue, il se remplace sans repayer et se rembourse s'il est retiré. Si une correction ou un changement d'image le retire avant qu'il soit refait, rien n'est rendu et son remplacement se paie.

### Refus : **402**

Toute route du tableau ci-dessus peut rendre `402 {detail, cost, balance}`, et rien n'est alors fait ni mis en file. `detail` : « Il te faut 4 crédits, il t'en reste 2. Demande une recharge à l'administrateur. »

### Annoncer avant

**`cost`** est le prix que la page a montré et que la personne a accepté : un entier >= 0, dans le corps de la demande, ou en paramètre (`?cost=n`) pour `retry`, `choose` et `DELETE` d'un plan. Rien n'est fait ni débité quand la réponse est 409. `confirm` sert seulement à accepter d'écarter des prises.

| Routes | `cost` absent | `cost` plus bas que le prix |
|---|---|---|
| Corrections (`PATCH` d'un plan, `PUT` d'un personnage, décor, objet, `DELETE` d'un plan) et réécritures (plan, storyboard) | **409** si un prix est dû (une réécriture coûte au moins `writing`) | **409** |
| `POST /api/creations`, `redo`, `retry`, `POST /api/films`, `PATCH /api/films/{id}` (`auto`), `approve`, `takes`, `choose` | la demande passe, au prix du jour | **409** `{detail, cost}` : « Le prix a changé : 5 crédits au lieu de 0. Rien n'a été lancé. » |

- Pour les corrections et réécritures, la réponse **409** est `{detail, affected: {plans, film, cost}, revision}` : `affected.cost` est ce que ce compte paiera en renvoyant la demande avec `cost`, et `confirm: true` si `plans` n'est pas vide. `detail` : « Cette correction écarte des prises. Confirme pour continuer. », ou, les prises déjà acceptées, « Cette demande coûte 4 crédits. Confirme ce prix pour continuer. »
- Un compte illimité ne reçoit jamais ce 409 pour un prix.
- **Film** (résumé, détail, événement `film`) gagne `approval_cost` : ce que coûtera « approuver » les images (vidéos à refaire après un changement d'image), 0 le plus souvent. Il ne tient pas compte de l'illimité : ne pas l'afficher à un compte illimité.
- **Plan** gagne `free` : `{images, videos}`, les prises que `.../takes` donnera sans les faire payer.

### Routes et champs

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `PUT /api/accounts/{uid}/credits` (administrateur) | `action` : `set` (fixer), `add` (recharger), `unlimited`, `limited` ; `amount` (0 à 1 000 000) pour `set` et `add` ; `request` (`^[0-9a-z-]{8,40}$`, tiré par la page) pour `add` ; `password` (celui de l'administrateur) pour `unlimited` | 200 `{uid, balance, unlimited}` ; 403 « Ton mot de passe est incorrect. » (`unlimited`) ; 404 « Ce compte n'existe plus. » (inconnu ou administrateur) ; 409 si `request` a déjà servi à une autre recharge ; 422 `amount` ou `request` manquant ; 429 `{detail, retry_after}` (`unlimited`) |
| `PUT /api/credits/prices` (administrateur) | une ou plusieurs clés de prix | 200, tous les prix |
| `GET /api/credits/base` (administrateur) | | 200 `{amount}` : les crédits d'un nouveau compte (100 au départ) |
| `PUT /api/credits/base` (administrateur) | `amount` (0 à 1 000 000), seul champ admis | 200 `{amount}` ; 422 sinon |

**Illimité : mot de passe exigé** (AF-39). `unlimited` demande `password`, vérifié par le serveur comme pour la suppression d'un compte : faux, absent ou pas une chaîne, **403** « Ton mot de passe est incorrect. » ; essais répétés, **429** avec `Retry-After`, sur les mêmes compteurs que la connexion. En cas de refus, rien ne change (ni crédits, ni activation, ni registre). `set`, `add` et `limited` restent sans mot de passe, et `password` y est ignoré. Le mot de passe n'est renvoyé dans aucune réponse, 422 comprise, ni écrit dans un journal. Exemple : `{"action": "unlimited", "password": "…"}`.

**Page Compte d'un utilisateur** : `GET /api/studio` (`credits`, `prices`) et l'événement `credits` suffisent, aucune route de plus.

**Crédits de base.** Tout compte créé par `POST /api/accounts` reçoit ce nombre à sa création (mouvement `base` au registre) : il est activé d'emblée, même à 0, et le mot de passe provisoire bloque toujours jusqu'à son changement. Changer le nombre ne vaut que pour les comptes créés ensuite (mouvement `nombre de base`). Un compte créé avant AF-38 et jamais réglé reste non activé (`credits: null`). Au registre : un mouvement `base`, `amount` = le nombre reçu, `author` = l'uid de l'administrateur, sans `request` (`null`) ni `render` (vide). Le changement du nombre écrit un mouvement `nombre de base`, `uid` vide, `amount` 0, `render` `base=<n>`.

**Coupure entre les deux bases.** Le nombre dû est écrit avec le compte, dans la même transaction d'access.db (colonne `base_credits`), puis inscrit dans animeforge.db. S'il manque, il est inscrit au démarrage, à la première demande du compte, ou à la création, désactivation, réactivation ou suppression d'un autre compte : une seule fois, la ligne de crédits du compte servant de marque (elle n'est jamais effacée). Un compte sans `base_credits` n'en reçoit pas : c'est le cas des comptes d'avant AF-38, et d'un compte créé par l'ancien code pendant un retour arrière (il reste non activé, ses crédits se règlent à la main).

- Recharge rejouée (même `request`, même compte, même montant) : comptée une fois, 200.
- `GET /api/accounts` : chaque compte gagne `credits`, `{balance, unlimited}`, ou `null` si ses crédits n'ont jamais été réglés.
- `GET /api/studio` gagne `credits` `{balance, unlimited}` (les siens ; administrateur : `balance` vaut `null`) et `prices` (les six clés).
- Événement SSE `credits` : `{balance, unlimited, prices}`, au seul compte concerné, à chaque changement de son solde, de son état ou des prix (administrateur : aux changements de prix). L'administrateur relit `GET /api/accounts` pour voir les soldes bouger.

### Activation, file commune, comptes désactivés

- **Activation** : un compte peut créer dès que ses crédits ont été réglés une première fois (`credits` non `null` chez l'administrateur), même à 0 ; un nouveau compte l'est dès sa création (crédits de base). Avant : `can_render` faux et **403** « La création arrive bientôt pour ton compte. » Après : `POST /api/creations`, `redo`, `retry`, `cancel`, toutes les routes `/api/films…` et `/api/takes…` et `GET /api/queue` lui sont ouvertes, sur ses seules créations (l'objet d'un autre compte répond comme un objet inexistant). Activer un compte coupe son flux SSE en 3 s au plus : la page se reconnecte et relit `GET /api/studio`.
- **Toujours réservés à l'administrateur** : `PATCH /api/queue`, `PUT /api/queue/order`, les routes de crédits, les comptes. `resume` d'un utilisateur reprend son film mais ne relance pas une file arrêtée par une panne.
- **File vue par un utilisateur** (`GET /api/queue`, événement `queue`) : `{paused, waiting, error, holding: null, entries}`. `entries` : les **siennes** seulement, mêmes champs que pour l'administrateur sauf `owner` (`mine` vaut toujours vrai), plus `ahead` (nombre de demandes devant elle, tous comptes) ; `starts_in` est l'attente estimée en secondes. **`id` n'est pas le numéro de l'administrateur** : c'est l'identifiant de sa demande (`film` ou `batch`). Rien sur les autres. `waiting` et `error` valent `null` ou « La file attend : préviens l'administrateur. » / « La file est arrêtée : préviens l'administrateur. » Une page activée reçoit aussi `queue` à la connexion.
- **Erreurs** (`error` d'une image, d'un plan, d'un film, `failures` d'un projet, événements compris) : un utilisateur ne lit ni commande ni mémoire graphique. Une phrase qui vient d'une panne ou de la carte dit « préviens l'administrateur » ; les autres (storyboard refusé, plan sans image) sont inchangées. L'administrateur lit le texte entier, y compris dans l'espace d'un autre. L'erreur 500 d'un utilisateur dit aussi de prévenir l'administrateur.
- **Événements** : `film`, `film_live`, `shot`, `storyboard`, `film_removed`, `queue` partent à leur seul propriétaire ; un utilisateur ne reçoit jamais `gpu`, `certificate`, `cleanup`.
- **Quota** : `POST /api/creations` et `redo` d'un utilisateur dont l'espace est plein : **413** `{detail, quota: true}`, comme un import, avant tout débit. Les films sont hors quota.
- **Compte désactivé ou supprimé** : ses images en attente sont retirées et remboursées, ses films non finis passent `cancelled` (ni remboursés ni repayés, à reprendre à la main après réactivation), le calcul en cours finit et reste payé. Une demande partie au même instant est refusée (**403** « Ce compte est désactivé. ») ou retirée et remboursée. Rattrapé au démarrage après une coupure.
- Les numéros de prises (`/api/takes/{n}`) restent communs à tous les comptes : limite acceptée.

## Objets

**Modèle** (dans `GET /api/studio`) : `id`, `name`, `kind`, `available` ; pour un modèle disponible, aussi `references`, `languages`, `seconds` et `load_seconds`. `sizes` donne `[largeur, hauteur]` par résolution (`480p`, `720p`, `1080p`) et par format (voir [Résolutions](#résolutions-des-images)). `seconds` a la même forme, `{résolution: {format: secondes}}` : le temps mesuré d'une image, modèle chargé. `load_seconds` s'ajoute au premier calcul.

**Échec** (`failures`) : `project`, `shot`, `step`, `error`. **Prise** (`takes`) : `id`, `project`, `step`, `shot`, `part`, `number`, `path`, `prompt`, `seed`, `model`, `seconds`, `score`, `cause`, `source`, `active`, `created`. `path` est relatif au dossier du projet et n'est jamais renvoyé au serveur.

**Média** : `id`, `project`, `origin` (`creation`, `import`), `kind` (`image`), `status` (`queued`, `running`, `done`, `failed`), `batch` (images demandées ensemble), `title`, `prompt`, `model`, `ratio`, `resolution`, `width`, `height`, `seed`, `ext`, `favorite`, `keep`, `delete_at`, `error`, `seconds`, `created`, `finished`. En cours de calcul, il a aussi `live` : `step`, `value`, `max`, `elapsed`.

**Projet** : `id`, `name`, `default`, `count` (médias), `cover` (identifiant du dernier média terminé), `updated`, `shots` (plans du storyboard), `keep`, `film` (AF-10 : vrai si le projet est un film).

**Personnage** : `id`, `name`, `description`, `portrait` (identifiant d'un média ou `null`), et `created` sauf dans la réponse à une modification. Dans un texte, il est cité par `@[Nom](perso:identifiant)` ; le serveur le remplace par sa description, mot pour mot.

**Carte graphique** : `used` et `total` en Go (`null` si elle ne répond pas), `loaded` (modèle chargé), `working` (image ou film en cours de calcul), `external` (rendu lancé dans le terminal), `short` (un autre programme occupe la carte).

## Résolutions des images

`720p` par défaut. Une résolution ou un format inconnu rend 422 : « Ce modèle ou ce format n'est pas disponible. »

| Format | 480p | 720p | 1080p | Secondes en 1080p |
|---|---|---|---|---|
| `16:9` | 832x480 | 1248x720 | 1920x1080 | 9,0 |
| `9:16` | 480x832 | 720x1248 | 1080x1920 | 9,0 |
| `1:1` | 640x640 | 944x944 | 1080x1080 | 4,9 |
| `4:3` | 736x544 | 1088x816 | 1440x1080 | 6,5 |
| `3:4` | 544x736 | 816x1088 | 1080x1440 | 6,5 |
| `3:2` | 768x512 | 1152x768 | 1620x1080 | 7,6 |
| `2:3` | 512x768 | 768x1152 | 1080x1620 | 7,6 |
| `21:9` | 960x416 | 1456x624 | 2310x990 | 10,2 |

En 480p une image prend 1,6 s et en 720p 3,6 s, quel que soit le format.

- Ces tailles sont les tailles **livrées** : `width` et `height` du média, et taille du fichier. En 1080p, quand un côté n'est pas un multiple de 16, le moteur calcule un peu plus grand puis recadre au centre, sans étirer.
- La 1080p est calculée directement, sans agrandissement après coup. Elle demande plus de mémoire graphique (jusqu'à toute la carte en 21:9) ; la place est contrôlée avant chaque image.
- Mémoire insuffisante pendant le calcul : la création échoue avec « La carte graphique a manqué de mémoire. » suivi de ce qu'il faut choisir (720p ou 480p depuis la 1080p, 480p depuis la 720p).
- Les images clés des films restent en 1248x720.

## Routes

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/studio` | | `models`, `sizes`, `max_count`, `import_bytes`, `gpu` |
| `GET /api/events` | | flux d'événements, voir plus bas |
| `GET /api/projects` | | liste : projet par défaut, puis les plus récents |
| `POST /api/projects` | `name` (1 à 80 caractères, sans crochets) | 201, projet |
| `GET /api/projects/{id}` | | projet, `failures`, `takes` (rendus du terminal) |
| `PATCH /api/projects/{id}` | `name` | projet |
| `DELETE /api/projects/{id}` | | `{ok}` ; efface le projet et ses fichiers. 409 pour le projet par défaut, si une de ses créations est en cours, ou s'il a des prises et qu'un rendu tourne dans le terminal |
| `GET /api/media` | voir plus bas | `items`, `next` |
| `POST /api/creations` | `prompt` (4000 caractères au plus) ; facultatifs : `project` (`defaut`), `model` (`anima-turbo-v1.2`), `resolution` (`720p`), `ratio` (`16:9`), `count` (1 à 4, 1), `seed` (0 à 4294967295, ou `null`) | 201, `items` en attente ; graines `seed`, `seed + 1`, etc. 422 si le texte est vide, un personnage cité absent, ou le modèle ou le format indisponible ; 404 si le projet n'existe plus |
| `POST /api/imports?project=&name=` | contenu du fichier : PNG, JPEG ou WebP, 20 Mo et 50 mégapixels au plus. `project` (`defaut`) ; `name`, le titre (300 caractères au plus, 120 gardés) | 201, média ; 415 si ce n'est pas une image lisible ou si elle a trop de pixels ; 413 si trop lourd ; 404 si le projet n'existe plus |
| `GET /api/media/{id}` | | média et `full_prompt` (texte envoyé au modèle) |
| `PATCH /api/media/{id}` | `favorite` | média |
| `POST /api/media/{id}/redo` | `same_seed` | 201, `items` ; 422 pour un import |
| `POST /api/media/{id}/retry` | | média remis en attente ; 409 s'il n'est pas en échec |
| `POST /api/media/{id}/cancel` | | `ok` ; 409 s'il est terminé |
| `POST /api/media/move` | `ids` (1 à 200), `project` | `items` ; 404 si le projet n'existe plus. Un identifiant inconnu est ignoré |
| `POST /api/media/delete` | `ids` | `ok` ; 409 si l'un est en cours, et rien n'est supprimé. Un identifiant inconnu est ignoré |
| `POST /api/media/downloads` | `ids` (1 à 200) | 201, `{url}` à télécharger ; 404 s'il n'y a aucun média terminé. Les autres sont laissés de côté |
| `GET /api/media/archive/{jeton}` | | ZIP préparé, en pièce jointe, effacé après l'envoi ; 404 ensuite |
| `GET /api/media/{id}/file` | `download=1` pour télécharger | image d'origine |
| `GET /api/media/{id}/thumb` | | vignette WebP, 640 px de large au plus |
| `GET /api/characters` | | liste par nom |
| `POST /api/characters` | `name` (comme un projet), `description` (1 à 1000 caractères), `portrait` (identifiant d'un média, ou `null`) | 201, personnage ; 404 si le portrait n'existe pas |
| `PUT /api/characters/{id}` | les mêmes | personnage ; 404 s'il n'existe plus |
| `DELETE /api/characters/{id}` | | `ok`, même s'il n'existait plus |

**Téléchargement** : la page prépare, puis suit `url`. Un seul média : `url` est l'adresse de son fichier avec `download=1`. Plusieurs : le ZIP est fabriqué à la préparation (les erreurs arrivent là, en JSON), puis désigné par un jeton tiré au hasard. Un ZIP jamais demandé est effacé au démarrage du service, et à une préparation suivante passé 10 minutes.

**Liste des médias**, paramètres facultatifs : `project`, `origin`, `favorite`, `status` (`active`, `done`, `failed`), `ratio`, `q` (tous les mots, dans le texte ou le titre), `sort` (`new`, `old`), `limit` (60 par défaut, 200 au plus), `after`. Pour la page suivante, `after` reçoit le `next` de la réponse précédente ; `next` vaut `null` à la fin.

Un élément absent rend 404. Toute autre adresse sous `/api` rend 404 « Adresse inconnue. ».

## Événements (`GET /api/events`, SSE)

| Nom | Données | Quand |
|---|---|---|
| `hello` | `{}` | à la connexion |
| `certificate` | `{expires, error}` | à la connexion, puis à chaque changement |
| `gpu` | carte graphique | à la connexion, puis à chaque changement (relevé toutes les 1,5 s) |
| `media` | `items` | média ajouté ou modifié, et chaque pas de calcul |
| `removed` | `ids` | médias supprimés ou annulés |
| `projects`, `characters` | `{}` | liste à relire |

Un commentaire part après 10 s de silence. Le flux se ferme en 3 s au plus si la session ne vaut plus rien, ou si la page ne lit plus. Après une reconnexion, la page relit tout : les événements manqués ne sont pas renvoyés.

Chaque événement ne part qu'à son destinataire : le propriétaire pour `media`, `removed`, `projects`, `characters` (et les films) ; l'administrateur pour `gpu`, `certificate`, `cleanup` ; `queue` à l'administrateur (la sienne) et à chaque utilisateur activé (la sienne). Un utilisateur ne reçoit que `hello`, `media`, `removed`, `projects`, `characters`, `credits`, `film`, `film_live`, `shot`, `storyboard`, `film_removed`, `queue`. Le flux se ferme aussi si le droit du compte change.

Pages de l'interface servies sans session (AF-10 ajoute `/films` et `/films/{id}`) : `/`, `/connexion`, `/generer`, `/canvas`, `/ressources`, `/compte`, `/espace/{uid}` (AF-37), `/administration` (AF-39), ainsi que leurs fichiers (scripts, styles, polices). Interface non compilée : 503.

## Films (AF-10)

Un film est un projet : même identifiant. Étapes : storyboard, images clés, vidéos, film. Muet, 832x480, 16 images/s constantes. Voix, musique et film en 1080p viendront avec AF-11 et AF-13.

### Parcours

| `stage` | Ce qui se calcule | Ensuite, avec `auto` faux | Avec `auto` vrai (« sans arrêt ») |
|---|---|---|---|
| `storyboard` | Qwen4 écrit le storyboard | arrêt : corriger, puis approuver | enchaîne |
| `images` | 3 images clés par plan (1248x720) | arrêt : choisir une image par plan, puis approuver | retient la première image réussie de chaque plan, puis enchaîne |
| `videos` | 1 vidéo par plan, depuis l'image retenue | enchaîne (pas d'arrêt) | enchaîne |
| `film` | plans retenus bout à bout | `state` = `done` | idem |

- **Aucun contrôle automatique avant AF-12** : ni note, ni refus. Les images sont jugées par toi.
- **Choix** : chaque prise porte `chosen` : `"user"`, `"auto"` ou `null`. En « sans arrêt », c'est la première image réussie, `"auto"` : ce n'est pas un jugement de qualité. La première vidéo réussie d'un plan est retenue d'office (`"auto"`). Un choix automatique ne remplace jamais un choix déjà fait : refaire un plan ajoute une prise, à toi de la choisir.
- **Une prise n'est jamais effacée**, seulement écartée : `discarded` dit pourquoi (phrase), et elle ne peut plus être choisie. Seule la suppression du projet entier efface.
- **Plan en échec** (deux essais) : les autres continuent. Le plan porte `error`. Aucun film incomplet n'est monté : `state` = `blocked` quand il ne reste rien à calculer et qu'un plan manque.
- **Graine** : elle suit le numéro de prise. Un calcul en échec consomme son numéro, et un second essai ou une reprise change de graine : une erreur liée à la graine ne se répète pas. Un calcul coupé (arrêt, panne générale) est refait avec la même.

### Objets

**Film** (résumé) : `id`, `name`, `idea`, `length` (`short`, `normal`), `auto`, `stage`, `state`, `paused`, `revision` (change à chaque modification du storyboard), `created`, `updated`, `shots` (nombre), `progress` `{done, total}` (calculs de l'étape en cours), `estimate`, `live`, `error` (phrase ou `null`), `film` (identifiant de la prise du film, ou `null`), `stale` (vrai si les choix ont changé depuis le montage), `cover` (identifiant de la prise dont la vignette représente le film : le film, sinon la première image choisie, sinon la première image réussie, ou `null`), `since` (secondes Unix de l'entrée dans le couple `stage` + `state` actuel ; renommer ou choisir une prise sans en changer ne le bouge pas).

- `state` : `queued` (attend son tour), `running`, `waiting` (attend ton accord), `blocked` (quelque chose a échoué, voir `error`), `done`, `cancelled`. `paused` est indépendant.
- `live` : `null`, ou `{kind, shot, number, step, value, max, elapsed}` ; `step` comme pour les images (« Chargement du modèle », « Pause, carte trop chaude (92 °C) »...). `kind` : `storyboard`, `shot` (réécriture d'un plan), `image`, `video`, `film`.
- `estimate` : `{next_stop, total, starts_in, measured}`, en secondes, ou `null` s'il n'y a rien à calculer. **C'est une estimation, à afficher comme telle.** `next_stop` : calcul restant du film jusqu'à son prochain arrêt (pour un film `waiting` : ce que lancera « approuver », jusqu'à l'arrêt suivant) ; `total` : jusqu'au film fini, sans compter le temps où il attend ton accord ; `starts_in` : calcul des demandes placées avant. Calculée avec les temps mesurés (`catalog.py`) et la durée des plans, puis recalée sur les temps réels du projet (`measured` vrai).

**Film détaillé** (`GET /api/films/{id}`) : le résumé, plus `title`, `characters`, `places`, `objects` (vides tant que le storyboard n'est pas écrit), `plans`, liste des plans, et `montages`, les prises `kind: film`, plus anciennes d'abord.

**Plan** : `id`, `summary`, `framing`, `action`, `movements` (liste), `camera`, `keeps`, `characters`, `objects`, `place`, `lines` (`{character, text}`), `duration` (secondes), `error`, `rewriting` (booléen), `pending` `{images, videos}` (calculs demandés et pas finis, celui en cours compris), `images` et `videos` (prises, les plus anciennes d'abord, écartées comprises). Les répliques s'affichent ; le film est muet. Durée d'un plan : la plus longue entre `duration` et celle estimée des répliques, 5 s au plus.

Identifiants : plan, personnage, décor et objet suivent `^[a-z0-9][a-z0-9_-]{0,39}$` (le `_` est permis) ; prise et entrée de file : des chiffres.

**Prise de film** : `id` (nombre), `kind` (`image`, `video`, `film`), `shot` (vide pour le film), `number`, `prompt`, `seed`, `model`, `settings` (réglages réellement employés, clés en anglais), `seconds` (temps de calcul), `duration` (durée du clip ou du film, `null` pour une image), `source` (image d'une vidéo), `created`, `chosen`, `discarded`.

### Routes

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `POST /api/films` | `idea` (1 à 1000 caractères) ; facultatifs : `name` (80 caractères au plus), `length` (`normal`), `auto` (faux) | 201, film ; mis en file |
| `GET /api/films` | | liste, les plus récents d'abord |
| `GET /api/films/{id}` | | film détaillé ; 404 |
| `PATCH /api/films/{id}` | `name`, `auto`, `paused` (chacun facultatif) | film. `auto` passé à vrai sur un film qui attend le fait avancer |
| `POST /api/films/{id}/approve` | `stage` (l'étape approuvée : `storyboard` ou `images`), `revision` | film remis en file. 409 si le film n'en est pas là, ou si un plan qui a des images n'en a pas de choisie (`missing` : identifiants des plans) |
| `POST /api/films/{id}/cancel` | | film `cancelled` : le calcul en cours est arrêté, les prises finies sont gardées |
| `POST /api/films/{id}/resume` | | relance un film annulé ou `blocked` (seuls les calculs qui manquent) et lève sa pause |
| `POST /api/films/{id}/assemble` | | refait le film avec les prises choisies ; 409 s'il manque un plan |
| `POST /api/films/{id}/shots/{shot}/takes` | `kind` (`image`, `video`), `count` (1 à 4 images, 1 vidéo) | film ; prises en file, nouvelles graines. 409 pour une vidéo sans image choisie |
| `POST /api/takes/{id}/choose` | | plan. Choisir une vidéo choisit aussi son image. Choisir une autre image reprend sa vidéo si elle existe, sinon le film revient à l'étape `images`, à approuver. 409 pour une prise écartée |
| `GET /api/takes/{id}/file` | `download=1` pour télécharger | PNG ou MP4 ; requêtes `Range` acceptées (lecture et avance dans la vidéo). Vaut pour le film : `id` = `film` |
| `GET /api/takes/{id}/thumb` | | vignette WebP (vidéo : celle de son image ; film : celle du premier plan) |

La suppression d'un film passe par `DELETE /api/projects/{id}` : 409 tant qu'un de ses calculs est en cours (annuler d'abord).

### Corriger le storyboard

| Méthode et adresse | Demande |
|---|---|
| `PATCH /api/films/{id}/shots/{shot}` | au choix : `summary`, `framing`, `action`, `movements`, `camera`, `keeps`, `characters` (2 au plus), `objects` (3 au plus), `place`, `lines` (2 au plus), `duration` (2 à 5) |
| `DELETE /api/films/{id}/shots/{shot}` | supprime le plan ; 409 pour le dernier |
| `POST /api/films/{id}/shots/{shot}/rewrite` | « refaire ce plan » : Qwen4 le réécrit seul ; `instruction` facultative (français, 500 caractères au plus). Les autres plans ne changent pas |
| `PUT /api/films/{id}/characters/{cid}` | fiche : `name`, `role`, `voice`, `kind`, `species`, `age`, `hair`, `eyes`, `outfit`, `mark`, `extra`. La description est reconstruite par le serveur. Pour un storyboard ancien sans fiche : `description` |
| `PUT /api/films/{id}/places/{pid}`, `.../objects/{oid}` | `description` |
| `POST /api/films/{id}/storyboard/rewrite` | réécrit tout ; facultatifs : `idea`, `length`. L'ancien storyboard reste affiché tant que le nouveau n'est pas écrit |

Toutes demandent `revision` (dans le corps, ou en paramètre pour `DELETE`) et rendent le film détaillé, avec `warnings` (phrases, par exemple des répliques trop longues pour 5 s).

- **Dire avant d'écarter** : si la correction écarte des prises, la première réponse est **409** `{detail, affected: {plans: [{id, images, videos}], film, cost}, revision}` et rien ne change. Renvoyer la même demande avec `confirm: true` et `cost` (voir [Crédits](#annoncer-avant)). Pour une réécriture par Qwen4, `affected` annonce le maximum ; seules les prises dont le texte envoyé au modèle change vraiment sont écartées.
- **Ce qui dépend de quoi** : le texte de l'image (cadrage, action, fiches, objets, décor) écarte images et vidéos ; mouvements, caméra, « ce qui ne change pas » et durée écartent les vidéos seules ; résumé, nom, rôle, voix : rien.
- **Après une correction qui écarte**, le film revient à l'étape correspondante (`storyboard` si des images manquent, `images` si seules des vidéos manquent) et s'arrête : approuver ne calcule que ce qui manque. En « sans arrêt », le recalcul part tout seul.
- **409** aussi si `revision` est périmée (« Le storyboard a changé ailleurs. Recharge la page. »), ou si le calcul en cours porte sur un plan touché (mettre en pause ou attendre).
- Les règles imposées à Qwen4 ne s'appliquent pas aux corrections faites à la main.
- `GET /api/studio` gagne `film` : `{lengths: {short: [4, 6], normal: [6, 10]}, framings, cameras, takes_per_image: 3, max_seconds: 5, max_movements: 3, kinds}` (`kinds` : valeurs de `kind` d'une fiche). « court » : 4 à 6 plans, 12 à 30 s ; « normal » : 6 à 10 plans, 20 à 45 s.

### File commune

Une seule file pour les films et les images de la page Générer, pour le site et le terminal. Seul le service calcule.

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/queue` | | `{paused, waiting, error, holding, entries}` |
| `PATCH /api/queue` | `paused` | file. `false` relance aussi après une panne générale |
| `PUT /api/queue/order` | `ids` : toutes les entrées, dans le nouvel ordre | file ; 409 si la file a changé entre-temps |

- Une entrée : `{id, kind, film, batch, name, running, paused, estimate, starts_in, mine, owner}`, dans l'ordre. `mine` faux : la demande d'un autre compte ; `film` et `batch` valent alors `null` et `name` est vide. `owner` (AF-39, **administrateur seulement**, événement `queue` compris) : l'identifiant du compte à qui est la demande, le sien compris, ou `null` si le compte n'existe plus. `id` : chaîne de chiffres. `kind` vaut `film` (`film` = identifiant) ou `images` (`batch`). `estimate` : toujours un nombre, les secondes de calcul jusqu'à sa sortie de la file (prochain arrêt ou fin) ; `starts_in` : celles des demandes placées avant. Un film qui attend ton accord sort de la file ; approuvé, il revient à la fin.
- Annuler une entrée `images` : `cancel` sur chaque média du lot (`GET /api/media?status=active`, champ `batch`) ; pas de route par lot.
- `holding` : `null`, ou `{id, stage, left, seconds}` : la demande dont l'étape est commencée (`stage` : `storyboard`, `shot`, `image`, `video`, `film`, `images`), le nombre de calculs qui lui restent dans cette étape et leur durée estimée. **Une entrée placée avant elle ne commencera qu'à la fin de cette étape** : à dire à l'écran (mettre ce film en pause passe tout de suite à la suivante, après le calcul en cours).
- **Un calcul à la fois**, une prise par calcul. La demande commencée finit son étape avant qu'une autre prenne son tour (tous les plans d'une étape avant de changer de modèle) : un changement d'ordre vaut à la fin de l'étape en cours.
- **Pause** (globale ou d'un film) : le calcul en cours finit (une vidéo de 5 s : environ 7 minutes, 9 pour la première), puis rien de nouveau ; en pause globale le modèle est déchargé. Pause et ordre survivent à un redémarrage. **Annuler** arrête le calcul en cours.
- **Arrêt du service, même brutal** : rien de fini n'est perdu ni refait ; le calcul coupé recommence avec la même graine. Au démarrage, avant tout (même file vide, en pause ou arrêtée), un calcul resté dans ComfyUI est arrêté ; seulement s'il vient d'AnimeForge.
- **Carte prise par un autre programme** : rien n'échoue. `waiting` porte la phrase (« La carte graphique est occupée par un autre programme (… libres). La file attend et réessaie. ») et la file réessaie toutes les 30 s. Pour une image en 1080p, la phrase est : « Cette image demande … de mémoire graphique, mais un autre programme en prend : … sont libres. La file attend et réessaie ; pour la débloquer, annule cette image et recrée-la en 720p. » La fin, depuis « ; pour la débloquer », n'est là que si une 720p tiendrait dans la place libre ; si la place libre est illisible, « : … sont libres » disparaît aussi. Annuler ou supprimer ce qui attend la carte, même pendant un nouvel essai, efface `waiting` et la file passe à la suite.
- **Panne générale** (ComfyUI arrêté, carte perdue, surchauffe, disque plein, modèle qui ne se charge pas) : la file s'arrête, `error` dit quoi faire, rien n'est mis en échec ; `PATCH /api/queue {"paused": false}` reprend.

### Événements ajoutés

| Nom | Données | Quand |
|---|---|---|
| `queue` | la file | à la connexion, puis à chaque changement |
| `film` | le résumé d'un film, tel quel | créé, ou un de ses champs change (`live` y vaut toujours `null`) |
| `film_live` | `{id, live}` | chaque pas de calcul |
| `shot` | `{film, plan}` | prise ajoutée, choisie ou écartée, erreur d'un plan |
| `storyboard` | `{film, revision}` | storyboard écrit ou modifié : relire `GET /api/films/{id}` |
| `film_removed` | `{id}` | film supprimé |

### Terminal

- `write` crée le film, attend le storyboard et l'affiche ; le film attend ensuite l'accord (site, ou `resume`). `write --simulate` reste direct, sans la file.
- `resume PROJET` relance ce qui manque (annulation, pause du film, échecs, file arrêtée par une panne) et **respecte les arrêts** : s'il attend un accord, il le dit et s'arrête. Seul `resume PROJET --auto` passe en « sans arrêt ». `redo PROJET PLAN --from image|video [--auto]` écarte les prises du plan et les refait ; `--from voice` attend AF-11. `shorten` et `split` corrigent le storyboard avec les mêmes dépendances. Un ancien rendu simulé déjà monté n'est pas relancé.
- `--simulate` (`resume`, `redo`) : modèles simulés, refusé quand le service tourne. `serve --simulate [--simulate-seconds 2]` simule toute la chaîne d'un film.
- Service arrêté : le terminal fait tourner la même file lui-même, dans son ordre, jusqu'à ce que sa demande s'arrête. Un seul processus à la fois (verrou).
- `demo` reste la chaîne complète simulée (voix et musique comprises), hors file.

## Voix (AF-42)

Les voix passent par la [file commune](#file-commune). AF-42 les préparait au terminal seulement ; la page Voix et ses routes sont décrites dans [Voix (AF-43)](#voix-af-43).

### Dans la file

- `GET /api/queue` et l'événement `queue` (administrateur seul, comme le reste de la file) : une entrée `{id, kind: "voice", film: null, batch: null, name: "Voix ID", running, paused: false, estimate: 0, starts_in, mine: true}`, une par voix qui a quelque chose à calculer. `estimate` vaut 0 : aucune durée n'a été mesurée par scène. `holding` ne désigne jamais une voix. `PUT /api/queue/order` la déplace comme les autres ; `PATCH` (pause, reprise) vaut aussi pour elle. Pour l'annuler : [`POST /api/voices/{id}/cancel`](#routes-des-voix) ou `animeforge voice cancel ID`.
- Une étape tient le verrou de la carte, découpage sur processeur compris : **jamais une voix pendant un rendu**. Toutes les séparations d'une voix, puis ses découpages ; le découpage d'une scène attend sa séparation.
- Une question sort la demande de la file sans retenir les autres ; la réponse l'y remet, à la fin.
- Arrêt du service, carte prise, panne générale : mêmes règles que les films. Une étape faite n'est jamais redemandée, et les scripts sautent ce qui est déjà écrit. Une scène en échec n'arrête pas les autres. Après une coupure thermique, la file s'arrête : rien n'est relancé sans ton accord.

### Table `voice_requests`

`id, voice, scene (SHA-256), name (fichier), step (separation|speakers), speakers, target, status (queued|running|question|done|failed), question (JSON), error, result (JSON), created, updated`. Unique par `(voice, scene, step)`. Table ajoutée, aucune autre modifiée : une version précédente du service l'ignore.

### Terminal

| Commande | Effet |
|---|---|
| `animeforge voice prepare ID [--speakers N]` | met en file la séparation et le découpage des scènes analysées par `voice.py add` ; relance les échecs ; ne refait rien de fini |
| `animeforge voice status [ID]` | état de chaque scène, questions, commande pour y répondre |
| `animeforge voice answer ID [--scene NOM] --speakers N` | nombre de personnes ; sans `--scene`, toutes les scènes qui le demandent |
| `animeforge voice answer ID --scene NOM --target GROUPE` | le groupe qui est la voix cherchée, ou `none` |
| `animeforge voice run` | calcule la file depuis le terminal, service arrêté |
| `animeforge voice cancel ID` | retire les demandes de la voix, calcul en cours compris ; les fichiers faits restent |

- Le nombre de personnes n'est jamais deviné : sans lui, le découpage pose la question. S'il change, le groupe déjà choisi est oublié.
- Service en marche : la commande dépose la demande et suit son avancement. Service d'une version qui ne connaît pas les voix : elle le dit et s'arrête ; la demande attend la réinstallation. Service arrêté : le terminal calcule lui-même.
- `--simulate` (`prepare`, `answer`, `run`) : moteurs simulés, refusé quand le service tourne.
- `ANIMEFORGE_VOICE_DIR` change le dossier du moteur voix (par défaut `moteur-voix/` du dépôt).

## Voix (AF-43)

La page Voix pilote le moteur d'AF-42. **Réservée à l'administrateur** : tout autre compte reçoit 403 « Cette page est réservée à l'administrateur. ». Aucun crédit n'est débité. **Usage privé** : aucune route de partage, ni de téléchargement d'une voix, d'un jeu de données ou d'un modèle.

### À qui est une voix

Chaque voix a un propriétaire. Toute route filtre par lui : la voix, le clip ou le passage d'un autre compte répond **exactement** comme un inconnu (404), administrateur compris. Les voix n'apparaissent pas dans l'« espace » d'un autre compte. Une voix créée au terminal (`voice.py new`) n'est à aucun compte : elle n'est pas listée, sa seule route est `cancel`.

### Identifiants

| Identifiant | Forme |
|---|---|
| voix `{id}` | `^[a-z0-9]+(_[a-z0-9]+)*$`, 100 caractères au plus. La page en crée de la forme `v3fa9c01b22de` ; une voix du terminal peut contenir `_` |
| clip `{clip}`, question | `^[0-9a-z-]{1,40}$` |
| passage `{passage}` | `^[0-9a-f]{8}_[0-9]{9}_[0-9]{9}$` |

Aucune réponse ne contient de chemin.

### Objets

**Voix**

```json
{"id": "v3fa9c01b22de", "name": "Sukuna", "lang": "jpn", "usage": "usage privé",
 "created": 1798700000.0, "updated": 1798700300.0, "busy": true,
 "clips": {"total": 4, "uploading": 0, "waiting": 1, "running": 1, "question": 1, "done": 1, "failed": 0, "cancelled": 0},
 "clean_minutes": 3.2, "target_minutes": 15, "doubts": 12,
 "references": {"count": 2, "needed": 5, "missing": 3}}
```

`lang` : `jpn` ou `fra`. `busy` : un calcul de cette voix attend ou tourne (bouton « Annuler »). `references` : passages de référence appris ; tant que `missing` n'est pas 0, la personne n'est pas reconnue seule et chaque clip demande « c'est lui ».

**Clip**

```json
{"id": "a1b2c3d4e5f6", "name": "episode 12.mkv", "size": 734003200, "received": 734003200,
 "created": 1798700000.0, "duration_s": 1420.5,
 "state": "question", "step": "speakers", "error": null,
 "speakers": null, "track": null, "recognized": null,
 "result": null, "question": {"...": "voir Question"},
 "actions": ["delete"]}
```

- `name` : nom du fichier d'origine, pour l'affichage seulement.
- `duration_s` : `null` tant que le dépôt n'est pas terminé.
- `speakers` : nombre de personnes, donné au dépôt ou en réponse ; `null` s'il est inconnu. `track` : piste audio choisie en réponse (chaîne, comme `value`), ou `null`.
- `recognized` : `"user"` (tu as dit qui c'est), `"auto"` (reconnu seul) ou `null`.
- `result` (clip `done`) : `{"accepted": 41, "doubts": 12, "rejected": 7, "warnings": ["phrase"]}`, comptes de la fin du découpage.
- `actions` : ce que la page peut proposer, parmi `complete`, `retry`, `redo`, `delete`.

| `state` | `step` | Sens | `actions` |
|---|---|---|---|
| `uploading` | `upload` | dépôt en cours, `received` < `size` | `delete` |
| `uploading` | `upload` | tout reçu (`received` = `size`), pas encore vérifié | `complete`, `delete` |
| `waiting` | `analysis`, `separation`, `speakers` | dans la file (ou file en pause, carte prise : voir l'événement `queue`) | aucune |
| `running` | idem | en cours de calcul | aucune |
| `question` | `analysis` (piste), `speakers` (nombre, personne) | attend ta réponse, sans retenir les autres clips | `delete` |
| `done` | `null` | fini | `redo` |
| `failed` | l'étape en échec | `error` dit pourquoi ; les autres clips continuent | `retry`, `delete` |
| `cancelled` | `null` | calculs annulés ; les fichiers faits restent | `retry`, `delete` |

La vidéo déposée est effacée du serveur dès que son audio est extrait et enregistré (fin de `analysis`), jamais avant. Aucune image n'en est extraite.

**Question**

```json
{"id": "17-1798700300", "kind": "target", "text": "Quel groupe est la personne à apprendre ? ...",
 "max": null,
 "choices": [{"value": "1-3fa9c0", "passages": 14, "speech_s": 61.4,
              "examples": [{"n": 0, "duration_s": 4.2}, {"n": 1, "duration_s": 6.0}]}],
 "examples": []}
```

| `kind` | `choices` | `examples` (de la question) | Réponse attendue |
|---|---|---|---|
| `track` | une par piste : `{value: "0", language: "jpn", codec: "aac", channel_layout: "stereo", title: "", examples}` | vide | `{"track": value}` |
| `speakers` | vide | jusqu'à 8 extraits du clip | `{"speakers": N}`, de 1 à `max`. Jamais deviné |
| `target` | une par personne : `{value: "1-3fa9c0", passages, speech_s, examples}` | vide | `{"target": value}` (« C'est lui ») ou `{"target": "none"}` (« Personne de ce clip »), toujours accepté |

Un extrait est `{n, duration_s}` et s'écoute par la route `audio` du clip.

**Passage** (un morceau découpé de 3 à 10 s)

```json
{"id": "9f86d081_000012340_000018900", "clip": "a1b2c3d4e5f6", "start_s": 12.34, "end_s": 18.9,
 "duration_s": 6.56, "validated": null, "by": "auto", "emotion": null,
 "reason": "ressemblance moyenne (0.52)", "similarity": 0.52, "pitch_hz": 182.0, "applied": true}
```

- `validated` : `true` retenu, `false` rejeté, `null` douteux (à écouter).
- `by` : `auto` (la machine) ou `manual` (toi).
- `emotion` : un nom de `emotions` ou `null` (« non précisée »).
- `applied` : `false` tant que ta réponse, déjà enregistrée et comptée, n'est pas encore écrite dans le jeu de données. « Comptée » : les compteurs et les statistiques la prennent en compte dès la réponse, même file en pause. Une émotion donnée seule à un passage douteux le laisse douteux : il n'entre dans les émotions qu'une fois retenu (`validated: true`).
- `clip` : `null` pour un passage d'un extrait ajouté au terminal.
- Les répliques réservées au test ne sont jamais listées ; elles sont comptées dans les statistiques.

**Statistiques**

```json
{"clean_minutes": 3.2, "target_minutes": 15,
 "passages": {"kept": 41, "doubt": 12, "rejected": 7, "held_for_test": 0},
 "emotions": [{"name": "neutre", "minutes": 1.1, "target": 5}, {"name": "colère", "minutes": 0, "target": 2},
              {"name": "non précisée", "minutes": 2.1, "target": null}],
 "pitches": [{"name": "grave", "minutes": 0.4}, {"name": "moyenne", "minutes": 2.8},
             {"name": "non mesurée", "minutes": 0}],
 "discarded": {"rejected_minutes": 0.6, "too_short_minutes": 0.3},
 "references": {"count": 2, "needed": 5, "missing": 3},
 "advice": "Écoute les 12 passages douteux : ils peuvent ajouter 1,2 min."}
```

Seuls les passages retenus comptent dans `clean_minutes`, `emotions` et `pitches`. Les noms et objectifs viennent de la configuration du moteur voix. `advice` est une seule phrase, la première qui s'applique : aucun clip ; question en attente ; passages douteux ; références manquantes ; minutes manquantes ; émotion la plus en retard ; objectifs atteints.

### Routes des voix

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/voices` | | 200 `{usage, voices, emotions, limits, disk}` |
| `POST /api/voices` | `{name, lang}` | 201 voix |
| `GET /api/voices/{id}` | | 200 voix, où `clips` est ici la liste des clips (du plus ancien au plus récent) au lieu des comptes |
| `PATCH /api/voices/{id}` | `{name}` | 200 voix |
| `DELETE /api/voices/{id}` | | 200 `{ok}` ; efface ses clips, passages et références. La page demande confirmation |
| `POST /api/voices/{id}/cancel` | | 200 `{ok}` |
| `POST /api/voices/{id}/clips` | `{name, size, head, speakers?}` | 201 clip (nouveau dépôt) ou 200 clip (dépôt à reprendre), plus `chunk_bytes` |
| `PUT /api/voices/{id}/clips/{clip}/chunk?offset=N` | octets bruts | 200 `{received, size}` |
| `POST /api/voices/{id}/clips/{clip}/complete` | | 200 clip, `state: "waiting"` |
| `POST /api/voices/{id}/clips/{clip}/answer` | `{question, track}` ou `{question, speakers}` ou `{question, target}` | 200 clip |
| `POST /api/voices/{id}/clips/{clip}/retry` | | 200 clip |
| `POST /api/voices/{id}/clips/{clip}/redo` | | 200 voix, plus `clips` |
| `DELETE /api/voices/{id}/clips/{clip}` | | 200 `{ok}` |
| `GET /api/voices/{id}/clips/{clip}/audio?example=N` | `choice=VALEUR` pour un extrait d'un choix | 200 `audio/wav` |
| `GET /api/voices/{id}/passages` | `state=doubt` (défaut), `kept` ou `rejected` ; `limit` (1 à 200, 50) ; `after` | 200 `{items, next, total}` |
| `PATCH /api/voices/{id}/passages/{passage}` | `{validated?: bool, emotion?: nom ou null}`, au moins un des deux | 200 passage |
| `GET /api/voices/{id}/passages/{passage}/audio` | | 200 `audio/wav` |
| `GET /api/voices/{id}/statistics` | | 200 statistiques |

- `GET /api/voices` : `voices` du plus récent au plus ancien ; `emotions` : noms proposés ; `limits` : `{file_bytes: 8000000000, clip_seconds: 2700, chunk_bytes: 8000000, extensions: [".mp4", ".mkv", ".mov"]}` ; `disk` : `{free_bytes, reserve_bytes: 10000000000, available_bytes}`, où `available_bytes` = libre moins la réserve moins ce qui reste à recevoir des dépôts ouverts, au moins 0.
- `name` d'une voix : 1 à 60 caractères après retrait des espaces autour. Le couple nom et langue est unique par compte. La langue ne change pas.

### Dépôt d'un clip

1. La page calcule `head` : SHA-256, en 64 caractères hexadécimaux minuscules, des octets du **premier Mo suivis de ceux du dernier Mo** (1 Mo = 1 048 576 octets ; fichier plus petit : tout le fichier à chaque fois, donc deux fois).
2. `POST .../clips` avec `name` (1 à 200 caractères), `size` en octets, `head`, et `speakers` (1 à 20) si tu le connais. S'il y a un dépôt ouvert de même `size` et `head` dans la voix, le serveur le rend (200) au lieu d'en ouvrir un autre : **c'est la reprise**, après coupure, redémarrage ou rechargement.
3. Envoyer des morceaux de `chunk_bytes` au plus, un à la fois, à partir de `received`, avec `offset` = position du premier octet. Un morceau n'est écrit que reçu en entier. La taille du fichier sur le disque fait foi.
4. `offset` différent de la taille reçue : **409** `{detail, received}` ; repartir de `received`.
5. Quand `received` = `size` : `POST .../complete`. Le serveur vérifie `head`, calcule le SHA-256 entier et contrôle le contenu (Matroska ou MOV réel, au moins une piste audio, durée connue de 45 min au plus). Peut prendre une minute. Rejouable : un clip déjà vérifié rend 200.

**Refus au `complete`** : le dépôt est supprimé avec son fichier (il faudrait le refaire de toute façon).

### Disque

10 Go restent toujours libres sur le disque du moteur voix. Vérifié à l'ouverture (libre, moins ce qui reste à recevoir des autres dépôts ouverts, comparé à la taille), à chaque morceau, puis avant chaque étape (environ 1 Mo par seconde de clip). Refus au dépôt : **507** `{detail, free_bytes, needed_bytes, reserve_bytes}` ; le dépôt ouvert est gardé, à reprendre après avoir libéré de la place. Étape sans place : le clip passe `failed` avec la phrase, à relancer ; la file des films continue.

### Actions

- **Répondre** : `question` = `question.id`. Une question remplacée ou déjà répondue rend 409 : relire le clip. La demande retourne dans la file, à la fin.
- **Relancer** (`retry`, clip `failed` ou `cancelled`) : reprend à la première étape non faite. Rien de fini n'est recalculé.
- **Refaire** (`redo`, clip `done`) : oublie la personne choisie pour ce clip et les références qui en viennent, puis recalcule aussi les clips reconnus seuls après lui. Tes réponses sur les passages sont gardées.
- **Supprimer un clip** (`uploading`, `question`, `failed`, `cancelled`) : efface son fichier et ce qui en a été tiré.
- **Annuler** (`cancel`) : même effet que `animeforge voice cancel ID`, calcul en cours compris. Les clips non finis passent `cancelled`. Tes réponses sur les passages restent enregistrées et seront écrites quand même. Sans rien à annuler : 200 aussi.
- **Supprimer juste après avoir annulé** : la réponse est 200 et la voix ou le clip disparaît aussitôt de l'API ; si l'étape annulée n'est pas encore arrêtée, les fichiers sont effacés à sa fin (ou au redémarrage du service).
- **Passage** : `validated` accepte `true` ou `false` (pas de retour à « douteux ») ; `emotion` se change aussi sur un passage retenu, `null` l'efface. La réponse est enregistrée aussitôt, puis écrite dans le jeu de données par une étape de la file.

### Erreurs

Sur toutes ces routes : 401, 403 et 507 comme partout ; 404 « Cette voix n'existe plus. Reviens à la liste des voix. », « Ce clip n'existe plus. Recharge la voix. » ou « Ce passage n'existe plus. Recharge la liste. » ; 422 avec une liste si un champ a un mauvais type.

| Route | Code | Phrase (`detail`) |
|---|---|---|
| créer, renommer | 422 | « Donne un nom à la voix, de 60 caractères au plus. » |
| créer | 422 | « Choisis la langue : japonais ou français. » |
| créer, renommer | 409 | « Une voix porte déjà ce nom dans cette langue. Choisis un autre nom. » |
| supprimer la voix | 409 | « Un calcul de cette voix est en cours. Annule-le, puis réessaie. » |
| ouvrir un dépôt | 415 | « Format refusé. Dépose un fichier .mp4, .mkv ou .mov. » |
| ouvrir un dépôt | 413 | « Ce fichier dépasse 8 Go. Découpe-le, puis dépose les morceaux. » |
| ouvrir un dépôt | 422 | « Ce fichier est vide ou mal décrit. Choisis-le à nouveau. » ; « Indique de 1 à 20 personnes, ou laisse vide. » |
| ouvrir un dépôt | 409 | « Ce fichier est déjà dans la voix. » |
| ouvrir, morceau | 507 | « Pas assez de place : il faut X, il n'en reste que Y d'utilisables, car 10 Go libres sont toujours gardés (X et Y en Mo sous 1 Go). Supprime une voix ou un dépôt inachevé, puis réessaie. » ; disque réellement plein pendant l'écriture : « Le disque du moteur voix est plein. Supprime une voix ou un dépôt inachevé, puis réessaie. » (le morceau n'est pas gardé) |
| morceau | 409 | « Ce morceau n'est pas à la bonne place. Le dépôt reprend à partir de ce qui est reçu. » avec `received` ; « Ce dépôt est déjà terminé. » |
| morceau | 413 | « Morceau trop gros : 8 Mo au plus. » |
| morceau | 422 | « Morceau vide ou plus long que le fichier annoncé. Recharge la page et redépose le fichier. » |
| terminer | 409 | « Le dépôt n'est pas complet. Reprends l'envoi. » avec `received` |
| terminer | 422 | « Le fichier reçu n'est pas celui annoncé. Dépose-le à nouveau. » ; « Ce clip dure plus de 45 min. Découpe-le, puis dépose les morceaux. » ; « La durée de ce fichier est illisible. Réexporte-le, puis dépose-le à nouveau. » |
| terminer | 415 | « Ce fichier n'est pas une vidéo MP4, MKV ou MOV lisible. » ; « Ce fichier n'a aucune piste audio. » |
| terminer | 409 | « Ce fichier est déjà dans la voix. » |
| répondre | 409 | « Cette question n'attend plus de réponse. Recharge la voix. » |
| répondre | 422 | « Cette réponse ne fait pas partie des choix. » ; « Indique de 1 à N personnes. » |
| relancer | 409 | « Ce clip n'a rien à relancer. » |
| refaire | 409 | « Seul un clip terminé peut être refait. » ; « Un calcul de cette voix est en cours. Annule-le, puis réessaie. » |
| supprimer un clip | 409 | « Ce clip est terminé : refais-le, ou supprime la voix. » ; « Ce clip est dans la file. Annule les calculs de la voix, puis réessaie. » |
| extrait, audio d'un passage | 404 | « Cet extrait n'est plus disponible. Recharge la voix. » |
| réponse sur un passage | 422 | « Émotion inconnue. Choisis-la dans la liste. » ; « Indique une réponse ou une émotion. » |

Le champ `error` d'un clip `failed` est une phrase du même genre : ce qui s'est passé et quoi faire.

### File et événements

- L'entrée `voice` de [`GET /api/queue`](#file-commune) porte `voice` (identifiant) et le vrai nom : `name` = « Voix NOM ». `voice` vaut `null` sur les autres entrées. Une voix du terminal a aussi `voice`, et la route `cancel` marche pour elle.
- L'identifiant d'une voix **de la page** est toujours « v » suivi de 12 caractères hexadécimaux minuscules (`^v[0-9a-f]{12}$`) ; seule celle-là a une page. `voice.py new` refuse cette forme au terminal. Un tel identifiant inconnu (voix supprimée) répond 404 avec sa phrase : la page l'affiche.
- Événements SSE, envoyés au seul propriétaire :

| Événement | Données | Quand |
|---|---|---|
| `voice` | `{id}` | tout changement d'une voix, d'un de ses clips ou passages, création et suppression comprises : relire la liste et la voix (404 : elle est supprimée) |
| `voice_live` | `{id, clip, step, value, max, elapsed, pause}` ; `{id, clip: null, step: null, value: 0, max: 0, elapsed: 0, pause: null}` à la fin | pendant une étape ; `max` vaut 0 quand l'avancement n'est pas connu (seule la séparation le donne). `step` : `analysis`, `separation`, `speakers`, `review` ou `drop` (`clip` vaut alors `null`, comme pour `review`). `pause` : `null`, ou la phrase à afficher tant que le calcul est figé par la chaleur (« Pause, carte trop chaude (92 °C) », « Pause, la carte refroidit (65 °C) ») ; redite toutes les 2 s, puis `null` à la reprise |

L'avancement d'un envoi se suit dans la page, à partir de `received`.

### Base

Tables ajoutées : `voices`, `voice_clips`, `voice_work` (étapes `analysis`, `review` et `drop`, le retrait d'un clip supprimé), `voice_answers` (réponses sur les passages). `voice_requests` garde les séparations et découpages. Aucune table existante n'est modifiée : 3433a23 ouvre la base et ignore les nouvelles. Ses clips pas encore analysés attendent alors le retour de la nouvelle version ; un découpage qu'elle aurait fini est repris sur son clip au démarrage suivant. Les voix, leurs passages et leurs vidéos sont dans `moteur-voix/`, hors de la base.

## Agrandir (AF-35)

La page « Agrandir » (Real-ESRGAN, règles : [agrandissement.md](agrandissement.md)). **Contrat figé le 01/01/2027** (relu par designer, video et le chef ; tout changement leur est annoncé). Ouverte à l'administrateur et à tout compte **activé** (comme les films) : chacun ne voit que ses vidéos, celle d'un autre répond **404** comme une inconnue. Aucun détail de la carte graphique n'est dit à un utilisateur. Aucune réponse ne contient de chemin ; tous les identifiants suivent `^[0-9a-z-]{1,40}$`.

### Objets

**Modèle** (de `GET /api/upscales`, dans l'ordre d'affichage)

```json
{"id": "general", "name": "realesr-general-x4v3", "group": "real", "sentence": "Léger, débruitage réglable.",
 "scale": 4, "default": true, "unconfirmed": true, "slow": false,
 "denoise": {"min": 0, "max": 1, "default": 0.5}, "unavailable": null}
```

`group` : `anime` ou `real`. `default` : un par groupe (`animevideov3`, `general`). `denoise` : les bornes du réglage, `null` s'il n'y en a pas. `slow` : à signaler avant de lancer. `unavailable` : la raison d'un modèle inutilisable, affiché grisé. Identifiants : `animevideov3`, `x4plus-anime`, `v2-xsx2`, `v2-xsx4`, `general`, `x4plus`, `x2plus`.

**Résolutions** : `1080p`, `1440p`, `4k`.

**Vidéo** (une source)

```json
{"id": "a1b2c3d4e5f6", "name": "episode 12.mkv", "origin": "upload", "film": null,
 "state": "ready", "error": null, "code": null, "size": 734003200, "received": 734003200, "created": 1798800000.0, "updated": 1798800000.0,
 "info": {"width": 1920, "height": 1080, "display_width": 1920, "display_height": 1080, "fps": "24000/1001",
          "frames": 34047, "duration_s": 1420.0, "variable_fps": false, "interlaced": false,
          "audio": 2, "subtitles": 1, "attachments": 3, "chapters": 5},
 "resolutions": [{"id": "1080p", "width": 1920, "height": 1080, "possible": false,
                  "reason": "Cette vidéo est déjà en 1920x1080 : rien à agrandir vers 1080p."},
                 {"id": "1440p", "width": 2560, "height": 1440, "possible": true, "reason": null}],
 "warnings": [{"code": "interlaced", "text": "..."}],
 "thumb": true, "disk_bytes": 734003200, "current": null, "results": 0, "sample": null, "renders": []}
```

- `origin` : `upload` ou `film` (film du site, `film` = son identifiant).
- `state` : `uploading` (dépôt en cours), `checking` (le fichier est relu en entier sur le processeur, environ 1 min pour 24 min de vidéo ; `progress` de 0 à 1 ; la clé est toujours là, `null` dans les autres états), `ready`, ou `refused` (`error` : la phrase ; `code` : `unreadable`, `damaged`, `hdr`, `no_video`, `unsupported` ; le fichier est effacé, la ligne reste jusqu'au `DELETE`). `info` est `null` et `resolutions` vide avant `ready`. La relecture ne passe pas par la file de la carte ; elle reprend après un redémarrage.
- Codes stables des signalements : `interlaced`, `variable_fps`, `ten_bits`, `streams` (une piste non gardée) ; « déjà à cette taille » est dit par résolution (`possible`, `reason`). `thumb` : une vignette existe.
- `GET /api/upscales` donne les vidéos **sans** `sample` ni `renders` ; le détail les donne. Dans les deux : `busy` (un calcul attend ou tourne), `current` (le calcul en cours, sinon le dernier, même forme que ci-dessous, ou `null`), `results` (nombre de résultats finis), `disk_bytes` (source, morceaux, essai et résultats).
- `GET .../frame?at=S` : une image de la source à l'instant S, JPEG de 640 px de large au plus, pour choisir le début d'un essai.

**Calcul** (`renders` : la vidéo entière)

```json
{"id": "0f9e8d7c6b5a", "video": "a1b2c3d4e5f6", "model": "animevideov3", "resolution": "4k",
 "denoise": null, "keep_colors": false, "state": "running", "phase": "upscaling", "step": "Calcul",
 "width": 3840, "height": 2160, "container": "mkv", "cost": 48, "refunded": false, "refundable": false,
 "retry_cost": null, "warnings": [],
 "error": null, "waiting": null, "ahead": 0,
 "frames_done": 4320, "frames_total": 34047, "chunks_done": 6, "chunks_total": 48,
 "elapsed": 640, "remaining_s": 1900, "result": null, "playable": false,
 "created": 1798800000.0, "finished": null, "actions": ["pause", "cancel"]}
```

| `state` | Sens | `actions` |
|---|---|---|
| `queued` | attend son tour (`ahead` demandes devant), la carte, ou laisse passer un rendu (voir `phase`) | `pause`, `cancel` |
| `running` | `phase` : `preparing`, `upscaling`, `assembling` ou `thermal` | `pause`, `cancel` |
| `pausing` | pause demandée : le morceau en cours finit (30 à 60 s) | `cancel` |
| `paused` | morceaux faits gardés | `resume`, `cancel` |
| `done` | `result` rempli, `model` reste noté | `delete` |
| `failed` | `error` dit quoi faire ; crédits rendus ; morceaux gardés pour `retry` | `retry`, `delete` |
| `cancelled` | morceaux effacés | `delete` |

- **`phase`** est le code stable de l'étape, `step` sa phrase ; les deux sont `null` s'il n'y a rien à dire. La page ne reconnaît jamais le texte.

| `phase` | `step` (exemple) | `state` |
|---|---|---|
| `preparing` | « Préparation de la carte » | `running` |
| `upscaling` | « Calcul » | `running`, `pausing` |
| `assembling` | « Assemblage et contrôle » | `running` |
| `thermal` | « Pause, carte trop chaude (106 °C) » (utilisateur : sans la température) | `running`, `pausing` |
| `card` | la phrase de `waiting` | `queued` |
| `yielding` | « Laisse passer un rendu » | `queued`, `chunks_done` > 0, `waiting` `null` |

- La demande de pause change `state` en `pausing` dans la réponse même ; le morceau en cours finit ensuite.
- `refundable` : vrai si annuler (ou supprimer) maintenant rend les crédits. `retry_cost` : sur `failed`, le prix à montrer sur « Réessayer » (le prix du moment) ; `null` sinon. `warnings` : gardés sur le résultat (`complement`, `ten_bits`…). `result.seconds` : la durée réelle du calcul.
- `remaining_s` : `null` si inconnu et hors `queued`, `running`, `paused` (donc en `pausing`) ; il part de l'estimation, puis suit la vitesse mesurée à partir de 5 % des images faites ; marge de 25 % comprise. `elapsed` : temps de calcul cumulé, sans les pauses de refroidissement ni la préparation de la carte (comme `result.seconds`). `frames_done`, `frames_total` et `chunks_done` sont toujours des nombres (0 avant la première image) ; seul `chunks_total` vaut `null` tant que le moteur n'a pas compté les morceaux.
- `waiting` : la phrase de la file quand ce calcul attend la carte (utilisateur : « La carte graphique est occupée. La reprise est automatique. »).
- `cost` : ce qui a été débité (0 pour un compte illimité) ; `refunded` : rendu.
- `result` : `{width, height, fps, frames, bytes, seconds, filename, complement, dropped, checked}`. `complement` : facteur complété classiquement, ou `null` ; `dropped` : phrases sur ce qui n'a pas pu être gardé (vide le plus souvent) ; `checked` : images, cadence, durée et pistes contrôlées par ffprobe.
- `playable` : le navigateur peut lire le résultat tel quel (sortie `.mp4`, par `.../file`).
- `play` : pour regarder un résultat `.mkv` ; `null` s'il n'y a rien à préparer (résultat `.mp4`, ou pas fini). Sinon `{state, error}`, `state` : `none` (proposer « Regarder »), `preparing`, `ready` (lire `.../jobs/{job}/play`), `failed` (`error` : la phrase ; un nouveau `POST` réessaie). La copie est faite sur le processeur, sans passer par la file de la carte : même image sans réencodage, première piste son en AAC si besoin, sans sous-titres. Elle compte dans la place du compte et la réserve du disque, est effacée **6 h** après la dernière lecture ou avec le résultat, et ne remplace jamais le `.mkv` au téléchargement. Chaque changement d'état publie `upscale`.

**Essai** (`sample` : un seul par vidéo, un neuf efface le précédent)

```json
{"id": "5e4d3c2b1a09", "video": "a1b2c3d4e5f6", "start_s": 120.0, "seconds": 10, "resolution": "4k",
 "width": 3840, "height": 2160, "fps": "24000/1001", "frames": 240, "cost": 0, "refundable": false, "created": 1798800000.0,
 "original": {"state": "done", "error": null},
 "items": [{"model": "animevideov3", "denoise": null, "keep_colors": false, "state": "running",
            "step": "Calcul", "error": null, "waiting": null}],
 "actions": ["cancel"]}
```

- `original` : le même extrait agrandi classiquement, préparé comme les autres. L'« avant » et chaque élément sont des MP4 H.264 sans son, de même taille, même cadence, même première image et même nombre d'images, quelle que soit la sortie d'un calcul entier ; l'« avant » est encodé assez finement pour ne pas paraître plus abîmé que la source. Chaque côté a aussi une image fixe (celle du milieu, même numéro).
- `state` d'un élément : `queued`, `running`, `done`, `failed`, `cancelled` ; il a aussi `phase` et `step`. Un échec n'arrête pas les autres. `actions` : `cancel` tant qu'un élément n'est pas fini.
- **Gratuit**, 1 à 4 modèles différents, **un seul essai en attente ou en cours par compte** (choix provisoire du chef, à confirmer par Lucas) : le coût est annoncé par l'API (`cost`, `limits.sample_cost`), la page ne l'écrit pas en dur. Pour l'annoncer avant le clic, `GET /api/upscales` donne `active_sample` : `{video, sample}` ou `null`. Un second essai : **409** « Un essai est déjà en cours. Attends sa fin ou annule-le. » L'essai est gardé jusqu'au suivant sur cette vidéo, ou à sa suppression.

### Routes

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/upscales` | | 200 `{videos, models, resolutions, films, limits, disk, quota, active_sample, preparation}` |
| `POST /api/upscales` | `{name, size, head}` (dépôt) **ou** `{film}` (film du site) | 201 vidéo ; 200 si un dépôt ouvert est repris, ou si ce film, inchangé depuis, y est déjà. Dépôt : plus `chunk_bytes` |
| `PUT /api/upscales/{video}/chunk?offset=N` | octets bruts, 8 Mo au plus | 200 `{received, size}` |
| `POST /api/upscales/{video}/complete` | | 200 vidéo `checking` (rejouable) |
| `GET /api/upscales/{video}` | | 200 vidéo avec `sample` et `renders` |
| `DELETE /api/upscales/{video}` | | 200 `{ok}` : source, essais et résultats. 409 si un calcul tourne |
| `POST /api/upscales/{video}/estimate` | `{resolution, denoise?, keep_colors?}` | 200 estimation de **tous** les modèles ; rien n'est enregistré |
| `GET /api/upscales/{video}/thumb` | | vignette WebP |
| `GET /api/upscales/{video}/frame?at=S` | `at` en secondes | image JPEG ; 409 si pas `ready` |
| `POST /api/upscales/{video}/samples` | `{models: [1 à 4], resolution, start_s, denoise?, keep_colors?, cost?}` | 201 essai ; 409 si un essai de ce compte attend ou tourne |
| `POST /api/upscales/samples/{sample}/cancel` | | 200 essai |
| `POST /api/upscales/{video}/renders` | `{model, resolution, denoise?, keep_colors?, cost?}` | 201 calcul |
| `POST /api/upscales/jobs/{job}/pause`, `/resume`, `/cancel` | | 200 calcul ; 409 si son état ne le permet pas |
| `POST /api/upscales/jobs/{job}/retry` | `?cost=n` | 200 calcul remis en file ; les morceaux faits sont gardés |
| `DELETE /api/upscales/jobs/{job}` | | 200 `{ok}` ; 409 s'il tourne ou attend (annuler d'abord) |
| `GET /api/upscales/jobs/{job}/file` | `download=1` | la vidéo obtenue (`Range` accepté) ; 409 si pas `done` |
| `POST /api/upscales/jobs/{job}/play` | | 202 calcul, `play.state` `preparing` ; 200 s'il est déjà `ready` ; 409 si rien à préparer ; 413 ou 507 sans place |
| `GET /api/upscales/jobs/{job}/play` | | la copie de lecture `.mp4` (`Range` accepté) ; 409 si pas `ready` |
| `GET /api/upscales/samples/{sample}/{side}` | `side` : `original` ou un identifiant de modèle | le MP4 de ce côté (`Range` accepté) ; 409 s'il n'est pas prêt |
| `GET /api/upscales/samples/{sample}/{side}/still` | | son image fixe, PNG |
| `POST /api/upscales/prepare` (administrateur) | `{model, source: "832x480", resolution}` | 202 `{ok}` : préparation de la carte mise en file |

- `films` : ses films montés et à jour, `{id, name, width, height, duration_s}` ; un film pas encore monté, ou dont un plan a changé depuis le montage, n'y est pas.
- `limits` : `{file_bytes: 16000000000, chunk_bytes: 8000000, sample_seconds: 10, sample_models: 4, sample_cost: 0, extensions: [".mp4", ".mkv", ".mov"]}`.
- `disk` : `{free_bytes, reserve_bytes: 10000000000, available_bytes}`.
- `quota` : `{used_bytes, limit_bytes}` ; `limit_bytes` vaut `null` pour l'administrateur.
- `preparation` (administrateur ; vide sinon) : `{model, source, resolution, state, error}`, `state` : `todo`, `queued`, `running`, `done` ou `failed`, pour `animevideov3` et `general`, depuis `832x480`, `1280x720` et `1920x1080`, vers chaque résolution plus grande.
- La vidéo d'un film est prise à l'instant du `POST` : refaire ou supprimer le film ensuite ne change pas la source.

### Place par compte

Tout ce qui vient d'« Agrandir » (sources, morceaux, essais, résultats) : **15 Go** par utilisateur, **sans limite pour l'administrateur** (valeur provisoire, à confirmer par Lucas ; un seul réglage, `upscale_quota_bytes`). Les 10 Go libres du disque valent pour tous. Vérifié à l'ouverture d'un dépôt ou à l'ajout d'un film (place utilisée, dépôts ouverts comptés pour leur taille annoncée, plus ce fichier), et au lancement d'un calcul ou d'un essai. La limite du compte se compare à **ce qui restera** : les fichiers gardés, la sortie annoncée de chaque calcul déjà lancé (en attente, en cours ou en pause ; ses morceaux n'en sont pas) et celle du nouveau (`bytes` de l'estimation). La place exigée entière (`work_bytes` : morceaux, sortie et marge) ne compte que pour le disque et sa réserve de 10 Go. `quota.used_bytes` est ce même total. Refus **413** `{detail, quota: true, needed_bytes, used_bytes, limit_bytes}` : « Ta place pour Agrandir est pleine : supprime des vidéos pour libérer au moins 2,3 Go. » Un dépôt **abandonné** (aucun morceau reçu depuis 24 h) est effacé avec sa ligne et libère sa place.

**Dépôt** : même protocole qu'un [clip de voix](#dépôt-dun-clip) (`head`, reprise, **409** `{detail, received}`, **507** `{detail, free_bytes, needed_bytes, reserve_bytes}`). Deux écarts : les adresses, et `complete` qui répond tout de suite `checking` ; le verdict arrive dans l'objet (`ready` ou `refused`).

**Estimation**

```json
{"resolution": "4k", "width": 3840, "height": 2160, "container": "mkv",
 "container_reason": "Sortie en .mkv, pour tout garder. Un .mp4 perdrait : les sous-titres.", "cost": 48, "starts_in": 0,
 "models": {"animevideov3": {"seconds": 2800, "preparation_seconds": 80, "measured": false, "bytes": 3900000000,
                             "work_bytes": 8100000000, "enough_room": true, "room_reason": null, "complement": null,
                             "sample_seconds": 120,
                             "warnings": [{"code": "small_faces", "text": "Les petits visages peuvent être simplifiés."}]}}}
```

- `models` : tous les modèles utilisables. `seconds` : durée annoncée, **marge de 25 % (ajoutée par le serveur, une seule fois) et préparation de la carte comprises** : la page l'affiche telle quelle, sans rien ajouter. `preparation_seconds` : la part de préparation, 0 si la carte est prête. `sample_seconds` : la durée d'un essai de 10 s avec ce modèle, préparation et marge comprises (elle peut dépasser 13 min la première fois). `enough_room` : `work_bytes` tient sur le disque et `bytes` dans la place du compte ; `room_reason` : la phrase qui dit laquelle manque, ou `null`. `measured` : faux si la durée est extrapolée.
- `starts_in` : attente estimée des demandes devant, en secondes. `warnings` : `complement`, `slow`, `small_faces` (les modèles d'anime).
- Résolution impossible : **422** avec la raison.

**Lancer** : **201** ; **402** et **409** « Le prix a changé » comme en [crédits](#annoncer-avant) ; **422** modèle indisponible (la raison), résolution impossible, `start_s` hors de la vidéo, modèles répétés ou hors de 1 à 4 ; **409** vidéo pas `ready` ; **507** place insuffisante.

### Prix (défaut à valider par Lucas)

Par **minute de vidéo commencée**, réglable par l'administrateur, selon la résolution : `upscale` (vers 1080p, **1**), `upscale_1440` (**1**), `upscale_4k` (**2**). Le modèle n'y change rien. Les routes de prix et `prices` ont donc huit clés. `prices.upscale` reste un nombre. La clé `upscale` valait 5 avant AF-35 (jamais débitée) : une ligne restée à 5 dans la base est effacée une fois, à la mise à jour ; un autre prix choisi est gardé.

Calcul : 1 crédit vaut ailleurs environ une minute de carte (une vidéo de plan : 5 crédits, 290 s). Avec `animevideov3`, une minute à 24 images/s demande 15 s (832x480 vers 1080p), 39 s (832x480 vers 4K), 82 s (1080p vers 1440p) et 94 s (1080p vers 4K), d'après [mesures.md](mesures.md). Un épisode de 24 min : 24 crédits en 1080p, 48 en 4K ; un film de 2 h : 120 et 240. Limite connue : les modèles lourds coûtent jusqu'à 25 fois plus de temps de carte pour le même prix.

La règle est celle d'AF-38 :

- Débit au lancement, une fois. Essai : gratuit.
- Annulation (règle d'AF-38, stricte) : remboursée **seulement si aucun calcul n'a commencé** : ni préparation ni premier morceau jamais lancés, attente de la carte comprise. Dès qu'il a commencé, rien n'est rendu, même en pause ou en attente de la carte. `refundable` le dit.
- **Échec** : remboursé aussitôt, une seule fois ; `retry` redébite.
- Pause, attente de la carte, redémarrage, panne générale : aucun débit ni remboursement.
- Vidéo supprimée ou compte fermé : ce qui n'avait rien calculé est remboursé.

### File, place et reprise

- Un morceau vise **60 s de calcul au plus**, d'après l'estimation du moteur (jamais moins qu'un minimum qu'il fixe) : un rendu n'attend pas plus. La préparation de la carte, faite une fois par taille (plus de 10 min pour `x4plus-anime` depuis du 1080p), s'interrompt pour laisser passer un rendu, puis reprend sans reperdre les réglages trouvés.
- La file commune gagne `kind: "upscale"` (`name` : nom de la vidéo ; `upscale` : son identifiant, `job` : le calcul ou l'essai, tous deux `null` pour la demande d'un autre compte ; `voice`, `film`, `batch` `null`). **Un agrandissement ne passe qu'entre les rendus** : après chaque morceau, toute image, tout film ou toute voix qui attend passe d'abord (un essai compte comme un agrandissement, et passe avant les vidéos entières). Son attente ne compte pas dans le `starts_in` des rendus.
- Chaque morceau fini est enregistré : après une coupure, seul le morceau en cours est refait.
- Un résultat n'est enregistré « fini » qu'une fois écrit sur le disque. Au démarrage du service, chaque calcul `done` est recontrôlé : fichier absent ou d'une autre taille que `result.bytes`, il passe `failed` (« Le fichier du résultat manque ou est incomplet. Réessaie : il sera refait. »), `result` redevient `null`, ses crédits sont rendus une fois.
- 10 Go restent libres sur le disque des projets : vérifié au dépôt, au lancement (`work_bytes`), avant chaque morceau, puis par le moteur à chaque image et pendant l'assemblage. Sans place, le calcul passe `failed` avec la phrase (crédits rendus une fois, morceaux finis gardés, morceau en cours effacé), la file continue ; « Réessayer » redébite et ne refait que ce qui manque.
- L'original n'est jamais écrit ni remplacé. Les vidéos ne comptent pas dans le quota de 1 Go (comme les films) et la suppression automatique ne les touche pas.

### Événements

- `upscale` `{id}` (la vidéo) : à relire (`GET /api/upscales/{id}`).
- `upscale_removed` `{id}` : vidéo supprimée.
- `upscale_preparation` `{}` (administrateur) : `preparation` à relire.
- `upscale_live` `{id, job, model, phase, step, pause, frames_done, frames_total, elapsed, remaining_s}` : avancement, au propriétaire seul (`model` : l'élément d'un essai).
- Après une reconnexion, tout se relit : les routes disent l'état complet.
- `queue` et `credits` : inchangés.

### Interface Python entre la file et le moteur

[`src/animeforge/upscaletypes.py`](../src/animeforge/upscaletypes.py), bibliothèque standard seulement. Le moteur simulé `engines/fakeupscale.py` : `FakeUpscaleEngine(log, scenario)`, branché par `fake_engines` ; le réel `engines/upscale.py` : `UpscaleEngine(settings)`, branché par `engines/real.py`. Un seul moteur, dans `Engines.upscale`. La file range tout sous `projects/upscales/`.

## Agrandir : taille en fourchette et assemblage (AF-35, suite)

- Contrôle d'une vidéo (`checking`) : 12 à 20 s pour un épisode, 42 s au pire mesuré, sans rien bloquer d'autre que le contrôle suivant et les copies de lecture. `progress` reste à 0,95 au plus jusqu'à `ready`.
- Estimation : chaque modèle garde `bytes` (valeur centrale) et gagne `out_bytes_low` et `out_bytes_high` (octets, `low` ≤ `bytes` ≤ `high`). Sans fourchette (vidéo contrôlée avant ce changement, ou pesée impossible), les trois valeurs sont égales. La limite de 15 Go d'un compte compte `out_bytes_high` ; `enough_room` et `quota.used_bytes` aussi ; pendant le calcul, la place réservée suit la fourchette resserrée après chaque morceau. Un essai n'annonce pas de taille.
- `phase` d'un calcul (et de `upscale_live`) : `preparing` (0 image, carte réglée), `upscaling`, `assembling` (toutes les images faites, fichier écrit et contrôlé), `thermal`, `card`, `disk`, `yielding`, ou `null`. Pendant `preparing` et `assembling`, `remaining_s` descend ; il vaut `null` quand il n'est pas connu ou que la durée prévue est dépassée, jamais `0` avant la fin. Les événements sont redits toutes les 5 s environ.

## Réserve disque de l'hôte (AF-44)

`df` ne voit pas la réserve commune de l'hôte (pool LVM thin). L'hôte en écrit le remplissage réel chaque heure (`scripts/hote/reserve.sh`) dans `/var/lib/animeforge/reserve.json` (variable `ANIMEFORGE_POOL_FILE` pour les essais) : `{"version":1,"time":<epoch UTC>,"size_bytes":…,"data_percent":76.7,"meta_percent":1.2}`. La garde des 10 Go de `df` reste.

Le chiffre est **non fiable** si le fichier est absent, illisible, d'une autre version, hors bornes (pourcentages 0 à 100, taille positive), daté de plus de 5 min dans le futur ou de plus de 2 h.

**Règle.** `prévu = data_percent + (place du calcul demandé + place encore à écrire des calculs acceptés et dépôts ouverts) / size_bytes` ; `meta_percent` suit les mêmes seuils, sans ajout. À partir de 80 % : avertissement. À partir de 88 % (prévu) : tout nouveau calcul ou dépôt est refusé. Chiffre non fiable : ce qui écrit 1 Go au plus reste permis, le reste est refusé.

**Au départ dans la file** : le même contrôle, pour le calcul qui part et les dépôts ouverts. S'il est refusé, rien n'échoue ni n'est redébité : il reste `queued`, et la phrase d'attente de la file (`waiting`) le dit ; reprise automatique. Un agrandissement en cours rend la main après son morceau (gardé) s'il reste moins de 10 Go dans la réserve.

**Refus** d'une route qui lance un calcul ou un dépôt : **507** `{detail, pool: true}`, `detail` à afficher tel quel. Aucun débit.

Routes concernées : créations (`POST /api/creations`, refaire, réessayer une image) ; films (créer, accorder, reprendre, assembler, prises en plus) ; voix (ouvrir un dépôt de clip, réessayer, refaire) ; Agrandir (ouvrir un dépôt, ajouter un film, lancer, réessayer, essai, copie de lecture). En pratique, une image et un film écrivent moins de 1 Go : un chiffre non fiable ne les bloque pas.

Une demande qui attend au départ : file `waiting` = « En attente de place sur la réserve disque du serveur. La reprise est automatique. » (la même phrase pour tout compte) ; un calcul d'agrandissement a `state: "queued"`, `phase: "disk"`, `step` et `waiting` = cette phrase. Elle repart seule dès que le chiffre le permet (revu toutes les 30 s).

### `GET /api/disk` (tout compte activé)

```json
{"level": "ok", "reliable": true, "percent": 76.7, "age_s": 340, "message": null}
```

`level` : `ok`, `warn` (80 % et plus, ou chiffre non fiable), `full` (88 % et plus). `percent` et `age_s` valent toujours `null` pour un utilisateur ; les phrases « préviens l'administrateur » deviennent « vérifie le relevé sur l'hôte » pour l'administrateur. `percent` : le plus haut de `data_percent` et `meta_percent`, `null` si non fiable. `age_s` : `null` si le fichier n'a pas pu être lu. `message` : `null` si `ok`, sinon la phrase à afficher en bandeau. L'administrateur reçoit en plus `{"data_percent", "meta_percent", "size_bytes", "pending_bytes"}` (`null` si non fiable, sauf `pending_bytes`). La page le redemande à l'ouverture, avant un lancement et toutes les minutes : pas d'événement.

Terminal : `animeforge disk` affiche le niveau, le pourcentage, l'âge et la phrase ; code de sortie 0 (`ok`), 1 (`warn`), 2 (`full`).

## File d'attente

**Depuis AF-10**, les images entrent dans la [file commune](#file-commune) : ordre modifiable, pause, carte prise = attente, et une panne générale arrête la file sans rien mettre en échec : les demandes restent en attente.

- Les créations sont dans la table `media`, leur ordre dans la [file commune](#file-commune). Une création à la fois ; la graine est fixée dès la demande.
- Après un arrêt du service, une création en cours repasse en attente et donnera la même image.
- Carte trop chaude : la création reste `running` et `live.step` vaut « Pause, carte trop chaude (92 °C) » tant que la carte est à 70 °C ou plus (le seuil de reprise), puis « Pause, la carte refroidit (55 °C) » une fois dessous : la reprise attend 30 s de suite sous ce seuil. Le nombre suit la température, et le début « Pause, » ne change pas. `live.value` et `live.max` reviennent à 0 si le calcul a été coupé : il sera refait avec la même graine. L'annulation reste possible. L'attente peut durer jusqu'à une heure et ne compte pas dans `seconds`. Coupée trois fois de suite, ou sans refroidissement tenu au bout d'une heure, la création échoue avec une phrase qui le dit : panne générale.
- Anima est déchargé après 5 minutes sans demande.

## Suppression automatique (AF-31)

**Livrée désactivée** : tant qu'aucune confirmation n'a été faite, rien n'est supprimé et `delete_at` vaut `null` partout.

### Règles

- **Seules les créations de l'administrateur** sont concernées : celles des autres comptes ne sont ni listées, ni comptées, ni supprimées.
- **Concernés** : les créations du site terminées (`done`) ou en échec (`failed`), avec leur vignette, et les prises des projets du terminal. L'âge se compte depuis `created`. Les imports ne sont jamais supprimés.
- **Gardés** : favoris, « À garder », portraits de personnages, tout un projet monté en film (dès qu'un fichier de film existe), date absente, illisible ou future, fichier refusé. Ce qu'utiliseront les voix s'ajoutera dans `references()` de `cleanup.py`.
- **Prises d'un projet** : elles partent ensemble, quand toutes ont l'âge. Le projet et son storyboard restent.
- **Avertissement** : rien ne part sans avoir été annoncé 7 jours, même une création très ancienne. Après une activation, une reprise ou un changement de durée, rien n'est donc supprimé avant 7 jours ; de même après « Ne plus garder », un favori retiré ou un portrait changé. Reconfirmer la durée en cours garde les dates annoncées. Ces jours ne comptent que pendant que le service tourne (horloge monotone, enregistrée chaque minute). Un élément protégé puis relâché repart pour 7 jours, même protégé une seconde. L'annonce porte sur des fichiers précis : un fichier remplacé repart aussi pour 7 jours.
- **Horloge** : en marche, un écart de plus de 5 minutes entre l'heure et l'horloge monotone suspend tout. Au démarrage, l'heure est comparée au dernier relevé : un recul de plus de 5 minutes, ou plus de 48 heures sans relevé, suspend aussi (rien ne distingue un long arrêt d'un saut). Limite : un saut en avant de moins de 48 heures pendant un arrêt n'est pas vu ; les 7 jours d'avertissement restent entiers.
- **Coupure au milieu** : un effacement commencé ne se finit au redémarrage que si la ligne n'est plus en base. Si elle y est, rien n'est effacé : l'élément repasse par tous les critères et 7 jours d'avertissement. Un effacement commencé se finit même si tu as entre-temps choisi « jamais » : sa ligne n'est déjà plus en base.
- **Calculs** : rien ne part si une création attend ou se calcule, si la file garde un modèle chargé (5 minutes après la dernière image), ou si un rendu du terminal tient la carte.
- **Fichiers** : seuls ceux qu'une ligne de la base désigne, dans `media/` ou le dossier du projet, ouverts sans suivre de lien. Refusés : lien symbolique, plusieurs liens physiques, autre chose qu'un fichier, nom inattendu, fichier introuvable, dossiers `revue-nuit`, `af06-anima`, `af07-anisora`, `af09`, `archives`. Aucun dossier n'est supprimé.
- **Pannes** : base illisible, abîmée ou occupée, ou erreur imprévue : rien n'est supprimé.

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `GET /api/cleanup` | | état (voir plus bas) |
| `GET /api/cleanup/preview?days=30` | `days` : 7, 30 ou 90 | aperçu ; ne change rien |
| `POST /api/cleanup/confirm` | `days`, `token` de l'aperçu | 200, état. 409 `{detail, preview}` si la liste a changé : montrer `preview` et redemander |
| `PUT /api/cleanup` | `days` : 7, 30, 90 ou `null` (jamais) | 200, état. 409 `{detail}` si la durée est raccourcie alors que la suppression est active |
| `POST /api/cleanup/keep` | `keep` (booléen), `ids` (médias), `projects` (projets), 200 au plus chacun | `{items, projects}` : médias et projets changés. Un identifiant inconnu est ignoré |
| `GET /api/cleanup/log?limit=60&after=` | `limit` 200 au plus ; `after` : le `next` précédent (nombre) | `{items, next}`, du plus récent au plus ancien |

**État** : `{days, active, suspended, warning_days, choices, used_bytes, freed_bytes, next_at, error}`.

- `days` : durée choisie, 30 au départ, `null` pour « jamais ». `active` : la suppression a été confirmée.
- `suspended` : `null`, ou la phrase à afficher. Rien n'est supprimé ni prévu tant qu'une nouvelle confirmation n'est pas faite (aperçu, puis `confirm` avec la même durée ou une autre).
- `error` : `null`, ou la phrase du dernier passage qui a échoué ; rien n'a été supprimé.
- `used_bytes` : place des créations, imports et prises connus de la base. `freed_bytes` : place que libérera la liste de l'aperçu pour `days` (0 si `null`). `next_at` : prochaine suppression prévue, ou `null`.

**Aperçu** : `{days, token, delete, kept, later: {count, bytes}, used_bytes, freed_bytes}`.

- `delete` : ce qui partira dans les 7 jours qui viennent ou juste après, si on confirme. `later` : le reste, trop récent, seulement compté.
- `kept` : ce qui est gardé, avec `reason` (phrase courte). Les imports n'y sont pas : ils ne sont jamais supprimés.
- Un élément : `{kind, id, project, title, created, size, delete_at, reason}`. `kind` vaut `media` (création) ou `takes` (toutes les prises d'un projet du terminal ; `id` est celui du projet). `created` peut être `null` (date illisible). `delete_at` vaut `null` et `reason` est une phrase pour `kept` ; l'inverse pour `delete`.
- `token` lie la confirmation à cette liste et à cette durée. L'ordre de la liste est stable.

**Effet des réglages** : une durée plus longue ou « jamais » s'applique tout de suite. Plus courte, ou première activation : aperçu puis `confirm`. Suppression inactive : `PUT` retient seulement le choix. « Jamais » (`days: null`) repasse `active` à `false` : choisir ensuite une durée redemande `confirm`. « Jamais » et désactivé se comportent de même ; seul `days` diffère. Tout changement de durée relance les 7 jours d'avertissement.

**Sur chaque média** : `keep` (booléen, « À garder ») et `delete_at` (secondes Unix, ou `null` : élément protégé, suppression désactivée ou suspendue, import, ou création en attente ou en cours). La date est au plus tôt : elle recule si le service est arrêté. Sur chaque projet : `keep` (garde les prises du terminal).

AF-10 : les prises d'un film non terminé (en file, en attente d'un accord, en échec ou annulé) sont toujours gardées, avec leurs vignettes.

**Journal** : `{seq, at, kind, id, project, title, created, size, days, files, state, reason}`. `state` : `deleted`, `refused` (élément gardé en base, `reason` dit pourquoi), `pending` (effacement commencé, sera fini) ou `error`. `files` : chemins relatifs au dossier des projets, pour lecture seulement.

**Événement `cleanup`** (SSE) : mêmes données que `GET /api/cleanup`, à la connexion puis à chaque changement de réglage, d'état ou après des suppressions. À sa réception, relire la liste des médias : les `delete_at` ont pu changer. Les médias supprimés arrivent aussi par `removed`.

Commande terminal, en lecture seule : `animeforge cleanup preview [--days 7|30|90]`.

## Pas encore dans l'API

Vidéo seule, Timeline, Canvas, Agent, image de référence, voix et musique d'un film.
