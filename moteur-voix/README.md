# ML-Anime-Voice

Pipeline locale de conversion de voix (RVC via Applio), de la vidéo source à l'inférence.

> **Usage strictement local.** Les sources, extraits, datasets, modèles et sorties
> ne doivent être ni publiés, ni partagés, ni envoyés vers un service en ligne.
> Ils contiennent des œuvres protégées et la voix de personnes réelles.
> `.gitignore` les exclut et le dépôt n'a pas de remote.

## Bibliothèque de voix

Une voix = un personnage et une langue. Elle s'enrichit au fil des scènes et s'améliore
par versions.

```
voices/<id>/
  voice.yaml      personnage, langue, usage: private
  scenes/         vos extraits, jamais modifiés
  references/     passages validés « c'est lui »
  dataset/        segments et manifest.jsonl
  test/           répliques fixes, jamais utilisées à l'entraînement
  models/v001/    modèle, index, réglages, mesures
  scenes.json     scènes déjà traitées (généré)
```

```
python scripts/voice.py new sukuna_vo --lang jpn
python scripts/voice.py add sukuna_vo
python scripts/voice.py status sukuna_vo
```

- `add` ne traite que les nouvelles scènes : choix de la piste, extraction WAV 24 bits,
  sous-titres, zones de parole et coupure des aigus. Un fichier identique déjà connu est
  ignoré, même renommé ; la même scène réencodée n'est pas reconnue comme doublon.
- Si la piste est ambiguë ou sans étiquette de langue, `add` pose la question. Réponse :
  `--track "scene.mkv=1"`, ou `--assume-lang` pour les scènes à piste unique.
- `status` affiche les minutes validées, leur répartition par émotion et hauteur, et ce
  qui manque.
- `test/` : `09_train.py` refuse un dataset qui contient une réplique de test ou un
  segment qui la recouvre. Indiquez dans `test/repliques.csv` la scène, le début et la fin
  de chaque réplique : c'est ce qui permet de détecter les recouvrements.
- **Règle exacte de `09_train.py`** : chaque fichier audio du dataset (`.wav`, `.mp3`, `.flac`,
  `.ogg`, sous-dossiers compris), quels que soient son dossier et son nom, doit avoir le
  contenu (SHA-256) d'un segment validé d'un manifeste, sans recouvrement avec une réplique de
  test. Dans le dossier d'une voix, seul son manifeste compte. Une copie d'un fichier de
  `test/` est toujours refusée. `--from-scratch` (essai technique) admet les fichiers inconnus,
  jamais une réplique de test reconnue. Manifeste sans empreinte : relancez
  `06_segment.py --voice ID`.
- **`--resume`** : à la préparation, le mode et l'empreinte de chaque fichier sont notés dans
  `models/applio/NOM/preparation.json` ; à la reprise, cette liste est recontrôlée contre les
  manifestes et `test/` actuels. La reprise est refusée si la note manque, si le mode
  (`--from-scratch`) diffère, ou si un fichier préparé n'est plus acceptable : la préparation
  est alors à refaire. Rien n'est supprimé automatiquement.
- **Limites connues de la protection de `test/`** :
  - une scène renommée avant son premier passage dans l'étape 06, puis remplacée par un autre
    fichier du même nom, perd la protection de sa première version ;
  - `--resume` fait confiance à `preparation.json` : ne modifiez pas ce fichier à la main.
- `train`, `compare` et `export` sont prévus, pas encore disponibles.

Le format destiné à AnimeForge est décrit dans `docs/voice_pack.md`.

## Étapes

| # | Étape | Script | Sortie | État |
|---|---|---|---|---|
| 00 | Diagnostic | `00_check_env.py` | `reports/env_report.json` | prêt |
| 01 | Inventaire | `01_inventory.py --voice ID` | `voices/<id>/sources.json` | prêt |
| 02 | Installation | `02_setup.py` | `config/locks/<backend>/` | prêt |
| 03 | Tests techniques | `03_smoke_test.py` | `reports/smoke_test.json` | prêt |
| 04 | Extraction et analyse | `voice.py add` | `data/01_extracted/<id>/` | prêt |
| 05 | Séparation vocale | `05_separate.py --voice ID` | `data/02_separated/<id>/` | prêt |
| 06 | Découpage, locuteur, contrôle | `06_segment.py --voice ID` | `voices/<id>/dataset/` | prêt, seuils à calibrer |
| 09 | Entraînement (Applio) | `09_train.py` | `models/applio/` | prêt, sans préentraînés |
| 10 | Versions et export | `voice.py train`, `compare`, `export` | `voices/<id>/models/` | à venir |

## Commandes

À lancer depuis la racine du projet, avec n'importe quel Python 3.12 ou plus récent :
les scripts utilisent eux-mêmes le bon environnement.

```
python scripts/00_check_env.py
python scripts/01_inventory.py --voice ID
python scripts/02_setup.py --dry-run
python scripts/02_setup.py
python scripts/03_smoke_test.py
python scripts/05_separate.py --voice ID
python scripts/06_segment.py --voice ID --speakers N
python scripts/06_segment.py --voice ID --scene EMPREINTE --speakers N --target GROUPE
python scripts/09_train.py --model NOM
```

- `02_setup.py` est relançable : il vérifie l'existant et ne complète que ce qui manque.
  `--relock` recalcule les versions. Il n'installe rien au niveau du système.
- `03_smoke_test.py` génère ses propres signaux. Un test échoue si un calcul prévu sur
  GPU passe sur CPU. `--only separation` limite l'exécution à un test.
- `09_train.py` refuse de démarrer tant que les préentraînés sont absents.

### Protection de la carte

Les scripts lancés seuls n'ont **ni verrou de la carte, ni protection thermique, ni contrôle de la
limite de 272 W** : ils peuvent tomber pendant un rendu et chauffer la carte sans surveillance.

