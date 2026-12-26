# Mesures

## llama-server avec Vulkan (AF-04, 25/12/2026)

llama.cpp b13708, RADV Mesa 25.2.8, RX 7900 XTX. Contexte de 4096 tokens, une seule requête à la fois.

Modèle de test : `Qwen3-1.7B-Q8_0.gguf` (1,83 Go, Apache 2.0), dans `/srv/models/llm/test`.

- Source : https://huggingface.co/Qwen/Qwen3-1.7B-GGUF, révision `90862c4b9d2787eaed51d12237eafdfe7c5f6077`
- SHA-256 : `061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`

Commande : `.venv/bin/python scripts/check-llama.py /srv/models/llm/test/Qwen3-1.7B-Q8_0.gguf 2.6`

- VRAM occupée : 129 Mo avant, 2491 Mo pendant, 129 Mo après l'arrêt.
- Prêt en 1,2 s. Vitesse : 283 tokens/s, médiane de 5 générations de 512 tokens (281 à 284).

Carte prise par un autre programme (essai avec un processus PyTorch de 24 à 25 Go) :

- Sans contrôle, llama-server démarre sans erreur, mais 1,5 Go passent en RAM : 23 tokens/s au lieu de 161 sur le même essai court (64 tokens, 4 requêtes possibles à la fois).
- Avec contrôle : refus avant le chargement si la carte est déjà prise, arrêt à la requête suivante si elle est prise en cours de route.

Ces chiffres ne disent rien de Qwen4-35B-A3B : à mesurer après AF-05.

## Images clés avec Anima (AF-06, 25/12/2026)

Anima Turbo v1.2, ComfyUI v0.50.0, RX 7900 XTX. 1248x720, 10 étapes, CFG 1, `euler`, `simple`.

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

- L'interface propose les surfaces de 832x480 (« 480p ») et de 1248x720 (« 720p »). Au-delà, le besoin annoncé de 13 Go ne suffit plus.
- Temps annoncé sur le bouton Générer : 1,7 ou 3,4 s par image, plus 6 s si Anima n'est pas chargé. Essais réels de 4 images en 720p dans le navigateur : 14,3 s modèle chargé (13,6 annoncées), 20,8 s chargement compris (19,6 annoncées).
- Français : 3 textes traduits mot à mot, même graine. En anglais, les éléments demandés sont là. En français, presque tout est perdu (écharpe, pluie, pêcheur, chat, couleur des cheveux). La fiche du modèle ne dit rien des langues.

## Vidéo avec AniSora V3.2 (AF-07, 25/12/2026)

ComfyUI v0.50.0, PyTorch 2.14.1 ROCm 7.2, RX 7900 XTX. 832x480, 65 images à 16 images/s, 8 étapes (3 HIGH, 5 LOW), CFG 1, shift 5, `uni_pc_bh2`. Images de départ : AF-06.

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

Rien n'est repoussé en RAM, mais ROCm a suspendu le calcul de 0,8 à 4,7 s par vidéo. Le maximum du point chaud dépasse celui de la température moyenne de la carte de 36 à 41 °C ; ces maximums ne sont pas forcément du même instant, le banc donnera la mesure simultanée.

Ni la description, ni le score de mouvement, ni le shift ne changent le temps de façon sensible (275 s : la description était celle de l'essai précédent, son encodage n'a pas été refait). Avec 285 s par vidéo, le 720p coûte 7 fois plus : Lucas l'écarte et reste en 832x480, avec agrandissement en 1080p ensuite. Le réglage par défaut du moteur n'a pas changé.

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

Dans l'ordre, ce que ces essais recommandent pour la vidéo, au choix de Lucas :

1. Passer aux descriptions longues, avec le même canevas pour chaque plan : décor, personnage, mouvements dans l'ordre, puis ce qui ne doit pas changer.
2. Garder shift 5 et cesser de régler le score de mouvement plan par plan : 3,0, la valeur par défaut du moteur, suffit.
3. Dépenser le temps gagné en prises : deux prises en 832x480 prennent moins de 10 minutes, une seule en 1280x720 en prend 34. Les défauts restants changent d'une graine à l'autre ou viennent de l'image clé.
