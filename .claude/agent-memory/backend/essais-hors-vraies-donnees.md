---
name: essais-hors-vraies-donnees
description: le site tourne en installation éditable depuis le dépôt ; tout essai doit viser des dossiers jetables
metadata:
  type: project
---

Le service sert le code du dossier de travail. Toute commande `animeforge account …` ou `serve` lancée sans dossiers jetables agit sur la vraie base avec du code non contrôlé (AF-36 : elle la migre).

**Why:** une migration lancée par un essai ne se défait qu'avec une copie, en perdant les comptes créés depuis.
**How to apply:** exporter `ANIMEFORGE_CONFIG_DIR`, `ANIMEFORGE_PROJECTS`, `ANIMEFORGE_GPU_LOCK` et `ANIMEFORGE_BACKUPS` dans chaque commande qui lance l'application, pytest compris. Un essai de `serve` demande aussi `ANIMEFORGE_ADDRESS=127.0.0.1` et des ports libres.

Depuis AF-37, les commandes de projet (`status`, `read`, `demo`...) lisent les comptes et **migrent** la base visée.

Pièges des tests : avec `TestClient`, `/api/events` ne se termine jamais (à essayer par le vrai serveur, `test_https.py`) ; un second `with` sur la même application redémarre le service et efface les ZIP prêts.
Sans « with », chaque requête de TestClient a sa propre boucle : pour des requêtes simultanées qui passent par un verrou asyncio (ZIP, imports), entrer le client par « with » ou appeler l'application en ASGI dans un seul asyncio.run (tests/test_owned.py).
