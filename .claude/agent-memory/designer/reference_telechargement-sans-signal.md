---
name: telechargement-sans-signal
description: Aucun événement du navigateur ne dit qu'une iframe est devenue un téléchargement ; préparer côté serveur d'abord
metadata:
  type: reference
---
Vérifié dans Chromium 1260 le 26/12/2026 : ni load, ni navigation API, ni PerformanceObserver ne signalent qu'une iframe est devenue un téléchargement. La retirer après un délai peut donc couper un gros fichier.
Solution retenue : `POST /api/media/downloads`, puis un lien `download` hors de la page. Voir aussi [[essais-designer]].
