# Installer AnimeForge

Depuis un container Ubuntu 24.04 vide jusqu'à l'interface web.

**À savoir :**

- L'installation complète depuis un container vide **n'a jamais été rejouée**. Chaque étape a servi à installer la machine actuelle, les 25 et 26/12/2026. Leur enchaînement sur une machine neuve n'est pas essayé.
- Seule carte essayée : RX 7900 XTX. Le script de llama.cpp en refuse une autre.
- Les scripts supposent l'utilisateur `forge` et le dossier `/home/forge`.
- L'adresse `192.168.0.128` est écrite dans le code. Une autre adresse n'est pas prévue ni essayée.

Voir aussi : [moteurs](moteurs.md), [sécurité](securite.md), [dépannage](depannage.md), [sauvegarde](sauvegarde.md).

## Place et durée

| Quoi | Place | Durée |
|---|---|---|
| ComfyUI et PyTorch ROCm | 17 Go sur la racine ; le script demande 25 Go libres avant d'installer PyTorch | 14 min au plus, d'après les dates des fichiers |
| llama.cpp | 0,64 Go sur la racine ; 5 Go libres demandés | environ 5 min, d'après les dates des fichiers |
| Modèles | 132,7 Go sur `/srv/models`, plus 30 Go que le script garde libres | 2 h 31 pour les 101,7 premiers Go, à 11 Mo/s environ |
| AnimeForge (`.venv`) | 0,24 Go | non mesurée |
| Node et `web/node_modules` | 0,37 Go | non mesurée |

Il faut donc environ 163 Go libres sur `/srv/models`. Les durées de téléchargement dépendent de la connexion.

## 1. Ce que l'hôte doit fournir

La configuration de l'hôte n'est pas dans ce dépôt, et ne se voit pas depuis le container. Voici ce que le container doit recevoir :

- Le pilote `amdgpu`, chargé par le noyau de l'hôte. Rien à installer côté noyau dans le container. Noyau actuel : 7.0.14-36-pve.
- `/dev/kfd` et `/dev/dri/renderD128`, en lecture et écriture pour le groupe `render` du container.
- `/srv/models` et `/srv/projects` : deux volumes montés, qui appartiennent à `forge`.
- Un accès à Internet pendant l'installation.
- La RAM : 52 Go, la seule taille essayée. ComfyUI en a pris jusqu'à 39,5 Go avec les réglages actuels.

Avec Proxmox, un périphérique se passe par une ligne `dev0: /dev/kfd,gid=GID` dans la configuration du container, où `GID` est celui du groupe `render` du container. **Non essayé** sous cette forme. Référence : https://pve.proxmox.com/pve-docs/pct.conf.5.html

## 2. L'utilisateur `forge`

En root, dans le container :

```
adduser forge
usermod -aG sudo,render forge
chown forge:forge /srv/models /srv/projects
```

Ensuite, tout se fait en tant que `forge`, jamais en root. Les scripts appellent `sudo` eux-mêmes quand il le faut. Ouvre une nouvelle session pour que les groupes soient pris en compte.

Contrôle :

```
id
ls -l /dev/kfd /dev/dri/renderD128
cat /sys/class/drm/renderD128/device/mem_info_vram_total
```

On doit voir le groupe `render`, puis deux périphériques `crw-rw---- root render`, puis `25753026560`.

## 3. Les paquets

```
sudo apt update
sudo apt install git ffmpeg python3-venv curl xz-utils openssl iproute2
```

Les scripts ajoutent seuls ce qui leur manque : `libatomic1` pour PyTorch, puis le compilateur, CMake et Vulkan pour llama.cpp.

## 4. Le dépôt et Python

Le dépôt est privé : le container a besoin d'une clé SSH autorisée sur GitHub.

```
cd ~
git clone ADRESSE_DU_DEPOT animeforge
cd ~/animeforge
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

Les versions de ces paquets Python ne sont pas toutes figées : une installation neuve peut en prendre de plus récentes.

Premier contrôle, sans carte graphique ni modèle, dans un dossier jetable :

```
essai=$(mktemp -d)
ANIMEFORGE_PROJECTS=$essai ANIMEFORGE_GPU_LOCK=$essai/gpu.lock .venv/bin/animeforge demo
```

La dernière ligne doit être `Film : …/film-0-1.mp4`. Durée : 3 s. C'est un film factice, fait par des moteurs simulés.

## 5. ComfyUI

```
scripts/install-comfyui.sh
```

Le script vérifie l'accès à la carte, installe ComfyUI et PyTorch ROCm en versions figées, fait un petit calcul sur la carte, puis pose le service `comfyui`.

On doit voir passer :

- `utilisateur forge, GPU accessible` ;
- `commit 908b255d…` ;
- `2.14.1+rocm7.2 | AMD Radeon RX 7900 XTX | écart GPU/CPU …` ;
- à la fin, une ligne JSON qui contient `"comfyui_version": "0.50.0"`.

On peut le relancer. ComfyUI ne redémarre que si quelque chose a changé ; ne le fais pas pendant un calcul.

Si le script de ComfyUI ou celui de llama.cpp s'arrête sur l'un de ces messages, la carte n'arrive pas jusqu'à `forge` :

- `forge n'a pas accès à /dev/kfd` ou `/dev/dri/renderD128` : reprends les étapes 1 et 2, puis ouvre une nouvelle session ;
- `PyTorch ne voit pas le GPU` : même contrôle ;
- `Vulkan ne voit pas la RX 7900 XTX` : même contrôle, puis `vulkaninfo --summary`, qui doit citer la carte et Mesa.

