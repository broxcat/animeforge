# Architecture d'AnimeForge

État au 26/12/2026. Deux chemins existent :

- **L'interface web** crée de vraies images avec Anima.
- **La chaîne du film** (AF-10) va d'une idée à une scène muette avec Qwen4, Anima et AniSora, depuis le site ou le terminal. La chaîne complète, avec voix, contrôle, agrandissement et musique, n'existe qu'en simulé (`demo`).

Le moteur voix (AF-42) est un composant isolé, `moteur-voix/`, avec ses propres environnements : il sépare et trie les voix de scènes existantes, par la file commune, depuis le terminal ou la page Voix (AF-43). Il ne joue encore aucune réplique d'un film.

Le modèle de synthèse vocale et ceux de finition sont téléchargés, mais pas branchés. Celui de retouche (Qwen-Image-Edit-2511) est téléchargé et essayé (AF-15), mais pas encore branché dans l'application. Celui de bruitages (MMAudio) est choisi, mais pas téléchargé. Versions, réglages et licences : [moteurs.md](moteurs.md).

## But

Transformer une idée en courte scène d'anime, entièrement en local, pour un usage privé. Internet sert à installer et à télécharger, jamais au rendu.

## Schéma

Trait plein : en service. Pointillé : prévu, pas encore branché.

```mermaid
flowchart TD
    N[Navigateur] -->|HTTPS 8443| W[animeforge-web<br/>FastAPI et React]
    T[Terminal] --> C[animeforge<br/>ligne de commande]
    W --> F[File commune<br/>studio.py, filmqueue.py]
    C --> F
    F --> R[Calculs d'un film<br/>filmrun.py]
    F --> G{{gpu.py<br/>un seul gros modèle à la fois}}
    R --> G
    C --> P[Chaîne simulée, demo<br/>pipeline.py]
    G -->|images| U[ComfyUI<br/>127.0.0.1:8188]
    G -->|storyboard| L[llama-server<br/>127.0.0.1:8190]
    U --> A[Anima]
    U --> V[AniSora]
    L --> Q[Qwen4]
    P --> S[Moteurs simulés<br/>voix, images, vidéo, musique]
    P --> M[FFmpeg<br/>montage]
    R --> M
    H[thermal.py<br/>protection thermique] -->|pause ou coupe| U
    H -->|pause ou coupe| L
    W --> D[(SQLite et fichiers<br/>/srv/projects)]
    C --> D
    W --> K[(Comptes et certificats<br/>~/.config/animeforge)]
```

## Machine (vérifiée le 25/12/2026)

- Container LXC non privilégié, Ubuntu 24.04, 24 threads, 52 Go de RAM, 8 Go de swap.
- GPU gfx1100, 24 Go de VRAM. `/dev/kfd` et `/dev/dri/renderD128` s'ouvrent en lecture et écriture ; ils appartiennent au groupe `render` (GID 993).
- Place libre le 26/12/2026, tous les modèles téléchargés : 99 Go sur `/srv/models`, 56 Go sur `/srv/projects`, 98 Go sur la racine.

## Film muet (AF-10)

Un film est un projet. Quatre étapes : storyboard, images clés, vidéos, film.

- **Deux arrêts** : après le storyboard, puis après les images clés. Rien ne continue sans accord. « Sans arrêt » les saute et prend la première image réussie de chaque plan, sans juger sa qualité : le contrôle automatique viendra avec AF-12.
- **File commune** (`filmqueue.py`) : films et images de la page Générer, un seul ordre, une pause, un calcul à la fois. La demande commencée finit son étape avant qu'une autre prenne son tour : tous les plans d'une étape passent avant de changer de modèle. Le service du site calcule ; le terminal ajoute ses demandes, et ne calcule lui-même que si le service est arrêté.
- **Prises** (`films.py`) : texte, graine, modèle, réglages lus dans le workflow envoyé, temps de calcul et durée du clip. Une prise est écartée, jamais effacée.
- **Corrections** : le code compare les textes envoyés aux modèles avant et après, et n'écarte que les prises qui en dépendent, après les avoir annoncées. Chaque modification porte le numéro de version du storyboard : deux onglets ne s'écrasent pas.
- **Durée d'un plan** : la plus longue entre celle voulue et celle estimée des répliques, 5 s au plus. Les répliques sont gardées pour AF-11.
- **Reprise** : une demande est effacée dans la même transaction que l'enregistrement de sa prise. Un calcul coupé garde sa graine et redonne le même fichier ; un essai après échec en change.
- **Pannes** : un plan en échec n'arrête pas les autres. Une panne générale arrête la file sans rien mettre en échec. Si un programme extérieur occupe la carte, la file attend et réessaie toutes les 30 s.
- **Montage** : FFmpeg colle les vidéos choisies, en 832x480 à 16 images/s, sans son.

