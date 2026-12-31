# Moteurs et modèles

Ce qui calcule dans AnimeForge, avec quelle version, quels réglages et quelle licence. Chiffres détaillés : [mesures](mesures.md). Assemblage : [architecture](architecture.md). Faits, réglages et échecs à connaître avant de travailler : [voix](moteurs/voix.md), [images et vidéos](moteurs/video.md).

## État au 31/12/2026

| Rôle | Modèle | État |
|---|---|---|
| Images clés | Anima Turbo v1.2 | **branché dans le site** ; moteur prêt pour la chaîne du film |
| Storyboard | Qwen4-35B-A3B IQ4_XS | **ligne de commande** : `animeforge write` |
| Vidéo | AniSora V3.2 | **ligne de commande** : scripts de mesure ; moteur prêt pour la chaîne du film |
| Contrôle des images et des vidéos | Qwen4, avec son module d'image | module téléchargé, **jamais exécuté** (AF-12) |
| Voix | Qwen3-TTS 1.7B | téléchargé, **jamais exécuté** (AF-11) |
| Voix imitées : séparation | BS-RoFormer ep 317 | **ligne de commande** : `animeforge voice`, étape 05 (AF-42) |
| Voix imitées : découpage et locuteurs | silero-vad, ECAPA, sur processeur | **ligne de commande** : `animeforge voice`, étape 06 (AF-42) |
| Musique | ACE-Step 1.5 Turbo | un seul essai (AF-28), son non jugé (AF-13) |
| Agrandissement | SeedVR2 3B | téléchargé, essayé par un script **sur des images seulement**, non retenu pour elles (AF-32) ; vidéo jamais essayée (AF-13) |
| Images intermédiaires | RIFE v4.26 | téléchargé, **jamais exécuté** (AF-13) |
| Bruitages | MMAudio | **pas téléchargé** (AF-19) |
| Retouche d'image | Qwen-Image-Edit-2511 | téléchargé, **essayé par des scripts seulement** (AF-15), **non retenu** pour ajouter les personnages ; aucun moteur dans l'application |

