# AnimeForge

Studio d'animation anime 100 % local, à usage privé. Conception : `docs/architecture.md`.

État : l'interface web crée de vraies images avec Anima. La chaîne de rendu des films utilise encore des moteurs simulés.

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
scripts/install-web.sh
.venv/bin/animeforge password && sudo systemctl restart animeforge-web
```

Elle répond sur le port 8080 du container, depuis le réseau local seulement.
