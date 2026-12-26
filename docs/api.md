# API de l'interface web

Propriétaire : backend. Ce document décrit ce que le code fait (`src/animeforge/api.py`, `studio.py`, `auth.py`). Il change avant le code, et designer, qualite et moteurs sont prévenus.

## Règles communes

- Tout est sous `/api`, en JSON, sauf les fichiers et `POST /api/imports` (contenu brut du fichier).
- HTTPS seulement, port 8443. Le port 8080 ne fait que rediriger (308) les GET et HEAD ; aucune route de l'API n'y répond.
- Session : cookie `__Host-animeforge`, Secure, HttpOnly, SameSite=Strict, Path=/. Toute route la demande, sauf `POST /api/session`. L'ancien cookie `animeforge` n'est plus accepté. Voir « Connexion et compte ».
- Une erreur rend `{"detail": "phrase à afficher"}`. Exception : un corps mal formé rend 422 avec une liste dans `detail` ; l'interface affiche alors une phrase générale.
- Le navigateur n'envoie que des identifiants (`^[0-9a-z-]{1,40}$`), jamais de chemin.
- Les dates sont en secondes Unix, sauf dans les prises d'un rendu (texte de SQLite).

Disque des projets plein (`ENOSPC`, quota, ou « database or disk is full » de SQLite) : toute route qui écrit rend **507** avec `{"detail": "Le disque des projets est plein. Supprime des créations, puis réessaie."}`. Rien n'est gardé à moitié : ni fichier partiel, ni média sans fichier. `POST /api/media/delete` reste possible : si la base ne peut plus écrire, les fichiers demandés sont effacés d'abord pour lui rendre la place. Exception : le compte et les sessions sont sur le disque du container, pas dans les projets ; `/api/session` et `/api/account…` rendent alors « Le disque du container est plein. Libère de la place, puis réessaie. » Les autres pannes internes rendent 500 et leur message général.

Contrôles faits avant toute route :

| Code | Cause |
|---|---|
| 403 | adresse hors du réseau local, `Origin` absent (hors GET et HEAD) ou différent de `https://<Host>` |
| 421 | `Host` autre que `192.168.0.128` ou `animeforge.local` avec le port HTTPS |
| 411, 413 | taille inconnue, ou trop grande : 64 Ko, 20 Mo pour un import |
| 401 | pas de session valable |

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
- **429** : en-tête `Retry-After` et champ `retry_after`, en secondes. Essais comptés par adresse et par compte : après 5 échecs d'une adresse (10 pour un compte), attente de 30 s, puis 60, 120, 240, 480, 900 au plus. Une adresse d'où une connexion a réussi (90 jours au plus) n'attend pas pour le compte, seulement pour elle-même. Une réussite remet à zéro, comme 24 h sans essai. Le compte à rebours vit au redémarrage.
- `remember` vrai : 30 jours, cookie avec `Max-Age`. Sinon 12 h côté serveur et cookie de session (sans `Max-Age`). Seul `true` compte comme vrai.
- Identifiant : sans tenir compte de la casse ni des espaces autour.
- Mot de passe neuf : 12 caractères au moins, 1024 au plus, pas parmi les plus courants, sans l'identifiant.
- `password_changed`, `expires`, `created`, `last_seen` : secondes Unix.
- Une session de `sessions` : `{id, device, address, created, last_seen, expires, current}`. `id` est tiré au hasard, ni jeton ni empreinte. `device` est une phrase comme « Chrome sur Windows » ou « Appareil inconnu ». `last_seen` change une fois par minute au plus. La liste est triée : la session courante, puis les plus récentes.
- `certificate` : `{expires, error}`. `expires` vaut `null` s'il n'y a pas de certificat à lire ; `error` est une phrase à afficher ou `null`.
- Une session fermée (ou expirée) coupe son flux SSE en 3 s au plus.

## Objets

**Média** : `id`, `project`, `origin` (`creation`, `import`), `kind` (`image`), `status` (`queued`, `running`, `done`, `failed`), `batch` (images demandées ensemble), `title`, `prompt`, `model`, `ratio`, `resolution`, `width`, `height`, `seed`, `ext`, `favorite`, `error`, `seconds`, `created`, `finished`. En cours de calcul, il a aussi `live` : `step`, `value`, `max`, `elapsed`.

