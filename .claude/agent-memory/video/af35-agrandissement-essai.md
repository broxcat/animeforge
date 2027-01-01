---
name: af35-agrandissement-essai
description: AF-35 phase A - lots 1 et 2 mesurés le 01/01/2027, attend le choix de Lucas ; pièges trouvés en mesurant l'agrandissement et l'encodage
metadata:
  type: project
---

Lots 1 et 2 mesurés le 01/01/2027 dans `/srv/projects/af35-essai`. Outils : `outils/protege.sh NOM GO COMMANDE`, `outils/serie.sh N`, `outils/serie-encodage.sh`, `outils/bilan.py` (tableaux et page), `outils/page.sh start|stop`. Brut : `rapports/`, `sorties/*/*.json`, `journaux/`. Défaut des images réelles non choisi : aucun extrait réel déposé.

Pièges rencontrés :
- SSIM et PSNR de FFmpeg entre un .mp4 et du brut : sans `settb` commun, les images sont décalées et tout donne 10 dB. Toujours essayer d'abord un témoin sans perte (infini attendu).
- Couper un extrait sans `-fps_mode passthrough` rend régulière une cadence variable, en doublant des images, sans rien dire.
- `Referrer-Policy: no-referrer` rend l'origine « null » : un contrôle d'origine refuse alors le formulaire.
- `/dev/shm/af35-video` est effacé : refaire les maîtres bruts avant l'essai VAAPI.
- Un extrait tiré d'un .mkv : enlever chapitres, métadonnées et code temporel (pistes en trop), et remettre la cadence en fraction exacte, car ses instants sont arrondis à la milliseconde.
- Tuiles : la marge officielle de 10 laisse une couture (jusqu'à 80 niveaux pour x2plus). Marges mesurées : 32 pour les légers, 64 x4plus-anime, 96 x4plus, 128 x2plus.
- Débruitage de general : 0,5 par défaut dans l'outil officiel, mélange des poids [d, 1-d].
- Écart de couleur : vient du modèle ; 0 à +4 niveaux sur de vraies images (qualite), bien plus sur des aplats fabriqués. Ne pas citer les aplats comme l'effet sur un film.
- MIOpen (ROCm) cherche un réglage à chaque nouvelle taille d'image : jusqu'à 798 s avant la première image (x4plus-anime en entrée 1080p), ensuite gardé dans `~/.config/miopen` et `~/.cache/miopen`. `MIOPEN_FIND_MODE=FAST` : moins d'une seconde, mais 12 à 26 % plus lent.
- AV1 VAAPI : la qualité se règle par `-global_quality`, `-qp` est ignoré sans erreur. HEVC et AV1 VAAPI décodent plus grand que la taille annoncée (1872x1080 devient 1920x1088 ou 1920x1082) : bande noire visible. H.264 VAAPI est juste.
- Ne pas mettre `timeout` autour d'une série protégée, ni modifier un script pendant qu'il tourne.
- Le vrai site prend la carte entre deux mesures et ComfyUI la garde 5 min : voir qui tient la VRAM avant de parler de programme extérieur.

À régler dans le moteur de la phase B, laissé tel quel dans l'outil d'essai (trouvé par qualite) :
- son décalé si la vidéo source ne commence pas à 0 ;
- fichier abîmé accepté, car le nombre d'images attendu est lu dans ce même fichier ;
- titre et métadonnées du fichier perdus ;
- cadence variable refusée : garder les horodatages.

**Why:** chacun de ces pièges a donné un résultat faux qui avait l'air normal.
**How to apply:** relire avant d'écrire le moteur de la phase B. Aucune vidéo de prises de vues réelles n'existe sur la machine : demander à Lucas. Voir [[epreuves-comfyui-cache]], [[seuils-thermiques-banc]].
