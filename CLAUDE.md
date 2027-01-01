# AnimeForge

Studio d'animation anime 100 % local, à usage privé. Idée → storyboard → voix → images clés → vidéo → contrôle qualité → agrandissement → musique → montage. Réponds toujours en français. Conception : `docs/architecture.md`.

## Machine

Container LXC non privilégié (ID 400), Ubuntu 24.04, 24 threads, 52 Go de RAM. RX 7900 XTX 24 Go (gfx1100) via `/dev/kfd` et `/dev/dri/renderD128` ; aucun pilote noyau à installer ici. Modèles dans `/srv/models`, projets dans `/srv/projects`.

## Suivi Trello

https://trello.com/b/vvrYqm4N/animeforge : Backlog, Ready, In Progress, In Review, Blocked, Done.

- Cartes « AF-xx · [domaine] titre ». Une seule à la fois, dans l'ordre des numéros AF ; In Progress au début.
- Commencer par l'ÉTAPE 0 de la description. Si sa vérification échoue : s'arrêter, passer la carte en Blocked et expliquer pourquoi en commentaire.
- AC = critères d'acceptation. DoD = conditions pour passer en In Review.
- Tout est prouvé : commentaire (résultat, preuve, commit), puis In Review. Seul Lucas passe une carte en Done.
- Nouvelle carte : numéro AF suivant, une étiquette P0 à P3, une `type:`, une `epic:`, et la même structure (Contexte, Objectif, ÉTAPE 0, AC, DoD, Lié).
- Échéance irréaliste : proposer une date, ne pas la changer.
- Trello inaccessible : continuer et dire quoi mettre à jour.

## Choix techniques

- Python, FastAPI, SQLite. ComfyUI sans interface, par son API. FFmpeg.
- LLM : Qwen4-35B-A3B IQ4_XS, llama.cpp (Vulkan). Images : Anima. Retouche : Qwen-Image-Edit-2511.
- Vidéo : AniSora V3.2, 8 étapes, 832x480, 5 s au plus par plan. Shift 5, score de mouvement 3, descriptions longues au canevas fixe (`describe`).
- Voix : Qwen3-TTS. Musique : ACE-Step 1.5. Bruitages : MMAudio. Finition : SeedVR2, RIFE.
- Agrandissement d'une vidéo (AF-35) : Real-ESRGAN seulement, même cadence, sans RIFE. Contexte et règles : `docs/agrandissement.md`.
- Moteur voix (AF-42) : ML-Anime-Voice, copié dans `moteur-voix/`, piloté par la page Voix (AF-43), composant isolé avec ses propres environnements Python. Ne jamais mêler ses paquets à ceux d'AnimeForge ou de ComfyUI. Sous ROCm, `02_setup.py` se lance avec `--torch-from` : sans lui, uv retélécharge torch.
- Changer un choix demande une mesure et une proposition.

## Invariants

- Un seul gros modèle en VRAM, garanti par `gpu.py` et son verrou ; tous les plans d'une étape avant de changer de modèle.
- Avant de charger un modèle, comparer la VRAM libre au besoin (`vram.py`) : un autre container peut prendre la carte. Ne jamais arrêter un processus qu'AnimeForge n'a pas lancé, sauf ComfyUI par `thermal.py`.
- Tout calcul passe par la protection thermique (`thermal.py`) : pause après 30 s à 106 °C, coupure à 109 °C sur 3 relevés, reprise après 30 s de suite sous 70 °C.
- Les voix passent avant la vidéo : elles fixent la durée des plans.
- Storyboard validé par un schéma. Le LLM cite l'identifiant d'un personnage ; le code ajoute sa description, toujours identique.
- Les images clés sont contrôlées avant toute vidéo. Un refus de vidéo donne sa cause : mouvement ou image clé.
- Un plan en échec n'arrête pas les autres, mais aucun film incomplet n'est monté. Une panne générale arrête tout.
- Chaque modèle est derrière une interface commune, avec une version simulée.
- Suppression automatique (`cleanup.py`) : désactivée tant que Lucas n'a pas confirmé la liste ; au doute, elle garde. Seulement des fichiers de la base, jamais un lien, jamais un dossier.
- Chaque étape finie est enregistrée : reprise après coupure, plan refaisable seul.

## Règles