**Projet** : `id`, `name`, `default`, `count` (médias), `cover` (identifiant du dernier média terminé), `updated`, `shots` (plans du storyboard).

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
| `DELETE /api/projects/{id}` | | efface le projet et ses fichiers ; 409 pour le projet par défaut, ou si un rendu ou une création y est en cours |
| `GET /api/media` | voir plus bas | `items`, `next` |
| `POST /api/creations` | `project`, `prompt` (4000 caractères au plus), `model`, `resolution`, `ratio`, `count` (1 à 4), `seed` ou `null` | 201, `items` en attente ; graines `seed`, `seed + 1`, etc. |
| `POST /api/imports?project=&name=` | contenu du fichier : PNG, JPEG ou WebP, 20 Mo et 50 mégapixels au plus | 201, média ; 415 si ce n'est pas une image lisible |
| `GET /api/media/{id}` | | média et `full_prompt` (texte envoyé au modèle) |
| `PATCH /api/media/{id}` | `favorite` | média |
| `POST /api/media/{id}/redo` | `same_seed` | 201, `items` ; 422 pour un import |
| `POST /api/media/{id}/retry` | | média remis en attente ; 409 s'il n'est pas en échec |
| `POST /api/media/{id}/cancel` | | `ok` ; 409 s'il est terminé |
| `POST /api/media/move` | `ids` (1 à 200), `project` | `items` |
| `POST /api/media/delete` | `ids` | `ok` ; 409 si l'un est en cours |
| `POST /api/media/downloads` | `ids` (1 à 200) | 201, `{url}` à télécharger ; 404 s'il n'y a aucun média terminé |
| `GET /api/media/archive/{jeton}` | | ZIP préparé, en pièce jointe, effacé après l'envoi ; 404 ensuite |
| `GET /api/media/{id}/file` | `download=1` pour télécharger | image d'origine |
| `GET /api/media/{id}/thumb` | | vignette WebP, 640 px de large au plus |
| `GET /api/characters` | | liste par nom |
| `POST /api/characters` | `name`, `description` (1 à 1000 caractères), `portrait` | 201, personnage |
| `PUT /api/characters/{id}` | les mêmes | personnage |
| `DELETE /api/characters/{id}` | | `ok` |

**Téléchargement** : la page prépare, puis suit `url`. Un seul média : `url` est l'adresse de son fichier avec `download=1`. Plusieurs : le ZIP est fabriqué à la préparation (les erreurs arrivent là, en JSON), puis désigné par un jeton tiré au hasard. Un ZIP jamais demandé est effacé au démarrage du service, et à une préparation suivante passé 10 minutes.

**Liste des médias**, paramètres facultatifs : `project`, `origin`, `favorite`, `status` (`active`, `done`, `failed`), `ratio`, `q` (tous les mots, dans le texte ou le titre), `sort` (`new`, `old`), `limit` (60 par défaut, 200 au plus), `after`. Pour la page suivante, `after` reçoit le `next` de la réponse précédente ; `next` vaut `null` à la fin.

Un élément absent rend 404. Toute autre adresse sous `/api` rend 404.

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

Pages de l'interface servies sans session : `/`, `/connexion`, `/generer`, `/canvas`, `/ressources`, `/compte`.

## File d'attente

- La file est la table `media`. Une création à la fois, dans l'ordre des demandes. La graine est fixée dès la demande.
- Après un arrêt du service, une création en cours repasse en attente et donnera la même image.
- Carte trop chaude : la création reste `running` et `live.step` vaut « Pause, carte trop chaude (92 °C) » tant que la carte est à 70 °C ou plus (le seuil de reprise), puis « Pause, la carte refroidit (55 °C) » une fois dessous : la reprise attend 30 s de suite sous ce seuil. Le nombre suit la température, et le début « Pause, » ne change pas. `live.value` et `live.max` reviennent à 0 si le calcul a été coupé : il sera refait avec la même graine. L'annulation reste possible. L'attente peut durer jusqu'à une heure et ne compte pas dans `seconds`. Coupée trois fois de suite, ou sans refroidissement tenu au bout d'une heure, la création échoue avec une phrase qui le dit : panne générale.
- Une panne générale (carte prise, ComfyUI arrêté, disque plein, surchauffe) met aussi en échec les demandes en attente. « Réessayer » les relance avec la même graine.
- Anima est déchargé après 5 minutes sans demande. Tant qu'il est chargé, un rendu lancé dans le terminal est refusé.

## Pas encore dans l'API

Vidéo, Timeline, Canvas, Agent, image de référence, lancement d'un film. Les rendus du terminal sont seulement lisibles, par `GET /api/projects/{id}`.