- Séparation et découpage : `animeforge voice prepare ID`, qui les passe par la file protégée.
- Autre commande qui calcule : par le lanceur protégé, depuis la racine d'AnimeForge. La commande
  part de `moteur-voix/` ; `--vram` est la VRAM libre exigée en Go (0 sur processeur) ;
  `--une-fois` ne relance pas après une coupure thermique.

```
.venv/bin/python scripts/check-voice-engine.py --vram 24 --une-fois --nom smoke -- python3 scripts/03_smoke_test.py
.venv/bin/python scripts/check-voice-engine.py --vram 24 --une-fois --nom entrainement -- python3 scripts/09_train.py --model NOM
```

**Ne lancez pas encore `app.py` dans Applio :** au démarrage, il télécharge tous les
préentraînés et des exécutables FFmpeg.

## Séparation et découpage (05, 06)

Depuis AnimeForge, `animeforge voice prepare ID` les enchaîne dans la file commune, jamais en
même temps qu'un rendu (voir `docs/api.md`, section Voix). Les scripts seuls ne prennent pas le
verrou de la carte.

- `--scene EMPREINTE` (clé de `scenes.json`) limite à une scène ; sans elle, toutes les scènes.
  `--report FICHIER.json` écrit le résultat. Une scène déjà faite est sautée.
- 05 calcule sur la carte, 06 sur le processeur.
- 06 range les segments acceptés dans `voices/<id>/dataset/`, ceux à écouter dans
  `data/04_speaker/<id>/`, les rejetés dans `data/03_segments/<id>/`.
- 06 s'arrête avec le code 3 quand il lui manque une réponse :
  - **`speakers`** : combien de personnes parlent. Il ne le devine pas : relancez avec
    `--speakers N` ;
  - **`target`** : faute d'extraits de référence, quel groupe est la personne à apprendre.
    La question donne le fichier à écouter et les passages de chaque groupe : relancez avec le
    même `--speakers` et `--target GROUPE`, ou `--target none` si elle n'est pas dans la scène.
- **Limite** : prouvé le 30/12/2026 sur la carte et par la file, avec un extrait fabriqué et
  facile. Les seuils de `config/config.yaml` marqués [à calibrer] restent à régler sur un vrai
  extrait.

## Environnements

| Environnement | Rôle |
|---|---|
| `.venv-prep` | séparation, VAD, empreintes vocales |
| `external/Applio/.venv` | prétraitement, entraînement et inférence RVC |

Chaque backend a son lock dans `config/locks/` : versions et empreintes des paquets,
tag et commit d'Applio, empreintes des modèles.

| Backend | État |
|---|---|
| `cuda` (NVIDIA) | testé |
| `rocm_linux` (AMD, Linux) | testé le 30/12/2026 (RX 7900 XTX) |
| `rocm_windows` (AMD, Windows) | non testé |
| `directml` (AMD ou Intel, Windows) | non testé |
| `cpu` | non testé |

`02_setup.py` refuse d'installer un backend non testé. `--essai` reste accepté : il sert à un
backend décrit en entier qui attend encore son premier essai réussi de `03_smoke_test.py`.

### ROCm sous Linux

```
python scripts/02_setup.py --torch-from VENV [--torch-from VENV] --models-from DOSSIER
python scripts/03_smoke_test.py
```

- PyTorch 2.14.1+rocm7.2, torchvision 0.29.1, torchaudio 2.11.0 ; la demande d'Applio
  (torch 2.11.0) est remplacée à la résolution, son code n'est pas modifié.
- `--torch-from` reprend PyTorch d'un environnement existant par liens physiques (même
  disque). Il donne aussi à uv les dépendances de ces paquets, lues dans leurs `METADATA` :
  le calcul des versions (`--relock` compris) ne télécharge alors ni torch ni triton.
- Sans `--torch-from`, rien qui puisse télécharger PyTorch ROCm (plus de 1 Go) n'est lancé
  sans `--telecharger-torch`.
- `--models-from DOSSIER` lie les modèles déjà présents (`applio/`, `separation/`, `ecapa/`)
  après contrôle des empreintes. ECAPA (étape 06) n'est que lié, jamais téléchargé.
- `config/locks/rocm_linux/*.constraints` : versions éprouvées sur une RX 7900 XTX.
- ONNX Runtime reste sur processeur : les deux tests « ONNX Runtime sur GPU » sont
  affichés « NON TESTABLE » avec leur raison, jamais comptés comme réussis.

## Entraînement

- **VRAM :** fermez navigateur, émulateur et jeux avant de lancer. `09_train.py` limite
  PyTorch à la VRAM libre au démarrage. Sans cette limite, Windows déborde en mémoire
  vive : l'entraînement continue, mais très lentement et sans erreur.
- **Démarrage :** la première étape prend environ 90 s sur RTX 4050, sans rien afficher.
  cuDNN choisit alors ses algorithmes ; les étapes suivantes prennent environ 0,5 s.
- **Batch :** 4, puis 2 si la mémoire manque. Le second essai est annoncé à l'écran.
- **Dataset :** la durée de parole (VAD) est comparée avant et après le prétraitement. Une
  perte de plus de 5 % déclenche une alerte ; les silences retirés sont affichés à part.

## Organisation

- `config/config.yaml` : chemins, seuils et paramètres, tous commentés
- `reports/setup_plan.md` : plan d'installation et écarts constatés
- `external/` : outils tiers (Applio, non modifié)
- `models/` : poids téléchargés et modèles entraînés

Git ne suit pas `voices/`, `data/`, `models/`, `external/` et `logs/` : après un clone,
`02_setup.py` recrée les environnements, et les dossiers de `data/` sont à recréer.
