# Agrandir une vidéo (AF-35)

Contexte commun aux agents, à lire au départ. Carte : https://trello.com/c/gQS0jtsY. Décisions de Lucas, 01/01/2027. Ce qui n'a pas de source ici est « non mesuré ». Les mesures vont dans [mesures](mesures.md).

## La page « Agrandir »

1. Déposer un .mp4, .mkv ou .mov, ou choisir un film du site.
2. Choisir le modèle, dans deux groupes, « Anime » et « Images réelles » : une phrase par modèle, le défaut signalé.
3. Choisir à part la résolution : 1080p, 1440p ou 4K.
4. Voir le temps, la taille et le coût en crédits estimés, avant de lancer.
5. Essayer 1 à 4 modèles sur un extrait de 10 s au plus, et comparer avec un curseur.
6. Lancer, voir le temps restant, mettre en pause, reprendre ou annuler.
7. Regarder et télécharger le résultat, où le modèle reste noté.

## Real-ESRGAN, et rien d'autre

[Dépôt](https://github.com/xinntao/Real-ESRGAN), BSD-3, commit a4abfb2. Chaque image est redessinée seule, sans regarder ses voisines : surveiller le scintillement.

| Modèle | Groupe | Échelle | Version officielle | Note |
|---|---|---|---|---|
| realesr-animevideov3 | anime | x4 | v0.2.5.0 | très léger, défaut |
| RealESRGAN_x4plus_anime_6B | anime | x4 | v0.2.2.4 | trait plus marqué, plus lent |
| RealESRGANv2-animevideo-xsx2 | anime | x2 | v0.2.3.0 | ancienne version |
| RealESRGANv2-animevideo-xsx4 | anime | x4 | v0.2.3.0 | ancienne version |
| realesr-general-x4v3 | réel | x4 | v0.2.5.0 | léger ; débruitage réglé avec realesr-general-wdn-x4v3 |
| RealESRGAN_x4plus | réel | x4 | v0.1.0 | lourd |
| RealESRGAN_x2plus | réel | x2 | v0.2.1 | lourd |

- Huit fichiers, 169 Mo. Tailles et SHA-256 : commentaire de la carte du 01/01/2027.
- Les 4 modèles d'anime restent tous au choix. Un modèle qui échoue sur la carte reste affiché, indisponible, avec la raison.
- **Moteur principal** : PyTorch ROCm, à prouver modèle par modèle, en demi-précision, puis en précision complète si l'image est noire ou abîmée.
- **ncnn-Vulkan** officiel : comparaison, et secours si ROCm échoue, pour animevideov3, x4plus-anime et x4plus seulement.
- **Chargement** : `spandrel` 0.4.2, poids seuls, jamais un .pth complet. `basicsr` ne s'installe pas avec un PyTorch récent.
- **Ne pas reprendre `inference_realesrgan_video.py`** : cadence approchée, une seule piste son, sous-titres perdus, image sautée si la mémoire manque, noms de fichiers passés au shell.
- **Taille** : proportions gardées, sans bandes. 832x480 donne 1872x1080 (x2,25). Modèle trop fort : réduction propre à la cible. Trop faible (832x480 vers la 4K, x4,5) : complément par un agrandissement classique, signalé.

## Règles

**Images**
- En flux : FFmpeg, modèle, FFmpeg. Jamais toutes les images sur le disque.
- Morceaux courts, avec reprise. L'assemblage ne perd ni ne double une image.
- Cadence exacte, en fraction : 24000/1001 reste 24000/1001, 16 reste 16. Horodatages gardés si elle varie. Même nombre d'images, même durée, contrôlés avec `ffprobe` : un écart est un échec. Aucune image inventée, pas de RIFE.
- Couleurs, plage et proportions conservées. Vidéo entrelacée ou déjà à la bonne taille : signalée avant de lancer. HDR : signalé et refusé pour l'instant.
- VRAM insuffisante : tuiles plus petites, puis échec clair. Jamais d'image sautée.

**Fichiers**
- Toutes les pistes son, sous-titres, polices et chapitres copiés ; son calé à une image près. Sortie .mkv si le .mp4 ne peut pas tout garder.
- L'original reste intact pendant le calcul et n'est jamais remplacé par la sortie.
- Commandes sans shell, noms régénérés, contenu vérifié par `ffprobe`.
- Place vérifiée avant et pendant : original, morceaux et sortie. 10 Go libres au minimum.

**File et comptes**
- Un seul gros modèle à la fois. Un rendu demandé passe entre deux morceaux. `thermal.py` et ses seuils ne changent pas.
- Chacun ne voit que ses vidéos (AF-37).
- Crédits selon la durée et la résolution, prix réglable par l'administrateur, remboursés en cas d'échec, jamais comptés deux fois (AF-38).

## Interdit

Chercher ou télécharger une vidéo en ligne, utiliser un service en ligne ou un autre agrandisseur, changer un seuil thermique, mettre une vidéo ou un modèle dans git, redémarrer le vrai site ou essayer sur les vraies bases avant la phase C.

## Étapes

- **A, prouver** : video, puis qualite, en sous-agents. Essais dans `/srv/projects/af35-essai`, environnement séparé. STOP : Lucas choisit les défauts.
- **B, construire** : équipe de backend, video, designer et qualite. backend écrit d'abord le contrat dans `docs/api.md` ; video et designer le relisent. STOP avant d'installer.
- **C, installer** : après l'accord de Lucas seulement.

| Qui | Quoi |
|---|---|
| video | nouveau moteur dans `engines/` : modèles, flux, morceaux, reprise d'un morceau, estimation |
| backend | dépôt, file, reprise, place, crédits, droits, API |
| designer | page, menu des modèles, comparaison, suivi, mobile |
| qualite | contrôle du résultat et des pannes |
