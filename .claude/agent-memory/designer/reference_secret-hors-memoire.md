---
name: secret-hors-memoire
description: React garde une copie d'un texte affiché puis retiré ; comment l'éviter et comment le prouver
metadata:
  type: reference
---
Mesuré le 28/12/2026 (AF-36, Chromium 1260) : un secret rendu par React reste en mémoire après la fermeture de sa boîte. Écrit par `textContent` et effacé de l'objet à la fermeture, il n'y est plus.
Preuve : CDP `HeapProfiler.collectGarbage`, puis `takeHeapSnapshot`, et chercher le texte.
Autre piège : un `dialog` dont la fermeture est refusée se ferme quand même au deuxième Échap ; il faut le rouvrir dans `onClose`. Voir aussi [[essais-designer]].
