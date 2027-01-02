# Images et vidéos : ce qu'on sait

À lire par l'agent `video` au départ. Il propose ses ajouts à la fin, avec leur source ; le chef les inscrit. Rien sans source : sinon, « non mesuré ». État au 01/01/2027. Agrandissement d'une vidéo : lire aussi [agrandissement](../agrandissement.md). Détail : [mesures](../mesures.md). Versions, modèles et licences : [moteurs](../moteurs.md).

## Faits mesurés

| Calcul | Temps | VRAM au plus haut | Source |
|---|---|---|---|
| Image Anima 1248x720 | 3,4 à 3,6 s ; la première 8 à 21 s | 12,4 Go | mesures, AF-06 et AF-32 |
| Image Anima 1920x1080, 272 W | 8,5 à 9 s ; la première 24 à 26 s | 22,4 Go ; 24,5 Go en 21:9 | mesures, AF-32 |
| Vidéo AniSora 832x480, 2 s | 114 s ; la première 168 s | 17,9 Go | mesures, AF-10 |
| Vidéo AniSora 832x480, 4 s | 290 s ; la première 365 s | 19,5 Go | mesures, AF-08 |
| Vidéo AniSora 832x480, 5 s | 439 s ; la première 536 s | 20,2 Go | mesures, AF-10 |
| Vidéo AniSora 1280x720, un essai | 34 min | 22,3 Go | mesures, AF-07 |
| Image agrandie par SeedVR2 3B, 720p vers 1080p | 5,9 s | 25,7 Go, carte pleine | mesures, AF-32 |
| Storyboard Qwen4, commande entière | 49 à 100 s, un ou deux essais | 21,3 Go | mesures, AF-09 |
| Scène de 30 s, images et vidéos | 39 min avec une prise, 117 min avec trois : calcul, pas une mesure | | mesures, AF-08 |

- **20 plans de suite** : 20 réussis, ni dérive, ni fuite de VRAM. 107 °C au plus, à 303 W. (AF-08)
- **272 W au lieu de 303 W** : 2 % plus lent, point chaud plus bas de 3 à 4 °C, mêmes fichiers. (AF-09)
- **Même graine, même fichier**, à l'octet, pour Anima et AniSora. (AF-06, AF-07)
- **Reprise après kill -9** : rien de fini n'est refait, la prise coupée est identique. (AF-10)

## Réglages retenus

| Réglage | Valeur | Source |
|---|---|---|
| Anima | Turbo v1.2, 10 étapes, CFG 1, `euler`, `simple` ; textes en anglais | moteurs |
| Images 1080p | calcul direct au multiple de 16, puis recadrage ; choix de Lucas | mesures, AF-32 |
| Images clés d'un film | 1248x720 | mesures, AF-32 |
| AniSora V3.2 | 832x480, 16 images/s, 5 s au plus, 8 étapes (3 HIGH, 5 LOW), CFG 1, shift 5, `uni_pc_bh2`, mouvement 3, descriptions longues (`describe`) | mesures, AF-07 ; choix de Lucas |
| Qwen4 | contexte 16384, température 0,3, réflexion de 3000 tokens, schéma imposé | mesures, AF-09 |
| VRAM libre exigée | Anima 13 Go (15 à 24,3 en 1080p), AniSora 21 Go, Qwen4 20,8 Go | moteurs |
| Agrandissement d'une vidéo (AF-35) | Real-ESRGAN seulement, modèles et résolutions au choix ; même cadence et même nombre d'images, sans RIFE | carte AF-35, Lucas |

## Échecs déjà rencontrés

**Modèles**
- **1280x720 direct** : 7 fois plus long, écarté par Lucas. Ne plus l'essayer. (AF-07)
- **SeedVR2 sur des images** : efface taches de rousseur et petits bijoux. Non retenu pour les images ; même risque à vérifier sur la vidéo. (AF-32)
- **Début figé** : ni l'ordre du texte, ni le score de mouvement, ni les étapes HIGH ne le changent ; couper avant le geste marche, mais prend la place des répliques. (AF-15)
- **Petits détails du visage** : effacés par le VAE d'AniSora ; aucun réglage ne les garde à cette taille. (AF-15)
- **Ajouter un personnage avec Qwen-Image-Edit** : 0 sur 15 à l'aveugle en automatique, 1 sur 15 avec un rectangle. Redessiner la pièce sous un autre angle marche : 4 sur 5. (AF-15)
- **Constance d'un personnage** : visage, âge et taille changent d'une image à l'autre avec le texte seul. (AF-09)
- **Textes** : le français est mal suivi par Anima (AF-27) ; nommer ce qu'on ne veut pas le fait dessiner ; « empty » vide la pièce (AF-15) ; « solo » retire les passants, pas les reflets (AF-32).
- **Défauts d'AniSora** : texte parasite sur 3 vidéos sur 20, objets inventés, mains floues dans l'action, yeux déformés sur une seule image. (AF-08)
- **Le code accepte des images trouées** ou au mauvais chignon : toujours regarder. (AF-15)

