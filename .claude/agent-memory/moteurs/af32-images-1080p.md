---
name: af32-images-1080p
description: AF-32 - Lucas a choisi Anima direct en 1080p (b) ; SeedVR2 refusé pour les images ; « solo » marche 2 fois sur 3 ; faux manque de VRAM entre deux images
metadata:
  type: project
---

Lucas a retenu le 28/12/2026 le calcul direct en 1080p par Anima, et juge que figurants et reflets ne sont pas des doubles. SeedVR2 3B efface taches de rousseur et petits bijoux : non retenu pour les images. « solo » en tête du texte a retiré les passants de 2 images sur 3, pas les reflets de vitrines ; « no humans » : utilité non montrée.

**Why:** la même perte de détails est à craindre sur l'agrandissement des vidéos, non essayé. Le contrôle de VRAM avant chaque image, juste en test simulé, a échoué sur la vraie carte : le compteur du pilote baisse jusqu'à 0,5 s après ComfyUI.
**How to apply:** tout nouveau contrôle de VRAM entre deux calculs doit être essayé sur la carte, avec une petite demande puis une grande, sans pause. Pour une vidéo agrandie, vérifier d'abord les petits détails du visage. Chiffres : docs/mesures.md. Voir [[epreuves-comfyui-cache]], [[format-video-choisi]].
