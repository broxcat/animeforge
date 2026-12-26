# API de l'interface web

Propriétaire : backend. Ce document décrit ce que le code fait (`src/animeforge/api.py`, `studio.py`, `auth.py`). Il change avant le code, et designer, qualite et moteurs sont prévenus. Le compte, le HTTPS et les essais répétés sont décrits dans [securite.md](securite.md) ; les messages et leurs solutions dans [depannage.md](depannage.md).

## Règles communes

- Tout est sous `/api`, en JSON, sauf les fichiers et `POST /api/imports` (contenu brut du fichier).
- HTTPS seulement, port 8443. Le port 8080 ne fait que rediriger (308) les GET et HEAD ; aucune route de l'API n'y répond.
- Session : cookie `__Host-animeforge`, Secure, HttpOnly, SameSite=Strict, Path=/. Toute route la demande, sauf `POST /api/session`. Voir « Connexion et compte ».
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
| 411, 413 | hors GET et HEAD : taille inconnue (`Transfer-Encoding`), ou trop grande : 64 Ko, 20 Mo pour un import |
| 401 | pas de session valable, sur toute adresse sous `/api` sauf `POST /api/session` |

Dans cet ordre, les contrôles passent avant le 404 : une adresse inconnue sous `/api` rend 401 sans session. Les réponses de l'API portent `Cache-Control: no-store` (les fichiers : `private, no-cache`), et toutes les réponses une politique de sécurité (`Content-Security-Policy`).

## Connexion et compte

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `POST /api/session` | `username`, `password`, `remember` (booléen) | 200 `{ok, username}` et cookie ; 401 `{detail}` ; 429 `{detail, retry_after}` |
| `GET /api/session` | | `{ok, username, expires, remember}` ; 401 sinon |
| `DELETE /api/session` | | `{ok}` ; ferme la session et efface le cookie |
| `GET /api/account` | | `{username, password_changed, sessions, certificate}` |
| `POST /api/account/password` | `current`, `new` | 200 `{ok}` et nouveau cookie, toutes les autres sessions fermées ; 403 `{detail}` si l'ancien est faux ; 422 `{detail}` (une phrase) si le nouveau est refusé ; 429 comme la connexion |
| `DELETE /api/account/sessions/{id}` | | `{ok}` ; 404 si inconnue ou d'un autre compte. Fermer la sienne efface aussi le cookie |
| `POST /api/account/sessions/close-others` | | `{closed}` (nombre) |

- **401** : « Identifiant ou mot de passe incorrect. » dans tous les cas, y compris un corps mal formé. La saisie n'est jamais renvoyée. Un 401 ailleurs que sur `POST /api/session` veut toujours dire « session perdue » : un mauvais mot de passe actuel rend **403**.
- **429** : en-tête `Retry-After` et champ `retry_after`, en secondes. Les seuils sont dans [securite.md](securite.md). Un serveur trop occupé à vérifier des mots de passe répond aussi 429.
- `remember` vrai : 30 jours, cookie avec `Max-Age`. Sinon 12 h côté serveur et cookie de session (sans `Max-Age`). Seul `true` compte comme vrai.
- Identifiant : sans tenir compte de la casse ni des espaces autour. Les règles du mot de passe sont dans [securite.md](securite.md).
- `password_changed`, `expires`, `created`, `last_seen` : secondes Unix.
- Une session de `sessions` : `{id, device, address, created, last_seen, expires, current}`. `id` est tiré au hasard, ni jeton ni empreinte. `device` est une phrase comme « Chrome sur Windows » ou « Appareil inconnu ». `last_seen` change une fois par minute au plus. La liste est triée : la session courante, puis les plus récentes.
- `certificate` : `{expires, error}`. `expires` vaut `null` s'il n'y a pas de certificat à lire ; `error` est une phrase à afficher ou `null`.
- Une session fermée (ou expirée) coupe son flux SSE en 3 s au plus.

## Objets

**Modèle** (dans `GET /api/studio`) : `id`, `name`, `kind`, `available` ; pour un modèle disponible, aussi `references`, `languages`, `seconds` (par résolution) et `load_seconds`. `sizes` donne `[largeur, hauteur]` par résolution (`480p`, `720p`) et par format.

