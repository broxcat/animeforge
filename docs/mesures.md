# Mesures

Tout ce qui a été mesuré sur la carte, avec les commandes et les preuves. Réglages retenus et licences : [moteurs](moteurs.md).

## Résumé

| Calcul | Temps | VRAM de la carte au plus haut |
|---|---|---|
| Une image Anima, 1248x720 | environ 3,5 s ; première image 8 à 21 s, chargement compris | 12,3 Go |
| Une image Anima, 1920x1080, à 272 W | 8,5 à 9 s ; première image 24 à 26 s, chargement compris | 22,4 Go |
| Une vidéo AniSora de 4 s, 832x480 | 290 s de médiane ; 365 s pour la première | 19,5 Go |
| Un storyboard Qwen4, commande entière | 49 à 100 s | 21,3 Go |

- **Scène de 30 s** : 39 min avec une prise par plan, 117 min avec trois. Calcul à partir du banc, pour les images et les vidéos seulement.
- **Même graine, même fichier** : vérifié à l'octet pour Anima et AniSora.
- **Chaleur** : point chaud à 107 °C au plus pendant les 20 plans du banc, sans pause ni coupure.
- **Qualité** : des défauts restent à chaque étape. Ils sont décrits dans chaque section.
- **Voix** : séparation et découpage passent par la file, sur un extrait fabriqué ([AF-42](#séparation-et-découpage-des-voix-af-42-30122026)), jusqu'à 45 min ([AF-43](#clips-longs-références-et-calibrage-des-voix-af-43-31122026)) ; entraînement et conversion éprouvés seuls ([AF-28](#composants-de-la-page-voix-af-28-29122026)).
- **Agrandissement d'une vidéo** : un film AnimeForge passe en 1080p à environ 100 images/s avec animevideov3 ([AF-35](#agrandissement-avec-real-esrgan-af-35-01012027)).
- **Jamais mesurés** : synthèse vocale, bruitages et interpolation. Musique : un seul essai, son non jugé.

Conditions communes, sauf mention contraire : RX 7900 XTX, ComfyUI v0.50.0, PyTorch 2.14.1 pour ROCm 7.2, llama.cpp b13708. Limite de puissance de la carte : 303 W, sauf dans les sections qui disent 272 W. Les chemins sous `/srv/projects` désignent les preuves gardées sur la machine, hors du dépôt.

## Sommaire

- [llama-server avec Vulkan (AF-04, 25/12/2026)](#llama-server-avec-vulkan-af-04-25122026)
- [Images clés avec Anima (AF-06, 25/12/2026)](#images-clés-avec-anima-af-06-25122026)
- [Formats et langue d'Anima (AF-27, 25/12/2026)](#formats-et-langue-danima-af-27-25122026)
- [Vidéo avec AniSora V3.2 (AF-07, 25/12/2026)](#vidéo-avec-anisora-v32-af-07-25122026)
- [Banc de 20 plans (AF-08, 26/12/2026)](#banc-de-20-plans-af-08-26122026)
- [Qwen4-35B-A3B avec llama-server (AF-09, 26/12/2026)](#qwen4-35b-a3b-avec-llama-server-af-09-26122026)
- [Protection thermique (AF-09, 26/12/2026)](#protection-thermique-af-09-26122026)
- [Carte limitée à 272 W (AF-09, 26/12/2026)](#carte-limitée-à-272-w-af-09-26122026)
- [Canevas des descriptions de vidéo (AF-09, 26/12/2026)](#canevas-des-descriptions-de-vidéo-af-09-26122026)
- [Storyboards avec Qwen4 (AF-09, 26/12/2026)](#storyboards-avec-qwen4-af-09-26122026)
- [Images clés tirées des storyboards (AF-09, 26/12/2026)](#images-clés-tirées-des-storyboards-af-09-26122026)
- [Enchaînement des vrais moteurs (AF-10, 26/12/2026)](#enchaînement-des-vrais-moteurs-af-10-26122026)
- [Durée d'un plan : 2, 4 et 5 s (AF-10, 26/12/2026)](#durée-dun-plan--2-4-et-5-s-af-10-26122026)
- [Reprise d'un vrai rendu coupé (AF-10, 26/12/2026)](#reprise-dun-vrai-rendu-coupé-af-10-26122026)
- [Mouvement, teint et découpes automatiques (AF-15 étape 1, 27/12/2026)](#mouvement-teint-et-découpes-automatiques-af-15-étape-1-27122026)
- [Pièce, personnages ajoutés et début figé (AF-15 étape 2, 28/12/2026)](#pièce-personnages-ajoutés-et-début-figé-af-15-étape-2-28122026)
- [Images en 1080p (AF-32, 27 et 28/12/2026)](#images-en-1080p-af-32-27-et-28122026)
- [Composants de la page Voix (AF-28, 29/12/2026)](#composants-de-la-page-voix-af-28-29122026)
- [Moteur voix sous ROCm (AF-42, 30/12/2026)](#moteur-voix-sous-rocm-af-42-30122026)
- [Séparation et découpage des voix (AF-42, 30/12/2026)](#séparation-et-découpage-des-voix-af-42-30122026)
- [Clips longs, références et calibrage des voix (AF-43, 31/12/2026)](#clips-longs-références-et-calibrage-des-voix-af-43-31122026)
- [Agrandissement avec Real-ESRGAN (AF-35, 01/01/2027)](#agrandissement-avec-real-esrgan-af-35-01012027)

## llama-server avec Vulkan (AF-04, 25/12/2026)

RADV Mesa 25.2.8. Contexte de 4096 tokens, une seule requête à la fois.

Modèle de test : `Qwen3-1.7B-Q8_0.gguf` (1,83 Go, Apache 2.0), dans `/srv/models/llm/test`.

- Source : https://huggingface.co/Qwen/Qwen3-1.7B-GGUF, révision `90862c4b9d2787eaed51d12237eafdfe7c5f6077`
- SHA-256 : `061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`

Commande : `.venv/bin/python scripts/check-llama.py /srv/models/llm/test/Qwen3-1.7B-Q8_0.gguf 2.6`

- VRAM occupée : 129 Mo avant, 2491 Mo pendant, 129 Mo après l'arrêt.
- Prêt en 1,2 s. Vitesse : 283 tokens/s, médiane de 5 générations de 512 tokens (281 à 284).

Carte prise par un autre programme (essai avec un processus PyTorch de 24 à 25 Go) :

- Sans contrôle, llama-server démarre sans erreur, mais 1,5 Go passent en RAM : 23 tokens/s au lieu de 161 sur le même essai court (64 tokens, 4 requêtes possibles à la fois).
- Avec contrôle : refus avant le chargement si la carte est déjà prise, arrêt à la requête suivante si elle est prise en cours de route.

Qwen4-35B-A3B est mesuré à part, plus bas.

## Images clés avec Anima (AF-06, 25/12/2026)

Anima Turbo v1.2. 1248x720, 10 étapes, CFG 1, `euler`, `simple`.

Commande : `.venv/bin/python scripts/check-anima.py /srv/projects/af06-anima`, pendant le téléchargement des autres modèles.

- Temps : 8 à 13 s pour la première image, chargement compris, puis 3,4 s par image (une fois 6,8 s).
- VRAM de la carte : 11,9 Go au plus haut, 0,37 Go après déchargement. Besoin annoncé dans le code : 13 Go.
- Même graine : fichier PNG identique à l'octet, après déchargement du modèle et vidage du cache. Les 4 images sont aussi identiques d'un lancement du script à l'autre. Non testé après une mise à jour de ComfyUI, de PyTorch ou du pilote.
- Le pilote rend la VRAM jusqu'à une demi-seconde après PyTorch : `Comfy.free()` attend qu'elle ne baisse plus.

## Formats et langue d'Anima (AF-27, 25/12/2026)

Même modèle et mêmes réglages, une image à la fois, modèle déjà chargé :

| Taille | Temps | VRAM de la carte |
|---|---|---|
| 832x480 | 1,7 s | 8,7 Go |
| 960x960 | 3,5 s | 12,1 Go |
| 1248x720, 720x1248 | 3,4 s | 12,0 Go |
| 1536x864 | 5,0 s | 15,3 Go |
| 1536x1536 | 9,2 s | 24,8 Go |

- L'interface propose les surfaces de 832x480 (« 480p ») et de 1248x720 (« 720p »). Au-delà, le besoin annoncé de 13 Go ne suffit plus. Le 1080p a été ajouté depuis, avec un besoin selon la taille : [AF-32](#images-en-1080p-af-32-27-et-28122026).
- Temps annoncé sur le bouton Générer : 1,7 ou 3,4 s par image, plus 6 s si Anima n'est pas chargé. Essais réels de 4 images en 720p dans le navigateur : 14,3 s modèle chargé (13,6 annoncées), 20,8 s chargement compris (19,6 annoncées).
- Français : 3 textes traduits mot à mot, même graine. En anglais, les éléments demandés sont là. En français, presque tout est perdu (écharpe, pluie, pêcheur, chat, couleur des cheveux). La fiche du modèle ne dit rien des langues.

## Vidéo avec AniSora V3.2 (AF-07, 25/12/2026)

832x480, 65 images à 16 images/s, 8 étapes (3 HIGH, 5 LOW), CFG 1, shift 5, `uni_pc_bh2`. Images de départ : AF-06.

Commande : `.venv/bin/python scripts/check-anisora.py /srv/projects/af07-anisora`

Réglage mémoire définitif, vidéos calculées à la suite :

| Vidéo | Graine | Temps total | Par étape | VRAM de la carte au plus haut | Repoussé en RAM par le pilote | RAM de ComfyUI au plus haut | Après la vidéo : VRAM, RAM |
|---|---|---|---|---|---|---|---|
| `1-toits` | 201 | 349 s | 30,0 s | 19,2 Go | 0 | 39,4 Go | 0,71 Go, 38,8 Go |
| `3-gros-plan` | 203 | 279 s | 30,0 s | 19,2 Go | 0 | 38,8 Go | 0,71 Go, 38,8 Go |
| `4-gare` | 204 | 280 s | 30,0 s | 19,2 Go | 0 | 38,8 Go | 0,71 Go, 38,8 Go |
| `4-gare` refaite après déchargement complet | 204 | 363 s | 30,0 s | 19,2 Go | 0 | 39,5 Go | 0,71 Go, 38,8 Go |

- Le calcul des 8 étapes prend 4 min ; le reste est du chargement et du décodage. À 17 images : environ 4 s par étape.
- La 1re et la 4e lisent les modèles sur le disque : 70 à 85 s de plus. Entre deux vidéos d'une même série, les modèles restent en RAM (38,8 Go) ; le déchargement complet, à la fin de la série, la ramène à 2,4 Go.
- Les 4 fichiers sont identiques à l'octet à ceux calculés avec l'ancien réglage mémoire.
- Même graine : `4-gare` refaite après déchargement complet donne un fichier MP4 identique à l'octet. Un essai de 17 images reste identique après redémarrage de ComfyUI.
- Débordement : lu 10 fois par seconde dans les compteurs du pilote pour ce processus (`drm-total-vram` moins `drm-resident-vram`). Ces compteurs voient bien ROCm : 19,2 Go demandés pour 19,3 Go occupés sur la carte.
- Chargement lent : avec le cache de fichiers plein (52 Go sur 52), l'encodeur de texte se chargeait à environ 50 Mo/s et ComfyUI ne répondait plus. Cache vidé : 14 Go en 25 s environ.

### Réglage mémoire de ComfyUI

`MALLOC_MMAP_THRESHOLD_` et `MALLOC_TRIM_THRESHOLD_` à 1 Mo, dans le service : la libc rend les gros blocs au système dès leur libération.

Même essai court (`4-gare`, 17 images, graine 204), 4 fois de suite sur un service neuf, avec déchargement complet entre deux :

| | Ancien | Nouveau |
|---|---|---|
| Temps total | 96, 137, 140, **245 s** | 134, 103, 151, 122 s |
| Par étape | 3,9 s | 3,9 s |
| Calcul suspendu par le pilote | 0,006, 0,1, 2,7, **109 s** | 0,3 à 0,5 s |
| RAM de ComfyUI au plus haut | 39,4 à 42,5 Go, en hausse | 39,4 Go |
| RAM gardée après déchargement complet | 4,3, 17,8, 19,5, 19,7 Go | 2,3 à 2,4 Go |

Sur 65 images, 4e vidéo de suite (`4-gare` refaite) : 443 s et 80 s de calcul suspendu avec l'ancien, 363 s et 4 s avec le nouveau.

Contrepartie sur Anima, moyenne de 6 séries par réglage, en alternant : première image 21,5 s contre 18,8 s, image refaite après déchargement 12,4 s contre 8,9 s, images suivantes 3,5 s dans les deux cas. Les 4 images ont le même SHA-256.

### Défauts vus sur les vidéos

- `1-toits` : la course est lisible, visage et couleurs tiennent. Le faîtage de tuiles se change en terrasse plate en cours de plan. Un des deux pans de l'écharpe disparaît. Pieds et mains fondent dans les foulées rapides.
- `3-gros-plan` : visage stable, clignement propre. Presque rien ne bouge jusqu'à l'image 40 environ, puis la bouche s'ouvre et une mèche se soulève d'un coup. La bouche mal placée vient de l'image clé. Les étoiles changent d'une image à l'autre.
- `4-gare` : décor stable, herbe et écharpe animées. L'écharpe passe de deux pans à un, puis revient à deux. Tête et nuages presque immobiles. Visage petit, peu précis, dont l'expression varie. Couleurs un peu plus saturées à la fin.
- Aucun scintillement notable de la luminosité sur les trois.

### Comparaison de réglages (26/12/2026)

Un seul changement à la fois, même image clé et même graine, 65 images. 17 vidéos, 6674 s de carte. Nouvelles images clés Anima, choisies parmi 6 graines par scène : `1-toits` graine 1106, `3-gros-plan` graine 1305.

Commandes : `.venv/bin/python scripts/compare-video.py /srv/projects/revue-nuit/comparaisons images`, puis `videos`, puis `montages`. Les descriptions longues sont dans ce script.

| Taille | Temps par vidéo à la suite | Première vidéo | VRAM de la carte au plus haut | Repoussé en RAM | Point chaud au plus haut |
|---|---|---|---|---|---|
| 832x480 | 275 à 287 s, médiane 285 s | 361 s | 19,3 à 19,5 Go | 0 | 100 à 103 °C |
| 1280x720 (un seul essai) | 2054 s (34 min) | | 22,3 Go | 0 | 102 °C |

Rien n'est repoussé en RAM, mais ROCm a suspendu le calcul de 0,8 à 4,7 s par vidéo. Le maximum du point chaud dépasse celui de la température moyenne de la carte de 36 à 41 °C ; ces maximums ne sont pas forcément du même instant. Mesure simultanée : banc de 20 plans, plus bas.

Ni la description, ni le score de mouvement, ni le shift ne changent le temps de façon sensible (275 s : la description était celle de l'essai précédent, son encodage n'a pas été refait). Avec 285 s par vidéo, le 720p coûte 7 fois plus : Lucas l'écarte et reste en 832x480, avec agrandissement en 1080p ensuite.

Avis d'après les planches et des images extraites, sans mesure automatique de la qualité :

- **Description longue** (format du README officiel) contre description actuelle.
  - Toits : c'est le gain le plus net. Le sol reste un toit de tuiles ; avec la description actuelle, il devient une terrasse à muret. Vrai sur les deux graines.
  - Gros plan : le clignement dure 14 images (37 à 50) et le sourire suit, au lieu d'un clignement de 2 images et d'une bouche entrouverte. Une seule graine : la seconde n'a pas été calculée.
  - Réserve : le texte long dit explicitement que le toit de tuiles continue sans changer. Le gain peut venir de cette phrase plutôt que de la longueur ; l'essai ne permet pas de trancher.
  - Contrepartie : tout n'est pas respecté. Avec la seconde graine, la coureuse ouvre la bouche en grand alors que le texte demande un visage calme. La bouche du jeune homme s'entrouvre malgré « lèvres fermées ».
- **Score de mouvement 2, 3 ou 4**, description longue : presque la même vidéo. Quantité de mouvement moyenne, de 0 à 255 : 4,3, 4,4 et 4,3 sur les toits ; 1,2, 1,2 et 1,3 sur le gros plan. Une seule graine.
- **Shift 3** (2 étapes HIGH, 6 LOW) contre shift 5 (3 et 5) : pas de gain visible. Le toit devient aussi une terrasse, sur les deux graines. Le clignement n'apparaît qu'avec shift 5 sur une graine, et qu'avec shift 3 sur l'autre : c'est le hasard de la graine.
- **1280x720** : traits, visage et mains plus nets. Les mêmes fautes de contenu restent (terrasse, écharpe à un seul pan) et la bouche s'ouvre.

Défauts présents dans tous les essais, quel que soit le réglage :

- L'écharpe passe de deux pans à un vers l'image 18.
- Un bâtiment éclairé entre par la droite, sur la trajectoire de la course. Mains et jambes sont floues dans les foulées rapides ; le visage de profil se brouille par moments.
- Gros plan presque immobile pendant la première moitié, puis la tête bouge d'un coup. Les étoiles changent d'une image à l'autre.
- Aucun scintillement notable de la luminosité.

Défaut propre à un essai, à retenir pour le contrôle qualité (AF-12) : dans `gros-plan-temoin-g2`, la bouche s'ouvre et se referme trois fois (images 7, 11 et 24), comme si le personnage parlait. Rien ne le demandait.

Ce que Lucas en a retenu le 26/12/2026 : descriptions longues au canevas fixe, shift 5 et score de mouvement 3,0 pour tous les plans.

Le temps gagné sur le 720p sert mieux en prises : deux prises en 832x480 prennent moins de 10 minutes, une seule en 1280x720 en prend 34. Les défauts restants changent d'une graine à l'autre ou viennent de l'image clé.

## Banc de 20 plans (AF-08, 26/12/2026)

20 plans de 4 s à la suite, avec les réglages par défaut d'AniSora V3.2 (832x480, 65 images, 8 étapes, shift 5, descriptions courtes). Images clés Anima en 1248x720. Limite de puissance 303 W, réglages de la carte non modifiés.

Commande, qui lance ou reprend : `.venv/bin/python scripts/bench-video.py /srv/projects/revue-nuit/banc`. Le détail par plan est dans `resultats.md` et le relevé, seconde par seconde, dans `thermique.csv`, même dossier.

| Mesure | Résultat |
|---|---|
| Plans réussis | 20 sur 20, aucun débordement en RAM |
| Temps par plan | médiane 290 s, minimum 288 s |
| Maximum | 365 s (1er plan) et 348 s (relance) : modèles relus sur le disque. Sans ces deux plans : 295 s |
| Par phase, médiane | texte et image 7 s, HIGH 95 s, LOW 157 s, décodage 11 s ; 31,0 s par étape |
| Dérive | aucune : 289 s pour les 6 premiers plans, 289 s pour les 6 derniers (sans les deux plans ci-dessus) |
| VRAM de la carte | 19,5 Go au plus haut ; 0,96 Go après chaque plan, du premier au dernier : pas de fuite |
| RAM de ComfyUI | 38,1 Go au plus haut ; 37,5 Go après chaque plan : pas de fuite |
| Calcul suspendu par ROCm | 4 à 11 s par plan ; les plans 11 et 17, plus lents de 3 à 6 s, sont ceux qui en ont le plus (8 et 11 s) |
| Images clés | 3,6 s de médiane, 13,3 s pour la première |
| Durée totale | 107 min, images clés et vidéo de référence comprises |

- Scène de 30 s : 39 min avec 1 prise, 117 min (près de 2 h) avec 3. Hypothèses : 8 plans de 4 s, une image clé et une vidéo par prise, à la médiane ; ajouter 1 à 2 min pour la première lecture des modèles. Sans voix, contrôle, agrandissement, musique ni montage.
- Réglage par défaut inchangé : `4-gare`, graine 204, refaite après les 20 plans (289 s, hors banc), est identique à l'octet à celle d'AF-07.
- Reprise : banc tué par `kill -9` pendant le 3e plan, relancé 1 s après. Les 2 plans finis n'ont pas été refaits. Coût, compté à part : environ 110 s perdues, puis 60 s pour relire les modèles.
- Une autre session a chargé le processeur (priorité basse) de 02:01 à 02:16 UTC. Les plans 8, 9 et 10, calculés alors, ont pris 289, 289 et 291 s : aucun effet visible.

### Températures et fréquence

Relevé chaque seconde ; le point chaud est en plus lu 10 fois par seconde.

- Point chaud : 107 °C au plus haut ; 106 °C ou plus pendant au moins 12 s en tout, en réunissant les deux relevés (9 s dans `thermique.csv`, qui ne dépasse pas 106 °C, jamais plus de 2 s de suite dans ce relevé ; les 107 °C viennent de `resultats.jsonl`). Aucune pause ni arrêt thermique. Carte (moyenne) : 66 °C au plus. Mémoire : 78 °C au plus. Ventilateur : 2777 tr/min au plus.
- **Écart entre point chaud et moyenne, au même instant : il dépasse 30 °C.** Pendant les étapes de calcul : 34 °C en moyenne, 42 °C au plus, au-dessus de 30 °C 75 % du temps. Le maximum, 46 °C, date des images clés (106 contre 60 °C). Le point chaud oscille de 10 °C environ en quelques secondes ; lissé sur 10 s, l'écart reste de 34 °C (médiane).
- **Fréquence : pas de baisse sensible due à la chaleur.** À phase égale, entre les 6 premiers plans et les 6 derniers : HIGH 2643 puis 2633 MHz (-0,4 %), LOW 2652 puis 2631 MHz (-0,8 %), pour 1 °C de plus environ. Les plans les plus chauds sont un peu plus lents en fréquence (moyennes par plan, entre les extrêmes : 1,8 % à phase égale, de 2619 à 2665 MHz en HIGH et de 2615 à 2662 MHz en LOW ; 1,6 % les deux phases réunies), mais le temps par étape ne change pas (31,0 s).
- D'une seconde à l'autre, c'est l'inverse : la fréquence est plus haute quand la carte est plus chaude, car les deux suivent la charge. Ce relevé ne permet donc pas de séparer tout à fait chaleur et charge. La puissance, 292 W en moyenne, est proche de la limite de 303 W.
- Annuler proprement ne suffit pas à protéger la carte : ComfyUI ne s'arrête qu'entre deux étapes, et l'annulation mesurée à la relance a pris 31 s. Depuis AF-09, la protection thermique tue donc le processus à 109 °C.

### Défauts à détecter (pour AF-12)

Vus sur les planches et des images extraites. Plans du banc, une seule graine chacun.

- **Texte parasite, 3 vidéos sur 20**, malgré « There is no text in the video » :
  - `10-marche-face` : filigrane « bilibili » en haut à droite, présent dès l'image 5 en forçant le contraste, lisible vers l'image 30, et jusqu'à la dernière ;
  - `18-deux-face-a-face` : faux sous-titres chinois, images 39 à 54 ;
  - `20-deux-table` : un caractère chinois en sous-titre, images 15 à 30.
- **Personnage inventé** : `17-decor-ville`, décor vide demandé, une passante entre par la droite à l'image 38.
- **Objet inventé** : `02-visage-ren`, une camionnette bleue traverse le fond.
- **Yeux** : `04-visage-surprise`, image 6 (numérotée à partir de 0), yeux déformés pendant le clignement, surtout celui de gauche. Les images 5 et 7 sont propres : un contrôle par échantillon manquerait ce défaut.
- **Doigts** : `14-dialogue-mika`, doigts emmêlés de l'image 38 à 50 environ.
- **Couleurs** : `03-visage-profil`, la peau passe du brun au jaune pâle entre les images 29 et 35 ; `12-course-pluie` s'assombrit d'un quart ; `08-marche-rue` et `07-corps-saut` s'éclaircissent.
- **Consigne mal suivie** : `16-decor-mer`, pas de panoramique ; `17-decor-ville`, la caméra n'avance pas ; `19-deux-marche`, les personnages marchent presque sur place ; `10-marche-face`, visage figé ; `07-corps-saut`, elle ne relève pas les bras et le sable jaillit en taches molles.
- **Peu de mouvement au début** : la première moitié de `01`, `02`, `04`, `05` et `15` est presque immobile.
- **Écharpe** : deux pans deviennent un seul dans `13-course-champ`, comme dans AF-07.
- **Tenue du personnage** : la peau et la coiffure de l'héroïne changent d'un plan à l'autre. Cela vient des images clés.
- Les plus réussis : `04-visage-surprise`, `06-corps-assis`, `09-marche-neige`, `11-course-parc`, `15-dialogue-ren`. Visages stables sur les planches, pas de scintillement notable ; toutes les images n'ont pas été regardées une à une.

## Qwen4-35B-A3B avec llama-server (AF-09, 26/12/2026)

`Qwen4-35B-A3B-UD-IQ4_XS` en deux fichiers (20,5 et 11,5 Go), Vulkan, carte limitée à 272 W, une requête à la fois.

**Le modèle tient sur la carte** : 42 couches sur 42 en VRAM, aucun débordement, avec tous les contextes essayés.

| Contexte | VRAM de la carte au plus haut | Prêt en | Lecture du prompt | Génération | Point chaud au plus haut |
|---|---|---|---|---|---|
| 8192, modèle lu sur le disque | 21,1 Go | 22,9 s | 642 tokens/s, puis 2320 | 103 à 108 tokens/s | 92 °C |
| 8192 | 21,1 Go | 5,6 s | 1344, puis 2330 | 113 à 114 | 95 °C |
| 16384 | 21,3 Go | 5,0 s | 1410, puis 2350 | 116 à 117 | 95 °C |
| 32768 | 21,7 Go | 5,0 s | 1424, puis 2370 | 116 à 117 | 94 °C |
| 65536 | 22,6 Go | 5,0 s | 1420, puis 2320 | 115 à 117 | 94 °C |

- Prompt de 2484 tokens et 2000 tokens générés, 3 fois par ligne. La première lecture est plus lente que les suivantes.
- VRAM de la carte avant et après : 1,08 Go, dont ComfyUI au repos.
- Hors de la VRAM : `per_layer_token_embd` (10 986 Mio) et la table d'entrée habituelle (333 Mio). La première n'est pas chargée d'avance : llama.cpp la lit à la demande sur le disque, à travers le cache de fichiers. RAM de llama-server : 1,6 Go au plus en fin d'essai, hors cache.
- Les longs contextes sont réservés, mais pas remplis : 4500 tokens utilisés au plus. La vitesse avec un contexte plein n'est pas connue.
- Avec un schéma JSON imposé (`response_format`, schéma `Draft` d'AF-09) : accepté par llama.cpp, réponse valide de 2351 tokens en 24 s. Un seul essai ; plusieurs textes demandés en anglais sont sortis en français, sans les consignes de réalisation.
- Sans contrainte de schéma, le storyboard demandé en exemple était invalide : le champ `action` manquait dans les 8 plans. La contrainte est nécessaire.

## Protection thermique (AF-09, 26/12/2026)

Commande : `.venv/bin/python scripts/check-thermal.py DOSSIER [anima] [pause] [llama] [anisora]`. Le seuil de coupure est abaissé à 65 °C au milieu du calcul, puis les seuils normaux reviennent à la reprise. Preuves dans `/srv/projects/af09/epreuve-thermique`.

| Calcul coupé | Point chaud à la décision | Mort du processus constatée | Attente, redémarrage compris | Résultat |
|---|---|---|---|---|
| Anima, 4e pas sur 10 | 86 °C | 0,2 s après la décision | 16,0 s | même SHA-256 que sans coupure et qu'AF-06 |
| AniSora, 17 images, modèle LOW | 91 °C | 1,6 s | 12,5 s | même SHA-256 que sans coupure |
| Qwen4, pendant la génération | 90 °C | 0,1 s | 1,0 s, plus le rechargement | même texte que sans coupure |

Le code de coupure a été corrigé après cette épreuve. Refaite ensuite pour Anima et Qwen4 (`/srv/projects/af09/epreuve-thermique-2`) : décision à 82 et 89 °C, SIGKILL dans la même milliseconde, mort constatée après 0,2 et 0,1 s, attente de 16,0 et 0,5 s, résultats encore identiques. AniSora et la pause n'ont pas été refaits sur la carte.

- Pause : l'image en cours finit, la suivante attend ; une annulation est obéie en 1 s pendant l'attente.
- **Le point chaud retombe très vite** : de 90 à 68 °C en 1 s pour Qwen4, de 91 à 61 °C en 1,1 s pour AniSora. Les épreuves ci-dessus reprenaient dès le premier relevé sous 70 °C : l'attente était très courte, et le radiateur encore chaud.
- D'où la règle actuelle, choisie par Lucas le 26/12/2026 : reprise après **30 s de suite** sous 70 °C. Un relevé à 70 °C ou plus, un capteur muet ou plus d'une seconde sans relevé remettent le compte à zéro.
- Règle des 30 s éprouvée sur Anima, limite 303 W, seuils de reprise réels (`/srv/projects/af09/epreuve-30s`). Coupure décidée à 81 °C, seuil abaissé à 65 °C : reprise après 30,0 s sous 70 °C, même SHA-256 que sans coupure et qu'AF-06. Pause après 5 s à 65 °C ou plus : reprise après 30,3 s sous 70 °C ; annulation obéie en 1 s. Au moment de reprendre, le point chaud était à 40 et 45 °C, le bord à 33 et 37 °C. AniSora et Qwen4 n'ont pas été refaits avec cette règle, et la carte n'avait calculé que quelques secondes.
- Non éprouvé sur la vraie carte : trois coupures de suite, capteurs illisibles, relevé bloqué. Ces cas ne sont vérifiés que par des tests simulés.

## Carte limitée à 272 W (AF-09, 26/12/2026)

Limite posée par Lucas depuis l'hôte, contre 303 W pour le banc d'AF-08. La carte est revenue à 303 W au redémarrage du 26/12/2026 à 11:04 UTC : ces mesures ne valent que pour 272 W. Mêmes réglages, mêmes graines, mêmes images clés, même enchaînement : trois plans du banc, puis `4-gare`, graine 204.

Commande : `.venv/bin/python scripts/bench-video.py /srv/projects/af09/272w --plans 18 19 20`

| `4-gare`, modèles déjà en RAM, carte déjà chaude | 303 W | 272 W |
|---|---|---|
| Temps total | 289,1 s | 295,1 s (+2 %) |
| Par étape | environ 31,0 s (médiane du banc) | 31,8 s |
| Point chaud pendant HIGH et LOW : moyenne | 96,9 °C | 92,8 °C |
| Point chaud au plus haut | 104 °C | 101 °C |
| Moyenne de la carte : moyenne, maximum | 61,1 et 63 °C | 61,0 et 63 °C |
| Écart au même instant : moyenne, maximum | 35,8 et 42 °C | 31,8 et 38 °C |
| Fréquence moyenne | 2627 MHz | 2526 MHz (-4 %) |
| Puissance moyenne | 289 W | 269 W |
| Ventilateur, moyenne | 2660 tr/min | 2370 tr/min |
| SHA-256 | `e7252af6...` | identique, et identique à AF-07 |

- `20-deux-table` : 288,4 puis 294,3 s. `19-deux-marche` : 289,7 puis 301,0 s ; ses étapes HIGH ont été plus lentes. ROCm a suspendu le calcul 10,9 s pendant ce plan, contre 4,7 s pour le `20`, ce qui explique une partie de l'écart. Les trois plans du banc donnent aussi les mêmes fichiers, à l'octet près.
- `18-deux-face-a-face`, premier plan du lancement, a relu les modèles sur le disque : 331,6 s. À comparer au premier plan du banc (365 s), pas à ses 288,9 s. Son point chaud a atteint 105 °C, le maximum de la série.
- L'écart entre point chaud et moyenne baisse de 4 °C, mais reste au-dessus de 30 °C en moyenne.
- Aucune pause ni coupure. Quatre vidéos seulement : une longue série à 272 W reste à mesurer.

Anima à 272 W, commande `.venv/bin/python scripts/check-anima.py /srv/projects/af09/272w --temps`, 3 séries :

| | 480p | 720p |
|---|---|---|
| Première image, modèle lu sur le disque | 18,2 à 20,8 s | 20,1 à 20,8 s |
| Première image, modèle dans le cache de fichiers | 10,9 à 11,6 s | 12,1 à 13,4 s |
| Suivantes, médiane de 24 images | 1,62 s | 3,63 s |

Le chargement ajoute donc environ 17 s depuis le disque, 9,5 s depuis le cache.

## Canevas des descriptions de vidéo (AF-09, 26/12/2026)

Le canevas retenu après la comparaison de réglages : décor, personnages, mouvements dans l'ordre, caméra, ce qui ne doit pas changer. La fonction `describe` de `engines/anisora.py` l'assemble.

Un essai : `.venv/bin/python scripts/check-anisora.py /srv/projects/af09/canevas gare-canevas`, même image et même graine que `4-gare`, 361 s avec lecture des modèles sur le disque, 19,3 Go de VRAM, aucun débordement.

- Pas de gain visible sur ce plan. Décor, banc et visage sont stables, comme avec la description courte.
- L'écharpe passe encore de deux pans à un dès les premières images, alors que le texte demande de garder les deux.
- La tête ne tourne presque pas, et aucun clignement net n'apparaît sur les images regardées (une sur quatre).
- Une seule graine, un seul plan presque immobile : cela ne dit rien des plans d'action, où la description longue avait aidé.

## Storyboards avec Qwen4 (AF-09, 26/12/2026)

Carte limitée à 303 W, contexte de 16384 tokens, 20,55 Go de VRAM occupés au plus sur toute la carte, 0,28 Go avant et après chaque commande. Environ 105 tokens par seconde.

Réglages comparés sur cinq idées d'essai, distinctes des dix idées plus bas. Trois essais au plus par idée.

| Réglage | Acceptées | Dès le premier essai | Temps par idée, modèle chargé |
|---|---|---|---|
| Consignes v3, sans réflexion, température 0,6 | 5 sur 5 | 0 | 42 à 48 s |
| Consignes v3, réflexion de 3000 tokens, 0,6 | 5 sur 5 | 3 | 44 à 82 s |
| Consignes v4, réflexion de 3000 tokens, 0,6 | 5 sur 5 | 4 | 40 à 73 s |
| **Consignes v4, réflexion de 3000 tokens, 0,3 (retenu)** | 5 sur 5 | 2 | 40 à 82 s |

- v4 ajoute à v3 les objets séparés des fiches et trois phrases de consignes (orthographe, deux personnages du même genre, longueur des décors).
- La réflexion est choisie à la lecture : sans elle, les storyboards sont valides, mais l'histoire perd parfois le cœur de l'idée.
- À 0,6, des mots français inventés (« cloonne », « survivu »). Aucun remarqué à 0,3 sur ces cinq idées, mais des fautes restent.
- Une seule graine par réglage : c'est une indication, pas une preuve.

Série A : dix idées avec `animeforge write`, réglage retenu, une seule série, rien de retouché. Réponses et journal dans `/srv/projects/af09/storyboards`.

| Idée | Essais | Tokens produits, par essai | Commande entière | Plans | Durée prévue |
|---|---|---|---|---|---|
| 1 romance | 1 | 5291 | 55,5 s | 8 | 32 s |
| 2 action | 1 | 5810 | 60,5 s | 9 | 35 s |
| 3 horreur | 1 | 5320 | 56,9 s | 8 | 30 s |
| 4 comédie | 1 | 5662 | 59,8 s | 9 | 30 s |
| 5 science-fiction | 2 | 5263 et 2593 | 80,1 s | 8 | 33 s |
| 6 fantastique | 2 | 5413 et 3242 | 87,5 s | 8 | 30 s |
| 7 enquête | 1 | 5365 | 57,4 s | 8 | 29 s |
| 8 sport | 1 | 5466 | 58,5 s | 8 | 30 s |
| 9 tranche de vie | 2 | 5260 et 2909 | 82,8 s | 8 | 29 s |
| 10 drame historique | 1 | 5646 | 58,4 s | 8 | 29 s |

- Dix acceptées sur dix, sept dès le premier essai. Refus : apparence redite dans un plan (idées 5 et 6), personnage montré sans fiche (idée 9).
- 13 réponses en tout, aucune coupée par la limite de 8000 tokens.
- Accepté ne veut pas dire sans défaut : fautes de français (« va terminateur sa tournée »), mots mal employés (« Ils s'écharpent » pour deux lycéens muets), répliques peu claires (« Il demande du pain pour le voyage »).
- Point chaud : 94 °C au plus, relevé deux fois par seconde.

Série B : mêmes dix idées, mêmes réglages et mêmes graines, avec les consignes et les règles corrigées après le contrôle de la série A. Dans `/srv/projects/af09/storyboards-b`, une seule série, rien de retouché.

| Idée | Essais | Tokens produits, par essai | Commande entière | Plans | Durée prévue |
|---|---|---|---|---|---|
| 1 romance | 1 | 5576 | 58,2 s | 8 | 31 s |
| 2 action | 2 | 5577 et 4440 | 98,5 s | 8 | 31,1 s |
| 3 horreur | 2 | 5584 et 3703 | 92,2 s | 9 | 32 s |
| 4 comédie | 1 | 5780 | 59,6 s | 8 | 30 s |
| 5 science-fiction | 2 | 5524 et 3196 | 93,2 s | 9 | 34 s |
| 6 fantastique | 1 | 5455 | 61,4 s | 8 | 30 s |
| 7 enquête | 1 | 4597 | 49,1 s | 8 | 28 s |
| 8 sport | 2 | 5754 et 3223 | 90,7 s | 8 | 33 s |
| 9 tranche de vie | 1 | 5818 | 75,6 s | 8 | 30 s |
| 10 drame historique | 1 | 5673 | 59,2 s | 8 | 30,3 s |

- Dix acceptées sur dix, six dès le premier essai (sept en A). 14 réponses, aucune coupée par la limite.
- Refus en B : apparence redite (idées 2 et 5), trois cadrages identiques de suite (idée 3), numéro sur un maillot et deux poses dans une action (idée 8).
- Répliques plus claires et questions presque toujours suivies d'une réponse. Il reste des fautes (« Vous me barre la route », « Tu vas te grasser »), un mot anglais (« le plum rouge »), une capitaine de lycée de 24 ans et un échange confus (idée 10).
- VRAM : 0,71 Go avant et après chaque commande, 20,99 Go au plus sur toute la carte. Point chaud : 97 °C au plus ; ni pause ni coupure.
- Des calculs sur le processeur tournaient pendant les idées 5 à 10 de la série B (84 à 107 tokens par seconde, contre 107 à 108 avant) : leurs temps sont un peu pessimistes.

Série C, la dernière : mêmes dix idées, mêmes réglages et mêmes graines, avec trois ajouts aux consignes et aux règles : un objet est décrit sans état, contenu ni position ; ni numéro, ni lettre, ni logo ; rien de nommé hors de l'image. Dans `/srv/projects/af09/storyboards-c`, une seule série, rien de retouché, 303 W.

| Idée | Essais | Commande entière | Tokens produits | Plans | Durée prévue | Objets |
|---|---|---|---|---|---|---|
| 1 romance | 2 | 83,4 s | 5428 et 2923 | 8 | 31 s | 2 |
| 2 action | 1 | 59,7 s | 5703 | 9 | 36 s | 1 |
| 3 horreur | 1 | 57,0 s | 5369 | 9 | 32 s | 1 |
| 4 comédie | 2 | 89,9 s | 5698 et 3280 | 8 | 30 s | 3 |
| 5 science-fiction | 2 | 80,9 s | 5299 et 2754 | 8 | 30 s | 3 |
| 6 fantastique | 2 | 100,0 s | 5872 et 4301 | 9 | 33 s | 2 |
| 7 enquête | 2 | 90,1 s | 5577 et 2934 | 8 | 28 s | 2 |
| 8 sport | 2 | 93,3 s | 5711 et 2884 | 9 | 36 s | 2 |
| 9 tranche de vie | 1 | 63,6 s | 5690 | 8 | 29 s | 4 |
| 10 drame historique | 1 | 57,5 s | 5465 | 8 | 31 s | 2 |

- Dix acceptées sur dix, quatre dès le premier essai (sept en A, six en B). 16 réponses, aucune coupée par la limite.
- Six idées ont demandé un deuxième essai. « Hors de l'image » y est la seule cause pour les idées 1 et 7, et une cause parmi d'autres pour les idées 4 et 5. Les autres refus : apparence redite (4 et 6), objet non cité (5 et 8).
- Objets contredits par un plan : aucun trouvé à la lecture sur 22 objets, contre quatre idées sur dix en B. Reste une position dans une description (« resting on a matching porcelain saucer », idée 7).
- Tournures « off frame » et proches dans les storyboards acceptés : aucune, contre sept en B. Mais six plans à un seul personnage nomment encore l'autre sans dire qu'il est absent (« looking at the girl » : idées 2, 7, 8 deux fois, 9 et 10), contre neuf en B. La règle ne les voit pas.
- Défauts lus : idée 6, la fille garde son parapluie à la fin au lieu de le prêter ; idée 10, la boulangère de 44 ans est appelée « the girl » dans les plans ; idée 8, une capitaine de lycée de 23 ans ; idée 9, le mot est mis dans la boîte puis montré à côté. Fautes de français : « vieux homme », « il reste garder », « comme le matin d'après ».
- VRAM : 0,72 Go avant et après chaque commande, 21,00 Go au plus sur toute la carte. Point chaud : 93 °C au plus.

## Images clés tirées des storyboards (AF-09, 26/12/2026)

`scripts/make-keyframes.py`, carte limitée à 303 W. Tous les plans des idées 6 et 7 de la série B, 1248x720, une prise par plan, prompts et graines de la chaîne, rien de trié. Planches et images dans `/srv/projects/af09/planches`.

- Première image : 12,1 s, chargement compris. Les 15 autres : 3,4 à 3,6 s.
- Enchaînement de Qwen4 puis d'Anima, relevé juste avant sur un vrai `animeforge write` : 0,71 Go de VRAM avant, 20,97 Go au plus pendant, 0,71 Go après et juste avant Anima, sans `llama-server` ; 12,27 Go avec Anima.
- Décors, lumière et vêtements principaux sont bien suivis.
- Six images sur seize sont à refaire. Parapluie : p4 (esprit géant et debout), p5 (parapluie pas donné, troisième œil), p7 (parapluie resté à la fille). Thé : p2 (homme en trop, sans visage), p5 (Marc en double), p6 (tasse dans la main de Marc).
- Le visage, l'âge et la taille d'un personnage changent d'un plan à l'autre avec le texte seul. Les cadrages serrés sortent souvent en plan large.
- Causes probables, non testées : aucune image de référence ne fixe le personnage d'un plan à l'autre ; les fiches décrivent les personnages en pied, ce qui pèserait plus que le cadrage demandé. À traiter hors d'AF-09.
- Une personne citée hors champ peut être dessinée : les prompts de thé p2 (« the detective who is off frame ») et p5 (« the detective standing off frame ») en citent une, et ces deux images montrent une personne en trop. Les consignes et une règle l'interdisent depuis.

## Enchaînement des vrais moteurs (AF-10, 26/12/2026)

Qwen4, Anima, AniSora, puis Qwen4, avec le code du site (`engines/real.py`, `gpu.py`), limite 303 W : un storyboard, l'image clé et la vidéo de 4 s de son premier plan, puis ce plan réécrit seul. Un seul passage de bout en bout.

Commande : `.venv/bin/python scripts/check-chain.py DOSSIER`. Relevés dans `DOSSIER/passages.json`.

| Passage | VRAM au plus haut avant le passage | VRAM après | Déchargement | Chargement du suivant |
|---|---|---|---|---|
| au départ | | 0,6 Go | | Qwen4 : 4,6 s, déjà en cache |
| Qwen4 vers Anima | 20,9 Go | 0,6 Go | 1,4 s | à la première image |
| Anima vers AniSora | 12,0 Go | 0,7 Go | 3,4 s | à la première vidéo |
| AniSora vers Qwen4 | 19,4 Go | 0,9 Go | 0,9 s | Qwen4 : 21,2 s, lu sur le disque |
| Qwen4, à la fin | 21,1 Go | 0,9 Go | 0,9 s | |

VRAM de toute la carte. Ce qui reste après un passage est ComfyUI au repos (0,5 à 0,8 Go) et 0,12 Go de fond, sans programme.

| Calcul | Temps, sans le chargement de Qwen4 | Point chaud |
|---|---|---|
| Storyboard, deux essais | 52,0 et 29,1 s | 89 et 94 °C |
| Image 1248x720, chargement compris | 16,9 s | 92 °C |
| Vidéo 832x480, 65 images, chargement compris | 333,9 s | 104 °C |
| Un seul plan réécrit | 7,9 s | 87 °C |

- Aucun débordement en RAM, aucune pause ni coupure. ComfyUI garde 37 Go de RAM après la vidéo, 1,0 Go une fois déchargé.
- Image : visage, mains, vêtements et décor propres. Le cadrage est plus serré que demandé, la fille regarde la caméra et non la route, le texte du panneau est illisible.
- Vidéo : visage, parapluie et couleurs stables sur la planche. La fille reste immobile à la première moitié, puis marche vers la gauche au lieu de changer d'appui. La pluie s'efface peu à peu. Jugée sur 8 images, pas image par image.
- Plan réécrit : identifiant gardé, texte cohérent, consignes provisoires.

### Programme extérieur

Essai avec un processus PyTorch de 6 Go lancé hors d'AnimeForge : 6,2 Go comptés comme extérieurs. Qwen4 et AniSora sont refusés avant de charger, avec cette cause ; Anima passe le contrôle. Après l'arrêt de ce processus, plus rien d'extérieur.

### Vider le cache de fichiers avant de charger

Cache rempli d'autres modèles (38 à 51 Go), modèle à charger absent du cache. Deux essais par cas, en alternant l'ordre :

| | Sans vider | En vidant |
|---|---|---|
| Qwen4 prêt | 60,9 et 51,4 s | 42,1 et 35,0 s |
| Première image d'Anima | 21,7 et 20,9 s | 31,9 et 32,7 s |

- Qwen4 : vider aide. Le code retire donc les autres modèles du cache, mais garde les fichiers de Qwen4. Vérifié ensuite : 32,8 s avec le cache plein d'autres modèles, 4,9 s quand Qwen4 y est déjà.
- Anima : vider fait perdre environ 11 s, ce n'est pas fait. AniSora continue de vider le cache avant chaque phase, comme depuis AF-07.
- Le débit du disque variait beaucoup pendant ces essais (de 88 à 216 s pour relire les mêmes 63 Go) : l'écart est net, sa taille exacte ne l'est pas.

## Durée d'un plan : 2, 4 et 5 s (AF-10, 26/12/2026)

832x480, réglages habituels, 303 W. Commande : `.venv/bin/python scripts/check-anisora.py DOSSIER 4-gare 1-toits --frames 81`, puis `--frames 33`. Des essais d'interface chargeaient le processeur pendant les vidéos de 81 images.

| Images | Première vidéo | Suivante, modèles en RAM | Par étape | VRAM de la carte au plus haut | Repoussé en RAM |
|---|---|---|---|---|---|
| 33 (2 s) | 168 s | 114 s | 9,2 s | 17,9 Go | 0 |
| 65 (4 s), mesures d'AF-07 et AF-08 | 365 s | 285 à 290 s | 30 à 31 s | 19,5 Go | 0 |
| 81 (5 s) | 536 s | 439 s | 49 s | 20,2 Go | 0 |

- Le temps croît plus vite que la durée : 5 s coûtent 1,5 fois plus que 4 s, pas 1,25. Une seule vidéo par case à 33 et 81 images.
- Les 21 Go exigés par AniSora tiennent à 81 images : 20,2 Go en tout, dont 0,9 Go de ComfyUI au repos et de fond.
- Qualité à 81 images, sur 8 images par vidéo : mêmes défauts qu'à 65. `4-gare` stable, écharpe passée de deux pans à un. `1-toits` : le toit de tuiles devient une terrasse à muret et un arbre entre par la droite ; visage et couleurs tiennent.

## Reprise d'un vrai rendu coupé (AF-10, 26/12/2026)

Le vrai service (`animeforge serve`), dans une instance jetable, avec les vrais modèles. Film court réduit à 3 plans de 2 s, piloté par l'API ; le script donne les accords à la place d'une personne. Une seule série.

Commande : `.venv/bin/python scripts/check-resume.py DOSSIER`, environ 25 min. Sans carte, avec les moteurs simulés, en 23 s : ajouter `--simulate`. Empreintes, dates des fichiers et calculs de ComfyUI dans `DOSSIER/resultats.json`.

| Épreuve | Constaté | VRAM laissée | Calcul reparti après | Prise refaite en |
|---|---|---|---|---|
| kill -9 pendant la 3e image | 2 images inchangées, la 3e refaite | 6,8 Go, à nous | 15,9 s | 19,5 s |
| kill -9 entre images et vidéos | 9 images inchangées, aucune recalculée | 6,6 Go, à nous | 53,6 s | |
| kill -9 pendant la 2e vidéo, modèle HIGH | 10 fichiers inchangés, la 2e vidéo refaite | 17,7 Go, à nous | 72,2 s | 199,6 s |
| SIGTERM pendant la 3e vidéo, modèle LOW | arrêt en 16,1 s ; 11 fichiers inchangés, la 3e refaite | 0,9 Go, au repos | 59,6 s | 190,1 s |

- « Inchangé » : même SHA-256 et même date. ComfyUI n'a reçu aucun calcul pour une prise déjà finie, et un seul calcul complet pour chaque prise coupée.
- Même graine, même fichier : l'image et la vidéo coupées par kill -9 puis refaites sont identiques à l'octet à la même graine calculée d'une traite.
- Plan en échec : image du 3e plan rendue illisible. Les deux autres vidéos se font, seul ce plan porte l'erreur, et « reprendre » ne refait que lui.
- Programme extérieur de 6 Go : la file attend au bout de 1 s, le dit, attend encore 40 s plus tard, puis repart seule. Premier pas de calcul 70,6 s après la fin du programme.
- Film monté : 832x480, 16 images/s constantes, aucune piste audio, 99 images, 6,1875 s, soit la somme des plans.
- À l'œil, sur 17 images : visages et chat stables. Le parapluie est beige au plan 1, bleu nuit ensuite, et l'abri change de forme d'un plan à l'autre : cela vient des images clés. Le plan 2 est presque immobile.

Défaut trouvé et corrigé avant cette épreuve : AnimeForge tué pendant une vidéo de 65 images, ComfyUI gardait 19,3 Go et finissait le calcul du mort. Le chargement suivant échouait après 97,6 s, ce qui aurait arrêté la file. Avec `Comfy.reclaim()`, même essai : carte rendue en 37,4 s.

### Calcul orphelin, file en pause

Vidéo de 81 images en cours, file mise en pause, kill -9, service relancé tout de suite par le script. Commande : `.venv/bin/python scripts/check-resume.py DOSSIER --orphan`, environ 4 min.

| Après la mort d'AnimeForge | Essai 1 | Essai 2 | Essai 3 |
|---|---|---|---|
| Température de nouveau surveillée | 0,5 s | 0,4 s | 0,5 s |
| Calcul de ComfyUI arrêté | 48,1 s | 48,3 s | 49,6 s |
| VRAM rendue (20,2 puis 0,9 Go) | non mesuré | non mesuré | 55,4 s |
| Point chaud au plus haut, une fois le service prêt | 106 °C | 106 °C | 108 °C |

- La file reste en pause et rien n'est recalculé.
- **Temps sans surveillance : environ 0,5 s ici.** Avec le vrai service, systemd attend 5 s avant de relancer (`RestartSec=5`) : compter 5,5 s environ, non mesuré.
- L'arrêt attend la fin de l'étape en cours, 49 s à 81 images. Pendant ce temps la protection thermique veille et peut tuer ComfyUI.
- Trois essais au lieu d'un : dans les deux premiers, le script contrôlait la VRAM trop tôt. Le premier a donc été noté en échec.

Non éprouvé en vrai : arrêt pendant le storyboard ou pendant le montage, arrêt de ComfyUI lui-même, coupure de courant.

## Mouvement, teint et découpes automatiques (AF-15 étape 1, 27/12/2026)

Essais sans développement dans l'application. Carte limitée à 272 W : la limite est lue avant chaque série et chaque calcul, et le script refuse de partir au-dessus. Preuves : `/srv/projects/af15-etape1`.

### Mouvement des plans 2 et 4

Même image et même graine que le film v2, un seul changement à la fois, 65 images à 832x480. Dix vidéos calculées ; les deux témoins viennent de la v2 et n'ont pas été recalculés.

Commandes : `.venv/bin/python scripts/essai-mouvement.py b d e c2 c4`, puis `essai-mouvement.py bilan`.

Définitions, fixées avant de regarder : mouvement du visage, caméra retirée, en hauteurs de visage par seconde ; le geste commence quand il dépasse 0,10 pendant deux fenêtres de 0,25 s de suite. Mesure éprouvée sur une image fixe, un panoramique, un zoom et une tête seule en mouvement.

| Essai | p2 mouvement | p2 début | p2 pire teint | p4 mouvement | p4 début | p4 pire teint |
|---|---|---|---|---|---|---|
| Témoin : 3 étapes HIGH, score 3 | 0,049 | 1,4 s | 9,5 | 0,063 | 2,25 s | 9,0 |
| b : geste décrit en premier | 0,337 | 1,4 s | **20,7** | 0,063 | 2,25 s | 9,4 |
| c : score 2 | 0,050 | 1,4 s | 9,5 | 0,063 | 2,25 s | 9,0 |
| c : score 4 | 0,049 | 1,4 s | 9,2 | 0,060 | 2,25 s | 9,0 |
| d : 4 étapes HIGH sur 8 | 0,050 | 1,4 s | 9,3 | 0,060 | 2,25 s | 9,0 |
| e : image de fin | 0,044 | 1,4 s | 9,0 | 0,068 | 2,25 s | 8,7 |

- **Le début du geste n'a pas changé avec ces réglages.** Sur p4, il commence à 2,25 s, après la moitié du plan (environ 2 s), dans tous les essais. Hypothèse non essayée : la graine ou l'image de départ le fixe.
- **e est le meilleur essai** : la tête finit dans la pose voulue, nettement sur p4, peu sur p2. Contrepartie : sur p2-e, Yoran ne tourne plus la tête (0,007 contre 0,068).
- b échoue sur p2 : Delphine marche au lieu de lever la tête et une poignée de porte apparaît dans le mur.
- Caméra fixe dans les 12 vidéos. Défaut commun sur p2 : les yeux gris tirent vers le brun quand la tête tourne.
- 285 à 337 s par vidéo, 99 °C au plus, 19,2 Go, rien de débordé.

### Mesure du teint

Une seule méthode pour les vidéos et les images : écart Lab entre la peau telle quelle et sa planche, sur tout le visage, trouvé dans chaque image. Limite 9. **Incertitude : environ 0,3**, selon la zone choisie. Entre 8,7 et 9,3, le verdict n'est donc pas sûr.

La même vidéo p4-2 avait donné trois chiffres :

| Chiffre | Image | Zone et calcul |
|---|---|---|
| 9,3 | la dernière | petite zone de joue posée à la main |
| 8,98 | la dernière, qui est aussi la pire | tout le visage, trouvé par le code : **méthode retenue** |
| 7,2 | la pire | tout le visage, mais plus petit écart entre la peau telle quelle et la peau corrigée par la couleur du manteau |

La correction par le vêtement est abandonnée : sur la dernière image de p4, elle varie de 6,4 à 9,3 selon l'endroit du manteau. La peau telle quelle n'est jamais plus indulgente que l'ancienne règle, qui gardait le plus petit des deux. Avec elle, le témoin p2 dépasse 9 sur 2 images (9,5), et le témoin p4 passe de justesse.

Les teints annoncés pour le film v2 (essai court d'AF-15) venaient de l'ancienne méthode : zones posées à la main sur quelques images, et plus petit des deux écarts. Elle donnait 7,9 puis 7,8 pour p2-1, et 8,2 puis 9,3 pour p4-2 (première puis dernière image). Avec la nouvelle, sur les 65 images :

| Vidéo du film v2, Delphine | Première image | Dernière image | Pire image | Images au-dessus de 9 |
|---|---|---|---|---|
| p2-1 | 9,2 | 7,9 | 9,5 | 2, les deux premières |
| p4-2 | 8,3 | 9,0 | 9,0 | 0 |

### Correction du teint d'une vidéo

Plans 2 et 4 du film v2, même code et mêmes réglages, processeur seul, environ 5 s par vidéo. AniSora perd du vert et du bleu dans tout le cadre dès la première image. `scripts/couleurs.py` cale la première image sur l'image clé, puis suit la dérive lente sur les points immobiles.

| Mesure | p2 avant | p2 après | p4 avant | p4 après |
|---|---|---|---|---|
| Teint de Delphine, première image | 9,2 | 6,7 | 8,3 | 6,6 |
| Teint de Delphine, dernière image | 7,9 | 6,2 | 9,0 | 7,7 |
| Teint de Delphine, pire image | 9,5 | 6,8 | 9,0 | 7,7 |
| Teint de Yoran, pire image | 4,2 | 3,3 | | |
| Boiserie, écart à l'image clé, dernière image | 1,3 | 0,7 | 4,6 | 3,8 |
| Lampe, écart à l'image clé, au pire | 3,1 | 3,0 | 3,0 | 2,8 |

- Les deux plans passent sous 9 sur toutes les images, au-delà de l'incertitude de 0,3.
- Sur les images extraites (début, milieu, fin), aucun défaut ajouté visible à l'œil. Scintillement mesuré : presque stable sur le décor de p2 (0,089 à 0,365 avant, 0,095 à 0,308 après) ; en hausse légère sur p4, surtout la peau (0,215 puis 0,304 niveau sur 255).
- La lampe est peu corrigée. Légèrement moins justes à la dernière image : le manteau de p4 (2,1 puis 2,4) et la théière de p2 (1,1 puis 1,2).
- La correction ne ramène pas les détails perdus : sur p2, les yeux de Delphine virent toujours au brun à la fin.
- Non essayé : un plan où la caméra bouge.

### Petits détails effacés par le VAE d'AniSora

Sur p2, le grain de beauté et les yeux bruns de Yoran sont nets dans l'image clé réduite à 832x480, où son visage fait environ 40 pixels. Dans la première image de la vidéo, le grain de beauté n'est plus qu'une trace et les yeux sont bleu nuit. Aller-retour de la même image par `wan_2.1_vae.safetensors` seul, sur processeur, en 9 s : même perte. **C'est le VAE qui efface ces détails**, avant tout calcul du modèle vidéo. Aucun réglage d'AniSora ne peut donc les garder à cette taille de visage. Pistes non essayées : visage plus grand dans le cadre, ou détail reposé après la vidéo.

### Découpes automatiques

Mise au point en six tours sur trois images d'essai, différentes des cinq images du test. Descriptions et code figés avant le test, trois essais par image. **La méthode échoue au test : 0 image acceptée sur 5** au contrôle à l'aveugle de qualite, alors que le code acceptait ses cinq choix. Il en fallait 4.

Commande : `.venv/bin/python scripts/essai-decoupes.py SCÈNES.json`. Le personnage est ajouté dans la pièce, trouvé par différence, redessiné seul sur un fond uni, puis posé sur la pièce d'origine : hors du personnage, la pièce ne change pas.

- Pièce redessinée par le modèle : reconnue par la part des traits retrouvés, 0,77 à 0,97 quand elle est gardée, 0,25 à 0,37 sinon. Seuil 0,5.
- Le mot « empty » vide la pièce : ne pas l'écrire. Corriger le corps avec deux planches rend la planche elle-même : une seule planche, sur fond uni demandé.
- Au sixième tour, les trois images d'essai sont acceptées par le code. À l'œil, l'une a deux grains de beauté et un pantalon qui passe devant le bureau.
- Ajout à trois images de référence : 7,8 à 8,1 s par étape, environ 33 s par image une fois le modèle chargé, 25,2 Go. Correction à deux références : 5,5 s par étape. 100 °C au plus (sixième tour), rien de débordé.

Test des cinq images, le 27/12/2026, 19:55 UTC. 15 essais calculés, 8 acceptés par le code, 7 écartés pour le teint :

| Image | Essai choisi | Teint | À l'œil (moteurs, avant le contrôle à l'aveugle) |
|---|---|---|---|
| n1-foyer | 2 | Yoran 5,1 | deux grains de beauté |
| n2-vitres | 3 | Delphine 6,4 | pas de défaut net ; yeux plutôt bleus que gris, chignon à peine visible |
| n3-lampe | 2 | Delphine 7,6 | haut de la tête coupé, épaules rongées, robe posée sur le bureau |
| n4-ensemble | 3 | Yoran 4,4 ; Delphine 3,9 | tache noire sur le visage de Delphine, épaule trouée, personnages collés |
| n5-face-a-face | 2 | Yoran 8,2 ; Delphine 3,2 | joue de Yoran trouée, un bras manque, l'autre est coupé ; il regarde la caméra |

Contrôle à l'aveugle (qualite) : les cinq images sont refusées.

- n2-vitres, la seule sans défaut net à mon œil, est refusée : chignon absent, carnet devenu pochette à rabat.
- n1-foyer est refusée pour ses deux grains de beauté seulement.
- Constance de la pièce : 5/5 sur les quatre images du même angle, ce qui était acquis d'avance (même planche) ; **3/5 sur les cinq**, car le bureau change de place entre les deux angles de la planche.

Causes et limites :

- **Cause principale, vue sur les images intermédiaires de n3, n4 et n5** : le redessin sur fond uni change la pose, la taille ou l'angle du personnage. Posé à la place de l'ancien, il ne remplit plus la découpe. Le seuil de recouvrement de 0,8 ne l'arrête pas : ces images ont 0,86 à 0,95.
- Sur les images choisies de n3 et n5, le personnage était entier après le premier ajout, avant le redessin. Piste non essayée : garder cet ajout et ne redessiner que si un défaut est mesuré.
- Le grain de beauté reporté s'ajoute parfois à celui que le modèle a déjà dessiné.
- Les contrôles du code (teint, pièce gardée, visage trouvé) ne voient ni un visage troué, ni un bras absent, ni un grain de beauté double. Ils ne remplacent pas un contrôle à l'œil.
- La pièce est bien gardée : 0,78 à 0,90 des traits retrouvés à l'arrivée de chaque personnage dans les images choisies. C'est acquis en partie par construction, le fond venant de la planche.
- Une série : 1 828 s pour 15 essais, soit environ 122 s par essai, 272 W, 99 °C au plus, 25,4 Go, rien de débordé, aucune erreur.

### Panne de ComfyUI

Première erreur à 17:28:45.704 UTC le 27/12, pendant la mise au point : « illegal memory access » (`hipErrorIllegalAddress`), pendant l'encodage de nos images de référence, au chargement du VAE sur la carte. Aucun manque de mémoire vive. Les avertissements « allocation failed with OOM » sont habituels (186 depuis le 20 décembre) et n'arrêtent pas les calculs. **Cause : inconnue.** Le processus restait en vie, mais `system_stats` répondait 500. Service redémarré à 18:41 UTC avec l'accord de Lucas ; le calcul de contrôle qui a suivi a réussi (une image, 81 s, 93 °C, 25,2 Go).

## Pièce, personnages ajoutés et début figé (AF-15 étape 2, 28/12/2026)

**Les personnages ajoutés dans la pièce ne passent pas le contrôle** : aucune image choisie par le code n'est acceptée, ni en automatique, ni avec un rectangle tracé à la main. Le second angle de la pièce est bon : 4 sur 5.

Scripts seulement, aucun développement dans l'application. Limite de 272 W relue avant chaque calcul. Le temps de carte est compté dans `/srv/projects/af15-etape2/temps-carte.json` : 4 330 s au total, sur 7 200 s accordées. Les autres chemins de cette section partent de `/srv/projects/af15-etape2`. Rien de débordé, 25,4 Go et 102 °C au plus.

### La même pièce sous deux angles

La planche large est une perspective à un point de fuite : la place du bureau, des murs et de la lampe s'y mesure. `scripts/piece.py` en tire une maquette vue d'une autre caméra, et Qwen-Image-Edit la redessine proprement, avec la planche large en référence.

| Demande | Résultat |
|---|---|
| **Maquette calculée, puis redessinée**, 2 graines | meubles à leur place sur les deux ; la seconde est retenue, `piece/piece-porte-2.png` |
| Texte seul (« la caméra tourne de 45 degrés ») | une étagère de trop près de la cheminée, bureau de forme impossible |
| Ancien angle, avec l'ordre de déplacer le bureau | bureau juste, mais la porte reste entre la bibliothèque et la cheminée, ce que la planche large contredit |

- Fenêtres, cheminée, bibliothèque, bureau et lampe gardent leur ordre et leur orientation. Écart avec la maquette : jusqu'à 70 pixels environ sur 1 248, lu à l'œil. Le bord droit du bureau sort du cadre.
- **Note de qualite : 4 sur 5**, tous les meubles à leur place. Petits écarts : bibliothèque plus étroite, lampe qui garde la même orientation. La place de la porte est compatible, pas confirmée.
- La porte est placée sur une partie du mur que la planche large ne montre pas.
- Comparaison : `piece/cote-a-cote.png`. Une seule pièce essayée. La maquette demande de relever à la main les mesures de la planche.

### Trois façons de poser un personnage

Même premier ajout et même graine pour les trois, cinq images de mise au point (`mise-au-point/comparaison-abc.png`). b et c partagent la même image redessinée.

| | a : ajout gardé, son cadre posé à bords fondus | b : redessiné, puis silhouette | c : redessiné, puis cadre fondu |
|---|---|---|---|
| Tenue et objets | gardés | manches absentes sur 2 images, tasse disparue | comme b |
| Place et taille | gardées | personnage grossi sur 3 images, passé devant le bureau sur une | comme b |
| Contour | pas de bord visible | cheveux rognés | bon, mais fenêtres floues autour |
| Teint, limite 9 | 5,2 à 7,6 ; une image à 15,6 | 1,6 à 11,0 | 1,6 à 11,0 |
| Temps par ajout, modèle chargé | 22 s | environ 45 s | environ 45 s |

**a est retenue pour le test.** Trois demandes de redessin ont été essayées ; les deux premières rendaient presque toujours un fond gris à la place de la pièce.

- **Couleurs** : le modèle assombrit la pièce. Le décor est ramené à la planche couleur par couleur. Le personnage ne reçoit qu'une correction de clarté, puis un gain vers sa planche : une courbe par couleur rosissait la peau.
- **Repère peint** : un mannequin gris, à la taille donnée par la perspective, fixe la place et l'échelle d'une personne debout. Suivi sur 3 scènes, un essai chacune. Écrit seulement, « de la tête aux pieds » n'est pas suivi. Personne assise : sans mannequin ; essayée pendant le test, plus bas.
- **Deux références au lieu de trois** : 5,2 s par étape au lieu de 7,9. Avec un gros plan du visage en troisième référence, une seconde tête est apparue une fois.
- **Retouches par le code** : yeux bleuis, bande sombre au bord de l'image, points pâles sur la joue.
- **Non vu par le code** : objet posé au mauvais endroit, coiffure ou accessoire changé, grain de beauté absent ou déplacé.

Commande : `.venv/bin/python scripts/essai-abc.py SCÈNES.json --out DOSSIER --methodes a`.

### Test à l'aveugle de la méthode a

Cinq scènes nouvelles écrites par qualite, trois essais chacune, code et planches figés avant de les lire (`test/empreintes-code.txt`). Seuil : 4 images acceptées sur 5.

**Résultat : 0 image acceptée sur 15.** Ni les 5 choisies par le code, ni les 10 autres. **Le mode automatique échoue.**

| Scène | Image choisie par le code | Cause du refus | Les deux autres essais |
|---|---|---|---|
| t1, Delphine assise sur le bureau | essai 2 | jambes nues, bottes absentes, encolure ouverte | teint 10,1 ; queue de cheval au lieu du chignon |
| t2, Yoran à la cheminée | essai 3 | grain de beauté devenu un petit trait | teint 10,9 ; teint 9,5 |
| t3, Yoran à la porte, Delphine au bureau | essai 3 | Delphine tournée à l'opposé de Yoran ; Yoran trop grand d'un tiers environ | Yoran trop grand ; dos tournés et grain de beauté absent |
| t4, Yoran tient la tasse | essai 1 | aucun défaut bloquant, mais plus de deux mineurs : regard vers nous, cheveux coupés, debout à côté du bureau | teint 11,2 et tasse qui flotte ; grain de beauté absent |
| t5, tous les deux devant la pluie | essai 2, déjà refusé par le code | décor taché, pièce redessinée | teint 37,3 et taches noires ; teint 13,0 et taches |

- Le point « pas l'air collé », ajouté à cette étape, n'a jamais été la seule cause d'un refus dans cette série. Le contact est bon dans 13 images sur 15.
- **Personne assise** (t1) : la pose est crédible sur les trois essais, main posée et tissu plié sur le bord. Les refus viennent de la tenue, de la coiffure et du teint.
- Calcul : 824 s de carte, 25,2 Go, 97 °C au plus, rien de débordé, aucune panne.
- Images : `test/planche-5-choisies.png` et `test/planche-15-essais.png`. Notes : `qualite/notes-images.md`.

### Mode semi-automatique : un rectangle par personnage

Un rectangle est tracé pour chaque personnage ; il est ajouté dans la seule découpe autour, agrandie. Mêmes scènes, mêmes graines, même méthode a, même règle de choix, trois essais. **Les rectangles ont été placés par le chef d'équipe, pas par Lucas** (`semi/rectangles.json`).

**Résultat : 1 image acceptée sur 15, et aucune des 5 choisies par le code. Le mode semi-automatique échoue aussi.**

| | Images choisies acceptées | Essais acceptés | Scènes avec au moins un bon essai |
|---|---|---|---|
| Automatique | 0 sur 5 | 0 sur 15 | 0 sur 5 |
| Semi-automatique | 0 sur 5 | 1 sur 15 | 1 sur 5 |

| Scène | Image choisie par le code | Cause du refus | Les deux autres essais |
|---|---|---|---|
| t1 | essai 1 | longs cheveux dans le dos, pas de chignon | **essai 3 accepté** ; essai 2 : teint 14,2, queue de cheval, pieds nus |
| t2 | essai 2 | ombre en forme de deuxième personne, coupée net | teint 23,2 et deux grains de beauté ; teint 10,5 |
| t3 | essai 3 | haut des cheveux de Delphine transparent, chignon absent | même transparence sur les deux, et Yoran tourné à l'opposé sur l'un |
| t4 | essai 3 | tasse et soucoupe en l'air | teint 11,0 et cheveux délavés ; teint 10,7 |
| t5 | essai 3 | deux grains de beauté côte à côte | teint 14,2 ; teint 12,3 |

Faits :

- L'image acceptée (t1, essai 3) l'est de justesse selon qualite. Le code avait donné le même total aux essais 1 et 3, et pris le premier : il ne voit pas la coiffure.
- Quatre essais n'ont que le teint comme défaut bloquant : t2 essai 3, t4 essai 2, t5 essais 1 et 2. La limite reste à 9 et ces images restent refusées.
- La place, l'échelle et la pièce sont mieux tenues : aucune échelle fausse sur 15, aucune pièce redessinée. Sur t3, le bureau est tout de même prolongé sous la main de Delphine.
- Le raccord a causé des défauts. Sur t3, la tête de Delphine monte dans la bande fondue du haut de la découpe, d'où la transparence. Sur t2, l'ombre s'arrête au bord droit de la découpe.
- Personne assise : pose bonne sur les trois essais, une image acceptée.
- Calcul : 734 s de carte, 25,3 Go, 100 °C au plus, rien de débordé, aucune panne.
- Images : `semi/planche-5-choisies.png` et `semi/planche-15-essais.png`. Notes : `qualite/notes-images-2.md`.

Ce que la comparaison ne dit pas :

- **Elle ne mesure pas le rectangle seul.** Le code a aussi été adapté : texte sans la place dans l'image ni la personne ou les meubles hors de la découpe, mannequin à la taille du rectangle, découpe plus large, bords fondus.
- Les scènes n'étaient plus nouvelles : moteurs avait vu les images de la première série. Les règles ajoutées sont générales, et réglées sur les scènes de mise au point.
- Défaut connu avant la série, non corrigé : sur une scène de mise au point, le modèle a dessiné un second bureau, aux deux tours.

Hypothèses, non vérifiées :

- Un choix fait à l'œil parmi les trois essais aurait retenu l'image acceptée de t1. Cela ne donnerait qu'une scène sur 5.
- Fondre plus loin de la tête et de l'ombre éviterait les deux défauts de raccord ; les autres causes de refus resteraient.

### Temps de carte et tests

| Série | Temps de carte |
|---|---|
| Pièce sous deux angles | 144 s |
| Mise au point du mode automatique | 2 163 s |
| Test du mode automatique | 824 s |
| Mise au point du mode semi-automatique | 465 s |
| Test du mode semi-automatique | 734 s |
| **Total** | **4 330 s sur 7 200** |

Deux limites de `scripts/etape2.py`, à corriger avant toute nouvelle série : le compte de temps est lu avant l'attente du verrou, donc deux séries qui se croisent en perdent une partie ; la limite de 2 h n'est vérifiée qu'au départ d'une série. Les 4 330 s restent justes : les séries se sont suivies.

Après les calculs, un nettoyage de `raccord.py` et de `essai-abc.py` a été vérifié sans carte : six images déjà calculées, trois de chaque mode, ressortent identiques à l'octet. Suite de tests, hors parcours du navigateur : 905 réussis.

Commande du mode semi-automatique : `.venv/bin/python scripts/essai-abc.py SCÈNES.json --cadres RECTANGLES.json --out DOSSIER --methodes a`.

### Début figé : couper avant le geste (AF-15 étape 2, 28/12/2026)

Processeur seul, sur une copie des plans du film v2. Preuves : `/srv/projects/af15-etape2/debut-fige` (`film-coupe.mp4`, `avant-apres.mp4`, `coupes.json`).

Commande : `/home/forge/ComfyUI/venv/bin/python scripts/coupe-debut.py PLANS.json DOSSIER`.

Début du geste : première image où un dixième du corps, ou trois dixièmes du visage, se déplace d'au moins 2 pixels en 4 images, caméra retirée. Le corps entier compte, pas seulement le visage. Seuils réglés sur ces cinq plans et non éprouvés sur d'autres. Le début est aussi relevé à l'œil, image par image ; le plus tôt des deux est retenu. On garde 6 images avant (0,38 s) et au moins 29 images par plan (1,81 s).

| Plan | Durée avant | Début mesuré (image) | Début à l'œil (image) | Début retenu | Coupe | Durée après | Temps avant le geste |
|---|---|---|---|---|---|---|---|
| p1 | 4,06 s | 13 | 11, la main de Delphine | 0,69 s | 5 images, 0,31 s | 3,75 s | 0,38 s |
| p2 | 4,06 s | 26 | 25, ses yeux | 1,56 s | 19 images, 1,19 s | 2,88 s | 0,38 s |
| p3 | 4,06 s | aucun personnage | 0, la vapeur | 0 s | aucune | 4,06 s | 0 s |
| p4 | 4,06 s | 35 | 36, ses paupières | 2,19 s | 29 images, 1,81 s | 2,25 s | 0,38 s |
| p5 | 4,06 s | 39 | 39, ses paupières | 2,44 s | 33 images, 2,06 s | 2,00 s | 0,38 s pour Delphine, 1,13 s pour Yoran |
| Film | 20,31 s | | | | 86 images, 5,38 s | 14,94 s | |

- La mesure et l'œil s'accordent à une image près sur p2, p4 et p5. Sur p1, la mesure voit la main 2 à 3 images trop tard : elle est petite dans la silhouette. L'œil l'emporte.
- **p5 : le geste retenu est celui de Delphine, pas celui que demande le storyboard.** Yoran détourne la tête à l'image 51, à la mesure comme à l'œil, soit 1,13 s après la coupe. Garder 0,38 s avant son geste ne laisserait que 20 images (1,25 s), sous le minimum de 1,8 s. Ce minimum ne permettrait que 3 images de coupe en plus.
- p3 n'a pas de début figé : la vapeur bouge dès la première image, et la caméra n'avance qu'à la fin. Il n'est pas coupé. Il devient le plan le plus long du film, et sa vapeur a presque disparu pendant la dernière seconde.
- Le minimum de 1,8 s n'a bloqué aucune des coupes calculées sur le premier geste ; il empêche de couper jusqu'à celui de Yoran sur p5.
- Gagné : l'attente avant le geste passe de 0,7 à 2,4 s selon le plan à 0,38 s sur les quatre plans coupés, pour le premier geste vu. Sur p5, le geste demandé, celui de Yoran, arrive après 1,13 s au lieu de 3,19 s.
- **Perdu : la place des répliques de p4 et de p5.** Aucune voix n'existe encore. D'après l'estimation du code (`speech_seconds`, plus 0,3 s de marge), p4 demande 3,56 s et p5 3,41 s ; il leur reste 2,25 et 2,00 s. Sans voix qui déborde sur le plan voisin, on ne pourrait couper que 8 images sur p4 et 10 sur p5. p1 et p2 gardent assez de place.
- Perdu aussi : de petits mouvements de lèvres avant le geste, sur p4 et p5. p5 commence maintenant sur la bouche entrouverte de Yoran.
- Rythme, sur images extraites seulement : p4 et p5 deviennent courts. Sur p4, le geste arrive presque aussitôt ; sur p5, Delphine bouge d'abord, Yoran seulement dans la seconde moitié du plan. À juger en lecture par Lucas.
- Une seule compression depuis les plans d'origine (x264, CRF 12). Ressemblance avec les sources : SSIM 0,997.

### Correction du teint quand la caméra bouge (AF-15 étape 2, 28/12/2026)

Vidéo déjà calculée : `p4-1`, première prise du plan 4, écartée du film v2 parce que la caméra recule (l'image finit à environ 0,70 fois sa taille). Image clé : `cadrages/p4-c-1-fin.png`. `scripts/couleurs.py` sans aucun changement. Preuves : `/srv/projects/af15-etape2/teint-camera` (`avant-apres.mp4`, `visages.png`, `mesures-decor.json`).

| Mesure | Avant | Après |
|---|---|---|
| Teint de Delphine, première image | 8,5 | 7,3 |
| Teint de Delphine, dernière image | 9,4 | 7,9 |
| Teint de Delphine, pire image | 9,9 | 8,3 |
| Images au-dessus de 9 | 26 sur 65 | 0 |
| Manteau, écart à l'image clé, première puis dernière image | 2,6 puis 1,2 | 0,7 puis 1,3 |
| Boiserie, écart à l'image clé, première puis dernière image | 0,7 puis 3,1 | 0,0 puis 4,2 |
| Scintillement de la peau | 0,161 | 0,192 |

- **La correction tient sur ce plan** : toutes les images passent sous 9, au-delà de l'incertitude de 0,3. Aucune variante n'a été nécessaire.
- L'essentiel vient de la première image, calée sur l'image clé. Le suivi de la dérive s'arrête de lui-même : les points restés en place passent sous 10 % du cadre à l'image 35, et le dernier réglage est gardé. La dérive d'après n'est donc pas corrigée : le teint remonte de 7,3 à 7,9.
- Limite : une dérive plus forte pendant un mouvement de caméra ne serait pas rattrapée. Un seul plan essayé, un recul ; ni panoramique, ni caméra qui bouge dès la première image.
- Décor : la boiserie finit un peu moins juste (3,1 puis 4,2). La lampe et le mur éclairé ne sont pas jugés en fin de plan : la caméra recule, la zone ne montre plus la même lumière.
- Le scintillement est calculé ici par une formule écrite pour cet essai (`mesurer.py`), pas comparable aux chiffres de l'étape 1. Avec elle, p4-2, caméra fixe, passe de 0,122 à 0,181 : même légère hausse. Aucun défaut ajouté visible sur les images extraites.

## Images en 1080p (AF-32, 27 et 28/12/2026)

Limite 272 W, même graine et même texte pour chaque méthode. Preuves : `/srv/projects/af32-essai`. Commande : `.venv/bin/python scripts/essai-1080p.py DOSSIER ÉTAPE`.

### Trois méthodes

| Méthode | Temps par image, modèle chargé | Première image, modèle relu sur le disque | VRAM au plus haut |
|---|---|---|---|
| a. 1248x720, comme avant | 3,6 s | 19 à 21 s | 12,4 Go |
| **b. calcul direct en 1920x1088, recadré en 1920x1080** | 8,5 s | 24 à 26 s | 22,4 Go |
| c. image a agrandie par SeedVR2 3B | 5,9 s, plus l'image a | 19 à 22 s, plus l'image a | 25,7 Go |

Rien de débordé en RAM, aucune pause thermique, 102 °C au plus au point chaud. SeedVR2 remplit la carte.

**Décision de Lucas : b.** SeedVR2 n'est pas retenu pour les images.

### Notes à l'aveugle

qualite a noté 46 images sans connaître la méthode (`qualite/notes.md`). Images avec un défaut, grave ou mineur :

| Critère | a, 20 images | b, 20 images | c, 6 images |
|---|---|---|---|
| Visage | 2 mineurs | 2 mineurs | 1 mineur |
| Mains | 4 mineurs | 3 mineurs | 0 |
| Netteté | 9 mineurs | 3 mineurs | 4 mineurs |
| Respect de la description | 2 graves, 4 mineurs | 2 graves, 2 mineurs | 1 mineur |
| Personne en plus | 1 | 4 | 1 |

- b est plus net. Il ajoute plus souvent des passants ou des silhouettes au fond. Lucas a jugé que ces figurants et reflets ne sont pas des doubles du personnage : aucun double certain sur les 46 images.
- c efface les taches de rousseur et déforme des boucles d'oreilles quand le visage est moyen ou petit.
- Limites : c n'a que 6 images, et les deux passages de notation ne sont pas indépendants.

### Temps et mémoire par format

La taille livrée est recadrée au centre d'un calcul au multiple de 16 supérieur.

| Format | Livré | Calculé | Temps, modèle chargé | VRAM au plus haut | Libre exigé |
|---|---|---|---|---|---|
| 1:1 | 1080x1080 | 1088x1088 | 4,6 à 4,8 s | 14,4 Go | 15 Go |
| 4:3, 3:4 | 1440x1080 | 1440x1088 | 6,0 à 6,3 s | 17,6 Go | 18 Go |
| 3:2, 2:3 | 1620x1080 | 1632x1088 | 7,0 à 7,3 s | 19,4 Go | 20 Go |
| 16:9, 9:16 | 1920x1080 | 1920x1088 | 8,5 à 8,7 s | 22,4 Go | 23 Go |
| 21:9 | 2310x990 | 2320x992 | 9,6 s | 24,5 Go | 24,3 Go |

- Le 21:9 occupe presque toute la carte. Le pic compte toute la carte, dont environ 0,3 Go de fond : l'image demande donc environ 24,2 Go. Il reste moins de 1 Go de marge au repos : un petit programme extérieur suffit à le faire attendre.
- Un carré calculé juste après un autre format montre 17,2 Go : ComfyUI garde alors de la mémoire du calcul d'avant.

### Le moteur du site (28/12/2026)

`AnimaEngine` à la suite : une 720p, les huit formats 1080p, une 720p (`moteur-final/`). Les 10 fichiers sont identiques à l'octet à ceux de l'essai, et de la taille annoncée. Recadrage et contrôle compris : 4,9 s en 1:1, 6,3 à 6,5 s en 4:3 et 3:4, 7,4 à 7,6 s en 3:2 et 2:3, 9,0 s en 16:9 et 9:16, 10,2 s en 21:9. Une seule image par format. 24,3 Go au plus, rien de débordé, 102 °C au plus.

**Faux manque de VRAM, vu puis corrigé.** Au premier lancement, la grande image a été refusée juste après la petite : ComfyUI venait de rendre 6 Go, mais le compteur de la carte les montrait encore, et ils passaient pour un programme extérieur. Mesuré : le compteur se corrige en 0,1 à 0,5 s. Un refus n'est donc cru qu'après 2 s.

### Figurants

Même graine, un seul changement au texte. Planche : `decision/figurants-avant-apres.png`.

| Image | Changement | Résultat |
|---|---|---|
| Portrait, graine 3212 | « solo » ajouté au début | les deux passants ont disparu |
| Portrait, graine 3213 | « solo » ajouté au début | le couple a disparu ; reste une petite forme sombre et floue près du bateau, peut-être une personne |
| Rue verticale, graine 3271 | « solo » ajouté au début | **sans effet** : les silhouettes des deux vitrines sont les mêmes |
| Restaurant, graine 3231 | non essayé | deux personnages voulus : « solo » ne convient pas |
| Décor, graines 3251 à 3253 | « no humans » **retiré** | personne avec ou sans : ces images ne montrent pas qu'il serve |

- Le visage, la tenue et la lumière restent très proches ; le décor, les plis et les cheveux changent un peu. Dans la rue, la main monte et le parapluie change. Aucun dégât nouveau vu.
- Trois images ne prouvent pas une règle : « solo » a retiré les passants de deux promenades, pas les reflets d'une vitrine.

### Départ d'une vidéo

Le nœud `WanImageToVideo` de ComfyUI v0.50.0 recadre l'image au centre, puis la réduit (`common_upscale(..., "bilinear", "center")`). Vérifié avec ce nœud, sur le processeur, sans modèle : un disque de 240 pixels attendus en mesure 240x240 depuis 1920x1080 et 2310x990, et 241x241 depuis 1248x720. Rien n'est étiré. Un 21:9 perd environ 26 % de sa largeur.

Défaut possible : cette réduction ne lisse pas. Sur un portrait 1920x1080 réduit en 832x480, les traits fins sont un peu plus crénelés qu'avec une réduction Lanczos (écart moyen de 1,0 sur 255, contre 0,55 depuis du 720p). Effet sur une vidéo : non mesuré. Les films gardent leurs images clés en 1248x720.

## Composants de la page Voix (AF-28, 29/12/2026)

Séparation, regroupement des locuteurs, entraînement et conversion tournent sur la carte, à 272 W. Le code de ML-Anime-Voice n'est pas sur la machine : seuls ses composants sont éprouvés. Voix : LibriSpeech dev-clean, en anglais, enregistrée à 16 kHz. **Aucun son n'a été écouté.** Commande : `.venv/bin/python scripts/check-voice.py ESSAI`. Preuves : `/srv/projects/af28-essai/journaux`. Installation : `~/voix/INSTALLE.md`.

| Essai | Précision | Temps | VRAM de la carte au plus haut | Point chaud |
|---|---|---|---|---|
| Séparer 60 s, MelBand RoFormer | fp32 | 9,0 s, puis 3,8 s | 5,0 Go | 88 °C |
| Séparer 60 s, BS-RoFormer 1297 | fp32 | 24,2 s, puis 23,3 s | 4,3 Go | 93 °C |
| Découpage et ECAPA, 585 s de voix | fp32 | 94 s, processeur et carte compris | 1,5 Go | 107 °C |
| Préparer 6 min 40 s de voix | fp32 | 8 s de découpe, 43 s d'extraction | 2,9 Go | 80 °C |
| Entraîner, 20 époques en 4 tranches | bf16 | 398 s ; une époque lancée 8 à 10 s, la première de chaque tranche 25 à 27 s, la 7e 32 s | 23,6 Go | 101 °C mesurés, avec des trous |
| Convertir une phrase de 2,5 à 3 s | fp32 | 15 à 20 s, chargement compris | 3,6 Go | 61 °C |

Aucun débordement en RAM, aucune pause pour chaleur.

- **Trous du relevé** : pendant l'entraînement, le relevé de température s'est arrêté 23, 14, 13, 6 et 6 s. Le vrai maximum a donc pu dépasser 101 °C. Cause : le fil du gardien écrivait lui-même sur le disque des sauvegardes (1,3 Go chacune), et ext4 le faisait attendre. Reproduit sans calcul : trous de 3 à 17 s avec l'ancien relevé, aucun avec un gardien sans écriture au même moment.
- **Après correction** : un fil à part écrit. Une tranche de 6 époques avec trois sauvegardes : 101 relevés, 1 s au plus entre deux, 96 °C et 23,3 Go au plus. Preuves : `/srv/projects/af28-essai/journaux-carte`.
- **Puissance** : la limite est restée à 272 W, mais 106 relevés la dépassent, jusqu'à 324 W et 5 s de suite. Pendant la tranche corrigée : 25 relevés, 304 W au plus.

- **Séparation** : une voix et une musique d'ACE-Step à puissance égale. SI-SDR de la voix : 0,9 dB avant, 20,4 dB après avec MelBand, 21,2 dB avec BS-RoFormer. Un seul mélange, plus facile qu'un vrai épisode : voix sans aigus, ni bruitages ni écho.
- **Locuteurs** : deux groupes de trois personnes, 30 phrases chacun, nombre de personnes donné d'avance. Parole attribuée à la mauvaise personne : 0,3 % et 0 %. Personne ne parle en même temps qu'un autre. Ce score exclut 10 à 12 % du temps, hors des morceaux découpés. Sans donner le nombre de personnes, aucun des quatre seuils essayés (0,5 à 0,8) ne trouve 3 personnes dans les deux groupes.
- **ECAPA va mieux sur le processeur** : 7 et 12 s, contre 25 et 30 s sur la carte, qui est montée à 107 °C. Résultats identiques à 0,000002 près. Comparaison au premier passage seulement : cache chaud non essayé.
- **Entraînement** : pertes finies et variables, mais sans baisse nette en 20 époques. Elles ne prouvent pas que le modèle progresse.
- **Pic de VRAM** : environ 8 Go la plupart du temps, mais 20 à 23,6 Go pendant moins d'une seconde par tranche. Il faut donc la carte presque entière : le script exige 24 Go libres, soit le pic et 0,4 Go de marge.
- **Reprise** : chaque tranche relit la sauvegarde de la précédente et continue au bon pas, jusqu'à 420.
- **Convolutions dilatées** : la lenteur connue sur cette carte n'apparaît pas avec PyTorch 2.14.1 et `MIOPEN_FIND_MODE=2`, qu'Applio pose lui-même. En bf16, 1,29 ms avec dilatation contre 1,33 ms sans. Applio mesure, puis décide seul : son contournement s'est activé une fois, dans le processus 1475932 de la deuxième tranche. Le forcer ne change pas la durée d'une époque.
- **Conversion** : trois phrases d'une autre femme, jamais vues. Ressemblance ECAPA avec la voix cible : 0,09 à 0,17 avant, 0,56 à 0,58 après. Durée gardée à 15 ms près.
- **Repères de ressemblance** : la vraie voix donne 0,87 dans le même chapitre, mais 0,59 dans un autre ; 117 phrases d'autres personnes donnent 0,40 au plus.
- **Effet de l'entraînement**, mesuré par le contrôle qualité sur processeur, 8 phrases, ressemblance moyenne :

| Modèle | Sans index | Avec index |
|---|---|---|
| Base, sans entraînement | 0,21 | 0,23 |
| 2 époques | 0,34 | non mesuré |
| 8 époques | 0,43 | non mesuré |
| 20 époques | 0,55 | 0,59 |

- **Coupure thermique** : seuil abaissé en plein entraînement, les 7 processus d'Applio sont morts en 0,53 s, puis la tranche a été refaite. Le gardien n'accepte qu'un processus par relevé : le script les lui désigne l'un après l'autre.
- **Non essayé** : fp16, 40 kHz, voix japonaise ou française, extrait d'anime.

## Moteur voix sous ROCm (AF-42, 30/12/2026)

Installation de `moteur-voix/` et test technique `03_smoke_test.py`, deux passages à la suite. Limite de 272 W, ComfyUI au repos, 25,1 Go de VRAM libres avant chaque passage, aucun réseau extérieur pour les programmes. Lancement : `.venv/bin/python scripts/check-voice-engine.py --vram 24 --nom smoke -- python3 scripts/03_smoke_test.py`. Les deux passages ont en plus été lancés sans réseau, à travers un script `isole.sh` placé dans `/tmp` et disparu au redémarrage : cette commande seule ne coupe pas le réseau. Preuves : `/srv/projects/af42-essai` (`smoke-1`, `smoke-2`, `repli-cpu`, `journaux`).

**Résultat : séparation, entraînement et inférence passent, deux fois sur deux.** Le code de sortie est 0. Le signal de test est synthétique : cela prouve que les calculs marchent sur la carte, pas que les voix sont bonnes. Aucun son n'a été écouté.

| Test | Résultat | Temps, passages 1 et 2 | VRAM de la carte au plus haut | Point chaud | Puissance |
|---|---|---|---|---|---|
| Calcul GPU, préparation | réussi | non isolé ; 2,3 s | 974 Mio | 51 °C | 12 W |
| Calcul GPU, Applio | réussi | non isolé ; 1,8 s | 974 Mio | 53 °C | 31 W |
| ONNX Runtime, préparation | **non testable** | non isolé ; 1,9 s | 776 Mio | 52 °C | 31 W |
| ONNX Runtime, Applio | **non testable** | non isolé ; 1,6 s | 602 Mio | 52 °C | 12 W |
| Rétropropagation conv1d | réussi | 30 s ; 13 s | 1202 Mio | 83 °C | 194 W |
| Séparation de 12 s | réussi, SI-SDR de 7,6 à 34,0 dB | 10 s ; 8 s | 4062 Mio | 83 °C | 300 W |
| Chargement d'Applio | réussi | 18 s ; 10 s | 1979 Mio | 67 °C | 125 W |
| Entraînement, 1 époque de 9 pas, bf16 | réussi | 77 s ; 62 s | 6273 Mio | 88 °C | 263 W |
| Inférence, 12 s converties | réussi | 19 s ; 17 s | 6424 Mio | 74 °C | 223 W |

VRAM, point chaud et puissance : maximum des deux passages, sauf pour les quatre premiers tests, où chaleur et puissance viennent du second. Relevé une fois par seconde : un test de 2 s n'a que deux ou trois points. Pour l'inférence, le relevé interne du moteur a manqué le pic (3618 Mio au passage 1, 5672 au passage 2) : 6424 Mio vient du relevé du lanceur, au passage 1. Passages entiers : 178 s, puis 122 s ; le premier compile les noyaux de la carte.

- **Relevé** : aucun trou, 1 s au plus entre deux lignes. Aucun débordement en RAM, aucune pause, aucune coupure.
- **Puissance** : trois relevés dépassent la limite de 272 W (300, 279 et 275 W), pendant la séparation. La limite n'a pas changé ; mêmes pointes que dans AF-28.
- **ONNX Runtime** calcule sur le processeur sous ROCm. Ces deux tests ne sont ni réussis ni ratés ; la séparation et la conversion utilisent PyTorch.
- **Repli sur le processeur** : avec la carte cachée (`HIP_VISIBLE_DEVICES=-1`), les cinq tests lancés échouent et le code de sortie est 1. Ce cas couvre une carte absente, pas un repli partiel au milieu d'un calcul.
- **Entraînement très court** : le détecteur n'entend que 1,3 s de parole dans les 80 s de signal synthétique. La VRAM d'un vrai entraînement sera plus haute : AF-28 a mesuré 23,6 Go.

### Téléchargements

**Incident** : un premier calcul des versions par uv a téléchargé la roue de torch pour ROCm, déjà sur la machine. Reçu : 1 059 Mo, pour un plafond de 150 Mo. L'index de PyTorch ne donne pas de métadonnées séparées pour torch, et uv prend alors la roue entière. Rien n'avait été installé.

Reprise, avec l'accord de Lucas : nouveau plafond de 150 Mo et coupure automatique à 120 Mo, éprouvée d'abord sur un faux compteur. Reçu : **78,7 Mo** (78 741 057 octets), tous trafics compris, dont 55,4 Mo pour 24 paquets et 19,2 Mo pour Applio 3.7.2. La coupure n'a pas servi.

- uv a ensuite travaillé sans réseau, avec les métadonnées de torch et de triton lues dans l'installation d'AF-28. Les deux environnements reprennent leurs fichiers par liens physiques.
- Les empreintes de torch, torchaudio, torchvision et triton-rocm viennent de l'index officiel de PyTorch ; celles des autres paquets, de PyPI. Les fichiers de torch repris d'AF-28 ne sont pas comparés à cette empreinte, qui porte sur la roue.
- Une seconde exécution de `02_setup.py` n'a changé aucun fichier.
- **Depuis** : `02_setup.py`, `--relock` compris, refuse de démarrer sous ROCm s'il devait télécharger torch. Il faut `--torch-from`, qui reprend un torch installé, ou l'accord explicite `--telecharger-torch`.

## Séparation et découpage des voix (AF-42, 30/12/2026)

Étapes 05 et 06 de `moteur-voix/`, lancées par `animeforge voice prepare` avec une base jetable et le vrai verrou de la carte. Limite de 272 W relue avant chaque série, ComfyUI au repos. Preuves et outils : `/srv/projects/af42-essai`.

**Extrait** : 108 s fabriquées, vérité connue. Trois personnes de LibriSpeech (deux femmes, un homme), 20 tours de 1,2 à 14 s, musique 6 dB sous la voix en moyenne. Un tour est saturé, un autre réverbéré. Deux versions : stéréo et 5.1. **C'est un cas facile** : lecture calme, micro propre, musique sans chant, personne ne parle en même temps. Aucun extrait d'anime n'a été essayé et aucun son n'a été écouté.

| Mesure | Stéréo | 5.1, canal central |
|---|---|---|
| SI-SDR avant, après (tour saturé écarté) | 6,3 puis 22,3 dB | 16,9 puis 24,4 dB |
| Séparation, chargement compris | 50 s | 49 s |
| Parole attribuée à la mauvaise personne, 3 personnes annoncées | 2,2 % | 2,2 % |
| Parole perdue, passages de moins de 3 s | 10,1 % | 10,0 % |
| Segments de la cible : acceptés, sur ceux qui devaient l'être | 7 sur 7 | 8 sur 8 |

- **Carte** : 3,9 Go au plus haut, sans débordement ; 90 °C au plus, aucune pause, aucune coupure. Besoin annoncé dans le code : 8 Go.
- **Puissance** : 269 W en moyenne pendant le calcul, mais la moitié des relevés dépasse 272 W et le plus haut atteint 367 W, à 5 relevés par seconde. La limite n'a pas changé.
- **Découpage** : 20 s sur processeur, empreintes comprises. ECAPA est limité à 8 fils : avec 24, un extrait de 5 s prend 1,85 s au lieu de 0,06 s.
- **Parole perdue** : les 10 % ne valent que pour cet extrait. Sur 12 autres scènes, le contrôle qualité a mesuré **17 à 49 %** : une pause de plus de 300 ms coupe la phrase, et les morceaux de moins de 3 s sont écartés. Seuils `min_silence_ms` et `min_duration_s` à calibrer sur de vrais extraits, au choix de Lucas.
- **Erreur d'attribution** : un seul segment, où deux personnes se suivent à 0,35 s d'écart ; le détecteur de parole les a réunies. Pour la cible, un second contrôle par fenêtres de 1,5 s demande alors une écoute. Sur 3 personnes et des segments de 5 s, il voit 7 à 8 fois sur 10 une autre voix qui dure 1 s, et presque toujours à partir de 1,5 s ; aucune fausse alerte sur 60 segments purs. Sans lui, un segment occupé à 30 % par une autre voix était accepté 5 à 8 fois sur 10.
- **Silence** : le seuil de 30 % est trop serré. Des phrases propres sont mesurées entre 14 et 35 %, et le niveau de l'enregistrement compte. À calibrer.
- **Coupure et reprise** : le terminal tué net au milieu de la séparation ne laisse aucun processus ; relancée, la demande repart et finit. Ce qui est déjà fait est sauté.
- **Environnements** d'AnimeForge et de ComfyUI : mêmes paquets et mêmes fichiers avant et après.

### Réverbération estimée

74 phrases de LibriSpeech, réverbération synthétique de durée connue, seuil de 0,5 s :

| Durée vraie | Son direct égal à la réverbération : estimée (médiane), signalée | Son direct 6 dB au-dessus |
|---|---|---|
| aucune ajoutée | 0,29 s, 8 % | |
| 0,3 s | 0,38 s, 7 % | 0,34 s, 3 % |
| 0,5 s | 0,51 s, 57 % | 0,43 s, 9 % |
| 0,8 s | 0,67 s, 100 % | 0,52 s, 68 % |
| 1,2 s | 0,80 s, 100 % | 0,59 s, 95 % |

Elle classe à peu près, mais sa valeur est fausse au-delà de 0,5 s et elle signale à tort une phrase propre sur 12. Elle demande donc une écoute et ne rejette jamais seule.

## Clips longs, références et calibrage des voix (AF-43, 31/12/2026)

Mêmes extraits fabriqués qu'en AF-42 : **toujours aucun vrai extrait d'anime**, et aucun son n'a été écouté. Limite de 272 W, ComfyUI au repos, verrou de la carte tenu. Clips longs : l'extrait de 108 s répété.

### Clip de 45 min

| | 108 s | 15 min | 45 min |
|---|---|---|---|
| Séparation, chargement compris | 50 s | 388 s | 1150 s |
| VRAM au plus haut, toute la carte | 4,20 Go | 4,20 Go | 4,20 Go |
| Débordement en RAM | aucun | aucun | aucun |
| Point chaud | 91 °C | 92 °C | 93 °C |

- **La VRAM ne dépend pas de la durée** : la croissance de 1,4 Mo par seconde supposée en AF-42 était fausse. Le besoin annoncé de 8 Go tient donc à 45 min, avec 3,8 Go de marge. Il n'a pas changé.
- **Puissance** : relevés jusqu'à 373 W à 45 min, limite toujours à 272 W, aucune pause ni coupure.
- **Sur processeur, à 45 min** : analyse par `voice.py add` 31 s ; parole et empreintes 290 s et 2,2 Go de RAM ; jugement de 400 passages 90 s ; clip déjà fait, sauté en 1 s ; réponses d'écoute 0,4 s.
- **Disque, à 45 min en stéréo 44,1 kHz** : 1,6 Go (682 Mo extraits, 682 Mo séparés, 250 Mo de passages). Un 5.1 en 48 kHz prendra plus.
- **Non mesurés** : la RAM de la séparation à 45 min, et un vrai clip de cette durée.

### Références apprises

Deux clips de la même scène, stéréo puis 5.1, trois personnes, par les vrais moteurs.

- Un seul choix « c'est lui » donne 5 références, de 178 à 193 Hz. Le second clip est alors reconnu seul : 8 passages acceptés, tous de la bonne personne.
- **C'est un cas très facile** : même scène, mêmes phrases, même micro. Reconnaître quelqu'un d'un épisode à l'autre n'est pas prouvé.
- Un passage refusé à l'écoute quitte les références, et le clip reconnu grâce à lui est signalé à refaire. Les mêmes réponses envoyées deux fois donnent le même rapport.
- Parcours complet par les vrais moteurs : clip déposé avec un nom de voix piégé (`--track=9 ; $(id)`), gardé tel quel ; question de piste ; séparation ; choix ; second clip de 40 s reconnu seul ; premier clip retiré sans reste, et question reposée pour le second.
- Choix oublié : les passages automatiques de ce clip sortent du dataset, la question revient. Autre choix : les références sont remplacées.

### Outil de calibrage

`scripts/calibrate-voice.py`, 9 réglages, 85 s pour 108 s de scène. Version 5.1 :

| Durée minimale | Silence | Parole écartée, trop courte | Passages | Acceptés sans écoute | Passages à deux voix |
|---|---|---|---|---|---|
| 1,5 s | 300 ms | 3,4 % | 19 | 73 % de la parole | 1 |
| **3 s** | **300 ms** (actuel) | 10,0 % | 16 | 68 % | 1 |
| 2 s | 500 ms | 2,7 % | 17 | 59 % | 2 |
| 1,5 s | 800 ms | 0 % | 13 | 16 % | 10 |

Sur cet extrait, allonger le silence réunit deux personnes dans un même passage, alors que baisser la durée minimale perd moins de parole. **Aucun seuil n'a été changé** : à refaire sur un vrai extrait, à l'écoute. Arrêté pendant la séparation, ou avec une piste inexistante, l'outil n'a rien laissé derrière lui. Tué net (`SIGKILL`), il laisserait son dossier.

## Agrandissement avec Real-ESRGAN (AF-35, 01/01/2027)

Carte à 272 W, PyTorch ROCm en demi-précision, `spandrel` 0.4.2. Mesures de video ; qualite en a refait 12, toutes à 5 % près. Preuves : `/srv/projects/af35-essai/rapports`, et `qualite/` pour le contrôle.

Sources : 10 s d'un film AnimeForge (832x480, 160 images, 16 images/s) pour l'anime ; un film en 3D (720x358, 240 images) pour les images réelles, **qui n'est pas une vraie prise de vues** ; un épisode 1080p fabriqué.

### Vitesse, mémoire et chaleur

Images/s de toute la chaîne : lecture, modèle, réduction, encodage x264 medium CRF 16. Démarrage non compté.

| Modèle | Petite source : 1080p / 1440p / 4K | Source 1080p : 1440p / 4K | VRAM de la carte, petite source / 1080p | Point chaud, petite source |
|---|---|---|---|---|
| animevideov3 | 98 / 60 / 37 | 17,6 / 15,4 | 1,1 / 1,6 Go | 89 °C |
| v2-xsx2 | 108 / 65 / 41 | 18,8 / 16,4 | 1,0 / 1,4 Go | 89 °C |
| v2-xsx4 | 100 / 75 / 39 | 17,0 / 15,7 | 1,1 / 1,6 Go | 91 °C |
| x4plus-anime | 10,1 / 10,0 / 9,7 | 1,8 / 1,8 | 3,1 / 13,4 Go | 91 °C |
| general, débruitage 0,5 | 87 / 77 / 36 | environ 10 / 9,3 | 1,0 / 1,6 Go | 93 °C |
| x2plus | 18,5 / 18,4 / 17,6 | 2,6 / 2,6 | 2,2 / 3,9 Go | 98 °C |
| x4plus | 5,2 / 5,2 / 5,1 | 0,60 / 0,60 | 6,8 / 14,4 Go | 96 °C |

- **Source 1080p** : 24 images seulement pour les trois modèles lourds, 240 pour les autres.
- **Chaleur** : 102 °C au plus (x2plus, source 1080p), aucune pause. Sur 5 min, animevideov3 et x4plus restent à 88 °C au plus.
- **Demi-précision suffisante** : aucune image noire ; moins de 0,08 niveau d'écart moyen avec la précision complète, sur 4 images.
- **Première image lente** : ROCm cherche un réglage à chaque nouvelle taille d'image, puis le garde dans `~/.config/miopen` et `~/.cache/miopen`. 84 s pour x4plus-anime en 832x480, 798 s en 1080p. `MIOPEN_FIND_MODE=FAST` : moins d'une seconde, mais un calcul 12 à 26 % plus lent.
- **Tuiles** : aucun raccord visible sur les 6 réglages regardés ; près du raccord, le même écart que sur toute l'image.

### Estimations

Calculées, jamais mesurées sur un film entier. Prévoir au moins 25 % de marge. Épisode et film à 24000/1001.

Pour general, x2plus et x4plus, la vitesse vient d'une source de 720x358. Les durées en 832x480 la corrigent du nombre de pixels (1,55 fois plus) : 87 images/s deviennent environ 56, donc 10 min et non 6,6 pour 24 min. Vérifié ensuite par une mesure directe de general en 832x480 : 57 images/s sur 1 280 images, soit 10,1 min.

| Modèle | 20 s AnimeForge, 1080p / 4K | 24 min, 832x480 vers 1080p / 4K | 24 min, 1080p vers 4K | 2 h, 1080p vers 4K |
|---|---|---|---|---|
| animevideov3 | 8 / 14 s | 6 / 16 min | 37 min | 3,1 h |
| v2-xsx2 | 8 / 13 s | 5 / 14 min | 35 min | 2,9 h |
| v2-xsx4 | 8 / 13 s | 6 / 15 min | 37 min | 3,1 h |
| x4plus-anime | 37 / 38 s | 57 / 59 min | 5,4 h | 26,8 h |
| general 0,5 | 11 / 19 s | 10 / 25 min | 62 min | 5,1 h |
| x2plus | 32 / 33 s | 48 / 51 min | 3,8 h | 18,8 h |
| x4plus | environ 2 min | 2,9 h | 16,1 h | 80,3 h |

Poids avec animevideov3, extrapolé de 10 s : 24 min font environ 1,0 Go en 1080p, 1,7 Go en 1440p et 3,9 Go en 4K.

### Rendu des modèles d'anime, en 1080p

Suites de 6 à 9 images regardées côte à côte ; **la lecture en mouvement reste à juger**.

| Modèle | Blocs immobiles variant de plus d'un niveau | Vu |
|---|---|---|
| animevideov3 | 0,48 % | le plus stable et le plus fidèle |
| v2-xsx4 | 0,63 % | peau plus jaune, halo clair |
| x4plus-anime | 0,75 % | trait très net, peau plus rose, détails redessinés |
| v2-xsx2 | 0,82 % | contraste forcé, halos |

Les quatre perdent la couleur de l'iris sur un petit visage. Les gros plans sont bons.

### ncnn et encodage

- **ncnn**, images PNG comprises, contre le modèle seul sous ROCm : 15,6 contre 118 images/s (animevideov3), 2,6 contre 10,6 (x4plus-anime), 0,93 contre 3,3 (x4plus).

| Encodage | 1080p / 1440p / 4K, images/s | Poids de 10 s en 4K | Lu par Chromium |
|---|---|---|---|
| x264 medium CRF 16, processeur | 122 / 69 / 30 | 18,2 Mo | oui |
| x264 veryfast CRF 16, processeur | 284 / 164 / 75 | 16,7 Mo | oui |
| x265 medium CRF 20, processeur | 46 / 30 / 14 | 5,4 Mo | non |
| AV1 preset 8 CRF 24, processeur | 44 / 30 / 19 | 3,9 Mo | oui |
| H.264 QP 18, carte | 288 / 208 / 98 | 8,4 Mo | oui |
| HEVC QP 20, carte | 390 / 271 / 146 | 8,1 Mo | non |
| AV1 qualité 60, carte | 512 / 368 / 178 | 4,9 Mo | oui, avec bande noire |

HEVC et AV1 sur la carte ajoutent une bande, même en 1920x1080 exact : 1088 et 1082 lignes décodées. Seul H.264 est juste dans toutes les tailles.

### Image demandée pendant une mesure

Le 01/01/2027, une image demandée pendant une mesure a trouvé la carte prise. Le journal du site l'annonce « en échec », mais la file a attendu 30 s (`busy_retry`), a repris seule et a fini l'image à 18:24:22, sans erreur en base. Le mot « échec » du journal est trompeur. Une première version de cette page parlait d'un échec : c'était faux.

**Non mesurés** : une vraie prise de vues, une vidéo longue entière, la chaîne complète avec H.264 sur la carte, un autre navigateur, un vrai téléphone.

### Phase B : vrai moteur, encodage 4K, couleurs et préparation (01/01/2027)

Carte à 272 W, machine calme, vitesse en régime établi, encodage compris. Mesures de video, pas encore refaites par qualite. Preuves : `/srv/projects/af35-essai/rapports/b/` et `journaux/b-*.log`.

- **832x480 vers 1080p**, images/s : animevideov3 99, v2-xsx2 109, v2-xsx4 98, general 57, x2plus 12,8, x4plus 3,3. 24 min à 23,976 avec general : 10 min.
- **Temps annoncé** : de 2 % trop bas à 29 % trop haut sur 17 essais de 18 à 52 s, avant la marge de 25 %. Aucune vidéo de plus de 80 s dans cette série.

**4K, x264 contre H.264 sur la carte**, images/s :

| Modèle | Depuis 832x480 | Depuis 1080p |
|---|---|---|
| animevideov3 | 35 / 70 | 16,6 / 17,0 |
| general | 40 / 42 | 10,0 / 10,0 |
| x2plus | 12,6 / 12,5 | non mesuré |

Un film AnimeForge en 1080p donne, pour 24 min en 4K, 3,2 Go en x264 et 1,7 Go sur la carte (calculé d'après un extrait). Une première mesure, 11,2 et 7,6 Go, venait d'une mire de couleurs : sans valeur. Sur deux images agrandies, aucune différence vue entre les deux encodages.

**« Garder les couleurs d'origine »**, 1080p, deux images d'un film. Écart de teinte avec la source agrandie sans IA (distance a/b en Lab), sans l'option puis avec :

| Modèle | Peau claire | Peau mate | Yeux | Liserés |
|---|---|---|---|---|
| animevideov3 | 1,21 / 0,64 | 1,13 / 0,46 | 1,96 / 1,38 | 3,57 / 2,33 |
| x4plus-anime | 2,30 / 0,65 | 1,01 / 0,51 | 2,58 / 1,52 | 5,76 / 3,27 |
| v2-xsx2 | 1,57 / 0,67 | 1,20 / 0,48 | 2,53 / 1,52 | 4,98 / 2,97 |
| v2-xsx4 | 2,64 / 0,68 | 2,23 / 0,44 | 2,67 / 1,65 | 5,14 / 3,24 |

Aucune couleur ne bave sur les traits ; les petits détails colorés pâlissent un peu. Moins de 3 % de temps en plus. Scintillement et 4K non mesurés avec l'option.

**Préparation de la carte**, la première fois, en secondes :

| Modèle | 832x480 | 720p | 1080p |
|---|---|---|---|
| animevideov3, v2-xsx4, general (réglage partagé) | 3,6 | 8 | 22 |
| v2-xsx2 | 1,5 | 3 | 9 |
| x2plus | 19 | environ 67 | 140 |
| x4plus | 100 | environ 290 | 722 |

x4plus-anime profite du réglage de x4plus (vu en 832x480). Interrompue, la préparation garde les réglages trouvés ; 10 arrêts brutaux n'ont rien abîmé. Coupée trop souvent, elle ne finit pas : x2plus toutes les 8 s, x4plus-anime toutes les 25 s.
