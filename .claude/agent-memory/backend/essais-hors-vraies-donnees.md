---
name: essais-hors-vraies-donnees
description: le site tourne en installation éditable depuis le dépôt ; tout essai doit viser des dossiers jetables
metadata:
  type: project
---

Le service sert le code du dossier de travail. Toute commande `animeforge account …` ou `serve` lancée sans dossiers jetables agit sur la vraie base avec du code non contrôlé (AF-36 : elle la migre).

**Why:** une migration lancée par un essai ne se défait qu'avec une copie, en perdant les comptes créés depuis.
**How to apply:** exporter `ANIMEFORGE_CONFIG_DIR`, `ANIMEFORGE_PROJECTS` et `ANIMEFORGE_GPU_LOCK` dans chaque commande qui lance l'application, pytest compris. Un essai de `serve` demande aussi `ANIMEFORGE_ADDRESS=127.0.0.1` et des ports libres.