## Chaîne complète (simulée)

C'est ce que suit `demo`, et ce que rejoindra le film muet avec AF-11, AF-12 et AF-13.


1. **Storyboard** : le LLM écrit un JSON contraint par un schéma.
2. **Voix** : une réplique par fichier. Leur durée fixe celle des plans.
3. **Images clés** : une image de départ par plan, puis contrôle par le LLM avant toute vidéo.
4. **Vidéo** : chaque image clé acceptée est animée.
5. **Contrôle des vidéos** : le LLM note chaque plan, comparé à son image clé.
6. **Agrandissement** : passage en 1080p, puis interpolation si besoin.
7. **Musique** : une piste pour la scène. Les bruitages s'ajouteront ici (AF-19).
8. **Montage** : FFmpeg assemble images et son.

Une étape traite tous les plans avant la suivante. Seule exception : les plans refusés au contrôle repassent ensemble, avec une autre graine.

## Contrôle qualité

- **Images clés** : une image refusée est refaite, 3 prises au plus. Aucune vidéo ne démarre avant la fin de ce contrôle.
- **Vidéos** : un refus donne sa cause. `motion` (défaut de mouvement) : la vidéo est refaite depuis la même image. `image` (défaut du personnage déjà visible sur l'image clé) : l'image est refaite et contrôlée, puis la vidéo. Un refus sans cause est une erreur du moteur.
- La limite est de 3 images et 3 vidéos par plan, toutes causes confondues. Si aucune ne passe, la meilleure note est gardée et le rendu le signale. Une image mise en cause par une vidéo n'est reprise qu'en dernier recours.

## Échecs

- **Échec isolé** : si un moteur échoue sur un plan, il est rechargé et le plan retenté une fois. Au second échec, le plan est marqué en échec et sauté ; les autres continuent. À la fin, la liste est affichée et le film n'est pas monté. `resume` ne retente que les plans en échec.
- **Panne générale** : GPU perdu (le moteur lève `GpuLost`), disque plein, base illisible, moteur qui ne se charge ou ne se décharge plus. Tout s'arrête et aucun plan n'est accusé ; `resume` reprend au même point.

## Moteurs

| Rôle | Modèle prévu | Exécution prévue |
|---|---|---|
| Storyboard, contrôle qualité | Qwen4-35B-A3B IQ4_XS | llama.cpp (Vulkan) |
| Images clés | Anima | ComfyUI |
| Retouche | Qwen-Image-Edit-2511 | ComfyUI |
| Vidéo | AniSora V3.2, 8 étapes, 832x480 | ComfyUI |
| Voix | Qwen3-TTS | à choisir, AF-11 |
| Musique, bruitages | ACE-Step 1.5, MMAudio | à choisir, AF-13 et AF-19 |
| Finition | SeedVR2, RIFE | à choisir, AF-13 |

Dépôts, révisions, tailles et SHA-256 des modèles téléchargés sont figés dans `scripts/models.json` ; les licences sont dans [moteurs.md](moteurs.md). Un choix qui se révèle mauvais est remplacé sur la base d'une mesure notée dans `docs/mesures.md`.

Chaque rôle a une interface Python (charger, produire, décharger) et deux versions : la vraie et une version simulée. La version simulée produit de vrais fichiers (PNG, WAV, MP4) sans GPU. Les tests et le film factice utilisent donc le même orchestrateur que le vrai rendu.

## Modèles (AF-05)

- `scripts/models.json` est la liste approuvée : 41 fichiers, 132,7 Go. `scripts/download-models.py` ne télécharge rien d'autre.
- Un fichier garde le nom `.part` jusqu'à ce que son SHA-256 soit vérifié : aucun moteur ne peut le charger avant. S'il est faux, il est supprimé et repris une fois, puis signalé en échec.
- Le téléchargement tourne dans un service systemd temporaire, sous `forge` : il survit à la session, mais pas à un redémarrage du container. `start` le reprend au même octet.
- Il s'arrête si la suite du fichier en cours laissait moins de 30 Go libres sur `/srv/models`.
- Fichiers de ComfyUI dans `comfyui/models`, Qwen4 dans `llm/qwen4-35b-a3b`, Qwen3-TTS dans `tts`. Journal : `/srv/models/download.log`.
- llama.cpp b13708 contient la prise en charge de Qwen4 (PR #33626, fusionnée le 03/12/2026).

## ComfyUI (AF-03)

- Version v0.50.0 (commit 908b255d), PyTorch 2.14.1 pour ROCm 7.2, Python 3.12. Les versions de toutes les dépendances sont figées dans `scripts/comfyui-constraints.txt`.
- Code et venv dans `/home/forge/ComfyUI`, séparés d'AnimeForge. Modèles, entrées et sorties dans `/srv/models/comfyui`. Aucune extension.
- Service systemd `comfyui`, sous `forge`, sur 127.0.0.1:8188, démarré avec le container. Journal : `journalctl -u comfyui`.
- Tout est posé par `scripts/install-comfyui.sh`, que l'on peut relancer : le service ne redémarre que si quelque chose a changé.
- `--offline`, d'après le code de la v0.50.0 : ajoute un en-tête qui interdit au navigateur de joindre un autre site, ne charge pas les nœuds partenaires (payants, distants) et refuse l'envoi vers le cloud de Comfy. L'option ne coupe pas le réseau du serveur Python lui-même : la preuve hors ligne reste à faire avec Internet coupé (AF-14).
- Juste après son démarrage, ComfyUI occupe 101 Mo de VRAM. Après un calcul, environ 0,7 Go restent occupés.

## Images clés (AF-06)

- `comfy.py` parle à l'API de ComfyUI : contrôle du workflow, exécution, récupération du fichier, déchargement. `engines/anima.py` est le moteur ; son workflow est `workflows/anima.json`.
- Avant tout chargement, chaque nœud, entrée et fichier de modèle est comparé à `/object_info`. Une différence est refusée avec sa liste.
- Pour un film : images en 1248x720, au même format que la vidéo (832x480), qui les réduira. L'interface propose 480p, 720p et 1080p, dans 8 formats. En 1080p, le moteur calcule au multiple de 16 supérieur, puis recadre au centre (AF-32).
- Un préfixe de style est ajouté à chaque prompt. Avec CFG 1, un prompt négatif n'a aucun effet.
- Mesures : `docs/mesures.md`, à refaire avec `scripts/check-anima.py`.
- Anima ne prend que du texte, et suit mal le français : les prompts sont à écrire en anglais.

## Vidéo (AF-07)

- `engines/anisora.py` et `workflows/anisora.json`, avec les nœuds natifs de ComfyUI. Réglages du code officiel (`bilibili/Index-anisora`, dossier `anisoraV3.2`, commit 119e823a) : 8 étapes, CFG 1, shift 5, 16 images/s, 3 étapes pour le modèle HIGH puis 5 pour le modèle LOW (`boundary = 0.900`).
- Échantillonneur `uni_pc_bh2`, le plus proche du `unipc` officiel. Différence connue : ComfyUI repart sans historique au changement de modèle, le code officiel le garde.
- Quatre phases, chacune suivie d'un déchargement : texte et image, HIGH, LOW, décodage. ComfyUI garde les résultats intermédiaires. La VRAM libre est contrôlée avant chaque phase.
- La fin de prompt demandée par le README est ajoutée par le code ; `motion` règle l'ampleur du mouvement : le code accepte 2 à 4, la valeur retenue est 3.
- Descriptions longues, avec un canevas fixe assemblé par `describe` : décor, personnages, mouvements dans l'ordre, caméra, ce qui ne doit pas changer (choix de Lucas, 26/12/2026).
- Les images rendues sont assemblées par FFmpeg (H.264, CRF 12, BT.709).
- Mesures et défauts : `docs/mesures.md`, à refaire avec `scripts/check-anisora.py`.

## llama.cpp (AF-04)

- Version b13708 (commit 237d0448), compilée avec Vulkan (pilote RADV de Mesa) par `scripts/install-llamacpp.sh`, que l'on peut relancer. Code et binaire dans `/home/forge/llama.cpp`.
- Aucun service : `llama.py` démarre `llama-server` sur 127.0.0.1:8190, attend `/health`, puis l'arrête, même en cas d'erreur. Si AnimeForge est tué, le noyau tue `llama-server` aussi (`setpriv --pdeathsig`). Un port déjà pris est refusé, et son occupant laissé en paix.
- `--n-gpu-layers all --fit off` : par défaut, llama.cpp placerait des couches en RAM sans le dire.
- Mesures : `docs/mesures.md`, à refaire avec `scripts/check-llama.py`.

## Gestion de la VRAM

- `gpu.py` décide seul quel moteur est en place ; AniSora change ensuite lui-même de modèle entre ses phases. Il décharge le moteur en place avant d'en charger un autre ; si le déchargement échoue, rien d'autre n'est chargé.
- Le processus qui calcule garde un verrou de fichier (`flock`). Il vaut pour toute la machine : un second film attend son tour dans la file. Le noyau libère le verrou si le processus est tué.
- `vram.usage()` sépare nos moteurs (ComfyUI et llama-server, reconnus à leur processus) d'un programme extérieur. `gpu.py` mesure la VRAM à chaque passage d'un moteur au suivant, et refuse le chargement si l'un des nôtres garde plus de 1,5 Go.
- `vram.py` lit les compteurs du pilote, qui couvrent toute la carte, autres containers compris. `require_vram` refuse un modèle avant son chargement et donne la VRAM libre et la VRAM nécessaire.
- Si un autre programme prend la carte ensuite, amdgpu ne signale rien : il repousse le modèle en RAM, et tout ralentit. `check_spill` le détecte après le chargement et avant chaque requête.
- Dans les deux cas, le rendu s'arrête comme pour une panne générale, et `resume` le reprend. AnimeForge n'arrête jamais un processus qu'il n'a pas lancé.
- `llama-server` est lancé à la demande, puis arrêté. ComfyUI reste actif, mais ses modèles doivent être déchargés avant de passer la main.
- Les deux modèles de la vidéo sont chargés l'un après l'autre, avec un déchargement vérifié entre les deux (AF-07).
- La RAM compte aussi : le cache des fichiers entre dans la limite de 52 Go du container. Quand il la remplit (relecture des SHA-256, gros GGUF), un chargement prend des minutes au lieu de secondes, et ComfyUI ne répond plus. `drop_file_cache` retire ce cache avant chaque chargement d'AniSora ; aussi avant celui de Qwen4, qui y gagne une quinzaine de secondes. Pas pour Anima, qui y perdrait.
- Le service de ComfyUI fixe deux seuils de malloc pour rendre la RAM après un déchargement complet. Sans eux, elle s'accumule et le pilote finit par suspendre les calculs. Anima se charge 3 s moins vite.
- **Protection thermique** (`thermal.py`, seuils de Lucas) : pendant tout calcul, un fil lit le point chaud 10 fois par seconde. À 109 °C sur 3 relevés de suite, il tue le processus qui calcule, ComfyUI ou llama-server ; après 30 s à 106 °C, il fait attendre le calcul suivant. Reprise après 30 s de suite sous 70 °C (choix de Lucas, 26/12/2026) : le point chaud retombe en une seconde alors que le radiateur est encore chaud. Un relevé à 70 °C ou plus, ou un capteur muet, remet le compte à zéro. L'image, la vidéo ou la requête coupée est refaite avec la même graine. Trois coupures de suite, ou des capteurs muets pendant 3 s, sont une panne générale. `Comfy.run` et `LlamaServer` passent toujours par elle : la file web, la chaîne et les scripts n'ont rien à faire. C'est le seul cas où AnimeForge tue ComfyUI, que systemd relance aussitôt. Épreuves : `scripts/check-thermal.py`.
- `require_vram` est appelé avant chaque chargement d'Anima, d'AniSora et de Qwen4. Le débordement en RAM est surveillé pour `llama-server` et pour ComfyUI.

## Storyboard (AF-09)

`animeforge write "idée"` fait écrire le storyboard par Qwen4 (`engines/qwen4.py`), puis l'arrête et rend la VRAM. Le projet n'est créé que si le storyboard est valide.

- **Deux schémas** (`storyboard.py`) : `Draft`, strict, est ce que le modèle doit écrire ; llama.cpp s'en sert de grammaire. `Storyboard` est ce qui est enregistré ; il relit aussi les anciens projets.
- **Contenu** : titre, musique, personnages, décors, objets et plans. Un plan a un cadrage, un décor, une pose de départ, des mouvements dans l'ordre, une caméra, ce qui ne change pas, des répliques, des bruitages et une durée.
- **Deux textes par plan** : le résumé en français, pour Lucas ; les descriptions en anglais, pour Anima et AniSora.
- **Fiches** : le modèle décrit une seule fois chaque personnage, décor et objet, puis ne cite que leur identifiant. Le code insère la description mot pour mot dans les plans qui la citent, et seulement là : un objet n'apparaît pas avant d'être trouvé.
- **Règles** : le code refuse ce qu'un schéma ne voit pas (identifiant inconnu, apparence répétée dans un plan, main en gros plan, course, texte dans l'image, cadrages monotones, mauvaise langue, moins de 6 plans, film hors de 20 à 45 s). Ces contrôles cherchent des mots : ils ne jugent ni l'histoire ni les raccords.
- **Refus** : le modèle reçoit sa réponse et la liste des erreurs, 3 essais au plus. Une réponse coupée par la limite de tokens compte aussi, mais seule l'erreur est renvoyée. Ensuite, la commande échoue avec la raison.
- `read` affiche un storyboard en français. `shorten` remplace une réplique trop longue ; `split` met la deuxième réplique d'un plan dans un nouveau plan.

## Durée des plans

Avant les voix, la durée d'une réplique est estimée à 14 caractères par seconde plus 0,4 s : une hypothèse, à recaler sur Qwen3-TTS (AF-11).

La durée d'un plan est la plus longue entre la durée souhaitée et celle de ses répliques plus une courte marge. Elle est limitée à 5 s : si des répliques dépassent, le rendu s'arrête après les voix, avant toute image, et liste en une fois tous les plans à découper. Elle est arrondie au-dessus à un nombre d'images de la forme 4n+1 : 65 images à 16 images/s pour 4 s, d'après AF-07, et 81 au plus pour 5 s. Le README d'AniSora V3.2 demande la forme 8x+1 : 65, 73 et 81 conviennent aux deux, 69 et 77 non. Ce choix reste ouvert.

## Données et reprise

SQLite garde l'état, le disque garde les fichiers. Trois tables pour les films (l'interface ajoute `media` pour ses créations et `characters` pour ses personnages) :

