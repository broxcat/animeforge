# AnimeForge

Un studio d'animation anime qui tourne entièrement sur ta machine, pour un usage privé. Le but : partir d'une idée et arriver à une courte scène animée, avec voix et musique, sans aucun service en ligne pendant le calcul.

Le projet est en construction. Aujourd'hui, il crée de vraies images et de vraies scènes muettes de quelques plans. Voix, musique et vidéos en 1080p viendront ensuite.

![L'Accueil de l'interface](docs/captures/accueil-1440.webp)

![L'écran Générer](docs/captures/generer-1440.webp)

![Le storyboard d'un film, avant validation](docs/captures/film-storyboard-1440.webp)

*Interface avec un compte d'essai. Les images montrées sont les vignettes du projet, dessinées par Anima puis importées.*

## Où en est le projet

| Fonction | État |
|---|---|
| Images anime depuis un texte (Anima) | **Marche**, dans l'interface web, en 480p, 720p ou 1080p et en 8 formats |
| Projets, bibliothèque, personnages, favoris, téléchargement | **Marche**, dans l'interface web |
| Suppression automatique des anciennes créations | **Livrée désactivée** : à activer dans les Réglages après avoir vu la liste |
| Comptes (un administrateur, des utilisateurs), créations séparées par compte, HTTPS, protection contre la chaleur | **Marche** |
| Crédits par compte et file partagée : coût affiché avant de lancer, recharge et prix réglés par l'administrateur (AF-38) | **Marche** avec des moteurs simulés ; pas encore essayé sur la vraie carte |
| Pages Administration (comptes, crédits, prix, file, activité) et Compte (AF-39) | **Marche** sur une instance d'essai |
| Scène muette depuis une idée (Qwen4, Anima, AniSora) | **Marche**, dans l'écran Films. Tu valides le storyboard, puis choisis une image sur trois par plan. En 832x480. Personnages et objets changent encore d'un plan à l'autre |
| File commune, pause, reprise après une coupure | **Marche**, éprouvé en coupant un vrai rendu |
| Film avec voix et musique (`demo`) | **Factice** : moteurs simulés, pour éprouver la chaîne complète |
| Extraire la voix d'un personnage : séparation, découpage, tri par personne (AF-42) | **Marche** au terminal et sur une instance d'essai de la page Voix (AF-43, administrateur seulement), sur des extraits fabriqués. Seuils à régler sur de vrais extraits |
| Voix jouées dans un film, musique | Pas encore |
| Agrandissement (vidéos en 1080p, 2K, 4K) | Pas encore. SeedVR2 essayé sur des images seulement (AF-32), jamais sur une vidéo |
| Bruitages | Pas encore. Modèle choisi, pas téléchargé |
| Retouche d'image, planches de référence | À l'essai (AF-15), par scripts seulement. Pas dans l'application |
| Vidéo seule, Timeline, Canvas et Agent dans l'interface | Pas encore : grisés « À venir » |

## Matériel

Le projet est écrit et mesuré pour une seule machine : une carte AMD RX 7900 XTX (24 Go), 24 threads, 52 Go de RAM, dans un container Ubuntu 24.04. Il faut environ 100 Go pour les modèles et 17 Go pour ComfyUI. Aucune autre carte n'a été essayée.

## Démarrage rapide

Pour essayer sans carte graphique ni modèle, avec un film factice écrit dans un dossier jetable :

```
sudo apt install git ffmpeg python3-venv
git clone ADRESSE_DU_DEPOT animeforge
cd animeforge
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
essai=$(mktemp -d)
ANIMEFORGE_PROJECTS=$essai ANIMEFORGE_GPU_LOCK=$essai/gpu.lock .venv/bin/animeforge demo
```

Le dépôt est privé : il faut une clé autorisée sur GitHub. La dernière ligne donne le chemin du film, 3 plans faits par des moteurs simulés. Sans les deux variables, `demo` écrirait dans les vrais projets, `/srv/projects`.

Pour l'installation complète : [docs/installation.md](docs/installation.md).

## Au quotidien

L'interface est sur `https://192.168.0.128:8443`, depuis le réseau local seulement.

Dans le container, depuis `~/animeforge` :

```
.venv/bin/animeforge write "UNE IDÉE"             # écrire un storyboard (attend son tour dans la file)
.venv/bin/animeforge read PROJET                  # le relire en français
# continuer un film ; il s'arrête pour tes accords, sauf avec --auto
.venv/bin/animeforge resume PROJET
.venv/bin/animeforge status                       # lister les projets
systemctl status animeforge-web comfyui           # état de l'interface et de ComfyUI
journalctl -u animeforge-web -n 50                # derniers messages de l'interface
.venv/bin/animeforge account reset                # mot de passe oublié
```

## Documentation

| Je veux… | Document |
|---|---|
| installer | [docs/installation.md](docs/installation.md) |
| utiliser l'interface | [docs/utilisation.md](docs/utilisation.md) |
| résoudre un problème, revenir à une version précédente | [docs/depannage.md](docs/depannage.md) |
| sauvegarder et restaurer | [docs/sauvegarde.md](docs/sauvegarde.md) |
| gérer les comptes, installer le certificat | [docs/securite.md](docs/securite.md) |
| connaître les modèles, réglages et licences | [docs/moteurs.md](docs/moteurs.md) |
| savoir ce qui a été mesuré et ce qui a échoué | [voix](docs/moteurs/voix.md), [images et vidéos](docs/moteurs/video.md) |
| comprendre la conception | [docs/architecture.md](docs/architecture.md) |
| appeler l'API | [docs/api.md](docs/api.md) |
| voir les mesures | [docs/mesures.md](docs/mesures.md) |
| voir ce qui a changé | [CHANGELOG.md](CHANGELOG.md) |

Pour développer : [CLAUDE.md](CLAUDE.md) (règles du projet), [docs/design.md](docs/design.md) (interface) et [docs/qualite.md](docs/qualite.md) (contrôles). Le suivi est sur [Trello](https://trello.com/b/vvrYqm4N/animeforge).
