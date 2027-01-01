---
name: controle-agrandissement-af35
description: AF-35 phase A (01/01/2027) - contrôle de l'outil d'essai et de la page avant la carte ; couleurs prouvées par trois chemins, défauts trouvés seulement avec des fichiers réalistes
metadata:
  type: project
---

Outil et page de `/srv/projects/af35-essai` contrôlés sur processeur ; mes scripts sont dans `qualite/` de ce dossier (`mien.py` : réseaux réécrits sans spandrel).

- L'éclaircissement des aplats vient des modèles, pas de l'outil : même chiffre avec le programme ncnn officiel, lancé sur processeur par `VK_ICD_FILENAMES=.../lvp_icd.json` (llvmpipe), donc sans toucher la carte. Sur de vraies zones unies du film, l'effet est de 0 à 4 niveaux, loin des 19 d'un aplat artificiel.
- Un .mkv avec chapitres, extrait en .mp4, gagne une piste `bin_data` : le dépôt échouait. Un .mkv d'essai sans chapitres ne le montre pas.
- Son décalé quand la vidéo ne commence pas à 0 ; division par zéro du scintillement sur une image immobile.
- Limite d'essais du mot de passe contournée par des demandes retenues au dernier octet, puis lâchées ensemble.

**Why:** tous ces défauts échappaient aux épreuves de video, faites avec des fichiers trop simples.
**How to apply:** en phase B, rejouer avec chapitres, polices, départ non nul, image immobile, fichier abîmé, et la course des mots de passe. Voir [[controle-video-pieges]], [[controle-1080p-af32]].

Dans un essai Playwright : `wait_for_function` échoue sous une CSP stricte, et `source` ou `a` dans `evaluate` désigne la variable de la page, pas l'élément.

Second contrôle, le même soir, sur la carte : accepté. Mes vitesses à 5 % près de celles de video, fichiers de même taille. Méthode à reprendre :
- `qualite/carte.sh NOM GO COMMANDE` : attend verrou libre et 10 min sans ligne au journal du site, coupe à 55 s, cherche `GpuBusy`. Le site attend 30 s puis reprend quand le verrou est pris (`waits` dans `studio.py`) : seul le journal dit « en échec ». Vérifier la base avant de parler d'échec.
- Une nouvelle taille d'image lance un long réglage MIOpen : `MIOPEN_FIND_MODE=FAST` pour les essais de tuiles ; l'écart moyen de 0,05 à 0,2 niveau vient alors du calcul, pas d'un raccord (même valeur loin du raccord).
- HEVC et AV1 VAAPI ajoutent une bande noire même en 1920x1080 exact, pas seulement en 1872x1080.
- Extrait d'un fichier au son AAC à 23,976 ou 24 : la première image est perdue par la page (59 sur 60).