**Échec** (`failures`) : `project`, `shot`, `step`, `error`. **Prise** (`takes`) : `id`, `project`, `step`, `shot`, `part`, `number`, `path`, `prompt`, `seed`, `model`, `seconds`, `score`, `cause`, `source`, `active`, `created`. `path` est relatif au dossier du projet et n'est jamais renvoyé au serveur.

**Média** : `id`, `project`, `origin` (`creation`, `import`), `kind` (`image`), `status` (`queued`, `running`, `done`, `failed`), `batch` (images demandées ensemble), `title`, `prompt`, `model`, `ratio`, `resolution`, `width`, `height`, `seed`, `ext`, `favorite`, `keep`, `delete_at`, `error`, `seconds`, `created`, `finished`. En cours de calcul, il a aussi `live` : `step`, `value`, `max`, `elapsed`.

**Projet** : `id`, `name`, `default`, `count` (médias), `cover` (identifiant du dernier média terminé), `updated`, `shots` (plans du storyboard), `keep`.

**Personnage** : `id`, `name`, `description`, `portrait` (identifiant d'un média ou `null`), et `created` sauf dans la réponse à une modification. Dans un texte, il est cité par `@[Nom](perso:identifiant)` ; le serveur le remplace par sa description, mot pour mot.

**Carte graphique** : `used` et `total` en Go (`null` si elle ne répond pas), `loaded` (modèle chargé), `working` (création en cours), `external` (rendu lancé dans le terminal), `short` (un autre programme occupe la carte).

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

Pages de l'interface servies sans session : `/`, `/connexion`, `/generer`, `/canvas`, `/ressources`, `/compte`, ainsi que leurs fichiers (scripts, styles, polices). Interface non compilée : 503.

## File d'attente

- La file est la table `media`. Une création à la fois, dans l'ordre des demandes. La graine est fixée dès la demande.
- Après un arrêt du service, une création en cours repasse en attente et donnera la même image.
- Carte trop chaude : la création reste `running` et `live.step` vaut « Pause, carte trop chaude (92 °C) » tant que la carte est à 70 °C ou plus (le seuil de reprise), puis « Pause, la carte refroidit (55 °C) » une fois dessous : la reprise attend 30 s de suite sous ce seuil. Le nombre suit la température, et le début « Pause, » ne change pas. `live.value` et `live.max` reviennent à 0 si le calcul a été coupé : il sera refait avec la même graine. L'annulation reste possible. L'attente peut durer jusqu'à une heure et ne compte pas dans `seconds`. Coupée trois fois de suite, ou sans refroidissement tenu au bout d'une heure, la création échoue avec une phrase qui le dit : panne générale.
- Une panne générale (carte prise, ComfyUI arrêté, disque plein, surchauffe) met aussi en échec les demandes en attente. « Réessayer » les relance avec la même graine.
- Anima est déchargé après 5 minutes sans demande. Tant qu'il est chargé, un rendu lancé dans le terminal est refusé.

## Suppression automatique (AF-31)

**Livrée désactivée** : tant qu'aucune confirmation n'a été faite, rien n'est supprimé et `delete_at` vaut `null` partout.

### Règles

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

**Journal** : `{seq, at, kind, id, project, title, created, size, days, files, state, reason}`. `state` : `deleted`, `refused` (élément gardé en base, `reason` dit pourquoi), `pending` (effacement commencé, sera fini) ou `error`. `files` : chemins relatifs au dossier des projets, pour lecture seulement.

**Événement `cleanup`** (SSE) : mêmes données que `GET /api/cleanup`, à la connexion puis à chaque changement de réglage, d'état ou après des suppressions. À sa réception, relire la liste des médias : les `delete_at` ont pu changer. Les médias supprimés arrivent aussi par `removed`.

Commande terminal, en lecture seule : `animeforge cleanup preview [--days 7|30|90]`.

## Pas encore dans l'API

Vidéo, Timeline, Canvas, Agent, image de référence, lancement d'un film. Les rendus du terminal sont seulement lisibles, par `GET /api/projects/{id}`.