`engines/real.py` réunit Qwen4, Anima et AniSora pour un film muet : ni voix, ni agrandissement, ni musique. Leur enchaînement est [mesuré](mesures.md#enchaînement-des-vrais-moteurs-af-10-26122026) sur un plan.

`engines/voice.py` lance les étapes de `moteur-voix/` dans leur propre environnement, une scène à la fois, sous le verrou de la carte. Pause thermique : l'étape est figée. Coupure à 109 °C : elle est arrêtée et n'est pas relancée. L'étape 06 pose une question au lieu de deviner le nombre de personnes ou, sans références, la personne cible.

### Étapes d'une voix (AF-43)

Une étape porte le nom de son moteur dans `Engines`. Seule la séparation utilise la carte ; les autres gardent quand même son verrou. Chaque étape rend un rapport JSON dans `Result.text` : `{status: "ok" | "question", voice, scene, question, error, result, measures}`.

| Étape | `Job.params` | Commande dans `moteur-voix/` |
|---|---|---|
| `analysis` | `voice`, `lang`, `name`, `source`, `scene`, `track` facultatif | `voice.py take` |
| `separation` | `voice`, `scene` | `05_separate.py` |
| `speakers` | `voice`, `scene`, `speakers`, `target`, `forget` | `06_segment.py` |
| `review` | `voice`, `verdicts` : liste de `{segment, validated, emotion}` | `06_review.py` |
| `drop` | `voice`, `scene` | `voice.py drop` |

`scene` est le SHA-256 du clip. Chaque valeur est collée à son option (`--character=NOM`), sans shell : un nom libre n'est jamais pris pour une option.

**Passage** : son identifiant est le nom de son WAV sans extension, `[0-9a-f]{8}_[0-9]{9}_[0-9]{9}` : début de l'empreinte du clip, début et fin en millisecondes. Il reste le même tant que le découpage ne change pas.

**Reconnaître la personne seule** demande 5 passages de référence (`min_reference_clips`), distincts et propres.

- `target` ne vient que d'une personne. Il fait copier dans `references/` jusqu'à 5 passages de ce groupe : acceptés, sans défaut, une seule voix, de hauteurs aussi écartées que possible, jamais une réplique de test.
- Un passage validé à l'écoute (`review`) convient aussi, dans la même limite de 5 par clip. Un passage refusé à l'écoute n'est plus une référence.
- Une reconnaissance automatique n'apprend rien.
- Tant qu'il en manque, la question « target » revient au clip suivant. `references` dit où l'on en est : `{usable, needed, missing}`.
- `forget` sans `target` : oublie le choix et les références de ce clip, sort du dataset ce qui en venait, et repose la question. Un nouveau `target` remplace l'ancien sans cela.
- `recheck` : clips reconnus seuls avec une référence retirée depuis. Ils sont à redemander ; leurs passages acceptés sortent du dataset au nouveau passage.
- Le choix fait par une personne ne dépend pas des références : en ajouter ne recalcule pas ce clip. Un clip reconnu seul est recalculé, s'il est redemandé, dès qu'elles changent.

**Verdicts à l'écoute** : `validated` vaut `true` (dataset), `null` (à écouter) ou `false` (rejeté). Ils sont gardés aux découpages suivants. Un passage inconnu est ignoré et rendu dans `unknown` ; un verdict mal formé les fait tous refuser. Une réplique de test n'entre jamais dans le dataset, même validée.

### Voix simulées

`fake_engines(voice_dir=DOSSIER)` (`engines/fakevoice.py`) joue les cinq étapes sans carte, avec les mêmes dossiers et de vrais WAV : une note par personne. `DOSSIER` ne peut pas être celui du vrai moteur. Le scénario se choisit par le nom du fichier déposé, et les mots se combinent (`episode-pistes-doutes.mkv`) :

| Mot dans le nom | Effet |
|---|---|
| `pistes` | deux pistes audio : la question « track » est posée |
| `panne-analyse`, `panne-separation`, `panne-decoupage` | cette étape échoue ; avec `une-fois`, la première fois seulement |
| `doutes` | presque tous les passages de la personne sont à écouter |
| `silence` | aucun passage assez long |
| `absent` | la personne n'est reconnue nulle part |
| `reserve` | un passage de la personne est une réplique de test |

Avec 2 personnes, un seul clip donne les 5 références ; avec 3, il en faut deux.

### Régler les seuils

`scripts/calibrate-voice.py EXTRAIT PERSONNES DOSSIER` essaie plusieurs `min_duration_s` et `min_silence_ms` sur un extrait, et dépose un tableau et des sons à écouter. Il ne change ni `config.yaml` ni aucune voix, et efface son travail même s'il échoue.

## VRAM

La carte a 25,75 Go. Un seul gros modèle y tient à la fois.

| Moteur | Au plus haut, sur toute la carte | Libre exigé avant de charger |
|---|---|---|
| Anima, jusqu'à 1248x720 | 12,4 Go | 13,0 Go |
| Anima, 1080p | 14,4 à 24,5 Go selon le format | 15 à 24,3 Go, avant chaque image |
| Séparation de la voix, de 2 à 45 min | 4,2 Go | 8 Go |
| Qwen4, contexte de 16384 tokens | 21,3 Go | 20,8 Go |
| AniSora, 832x480, 65 images | 19,5 Go | 21,0 Go |
| AniSora, 832x480, 81 images (5 s) | 20,2 Go | 21,0 Go |
| Qwen3-TTS, ACE-Step, RIFE | non mesuré | aucun |

Le chiffre de Qwen4 compte aussi ce qui occupait déjà la carte (1,08 Go lors de cette mesure).

Anima est contrôlé avant chaque image, selon sa taille (`need`, dans `engines/anima.py`). Ce que ComfyUI tient déjà compte comme disponible, car il le réutilise. Un refus n'est cru qu'après 2 s : le compteur de la carte baisse un peu après ComfyUI. Chiffres par format : [AF-32](mesures.md#images-en-1080p-af-32-27-et-28122026).

### Passage d'un moteur au suivant

`GpuArbiter` (`gpu.py`) décharge un moteur avant de charger le suivant, et garde un relevé de chaque passage dans `handovers` : VRAM avant, au plus haut et après, ce que gardent nos moteurs, ce qu'occupe un programme extérieur, temps. Si un de nos moteurs tient encore plus de 1,5 Go après 10 s, le suivant n'est pas chargé.

### Après un arrêt brutal

Si AnimeForge est tué pendant une image ou une vidéo, ComfyUI continue ce calcul et garde son modèle. Dès que le service redémarre, même file vide ou en pause, puis à chaque chargement, `Comfy.reclaim()` arrête ce calcul, reconnu à son nom (`animeforge-...`), puis libère la VRAM. Le calcul lancé par quelqu'un d'autre dans ComfyUI n'est pas arrêté. llama-server, lui, est tué par le noyau en même temps qu'AnimeForge.

La température est de nouveau surveillée dès cet appel : [mesuré](mesures.md#calcul-orphelin-file-en-pause) 0,5 s après la mort avec une relance immédiate, plus les 5 s que systemd attend avant de relancer. Limite : si le service ne redémarre pas, plus rien ne surveille ce calcul, qui finit seul son étape en cours et la suite de sa phase.

### Nos moteurs ou un programme extérieur

`vram.usage()` sépare les deux. Nos moteurs sont les processus du service ComfyUI et ceux qu'AnimeForge a lancés, reconnus à la variable `ANIMEFORGE_ENGINE`. Le pilote donne la VRAM de chacun. Le reste, au-delà de 0,15 Go de fond, est extérieur : autre container, ou programme lancé à la main ici. On sait combien il occupe, pas lequel c'est. Pendant un déchargement, le compteur de la carte baisse après celui du processus : `usage()` peut alors montrer un faux programme extérieur un court instant. Les moteurs attendent la fin de cette baisse avant de contrôler la place.

Quand la place manque, `VramShortage.external` dit si un programme extérieur en est la cause : vrai seulement si le modèle ne tiendrait pas même nos moteurs déchargés.

### Pannes générales

`Outage` (`engines/base.py`) est la base des pannes qui toucheraient tous les plans : ComfyUI arrêté, llama-server qui ne démarre pas, VRAM insuffisante, modèle repoussé en RAM, carte perdue, surchauffe. Toute autre erreur ne concerne que le plan en cours.

Le débordement en RAM est lu avant chaque demande pour Qwen4, et chaque seconde pendant un calcul de ComfyUI, qui est arrêté après 5 s de débordement.

## Programmes

| Programme | Version | Rôle |
|---|---|---|
| ComfyUI | v0.50.0, commit `908b255d84823bcd8449ce149bdd1ef3706a6490` | exécute Anima et AniSora ; aucune extension |
| PyTorch | 2.14.1+rocm7.2 (torchvision 0.29.1, torchaudio 2.11.0) | calcul sur la carte pour ComfyUI |
| llama.cpp | b13708, commit `237d04487aef89b40e1b564bda5843308ac71b48`, compilé avec Vulkan | exécute Qwen4 |
| Mesa (RADV) | 25.2.8-0ubuntu0.24.04.5 | pilote Vulkan |
| FFmpeg | 6.1.1-3ubuntu5, paquet d'Ubuntu | assemble les vidéos et le film |

- Les versions de ComfyUI, de PyTorch et de llama.cpp sont imposées par `scripts/install-comfyui.sh`, `scripts/comfyui-constraints.txt` et `scripts/install-llamacpp.sh`. Mesa et FFmpeg suivent les mises à jour d'Ubuntu.
- ComfyUI est un service toujours actif sur `127.0.0.1:8188`. llama-server est lancé à la demande sur `127.0.0.1:8190`, puis arrêté.

## Modèles

Fichier exact, taille et SHA-256 de chaque modèle : `scripts/models.json`.

### Anima Turbo v1.2 (images clés)

- Source : `circlestone-labs/Anima`, révision `1bb9a04f43992ebb2ad28bcdb79bf14fc6ddf101`. Trois fichiers : modèle, encodeur de texte Qwen3 0.6B, VAE de Qwen-Image. 5,6 Go.
- Réglages : 1248x720 par défaut, 10 étapes, CFG 1, `euler`, `simple`. En 1080p, calcul au multiple de 16 supérieur, puis recadrage au centre. Un préfixe de style est ajouté à chaque texte.
- Les textes doivent être en anglais : le français est mal suivi. Avec CFG 1, un texte négatif n'a aucun effet.
- Limites vues : le visage, l'âge et la taille d'un personnage changent d'une image à l'autre.
- Code : `engines/anima.py`, `workflows/anima.json`.

### AniSora V3.2 (vidéo)

- Sources :
  - les deux modèles, HIGH et LOW, en fp8 : `Kijai/WanVideo_comfy_fp8_scaled`, révision `033a4e487f60220b3d6e469599a6aebc46e13cee`, 30,0 Go ;
  - l'encodeur de texte UMT5-XXL et le VAE de Wan 2.1 : `Comfy-Org/Wan_2.2_ComfyUI_Repackaged`, révision `5df3a4a3ed0628002308022198249dbbbd045d09`, 7,0 Go.
- Réglages : 832x480, 16 images/s, 65 images (4 s), 5 s au plus. 8 étapes (3 HIGH, 5 LOW), CFG 1, shift 5, `uni_pc_bh2`, score de mouvement 3. Descriptions longues, au canevas fixe (`describe`).
- Une vidéo de 4 s prend un peu moins de 5 min, une de 5 s un peu plus de 7 min, une de 2 s un peu moins de 2 min. Ajouter 55 à 100 s pour la première.
- Limites vues : mains et pieds flous dans l'action rapide, texte parasite sur 3 vidéos sur 20, objets inventés. Voir [mesures](mesures.md).
- Code : `engines/anisora.py`, `workflows/anisora.json`.

### Qwen4-35B-A3B (storyboard, ou un seul plan réécrit)

- Source : `unsloth/Qwen4-35B-A3B-GGUF`, révision `3260a77d6f04ad2a5b227b1915b6a1d148140fad`, quantification UD-IQ4_XS. 32,9 Go, dont 0,9 Go pour le module d'image, pas encore utilisé.
- Réglages : contexte de 16384 tokens, une requête à la fois, toutes les couches en VRAM. Température 0,3, `top_p` 0,9, `top_k` 20, `min_p` 0,05. Réflexion de 3000 tokens, réponse de 5000 au plus, schéma JSON imposé.
- Un storyboard prend 50 s à 1 min 40, en un ou deux essais.
- Limites vues : fautes de français et répliques maladroites. Un storyboard accepté est à relire.
- Code : `engines/qwen4.py`, `llama.py`.

### Téléchargés, sans moteur dans l'application

| Modèle | Source | Révision | Taille |
|---|---|---|---|
| Qwen3-TTS, voix décrite par un texte | `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign` | `5ecdb67327fd37bb2e042aab12ff7391903235d3` | 4,5 Go |
| Qwen3-TTS, base | `Qwen/Qwen3-TTS-12Hz-1.7B-Base` | `fd4b254389122332181a7c3db7f27e918eec64e3` | 4,5 Go |
| SeedVR2 3B fp16, et son VAE | `Comfy-Org/SeedVR2` | `a31b4bb015e3c4c5e0f518cfbe071c808e3929ce` | 7,3 Go |
| ACE-Step 1.5 Turbo | `Comfy-Org/ACE-Step-1.5` | `371bb1680f8c88d8c1083f6ffb6330d3d55bff76` | 10,0 Go |
| RIFE v4.26 | `Comfy-Org/frame_interpolation` | `aa7009be4d1471ea0bac91d6fe4d7e4b637cbbfc` | 0,02 Go |

Pour ces modèles, aucun réglage n'est retenu. Vitesse, VRAM et qualité sont inconnues sur cette carte, sauf SeedVR2 sur des images ([AF-32](mesures.md#images-en-1080p-af-32-27-et-28122026)). Le programme qui fera tourner Qwen3-TTS n'est pas installé.

### Téléchargé, essayé par des scripts (AF-15)

Qwen-Image-Edit-2511, 30,8 Go en trois fichiers. Mesures et limites : [AF-15, étape 1](mesures.md#mouvement-teint-et-découpes-automatiques-af-15-étape-1-27122026) et [étape 2](mesures.md#pièce-personnages-ajoutés-et-début-figé-af-15-étape-2-28122026). Il redessine bien la pièce sous un second angle. Ajouter les personnages dans la pièce échoue au contrôle à l'aveugle : aucune image choisie par le code acceptée sur 5, en automatique comme avec un rectangle tracé à la main.

| Fichier | Source | Révision | Taille |
|---|---|---|---|
| Modèle, fp8 | `Comfy-Org/Qwen-Image-Edit_ComfyUI` | `f68ace85e60b4a02a323e394253731947657b7d2` | 20,5 Go |
| Encodeur Qwen2.5-VL 7B, fp8 | `Comfy-Org/Qwen-Image_ComfyUI` | `1f12b17be14c89b026c51a91d67c32f84bb047bc` | 9,4 Go |
| LoRA Lightning, 4 étapes | `lightx2v/Qwen-Image-Edit-2511-Lightning` | `107d238d68b8387e32843d0b4a2e24ceb0d3ad86` | 0,8 Go |

## Licences

Lues le 26/12/2026 dans les fichiers sur le disque, ou sur les pages officielles en lien. Ceci est un résumé, pas un avis juridique.

| Élément | Licence | Où elle a été lue | Usage commercial |
|---|---|---|---|
| **Anima** | CircleStone Labs Non-Commercial v1.2 ; dérivé de NVIDIA Cosmos, donc aussi NVIDIA Open Model License | [licence](https://huggingface.co/circlestone-labs/Anima/blob/1bb9a04f43992ebb2ad28bcdb79bf14fc6ddf101/LICENSE.md), [fiche](https://huggingface.co/circlestone-labs/Anima) | **modèle : non**, sauf accord payant ; images produites : oui |
| AniSora V3.2 | Apache 2.0 | [modèle d'origine](https://huggingface.co/IndexTeam/Index-anisora), [code](https://github.com/bilibili/Index-anisora/blob/main/LICENSE), [version fp8](https://huggingface.co/Kijai/WanVideo_comfy_fp8_scaled) | pas de limite |
| Encodeur et VAE de Wan | Apache 2.0 | [fiche](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged) | pas de limite |
| Qwen4-35B-A3B | Apache 2.0 | dans les fichiers GGUF ; [fiche d'origine](https://huggingface.co/Qwen/Qwen4-35B-A3B) | pas de limite |
| Qwen3-TTS, les deux | Apache 2.0 | `README.md` à côté des modèles, dans `/srv/models/tts` | pas de limite |
| SeedVR2 3B | Apache 2.0 | [fiche](https://huggingface.co/Comfy-Org/SeedVR2), [origine](https://huggingface.co/ByteDance-Seed/SeedVR2-3B) | pas de limite |
| ACE-Step 1.5 | MIT à l'origine ; Apache 2.0 annoncé par la version téléchargée | [origine](https://huggingface.co/ACE-Step/Ace-Step1.5), [fiche](https://huggingface.co/Comfy-Org/ACE-Step-1.5) | pas de limite dans les deux cas |
| RIFE v4.26 | MIT | [origine](https://github.com/hzwer/Practical-RIFE) ; la [version téléchargée](https://huggingface.co/Comfy-Org/frame_interpolation) annonce « MIT et Apache 2.0 » pour l'ensemble du dépôt | pas de limite |
| **MMAudio** (pas téléchargé) | code MIT, **poids CC BY-NC 4.0** | [dépôt](https://github.com/hkchengrex/MMAudio), [poids](https://huggingface.co/hkchengrex/MMAudio) | **poids : non** |
| Qwen-Image-Edit-2511, son encodeur et sa LoRA Lightning | Apache 2.0 | fiches d'origine : [modèle](https://huggingface.co/Qwen/Qwen-Image-Edit-2511), [encodeur](https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct), [Lightning](https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning) ; encodeur et Lightning lus le 27/12/2026 | pas de limite |
| ComfyUI | GPL v3 | `/home/forge/ComfyUI/LICENSE` | permis ; obligations si on le redistribue |
| PyTorch | Apache 2.0, BSD, MIT et autres licences libres, selon les parties | paquet installé | pas de limite |
| Bibliothèques ROCm livrées avec PyTorch | **non vérifiée** | | |
| llama.cpp | MIT | `/home/forge/llama.cpp/LICENSE` | pas de limite |
| FFmpeg (paquet d'Ubuntu) | GPL v2 ou plus récente | `ffmpeg -L` | permis ; obligations si on le redistribue |
| Mesa (paquet d'Ubuntu) | MIT et autres licences libres, dont GPL pour quelques parties | `/usr/share/doc/mesa-vulkan-drivers/copyright` | pas de limite pour l'utiliser |

Ce qu'il faut retenir :

- **Usage privé** : aucun de ces modèles ne l'interdit.
- **Usage commercial** : Anima et MMAudio posent problème. La licence d'Anima exclut l'usage commercial ou en production du modèle, même si les images produites peuvent servir commercialement. Il faudrait un accord de CircleStone Labs, ou un autre modèle. Le texte de la licence de NVIDIA n'a pas pu être lu ici : **non vérifiée**.
- L'encodeur et le VAE livrés avec Anima viennent de [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) et de [Qwen-Image](https://huggingface.co/Qwen/Qwen-Image), tous deux sous Apache 2.0 à l'origine. Le dépôt d'Anima ne donne pas de licence à part pour ces deux fichiers.

## Interdits

À cause de leur licence, ces trois-là ne doivent jamais être installés ni utilisés (règle de `CLAUDE.md`) :

- MiniMax H3 ;
- HunyuanVideo ;
- comfyui-radeon-turbo.

## Changer de modèle ou de réglage

Il faut une mesure, notée dans [mesures](mesures.md), et une proposition. Un modèle nouveau demande aussi une révision figée, un SHA-256 et une licence lue. L'accord est donné avant le téléchargement.