Ces trois pannes n'ont pas été provoquées : les solutions sont **non essayées**.

## 6. llama.cpp

```
scripts/install-llamacpp.sh
```

Le script compile `llama-server` avec Vulkan. Il ne crée aucun service.

On doit voir passer `Vulkan voit la RX 7900 XTX`, `commit 237d0448…`, puis, à la fin, une ligne `Vulkan0: … RX 7900 XTX …`. Relancé, il répond `déjà compilé, rien à faire`.

## 7. Les modèles

41 fichiers, 132,7 Go. La liste est figée dans `scripts/models.json` ; le script ne télécharge rien d'autre. Lis d'abord les licences dans [moteurs](moteurs.md).

```
scripts/download-models.py start
scripts/download-models.py status
```

- `start` travaille en tâche de fond. Il continue si tu fermes la session, mais pas après un redémarrage du container : relance alors `start`, il reprend au même octet.
- `status` doit afficher `132.7 sur 132.7 Go`, avec `vérifié` devant chaque gros fichier. Il ne montre pas les fichiers de moins de 10 Mo.
- La dernière ligne du journal, `/srv/models/download.log`, doit être `TERMINÉ : 41 fichiers vérifiés`.
- `scripts/download-models.py stop` arrête le téléchargement.

Le SHA-256 de chaque fichier est vérifié à l'arrivée. Pour tout recalculer plus tard :

```
scripts/download-models.py verify
```

Chaque ligne doit commencer par `ok`. La commande relit 132,7 Go ; sa durée n'est pas mesurée. Ne la lance pas pendant un calcul : elle remplit la RAM de copies de fichiers, ce qui ralentit le chargement des modèles.

## 8. Les tests

```
.venv/bin/pytest
```

Tous doivent passer. Durée : 1 min 40. Ils n'utilisent pas la carte, et marchent avant la compilation de l'interface : 571 réussis le 26/12/2026, sur une copie sans interface compilée.

Les tests dans un vrai navigateur sont à part : voir [qualité](qualite.md).

## 9. Le compte et le certificat

```
.venv/bin/animeforge account create
.venv/bin/animeforge cert create
```

La première commande demande un identifiant et un mot de passe, puis répond `Compte créé.` La seconde répond `Autorité créée.`, puis donne le fichier à copier sur les appareils et ses empreintes.

Règles du mot de passe et installation du certificat sur les appareils : [sécurité](securite.md).

Pour reprendre les données d'une ancienne machine, ne crée ni compte ni certificat : suis [sauvegarde](sauvegarde.md).

## 10. L'interface web

```
scripts/install-web.sh
```

Le script contrôle le compte, le certificat et les ports, essaie la nouvelle version à part, télécharge Node, compile l'interface, puis pose le service `animeforge-web`.

On doit voir `Démarrage d'essai réussi.`, puis, à la fin, `Interface : https://192.168.0.128:8443`.

## 11. Contrôles finaux

```
systemctl is-active comfyui animeforge-web
systemctl is-enabled comfyui animeforge-web
curl -s http://127.0.0.1:8188/api/system_stats
/home/forge/llama.cpp/build/bin/llama-server --list-devices
scripts/download-models.py status
```

On doit voir deux fois `active`, deux fois `enabled`, la version de ComfyUI, la carte, et `132.7 sur 132.7 Go`.

Puis deux essais qui utilisent la carte, l'un après l'autre :

1. **Une image** : ouvre `https://192.168.0.128:8443`, connecte-toi et génère une image en 720p. Compte une vingtaine de secondes pour la première, puis 3 à 4 s par image.
2. **Un storyboard** : `.venv/bin/animeforge write "IDÉE"`. Compte 50 s à 1 min 40. La commande crée un vrai projet dans `/srv/projects`. Attends 5 min après la dernière image : le site garde la carte pendant ce temps, et la commande serait refusée.

En cas d'erreur : [dépannage](depannage.md).
