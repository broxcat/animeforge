# Architecture d'AnimeForge

État au 25/12/2026 : le squelette tourne avec des moteurs simulés. ComfyUI est installé et répond, mais aucun vrai modèle n'a encore été exécuté.

## But

Transformer une idée en courte scène d'anime, entièrement en local, pour un usage privé. Internet sert à installer et à télécharger, jamais au rendu.

## Machine (vérifiée le 25/12/2026)

- Container LXC non privilégié, Ubuntu 24.04, 24 threads, 52 Go de RAM, 8 Go de swap.
- GPU gfx1100, 24 Go de VRAM. `/dev/kfd` et `/dev/dri/renderD128` s'ouvrent en lecture et écriture ; ils appartiennent au groupe `render` (GID 993).
- `/srv/models` : 196 Go libres. `/srv/projects` : 56 Go libres. Racine : 37 Go libres après l'installation de ComfyUI (17 Go).

## Chaîne de rendu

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

Dépôts, fichiers, tailles et licences seront vérifiés à la carte AF-05. Un choix qui se révèle mauvais est remplacé sur la base d'une mesure notée dans `docs/mesures.md`.

Chaque rôle a une interface Python (charger, produire, décharger) et deux versions : la vraie et une version simulée. La version simulée produit de vrais fichiers (PNG, WAV, MP4) sans GPU. Les tests et le film factice utilisent donc le même orchestrateur que le vrai rendu.

## ComfyUI (AF-03)

- Version v0.50.0 (commit 908b255d), PyTorch 2.14.1 pour ROCm 7.2, Python 3.12. Les versions de toutes les dépendances sont figées dans `scripts/comfyui-constraints.txt`.
- Code et venv dans `/home/forge/ComfyUI`, séparés d'AnimeForge. Modèles, entrées et sorties dans `/srv/models/comfyui`. Aucune extension.
- Service systemd `comfyui`, sous `forge`, sur 127.0.0.1:8188, démarré avec le container. Journal : `journalctl -u comfyui`.
- Tout est posé par `scripts/install-comfyui.sh`, que l'on peut relancer : le service ne redémarre que si quelque chose a changé.
- `--offline`, d'après le code de la v0.50.0 : ajoute un en-tête qui interdit au navigateur de joindre un autre site, ne charge pas les nœuds partenaires (payants, distants) et refuse l'envoi vers le cloud de Comfy. L'option ne coupe pas le réseau du serveur Python lui-même : la preuve hors ligne reste à faire avec Internet coupé (AF-14).
- Au repos, sans modèle, ComfyUI occupe 101 Mo de VRAM.

## Gestion de la VRAM

- `gpu.py` est seul à charger et décharger. Il décharge le moteur en place avant d'en charger un autre ; si le déchargement échoue, rien d'autre n'est chargé.
- Un rendu garde un verrou de fichier (`flock`) du début à la fin. Il vaut pour toute la machine : un second rendu est refusé avant d'avoir rien écrit. Le noyau libère le verrou si le processus est tué.
- `llama-server` est lancé à la demande, puis arrêté. ComfyUI reste actif, mais ses modèles doivent être déchargés avant de passer la main.
- Les deux experts de la vidéo sont chargés l'un après l'autre.
- À faire avec les vrais moteurs (AF-10) : mesurer la VRAM libre entre deux moteurs, et arrêter le rendu si elle n'est pas rendue.

## Storyboard

Le JSON contient un titre, des personnages (identifiant, nom, description, voix) et des plans (identifiant, cadrage, action, personnages cités, dialogues, durée souhaitée).

- Le schéma est défini une fois en Python ; il valide la réponse et contraint le LLM. Un JSON invalide lui est renvoyé avec l'erreur.
- Dans un plan, le LLM cite seulement l'identifiant d'un personnage. Le code insère la description dans le prompt, mot pour mot, à chaque plan.
- Un identifiant inconnu est une erreur de validation.

## Durée des plans

La durée d'un plan est la plus longue entre la durée souhaitée et celle de ses répliques plus une courte marge. Elle est limitée à 5 s : si des répliques dépassent, le rendu s'arrête après les voix, avant toute image, et liste en une fois tous les plans à découper. Elle est arrondie au-dessus à un nombre d'images de la forme 4n+1 : 65 images à 16 images/s pour 4 s, d'après AF-07, et 81 au plus pour 5 s. La forme 4n+1 reste à confirmer sur AniSora (AF-07).

## Données et reprise

SQLite garde l'état, le disque garde les fichiers. Trois tables suffisent :

- **projet** : idée, storyboard validé.
- **prise** : étape, plan, réplique, numéro, fichier, prompt, graine, modèle, temps de calcul, note, cause du refus, image clé d'origine, active ou remplacée.
- **échec** : plan, étape et erreur du dernier passage ; vidée à chaque reprise.

Un fichier est écrit sous un nom temporaire puis renommé, et la prise n'est enregistrée qu'après. Une étape est donc finie quand sa prise existe. À chaque lancement, le code déduit de la base ce qui manque : une reprise ne refait que cela. La graine dépend du projet, du plan et du numéro de prise ; une prise coupée est donc refaite à l'identique, et une nouvelle prise a une autre graine.

Refaire un plan écarte ses prises sans effacer les fichiers, puis relance la suite de ce plan et le montage. Si ses voix changent, la musique est refaite aussi.

Chaque projet a son dossier dans `/srv/projects`. Les poids restent dans `/srv/models`. Aucun des deux n'entre dans git.

## Accès

Une ligne de commande, et une API FastAPI en lecture seule pour l'instant (la suite dans AF-24 et AF-25). Tous les services écoutent sur 127.0.0.1 seulement.

## Risques

- VRAM prise par un programme extérieur au container : `gpu.py` ne le voit pas. Constaté le 25/12/2026, 25,1 Go occupés depuis l'hôte ou un autre container.
- Vitesse et mémoire de la vidéo sur ROCm : mesurées par AF-08.
- VRAM mal rendue entre ComfyUI et llama.cpp : testée par AF-04 et AF-10.
- Constance des personnages : validée par AF-18.
- Place disque : garder 30 Go libres sur `/srv/models` (AF-05).
