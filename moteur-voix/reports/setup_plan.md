# Plan d'installation

Vérifié et exécuté le 2026-12-25. Versions exactes : `config/locks/cuda/`.

## Machine

| Élément | Valeur | Conséquence |
|---|---|---|
| GPU | RTX 4050 Laptop, 6 Go | suffisant avec un petit batch, sans marge |
| VRAM libre au moment du test | environ 4,1 Go | fermer navigateur et applications avant d'entraîner |
| Pilote | 591.66 (CUDA 13.1 max) | aucune mise à jour nécessaire |
| RAM | 23,7 Gio | suffisant |
| Disque C: | 297 Gio libres | suffisant |
| Python | 3.13 par défaut, 3.12.16 via uv | utiliser 3.12 explicitement |

## Versions retenues

**Python 3.12, PyTorch 2.11.0, CUDA 12.8 (cu128)**, dans les deux environnements.

- Applio 3.7.2 épingle `torch==2.11.0` et son installateur utilise Python 3.12 et l'index cu128 [1][2].
- PyTorch documente bien la commande 2.11.0 + cu128 [3], et le wheel Windows cp312 existe [4].
- cu128 s'arrête à torch 2.11.0. Une version plus récente imposerait cu126, cu130 ou cu132 [3][4].
- NVIDIA demande un pilote >= 525 pour CUDA 12.x, et les pilotes plus récents restent compatibles [5].
- Le toolkit CUDA n'est pas à installer : les wheels PyTorch contiennent les DLL CUDA et cuDNN [6].

La résolution des dépendances a été simulée avec `uv pip compile` pour Windows et
Python 3.12 : les deux environnements donnent `torch 2.11.0+cu128`, sans conflit.
Résultats des tests sur GPU : `reports/smoke_test.json`.

## Installation

```powershell
python scripts/02_setup.py --dry-run
python scripts/02_setup.py
```

Le script crée `.venv-prep` et `external/Applio/.venv`, installe PyTorch en premier et
revérifie `torch.version.cuda` après chaque installation.

Ne pas utiliser `audio-separator[gpu]` seul. Dans la simulation, cette commande
choisit torch 2.16.0 depuis PyPI (pas le build cu128) et onnxruntime-gpu 1.32.0.
Or, depuis la version 1.27, les paquets onnxruntime-gpu de PyPI sont compilés
pour CUDA 13.0 [6]. La version 1.26.0 est la dernière compilée pour CUDA 12.8.

Ne pas lancer `run-install.bat` d'Applio : il installe Miniconda dans le profil
utilisateur et supprime des fichiers du dossier.

**Pourquoi deux environnements :** Applio impose `numpy==2.4.6`, `librosa==0.11.0` et
`onnxruntime-gpu==1.22.0`. Côté préparation, la simulation donne `numpy 2.5.5`,
`librosa 1.0.1` et `onnxruntime-gpu 1.26.0`.

## Entraînement sur 6 Go

| Paramètre | Valeur | Raison |
|---|---|---|
| Batch size | **4** | valeur par défaut d'Applio [7] ; 2 si la mémoire manque |
| Checkpointing | **activé dans `config.yaml`** | Applio ne l'active seul que sous 6 Go, et cette carte est arrondie à 6 [7][8] |
| Cache dataset in GPU | désactivé | garde la VRAM pour le modèle |
| Save only latest | activé | évite d'accumuler les sauvegardes |

Mesuré à 40 kHz sur cette carte, avec checkpointing et FP16 : environ 2,4 Go pour un
batch de 4 et 2,1 Go pour un batch de 2.

**Durée des segments.** Le mode de découpe « Skip » écarte sans avertir les segments
de plus de 6,75 s environ [9]. Vérifié : 7 fichiers rejetés sur 12, soit 61 % de perte. Avec des segments
de 3 à 10 s, garder le mode « Automatic », qui les redécoupe en tranches de 3 s.

## Espace disque

| Poste | Taille | Nature |
|---|---|---|
| Wheel PyTorch cu128 | 2,75 Go | mesuré |
| `.venv-prep` et Applio avec son environnement | 5,0 Go et 3,9 Go | mesuré (fichiers en partie partagés avec le cache uv) |
| Modèles installés (séparation, RMVPE, contentvec) | 1,2 Go | mesuré |
| Par épisode de 24 min : WAV extrait et voix isolée | 0,53 Go | calculé (PCM 16 bits stéréo) |
| Par sauvegarde d'entraînement (G + D) | environ 1,3 Go | d'après des modèles de même architecture |

Prévoir **40 Go** pour une douzaine d'épisodes, hors vidéos sources. Sans « Save only
latest », ajouter environ 26 Go pour 200 epochs sauvegardées toutes les 10.

## Écarts constatés à l'installation

| Constat | Traitement |
|---|---|
| `app.py` télécharge au démarrage tous les préentraînés et des exécutables FFmpeg | ne pas le lancer avant le choix de la fréquence |
| Sans limite, Windows déborde en mémoire vive au lieu de signaler un manque de VRAM : le batch ne serait jamais réduit | `09_train.py` impose une limite stricte à PyTorch |
| À chaque sauvegarde, Applio synthétise une référence de 35 s : 3,3 Go ne suffisent pas | entraînements dans `models/applio/`, où il valide sur une tranche du dataset |
| Première étape d'entraînement d'environ 90 s (réglage cuDNN sous Windows) | normal ; les étapes suivantes gagnent 25 % |
| Présence Discord activée par défaut dans Applio | désactivée par `02_setup.py` |
| Extraction de hauteur : Applio peut passer sur CPU avec un simple message | `09_train.py` et `03_smoke_test.py` s'arrêtent dans ce cas |

## Blocages et points d'attention

| Point | Action |
|---|---|
| Aucune source à traiter | déposer les fichiers dans `data/00_sources/`, puis `python scripts/01_inventory.py` |
| Préentraînés absents | choisir 40 ou 48 kHz d'après les sources, puis les télécharger |
| `python` lance la version 3.13 | toujours créer les environnements avec `uv venv --python 3.12` |
| VRAM en partie occupée | fermer les applications, puis `nvidia-smi --query-gpu=memory.free --format=csv` |
| conda absent | rien à faire, uv le remplace |

## Sources

1. https://github.com/IAHispano/Applio/blob/3.7.2/requirements-engine.txt
2. https://github.com/IAHispano/Applio/blob/3.7.2/run-install.bat
3. https://pytorch.org/get-started/previous-versions/
4. https://download.pytorch.org/whl/cu128/torch/
5. https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html
6. https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html
7. https://github.com/IAHispano/Applio/blob/3.7.2/tabs/train/train.py
8. https://github.com/IAHispano/Applio/blob/3.7.2/rvc/configs/config.py
9. https://github.com/IAHispano/Applio/blob/3.7.2/rvc/train/data_utils.py
