# AnimeForge

Studio d'animation anime 100 % local, à usage privé. Conception : `docs/architecture.md`.

État : l'interface web crée de vraies images avec Anima. Qwen4 écrit de vrais storyboards depuis une idée (`animeforge write "idée"`, puis `animeforge read PROJET`). La chaîne de rendu des films utilise encore des moteurs simulés.

```
sudo apt install git ffmpeg python3-venv
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/animeforge demo
```

`scripts/install-comfyui.sh` installe ComfyUI et PyTorch ROCm (17 Go sur la racine).
`scripts/install-llamacpp.sh` compile llama-server avec Vulkan (moins de 1 Go).

`demo` écrit un film factice de 3 plans dans `/srv/projects`. Voir `animeforge --help` pour les autres commandes.

## Interface web

```
.venv/bin/animeforge account create
.venv/bin/animeforge cert create
scripts/install-web.sh
```

Elle répond sur `https://192.168.0.128:8443`, depuis le réseau local seulement ; le port 8080 ne fait qu'y renvoyer. Installer le certificat sur les appareils, gérer le compte, revenir à l'ancienne version : `docs/https.md`.