- **projet** : idée, storyboard validé.
- **prise** : étape, plan, réplique, numéro, fichier, prompt, graine, modèle, temps de calcul, note, cause du refus, image clé d'origine, active ou remplacée.
- **échec** : plan, étape et erreur du dernier passage ; vidée à chaque reprise.

Un fichier est écrit sous un nom temporaire puis renommé, et la prise n'est enregistrée qu'après. Une étape est donc finie quand sa prise existe. À chaque lancement, le code déduit de la base ce qui manque : une reprise ne refait que cela. La graine dépend du projet, du plan et du numéro de prise ; une prise coupée est donc refaite à l'identique, et une nouvelle prise a une autre graine.

Refaire un plan écarte ses prises sans effacer les fichiers, puis relance la suite de ce plan et le montage. Si ses voix changent, la musique est refaite aussi.

Chaque film a son dossier dans `/srv/projects` ; les images de l'interface sont toutes dans `/srv/projects/media`. Les poids restent dans `/srv/models`. Aucun des deux n'entre dans git.

## Accès

Une ligne de commande et une interface web (AF-27). ComfyUI et llama-server écoutent sur 127.0.0.1 seulement.

## Interface web (AF-27)

- `web/` : React, TypeScript et Vite, compilés dans `src/animeforge/static` (hors de git) par `scripts/install-web.sh`. FastAPI sert ces fichiers et l'API sous `/api`. Police Inter et icônes Lucide sont servies par la machine ; une politique de sécurité interdit au navigateur tout autre site.
- Toutes les couleurs, tailles et durées sont dans `web/src/styles/variables.css`. Les vignettes de l'Accueil ont été dessinées par Anima.
- Lot A : connexion, Accueil, Générer en mode image, projets, Ressources, personnages. Vidéo, Timeline (lot B), Canvas et Agent (lot C) sont annoncés « À venir » ; le Canvas ouvre une page qui le dit. Le Canvas a sa place dans `web/src/lots`.
- **Service** : `animeforge-web`, sous `forge`. HTTPS sur le port 8443 ; le port 8080 ne fait que rediriger. Sans compte ou sans certificat, il s'arrête avec le code 78 et systemd ne le relance pas.
- **File** (`studio.py`) : la table `media` contient créations et imports ; ses demandes passent dans la file commune, avec les films. La graine est fixée à la demande : après un arrêt, l'image reprise est la même.
- **GPU** : la file garde le verrou de la carte tant qu'un modèle est chargé, 5 minutes au plus après la dernière demande.
- **Avancement** : ComfyUI donne les pas de calcul par WebSocket, le serveur les envoie aux pages par SSE.
- **Fichiers** : tous dans `media/`, nommés par identifiant. Changer de projet ne déplace aucun fichier. Le navigateur n'envoie que des identifiants.
- **Personnages** : @ insère un identifiant ; le serveur le remplace par la description, mot pour mot. Le texte complet est gardé avec l'image : la refaire ne dépend pas d'une fiche modifiée depuis. AF-15 enrichira ces fiches.
- **Accès** (`accounts.py`, `auth.py`) : identifiant et mot de passe, haché avec scrypt et un sel unique. Comptes, sessions, essais et journaux sont dans `~/.config/animeforge/access.db`, à part des projets. Un seul administrateur, garanti par la base, créé et réinitialisé dans le terminal ; il gère les utilisateurs dans l'app. Le rôle est relu à chaque requête, et une liste fermée dit ce qu'un utilisateur peut appeler (sa session, son compte et ses créations ; les calculs seulement si son compte est activé) : toute autre route, même future, lui est refusée. Chaque compte a un `uid` aléatoire jamais réutilisé, qui relie les créations à leur auteur. Essais limités par adresse et par compte, avec une attente de 30 s à 15 min ; une adresse déjà connectée à un compte échappe à l'attente de ce compte, jamais à la sienne ; une réussite n'efface que les échecs faits contre ce compte. Sessions de 30 jours ou 12 heures, stockées hachées, cookie `__Host-` Secure, HttpOnly et SameSite=Strict. Chaque requête est contrôlée avant toute route : adresse privée, HTTPS, Host, Origin, taille, session. Changer le mot de passe ferme les autres sessions.
- **À qui sont les créations** (`owned.py`) : `projects.owner` et `characters.owner` portent l'`uid` du compte ; images, films et prises suivent leur projet, pour qu'il n'y ait qu'une vérité. `Space(uid)` est la seule porte des routes vers les créations : l'objet d'un autre y répond comme un objet inexistant. Un événement part vers un destinataire nommé, sinon il ne part pas. `may_render` dit qui peut mettre un calcul en file : l'administrateur, et un compte dont les crédits existent. Le fil de calcul, lui, voit tout.
- **Crédits** (`credits.py`, AF-38) : dans la base de la file, pour que le débit et la demande soient validés ensemble, ou pas du tout. `credits.charge` est la seule porte des débits ; le fil de calcul ne débite ni ne refuse rien, donc une reprise ne compte jamais deux fois. Un débit et un remboursement au plus par demande (`UNIQUE`), solde jamais négatif (condition du débit, puis `CHECK`), registre qui ne se modifie pas. Dans un film, chaque image ou vidéo se calcule avec un droit : le forfait en donne 3 et 1 par plan, le reste a son débit. Les crédits de base d'un nouveau compte sont notés avec lui dans `access.db`, puis inscrits une seule fois : une coupure entre les deux bases se rattrape. Règles et prix : `docs/api.md`.
- **HTTPS** (`certs.py`, `server.py`) : autorité locale limitée à `192.168.0.128` et `animeforge.local`, certificat de 90 jours refait par le service 30 jours avant la fin, sans redémarrage. Un échec s'affiche dans l'interface. Voir `docs/securite.md`.
- Limites connues : la clé de l'autorité reste sur le container, car le renouvellement en a besoin ; pendant une attaque continue depuis le réseau local, un nouvel appareil peut attendre tant qu'elle dure ; les sessions ouvertes et les adresses déjà connues ne sont pas touchées.
- Les imports (PNG, JPEG, WebP, 20 Mo et 50 mégapixels au plus) sont décodés puis réencodés, sans métadonnées.