- Aucun service cloud à l'exécution.
- Interdits : MiniMax H3, HunyuanVideo, comfyui-radeon-turbo (licences). Ne reprendre ni la marque, ni l'interface, ni les visuels de Kling.
- Vérifier noms de fichiers, options et nœuds dans la documentation officielle ou le code installé. Ne rien inventer.
- Ne jamais dire qu'une chose marche sans l'avoir exécutée ; montrer la preuve.
- Demander avant de télécharger plus de 20 Go, ou de supprimer un modèle ou un projet.
- Ne jamais demander un mot de passe ou un jeton : donner la commande à lancer.
- Code simple, tests utiles, un commit par étape qui fonctionne, avec le numéro AF dans le message.
- Travailler en tant que `forge`, jamais root : aucun fichier du projet ne doit appartenir à root.
- GitHub (`origin`, dépôt privé) : après chaque commit dont les tests passent, envoyer `main`. Jamais de push forcé.
- `~/animeforge` est la seule version du projet, et le site tourne depuis ce dossier. Une copie temporaire (`git worktree`) n'est créée que si deux travaux sont vraiment parallèles ; elle est fusionnée puis supprimée à la fin de la mission, sans forcer.
- Jamais de modèle, de clip, de voix, de rendu ni de secret dans le dépôt. Seules images admises : les vignettes de l'interface, `web/public/vignettes/`, et les captures de la documentation, `docs/captures/`, sans information personnelle.

## Équipe

`/equipe AF-xx` lance une mission sur une carte (`.claude/skills/equipe`). La session principale est le chef : elle ne code pas, et elle seule utilise git et Trello, et attribue la carte graphique. Cinq rôles : le chef en choisit 2 ou 3 d'après la carte, 4 au plus, et les annonce avant de les lancer. Chaque fichier a un seul propriétaire :

| Rôle | Possède |
|---|---|
| voix | `moteur-voix/` en entier ; `engines/voice.py`, `engines/fakevoice.py` ; dans `scripts/` : `calibrate-voice.py`, `calibrage_voix.py`, `check-voice.py`, `check-voice-engine.py` ; les tests du moteur voix sauf `test_voice_queue.py` |
| video | le reste de `engines/`, `workflows/`, `comfy.py`, `gpu.py`, `llama.py`, `montage.py`, `thermal.py`, `vram.py` ; le reste de `scripts/` sauf `install-web.sh` ; dans `tests/` : `test_anisora.py`, `test_bench.py`, `test_comfy.py`, `test_coupe_debut.py`, `test_download.py`, `test_essai_1080p.py`, `test_etape1.py`, `test_etape2.py`, `test_fake.py`, `test_gpu.py`, `test_keyframes.py`, `test_llama.py`, `test_qwen4.py`, `test_real.py`, `test_references.py`, `test_thermal.py`, `test_vram.py` |
| backend | le reste de `src/animeforge/` et de `tests/`, `scripts/install-web.sh`, `pyproject.toml`, `docs/api.md`, `docs/securite.md`, `docs/sauvegarde.md`, `docs/depannage.md` |
| designer | `web/`, `docs/design.md`, `docs/utilisation.md`, `docs/captures/` ; appelé seulement si un écran change |
| qualite | `tests/e2e/`, `docs/qualite.md` |
| chef | `CLAUDE.md`, `README.md`, `CHANGELOG.md`, `docs/architecture.md`, `docs/agrandissement.md`, `docs/installation.md`, `docs/moteurs.md`, `docs/moteurs/`, `docs/mesures.md`, `.gitignore`, `.claude/` (chaque agent écrit sa propre mémoire). Les agents proposent le texte des mesures, le chef l'inscrit |

