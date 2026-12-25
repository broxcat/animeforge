# AnimeForge

Studio d'animation anime 100 % local, à usage privé. Conception : `docs/architecture.md`.

État : squelette avec moteurs simulés. Aucun vrai modèle n'est encore branché.

```
sudo apt install git ffmpeg python3-venv
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/animeforge demo
```

`demo` écrit un film factice de 3 plans dans `/srv/projects`. Voir `animeforge --help` pour les autres commandes.