## Suppression automatique (AF-31)

Livrée désactivée. `cleanup.py` supprime les créations du site et les prises du terminal après 7, 30 ou 90 jours.

- **Rien sans accord** : la confirmation porte sur la liste exacte montrée. Si la liste a changé, elle est refusée. Raccourcir la durée redemande un accord.
- **Toujours gardés** : favoris, « À garder », portraits de personnages, projets montés en film, imports, éléments sans date fiable. Ce que les voix utiliseront se déclarera dans `references()`.
- **7 jours d'avertissement**, comptés à l'horloge monotone pendant que le service tourne : un saut de l'heure ne les raccourcit pas. Un saut constaté, ou un arrêt de plus de 48 h, suspend tout jusqu'à une nouvelle confirmation.
- **Juste avant chaque suppression**, tous les critères sont relus sous le verrou de la file et celui de la carte. Rien n'est supprimé pendant un calcul.
- **Fichiers** : seulement ceux que la base nomme, ouverts dossier par dossier sans suivre de lien, et seulement s'ils n'ont pas changé. Aucun dossier n'est effacé, aucun disque n'est balayé.
- **Coupure** : la ligne disparaît et le journal est écrit en une transaction, les fichiers partent ensuite. Un effacement coupé se finit au passage suivant.
- Limites : un saut de l'heure en avant de moins de 48 h pendant un arrêt n'est pas vu ; un disque totalement plein empêche d'écrire le journal, donc de supprimer.

## Risques

- VRAM prise par un autre container (Ollama, constaté le 25/12/2026) : détectée, mais pas empêchée. Le rendu s'arrête, il faut libérer la carte puis lancer `resume`.
- Vitesse et mémoire de la vidéo sur ROCm : mesurées par AF-08.
- VRAM mal rendue entre ComfyUI et llama.cpp : llama-server la rend toute (AF-04) ; le passage de Qwen4 à Anima est mesuré (AF-09), le retour d'AniSora à Qwen4 aussi (AF-10).
- Constance des personnages : pas acquise. Visage, âge et taille changent d'un plan à l'autre (AF-09) ; à valider par AF-18.
- Place disque : garder 30 Go libres sur `/srv/models` (AF-05).