- **Tests du moteur voix** : `test_voix_engine.py`, `test_voice_engine.py`, `test_voice_steps.py` (et `voice_steps_worker.py`), `test_voice_take.py`, `test_voice_take_real.py`, `test_fake_voice.py`, `test_calibrate_voice.py`, `test_voice_queue.py`. Relancés à tout changement de `engines/base.py`, `vram.py`, `gpu.py` ou `thermal.py`, et de `montage.py` quand le son est concerné. video annonce ce changement à voix s'il participe.
- **Fichiers partagés** : la file (`filmqueue.py`, `studio.py`, `voicejobs.py`, `voices.py`) est à backend. Qwen4 et `llama.py` sont à video ; le schéma du storyboard et sa validation (`storyboard.py`) à backend. Si le propriétaire ne participe pas, le chef prête le fichier à un seul agent, l'annonce, et le reprend à la fin.
- **Carte graphique** : un seul agent à la fois, désigné par le chef. Il la rend, VRAM vérifiée, avant que le chef l'attribue à un autre.
- **Vrai site** : ni redémarrage, ni installation, ni essai sur les vraies bases sans l'accord de Lucas. Vaut pour le chef et les cinq rôles. Un redémarrage charge le code du dossier de travail et lance les migrations.
- **Disque** : sous 10 Go libres, STOP. Ne jamais copier `moteur-voix/` ni un environnement. Les tests effacent leurs dossiers.
- Étapes qui se suivent : session simple ou sous-agents. Vraie équipe seulement si des agents travaillent en parallèle.
- Aucun lot n'est commité sans l'accord de qualite, qui juge aussi le résultat produit et ne valide jamais son propre travail. Seul Lucas donne un accord au nom de Lucas.
- Kling sert de référence d'usage (AF-27) : parcours, organisation, densité. Les interdits des Règles restent valables.
- Aucun secret dans `.claude/`, mémoires des agents comprises.

## Commandes utiles

```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # installer
.venv/bin/pytest                                             # tests, sans GPU
.venv/bin/animeforge demo                                    # film factice de 3 plans
.venv/bin/animeforge write "IDÉE"                            # écrire un storyboard avec Qwen4 (--simulate : sans GPU)
.venv/bin/animeforge read PROJET                             # lire un storyboard en français
.venv/bin/animeforge shorten PROJET PLAN N "TEXTE"           # remplacer la réplique N d'un plan trop long
.venv/bin/animeforge split PROJET PLAN                       # mettre sa 2e réplique dans un nouveau plan
.venv/bin/animeforge resume PROJET                           # reprendre un rendu coupé
.venv/bin/animeforge redo PROJET PLAN --from image           # refaire un plan (voice, image, video)
.venv/bin/animeforge status [PROJET]                         # projets, ou prises d'un projet
.venv/bin/animeforge account create                          # compte administrateur ; les autres se créent dans l'app (password, reset, rename, show)
.venv/bin/animeforge cert create                             # autorité et certificat HTTPS (show, renew)
.venv/bin/animeforge serve                                   # interface web, HTTPS 8443, 8080 redirige (--simulate : sans GPU)
.venv/bin/animeforge voice prepare ID [--speakers N]          # séparer et découper les scènes d'une voix (status, answer, run, cancel)
.venv/bin/animeforge cleanup preview                         # ce que la suppression automatique enlèverait, sans rien changer
.venv/bin/python scripts/calibrate-voice.py EXTRAIT N DOSSIER  # comparer les réglages de découpage, sans rien changer
scripts/install-web.sh                                       # compiler l'interface et poser le service
scripts/install-comfyui.sh                                   # installer ou réparer ComfyUI
scripts/install-llamacpp.sh                                  # compiler ou réparer llama-server
scripts/download-models.py start                             # télécharger les modèles (status, stop, verify)
.venv/bin/python scripts/check-llama.py MODELE.gguf GO       # mesurer llama-server sur la carte
.venv/bin/python scripts/check-anisora.py DOSSIER [PLAN]      # animer les images d'AF-06 et mesurer
.venv/bin/python scripts/make-keyframes.py SOURCE DOSSIER NOM=PROJET # images clés d'un storyboard et planche, sans vidéo
.venv/bin/python scripts/check-thermal.py DOSSIER             # éprouver la coupure thermique, seuil abaissé
.venv/bin/python scripts/check-voice-engine.py --vram 24 -- python3 scripts/03_smoke_test.py # test technique du moteur voix, protégé
systemctl status comfyui ; journalctl -u comfyui             # état et journal de ComfyUI
systemctl status animeforge-web ; journalctl -u animeforge-web # état et journal de l'interface
```

`ANIMEFORGE_PROJECTS`, `ANIMEFORGE_GPU_LOCK` et `ANIMEFORGE_CONFIG_DIR` changent le dossier des projets, le verrou, et le dossier du compte et des certificats.
