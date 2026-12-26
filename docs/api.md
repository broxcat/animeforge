# API de l'interface web

Propriétaire : backend. Ce document décrit ce que le code fait (`src/animeforge/api.py`, `studio.py`, `auth.py`). Il change avant le code, et designer et moteurs sont prévenus.

## Règles communes

- Tout est sous `/api`, en JSON, sauf les fichiers et `POST /api/imports` (contenu brut du fichier).
- Session : cookie `animeforge`, HttpOnly, SameSite=Strict, 30 jours. Toute route la demande, sauf `POST /api/session`.
- Une erreur rend `{"detail": "phrase à afficher"}`. Exception : un corps mal formé rend 422 avec une liste dans `detail` ; l'interface affiche alors une phrase générale.
- Le navigateur n'envoie que des identifiants (`^[0-9a-z-]{1,40}$`), jamais de chemin.
- Les dates sont en secondes Unix, sauf dans les prises d'un rendu (texte de SQLite).

Disque des projets plein (`ENOSPC`, quota, ou « database or disk is full » de SQLite) : toute route qui écrit rend **507** avec `{"detail": "Le disque des projets est plein. Supprime des créations, puis réessaie."}`. Rien n'est gardé à moitié : ni fichier partiel, ni média sans fichier. `POST /api/media/delete` reste possible : si la base ne peut plus écrire, les fichiers demandés sont effacés d'abord pour lui rendre la place. Seule exception, `POST /api/session` : sans session on ne peut rien supprimer, la phrase est « Le disque des projets est plein. Libère de la place dans /srv/projects depuis le container, puis réessaie. » Les autres pannes internes rendent 500 et leur message général.

Contrôles faits avant toute route :

| Code | Cause |
|---|---|
| 403 | adresse hors du réseau local, `Origin` absent (hors GET et HEAD) ou différent |
| 421 | `Host` inconnu |
| 411, 413 | taille inconnue, ou trop grande : 64 Ko, 20 Mo pour un import |
| 401 | pas de session valable |

## Objets

**Média** : `id`, `project`, `origin` (`creation`, `import`), `kind` (`image`), `status` (`queued`, `running`, `done`, `failed`), `batch` (images demandées ensemble), `title`, `prompt`, `model`, `ratio`, `resolution`, `width`, `height`, `seed`, `ext`, `favorite`, `error`, `seconds`, `created`, `finished`. En cours de calcul, il a aussi `live` : `step`, `value`, `max`, `elapsed`.

**Projet** : `id`, `name`, `default`, `count` (médias), `cover` (identifiant du dernier média terminé), `updated`, `shots` (plans du storyboard).

**Personnage** : `id`, `name`, `description`, `portrait` (identifiant d'un média ou `null`), et `created` sauf dans la réponse à une modification. Dans un texte, il est cité par `@[Nom](perso:identifiant)` ; le serveur le remplace par sa description, mot pour mot.

**Carte graphique** : `used` et `total` en Go (`null` si elle ne répond pas), `loaded` (modèle chargé), `working` (création en cours), `external` (rendu lancé dans le terminal), `short` (un autre programme occupe la carte).

## Routes

| Méthode et adresse | Demande | Réponse |
|---|---|---|
| `POST /api/session` | `password` | `ok` et le cookie ; 401 si faux ; 429 après 5 échecs en 15 minutes |
| `GET /api/session` | | `ok` |
| `DELETE /api/session` | | ferme la session |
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
| `GET /api/media/archive?ids=a,b` | 200 au plus | fichier ZIP des médias terminés |
| `GET /api/media/{id}/file` | `download=1` pour télécharger | image d'origine |
| `GET /api/media/{id}/thumb` | | vignette WebP, 640 px de large au plus |
| `GET /api/characters` | | liste par nom |
| `POST /api/characters` | `name`, `description` (1 à 1000 caractères), `portrait` | 201, personnage |
| `PUT /api/characters/{id}` | les mêmes | personnage |
| `DELETE /api/characters/{id}` | | `ok` |

**Liste des médias**, paramètres facultatifs : `project`, `origin`, `favorite`, `status` (`active`, `done`, `failed`), `ratio`, `q` (tous les mots, dans le texte ou le titre), `sort` (`new`, `old`), `limit` (60 par défaut, 200 au plus), `after`. Pour la page suivante, `after` reçoit le `next` de la réponse précédente ; `next` vaut `null` à la fin.

Un élément absent rend 404. Toute autre adresse sous `/api` rend 404.

## Événements (`GET /api/events`, SSE)

| Nom | Données | Quand |
|---|---|---|
| `hello` | `{}` | à la connexion |
| `gpu` | carte graphique | à la connexion, puis à chaque changement (relevé toutes les 1,5 s) |
| `media` | `items` | média ajouté ou modifié, et chaque pas de calcul |
| `removed` | `ids` | médias supprimés ou annulés |
| `projects`, `characters` | `{}` | liste à relire |

Un commentaire part après 10 s de silence. Le flux se ferme si la session ne vaut plus rien, ou si la page ne lit plus. Après une reconnexion, la page relit tout : les événements manqués ne sont pas renvoyés.

## File d'attente

- La file est la table `media`. Une création à la fois, dans l'ordre des demandes. La graine est fixée dès la demande.
- Après un arrêt du service, une création en cours repasse en attente et donnera la même image.
- Une panne générale (carte prise, ComfyUI arrêté, disque plein) met aussi en échec les demandes en attente. « Réessayer » les relance avec la même graine.
- Anima est déchargé après 5 minutes sans demande. Tant qu'il est chargé, un rendu lancé dans le terminal est refusé.

## Pas encore dans l'API

Vidéo, Timeline, Canvas, Agent, image de référence, lancement d'un film. Les rendus du terminal sont seulement lisibles, par `GET /api/projects/{id}`.