**Agrandissement (AF-35, 01/01/2027 ; preuves dans `/srv/projects/af35-essai`)**
- **Marge de tuiles** : 10 laisse une couture, jusqu'à 33 niveaux. Retenu : 32 pour les modèles légers, 64 pour x4plus-anime, 96 pour x4plus, 128 pour x2plus ; 1,1 niveau d'écart au plus.
- **Couleurs** : les modèles éclaircissent un peu, 0 à 4 niveaux sur 3 images d'un film ; ncnn fait pareil. Ne pas juger sur des aplats gris, où l'écart monte à 19.
- **Débruitage de general** : 0,5 par défaut dans le code officiel, pas 1.
- **Indice de scintillement** : moyenne aveugle à un clignotement local, non comparable d'une résolution à l'autre. Regarder la vidéo.
- **Extrait tiré d'un .mkv** : enlever les chapitres, remettre la cadence en fraction exacte, `-fps_mode passthrough` si elle varie.
- **Les 8 modèles tournent sous ROCm** en demi-précision, sans image noire. animevideov3 : 98 images/s de 832x480 vers 1080p, mais 15 de 1080p vers 4K. C'est la taille d'entrée qui coûte.
- **Première image lente à chaque nouvelle taille** (MIOpen) : jusqu'à 798 s, puis gardé. Prévoir un message, ou `MIOPEN_FIND_MODE=FAST`, 12 à 26 % plus lent ensuite.
- **Encodage VAAPI** : HEVC et AV1 ajoutent une bande noire, même en 1920x1080 ; H.264 est juste. Contrôler la taille de l'image décodée, pas celle annoncée. AV1 se règle par `-global_quality`, `-qp` est ignoré sans erreur.
- **ncnn** : 3 à 8 fois plus lent que ROCm ; les 3 modèles communs marchent sous ROCm, pas besoin de secours.
- **Une mesure qui tient le verrou fait attendre les demandes du site**, par essais toutes les 30 s ; le journal écrit « en échec » à tort. Calculs courts, et site inactif.
- **Préparation interruptible** : MIOpen écrit chaque réglage dès qu'il est trouvé, dans `MIOPEN_USER_DB_PATH`. 10 `kill -9` : rien d'abîmé. Seul le réglage en cours est perdu, et le dernier est le plus long. animevideov3, v2-xsx4 et general partagent un réglage ; x4plus et x4plus-anime aussi.
- **4K** : H.264 sur la carte ; x264 double le temps d'animevideov3 depuis 832x480. Réglage 18 : blocs sur un dégradé très sombre, vus seulement à contraste poussé 5 fois ; 14 les enlève presque, fichier 2 fois plus gros, même vitesse.
- **Morceaux en .mkv** : donner une durée à la dernière image, sinon la cadence annoncée est fausse.
- **Mesurer** : pas une taille de fichier sur une mire, ni une vitesse sur la fin d'un extrait court.
- **SSIM ou PSNR contre du brut** : même base de temps (`settb`), et un témoin sans perte d'abord.

**Machine**
- **ComfyUI rend son résultat gardé** pour une demande identique : une mesure sur la même graine ne prouve rien. (mémoire de video)
- **Cache de fichiers plein** : AniSora se charge à 50 Mo/s ; le vider avant. Bon aussi pour Qwen4, mauvais pour Anima, qui perd 11 s. (AF-07, AF-10)
- **RAM accumulée par ComfyUI** : corrigée par les deux seuils de malloc du service. (AF-07)
- **Faux manque de VRAM** entre deux images : le compteur baisse 0,1 à 0,5 s après ; un refus n'est cru qu'après 2 s. (AF-32)
- **Annuler ne protège pas de la chaleur** : ComfyUI finit son étape, 31 s ; d'où l'arrêt du processus à 109 °C. (AF-08)
- **Calcul orphelin** après un arrêt brutal : `Comfy.reclaim()` l'arrête, en 48 s à 81 images. (AF-10)
- **Panne de ComfyUI du 27/12** : `system_stats` répond 500, `/queue` encore 200. Cause inconnue. (AF-15 ; carte AF-32)
- **Limite de puissance** : revenue seule à 303 W au redémarrage du 26/12. `check-anisora.py` et `bench-video.py` ne la contrôlent pas : la relire avant. (AF-09 ; carte AF-32)
- **`ffprobe` par un tuyau** lit mal certaines vidéos : lui donner un fichier. (carte AF-32)

## Non mesuré

- **Agrandissement d'une vidéo** : SeedVR2 ; Real-ESRGAN sur de vraies prises de vues, sur une vidéo longue entière, et jugé en mouvement. (AF-35)
- 2K et 4K. RIFE v4.26 : téléchargé, jamais exécuté (AF-13).
- Une longue série de vidéos à 272 W ; une vraie coupure à 109 °C.
- Contrôle des images par Qwen4 : module téléchargé, jamais exécuté (AF-12).
- Source à cadence variable, entrelacée, avec sous-titres ou plusieurs pistes : rien d'essayé.

### Taille et écriture finale (AF-35, 02/01/2027)

Source : `/srv/projects/af35-essai/outils-b/taille-gel/`.

- **Annoncer la taille d'une sortie :** peser de courts passages agrandis classiquement vers la taille visée, avec le même encodage (4K : `-qp 18 -bf 0`). Un décor net qui glisse pèse jusqu'à 2 fois plus que prévu, le grain jusqu'à 4 fois moins : annoncer une fourchette.
- **Écrire un gros fichier :** un seul `fsync` final de 5 Go bloque la base environ 6 s, même sur un disque rapide. Écriture étalée : 0,33 s au plus, mais 81 s au lieu de 11,5.
- **`episode1.mkv` d'AF-46 est une mire bruitée :** ne jamais la présenter comme un film.
