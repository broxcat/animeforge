---
name: af35-agrandissement-essai
description: AF-35, agrandissement Real-ESRGAN - pièges trouvés en mesurant (phase A) et en construisant le moteur (phase B, 01/01/2027)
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

Phase B, moteur écrit et essayé sur la carte le 01/01/2027. Outils : `outils-b/moteur.py` (vrai moteur, dossier jetable), `outils-b/attendre.sh` (attend site, verrou, VRAM, fils occupés). Pièges :
- Mesurer la vitesse en régime établi : sur un extrait court, la fin de l'encodage x264 fausse l'écart (88 % au lieu de 98, 8 au lieu de 5).
- `uptime` garde la trace de l'essai précédent : mesurer les fils occupés sur 2 s dans `/proc/stat`. Prévenir l'équipe avant une série.
- `sources-b/long1080.mp4` est une MIRE : bonne pour la vitesse, fausse pour les tailles de fichier.
- Un .mkv recopie la cadence moyenne du premier morceau ; `-r` en copie n'y change rien. Il faut une durée sur la dernière image (`setts=pts=PTS:dts=DTS:duration=N` ; sans pts ni dts explicites, setts écrase les instants). Ne se voit qu'en vraie taille d'image.
- MIOpen écrit chaque réglage fini : arrêt et reprise sans perte, sauf le réglage en cours, le dernier étant le plus long.
- Un test sans carte peut lire la vraie VRAM : fausse carte par `read_vram.__defaults__`.

**Why:** chacun de ces pièges a donné un résultat faux qui avait l'air normal.
**How to apply:** relire avant de toucher au moteur ou de mesurer. Aucune vidéo de prises de vues réelles n'existe sur la machine : demander à Lucas. Voir [[epreuves-comfyui-cache]], [[seuils-thermiques-banc]].

**Assemblage (01/01/2027)** : site d'essai avec le vrai moteur par `/srv/projects/af35-essai/outils-b/site-essai.py` (seuils abaissés en dernier argument ; ComfyUI du site en lecture seule). Piège : l'instance de qualite (`tests/e2e/instance.py`) remplace `thermal._guard` par des capteurs simulés ; avec un vrai calcul, remettre un vrai `thermal.Guard`, sinon rien ne protège la carte.

**Place et cadence (02/01/2027)** :
- Fabriquer un fichier qui dérive : `-fps_mode passthrough` ne suffit pas, il faut aussi `-enc_time_base:v demux`, sinon FFmpeg recale les instants et la dérive disparaît. Toujours comparer les instants à l'original.
- `/srv/projects/af46-essai/videos/episode1.mkv` est une MIRE : 0,224 bit par pixel en 4K, contre 0,05 à 0,09 pour des films. Ne pas caler la taille montrée dessus, seulement vérifier que la place exigée la couvre.
- Après une coupure de courant, un morceau peut porter son nom définitif et être tronqué (renommé avant d'être sur le disque) : `chunk_ok` le refuse, et `media.settle` l'évite depuis le 02/01. Un nouveau relevé (`scan`) qui change la cadence rend tous les morceaux invalides : reprendre avec l'ancien relevé.
- Le disque a deux vitesses : `fsync` de 180 Mo en 0,2 s ou en 2,9 s d'une série à l'autre. Mesurer plusieurs séries avant d'annoncer un coût.

**Disque (02/01/2027, 13:50 UTC)** :
- `df` ment : les disques du container sont dans une réserve commune de l'hôte (pool LVM thin `pve-data`, 363 Gio pour 450 promis). ENOSPC et « disk I/O error » avec plus de 27 Go affichés libres. Cause probable, à confirmer par `lvs` sur l'hôte. Mes séries de mesures avaient écrit plus de 109 Go : compter les écritures totales avant une série, pas seulement la place.
- Essais sans écrire sur le disque : `TMPDIR=/dev/shm` et `--basetemp=/dev/shm/...`.
- Un gros `fsync` final bloque la base 6 à 17 s. Étaler : pause de FFmpeg (SIGSTOP), vidage tous les 16 Mo, repos de 25 %. `+faststart` réécrit tout le fichier : `-moov_size` garde la place de l'index.
- Taille d'une sortie : le débit de la source ne dit rien ; réencoder quelques passages (x264 crf 16) sépare calme et action. 8 passages ne suffisent pas sur 24 min, 24 oui.
- Une mutation « détectée » en moins d'une seconde avec `-x` peut n'être qu'un essai déjà en échec : toujours un témoin.


**Fourchette de taille et gel (02/01/2027, soir)** :
- RELIRE CETTE NOTE AVANT D'ÉCRIRE UN BILAN : j'ai annoncé « vidéo réelle » pour `episode1.mkv`, qui est une mire bruitée, alors que c'était écrit plus haut. Regarder une image de chaque source avant de la nommer.
- Peser par un agrandissement classique vers la taille visée (x264 crf 16 ; en 4K `-qp 18 -bf 0`, comme VAAPI en CQP), première image à part, prévoit bien mieux que peser la source.
- Ce qui trompe la pesée : un décor net qui glisse (réel jusqu'à 2 fois la prévision), le grain (réel jusqu'à 4 fois moins). Un jeu d'essai fait seulement de nos plans 832x480 ne montre ni l'un ni l'autre.
- Banc du gel : morceau dans `/dev/shm`, sortie et site d'essai sur le même disque. L'ancien code fige 6 s même quand le disque est rapide.
- Outils et mesures : `mes.py`, `pese.py`, `juge.py`, `gel5.py`, `mes.jsonl`, `pese.json`, dans `/srv/projects/af35-essai/outils-b/taille-gel/`.
