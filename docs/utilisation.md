# Utiliser AnimeForge

Ce guide décrit l'interface web, écran par écran. Elle crée des **images** d'anime à partir d'un texte, et des **films** muets de quelques plans à partir d'une idée. Le reste est dans [Ce qui n'est pas encore là](#ce-qui-nest-pas-encore-là).

Rien n'est encore installé ? Commence par [installation.md](installation.md). Un problème ? Va voir [depannage.md](depannage.md).

**À propos des captures.** Elles viennent d'une copie d'essai, avec un compte fictif « demo ». Les images d'anime qu'on y voit sont les vignettes de l'interface, dessinées par Anima puis importées pour l'occasion. Les créations en cours et le dégradé de la vue agrandie viennent d'un moteur simulé : ce ne sont pas de vrais rendus. Les captures des films viennent d'un serveur d'essai : textes, temps et avancement sont inventés. Pour le nettoyage automatique, les vignettes sont présentées comme des créations, avec des dates vieillies.

## Première image en cinq étapes

1. Ouvre `https://192.168.0.128:8443` et connecte-toi.
2. Dans la barre de l'Accueil, décris une image **en anglais** : `wide shot, an empty train station at night, light rain, vending machines glowing`.
3. Clique sur **Générer**. La page Générer s'ouvre.
4. Suis l'avancement dans les premières tuiles. Par défaut, quatre images sont demandées.
5. Clique sur une image terminée pour l'agrandir, la télécharger ou en faire une variante.

## Se connecter

<img src="captures/connexion-390.webp" width="300" alt="Écran de connexion sur téléphone : identifiant, mot de passe, case Rester connecté">

*L'écran de connexion, sur téléphone.*

- L'adresse ne répond que depuis le réseau local. Chaque appareil doit d'abord faire confiance au certificat d'AnimeForge : [securite.md](securite.md).
- Il n'y a pas d'inscription. Le compte de l'administrateur se crée une fois, dans le terminal : [securite.md](securite.md). Il crée ensuite les autres : [Comptes des autres personnes](#comptes-des-autres-personnes).
- Écris ton **Identifiant** et ton **Mot de passe**, puis clique sur **Se connecter**. **Afficher** montre le mot de passe.
- **Rester connecté** garde la session 30 jours sur cet appareil. Sinon, elle dure 12 heures au plus, ou jusqu'à la fermeture du navigateur.
- Après plusieurs erreurs, le bouton se bloque et affiche un compte à rebours.
- Mot de passe perdu : demandes-en un nouveau à l'administrateur. Le sien se réinitialise dans le terminal ; l'écran affiche la commande après un refus.

Si la session se termine pendant que tu travailles, la connexion s'affiche par-dessus la page. Reconnecte-toi : ton texte est toujours là. Si une action a été refusée entre-temps, un message te demande de la refaire.

## Se repérer

La barre de gauche est présente partout. Sur téléphone, elle est en bas. Voici celle de l'administrateur ; un utilisateur en voit moins : [Ce que voit un utilisateur](#ce-que-voit-un-utilisateur).

| Élément | Rôle |
|---|---|
| **Accueil** | créer, reprendre un projet, revoir ses images |
| **Générer** | travailler dans un projet |
| **Films** | d'une idée à une scène : storyboard, images, vidéos, film |
| **Agrandir** | rendre une vidéo plus nette, en 1080p, 1440p ou 4K. Sur téléphone, dans le menu **…** |
| **Voix** | créer la voix d'un personnage à partir de clips ; administrateur seulement. Sur téléphone, dans le menu **…** |
| **Canvas** | page d'attente, « À venir ». Sur téléphone, dans le menu **…** |
| **Ressources** | toutes les images et les personnages |
| Cloche | créations et agrandissements terminés ou en échec, films qui attendent ton accord, finis ou arrêtés ; un clic les ouvre |
| Carte graphique | mémoire utilisée et état : Libre, Calcul, Occupée ou Absente ; un clic donne le détail et **Voir la file**. Un utilisateur voit son solde de crédits à la place |
| **…** | Compte, Administration (administrateur), Réglages, Se déconnecter |

## Accueil

![Accueil : barre de création, projet à reprendre, outils et mur d'images](captures/accueil-1440.webp)

*L'Accueil. Les images sont les vignettes de l'interface, importées.*

- **Barre de création** : la même que dans Générer. L'image va dans le projet ouvert en dernier.
- **Reprendre** : ouvre le projet qui contient ton image la plus récente.
- **Outils** : **Image**, **Film**, **Personnages** et **Agrandir** fonctionnent. Les autres sont grisés, « À venir ».
- **Récentes**, **Favoris**, **Projets** : trois façons de revoir ce que tu as fait. **Rechercher** filtre la liste affichée.

## Générer

![Générer : grille du projet, barre de création ouverte et panneau des réglages](captures/generer-1440.webp)

*La page Générer, avec les réglages ouverts. Les images sont les vignettes de l'interface, importées.*

En vue Grille, la barre du bas tient sur une ligne. Clique dessus pour l'ouvrir. Échap ou un clic à côté la referme, sans perdre le texte.

### Écrire la description

- Écris en anglais : le modèle d'images, Anima, suit mal le français. Un message te prévient si le texte semble être en français.
- Dis le cadrage, le personnage, l'action, le décor et la lumière.
- 4000 caractères au plus.
- Des passants non demandés ? Pour une image avec un seul personnage, ajoute « solo » au début de la description. Cela retire souvent les passants, sans garantie : 2 images sur 3 lors de nos essais. L'ampoule à droite du texte rappelle ce conseil ; elle n'écrit jamais à ta place.
- La gomme (**Vider la barre**) efface le texte et la graine.

### Citer un personnage avec @

1. Tape `@` puis le début du nom.
2. Choisis le personnage au clic, ou avec les flèches puis Entrée.
3. Une étiquette avec son portrait apparaît dans le texte.

AnimeForge remplace l'étiquette par la description du personnage, toujours mot pour mot. Les personnages se créent dans [Ressources](#personnages). Le modèle reçoit ce texte, pas le portrait : la ressemblance d'une image à l'autre n'est pas garantie.

### Choisir les réglages

Le bouton qui affiche la taille, comme `1248×720 · 16:9 · 4`, ouvre les réglages. Sur téléphone, il affiche la résolution à la place de la taille : `720p · 16:9 · 4`.

| Réglage | Choix |
|---|---|
| **Résolution** | 480p, 720p (au départ) ou 1080p |
| **Format** | 16:9, 9:16, 1:1, 4:3, 3:4, 3:2, 2:3, 21:9 ; la taille exacte est écrite sous chaque format |
| **Nombre de résultats** | 1 à 4 images par demande |
| **Graine et réglages avancés** | la graine, ou « Au hasard » si le champ est vide |

Taille de l'image et temps de calcul d'une image, modèle déjà chargé :

| Format | 480p | 720p | 1080p |
|---|---|---|---|
| 16:9 | 832×480, 1,6 s | 1248×720, 3,6 s | 1920×1080, 9,0 s |
| 9:16 | 480×832, 1,6 s | 720×1248, 3,6 s | 1080×1920, 9,0 s |
| 1:1 | 640×640, 1,6 s | 944×944, 3,6 s | 1080×1080, 4,9 s |
| 4:3 | 736×544, 1,6 s | 1088×816, 3,6 s | 1440×1080, 6,5 s |
| 3:4 | 544×736, 1,6 s | 816×1088, 3,6 s | 1080×1440, 6,5 s |
| 3:2 | 768×512, 1,6 s | 1152×768, 3,6 s | 1620×1080, 7,6 s |
| 2:3 | 512×768, 1,6 s | 768×1152, 3,6 s | 1080×1620, 7,6 s |
| 21:9 | 960×416, 1,6 s | 1456×624, 3,6 s | 2310×990, 10,2 s |

- La 1080p est dessinée directement à cette taille, pas agrandie après coup. Elle demande plus de mémoire à la carte graphique : si la mémoire manque, l'échec dit quelle résolution choisir.
- La résolution choisie est gardée pour la prochaine fois. **Modifier** et **Réutiliser** reprennent celle de l'image.
- Changer de résolution change aussi le dessin, même avec la même graine.

La **graine** est le nombre de départ du dessin. Même texte, mêmes réglages et même graine redonnent la même image. Si tu demandes plusieurs images, les suivantes prennent les graines d'après.

### Lancer

Clique sur **Générer**, ou fais Ctrl+Entrée dans le texte. Le temps affiché sur le bouton est une estimation pour cette demande. Il suit la résolution, le format et le nombre d'images. Il compte le chargement du modèle si nécessaire, mais pas les demandes déjà en attente. Les mesures sont dans [mesures.md](mesures.md). Un utilisateur y lit aussi le coût : [Crédits](#crédits).

## Films

De ton idée à une première scène, sans quitter le site. Un film passe par quatre étapes : **Storyboard**, **Images**, **Vidéos**, **Film**. Il est **muet** et en 832×480 : les voix, la musique et le 1080p viendront plus tard.

![Films : barre d'idée, file d'attente et liste des films](captures/films-1440.webp)

*La page Films, avec des films fictifs. Avancement et temps simulés, images tirées des vignettes de l'interface.*

### Créer un film

1. Ouvre **Films** et raconte ton idée **en français** : qui, où, ce qui arrive, comment ça finit. 1000 caractères au plus.
2. Choisis la longueur : **Court**, 4 à 6 plans, ou **Normal**, 6 à 10 plans.
3. Choisis la façon d'avancer :
   - **Avec mon accord** : le film s'arrête après le storyboard, puis après les images. Rien de long ne part sans toi.
   - **Sans arrêt** : il va seul jusqu'au bout, pour la nuit. Il garde la première image réussie de chaque plan, **sans contrôle de qualité**. Tu pourras changer ces choix ensuite.
4. Clique sur **Créer le film**, ou fais Ctrl+Entrée. Tu peux fermer la page.

En bas de l'écran d'un film, une barre dit où il en est et propose **une seule action principale** : celle qui le fait avancer. Les temps sont des estimations.

### Relire le storyboard

![Storyboard : plans numérotés, répliques, et bouton Valider et lancer les images](captures/film-storyboard-1440.webp)

*Un storyboard fictif à relire.*

- Le résumé et les répliques sont en français. **Textes envoyés aux modèles, en anglais** montre le reste.
- **Crayon** : corriger un plan, ou la fiche d'un personnage, d'un décor ou d'un objet.
- **Étincelles** : faire réécrire ce plan par Qwen4, avec une consigne si tu veux. **Tout réécrire** recommence le storyboard.
- **Corbeille** : supprimer le plan.
- **Valider et lancer les images** : trois images par plan.

Si une correction rend des images ou des vidéos inutilisables, une boîte donne la liste avant de changer quoi que ce soit. Ces prises sont **écartées**, pas effacées : tu peux les revoir, mais plus les choisir. Changer le résumé, un nom ou un rôle n'écarte rien.

### Choisir les images

![Comparateur : liste des plans à gauche, grande image, trois candidates dessous](captures/film-comparateur-1440.webp)

*Le comparateur. Les images sont les vignettes de l'interface, pas un vrai plan.*

1. Clique sur **Choisir les images**.
2. Passe d'une image à l'autre avec les flèches gauche et droite, ou avec les chiffres.
3. Appuie sur **Entrée** : l'image est choisie, et le prochain plan sans choix s'affiche.
4. Quand tout est choisi, clique sur **Valider et lancer les vidéos**.

**Côte à côte** montre les trois images ensemble. **3 de plus** demande d'autres images pour ce plan ; les anciennes restent. Choisir toi-même compte : aucun contrôle automatique n'existe encore.

### Vidéos et film

![Vidéos : une carte par plan, avec lecture, prises et bouton Refaire la vidéo](captures/film-videos-1440.webp)

*Les vidéos d'un film fictif.*

- Chaque plan se lit sur place. La première vidéo réussie est **retenue d'office**.
- **Refaire la vidéo** ajoute une prise. L'ancienne reste retenue tant que tu n'as pas choisi la nouvelle.
- Le rond **i** donne les détails d'une prise : texte, graine, modèle, réglages, temps de calcul.
- Le film se monte seul quand tous les plans sont prêts. **Télécharger** donne un fichier MP4.
- Si tu changes un choix après le montage, clique sur **Refaire le film**. Les montages précédents restent visibles.

### Quand ça s'arrête

| La barre affiche | Que faire |
|---|---|
| **Le film ne peut pas continuer** | un plan a échoué deux fois ; les autres sont prêts. **Réessayer**, corriger le plan ou le supprimer |
| **La file est arrêtée** | une panne générale. Suis la phrase affichée, puis **Relancer la file** |
| **La carte graphique est occupée** | rien : la file réessaie seule |
| **Film en pause**, **Film annulé** | **Reprendre** ne calcule que ce qui manque |
| **Connexion perdue**, en haut | rien : les calculs continuent sur la machine |

Le menu **…** du film permet de le **Renommer**, de passer en « sans arrêt » ou de **Supprimer le film**. Supprimer efface toutes ses prises, sans corbeille.

## Voix

Pour l'administrateur seulement. La page apprend à reconnaître la voix d'un personnage dans tes clips et garde les passages propres. **Usage privé** : rien ne se partage ni ne se télécharge. La création de répliques avec cette voix n'existe pas encore.

1. **Nouvelle voix** : un nom et la langue, VO japonais ou VF. La langue ne change plus ensuite.
2. **Dépose des clips** MP4, MKV ou MOV, de 8 Go et 45 min au plus. Si tu sais combien de personnes parlent, écris-le : compte celles qui disent au moins une phrase d'environ 3 s. **Garde l'original** : la vidéo est effacée du serveur une fois son audio extrait.
3. **Réponds aux questions** dans la ligne du clip : piste audio, nombre de personnes, puis **C'est lui** après avoir écouté chacune, ou **Personne de ce clip**. Après 5 passages de référence, la personne est reconnue toute seule.
4. **Doutes** : écoute les passages incertains, un par un.
5. **Passages** : relis ce qui est retenu ou rejeté, change d'avis, indique l'émotion. **Statistiques** : ce qu'il manque pour atteindre l'objectif.

Le moteur n'entend pas les émotions : c'est à toi de les indiquer, si tu veux. Sur un passage retenu, indiquer une émotion confirme aussi que c'est bien la personne : écoute-le d'abord, il peut alors servir de référence.

| Pendant l'envoi | Ce qui se passe |
|---|---|
| tu changes de page dans AnimeForge | l'envoi continue |
| le réseau se coupe, ou le service redémarre | l'envoi reprend tout seul |
| tu fermes ou recharges la page | le navigateur te prévient. Au retour, **Choisir le fichier** sur la ligne « Dépôt interrompu » : prends le même, l'envoi repart de ce qui est reçu |
| le disque est plein | libère de la place, puis **Réessayer** ; les autres fichiers continuent |
| un fichier est refusé | la raison est écrite, les autres continuent |

- **Relancer** : reprend un clip en échec ou annulé, sans refaire ce qui est fini.
- **Refaire** (flèche en rond) : oublie la personne choisie pour ce clip, et recalcule aussi les clips reconnus tout seuls après lui. Tes réponses sur les passages restent.
- **Annuler les calculs** : arrête tout pour cette voix ; ce qui est fini est gardé.
- **Supprimer la voix**, dans le menu **…** : efface ses clips, passages, réponses et références du serveur. Tes vidéos d'origine ne sont pas touchées.

## Agrandir

Une vidéo plus nette, en 1080p, 1440p ou 4K. La cadence, le son et les sous-titres ne changent pas. Ta vidéo n'est jamais modifiée : le résultat est un nouveau fichier.

1. **Choisir un fichier** MP4, MKV ou MOV, ou **Prendre un film du site**. La vidéo est relue en entier avant d'être acceptée.
2. **Essaie avant de lancer** : place le début de l'extrait, coche 1 à 4 modèles, puis **Essayer**. Un seul essai à la fois.
3. **Compare** : glisse le trait, à la souris, au doigt ou avec les flèches. Le menu de chaque côté change le modèle. **×2** et **×4** grossissent.
4. **Règle** le modèle et la résolution. La durée, la taille et le coût s'affichent avant de lancer. La taille est une fourchette : elle dépend des images. Un modèle **Lent** demande une confirmation.
5. **Agrandir**. Tu peux fermer la page : le calcul continue.

- **Modèles** : un groupe pour l'anime, un pour les images réelles. Le choix par défaut des images réelles reste à confirmer.
- **Garder les couleurs d'origine** : le modèle redessine les traits, les couleurs viennent de ta vidéo. Désactivé au départ.
- **Petits visages** : ils peuvent être simplifiés. Regarde-les pendant l'essai.
- **Préparation de la carte** : la première fois pour une taille, la carte se règle. L'administrateur peut le faire d'avance, en bas de la page.
- **Assemblage du fichier** : toutes les images sont faites, le fichier s'écrit et se contrôle. Cela peut prendre plusieurs minutes.
- **Pause** garde ce qui est calculé. **Annuler** le perd : les crédits ne reviennent que si rien n'a commencé, et la confirmation le dit.
- **Réessayer** repart de ce qui est déjà calculé.
- **Regarder** : un résultat MP4 s'ouvre tout de suite. Un MKV est d'abord préparé pour le navigateur, puis s'ouvre seul. Cette copie n'a pas les sous-titres ; **Télécharger** donne toujours le fichier complet.
- **Place** : la jauge en haut montre ce que tu utilises et ta limite. Supprime une vidéo depuis son menu **…** pour en libérer.
- **Dépôt interrompu** : choisis à nouveau le même fichier, l'envoi repart de là. Sans nouvelle pendant 24 h, il est effacé.

## File d'attente

![Une création au pas 5 sur 8 et deux en attente, en tête de la grille](captures/file-1440.webp)

*Une création en cours et deux en attente. Moteur simulé ; les autres images sont les vignettes de l'interface, importées.*

Une seule file sert aux films, aux images, aux voix et aux agrandissements. Un calcul à la fois, dans l'ordre. Tu peux changer de page ou fermer le navigateur : la file continue sur la machine. Après un redémarrage du service, elle reprend.

La file est dans la page **Films**, et derrière le bouton à liste numérotée d'un film. Ce qui suit est la file de l'administrateur ; un utilisateur voit [Mes demandes](#mes-demandes).

- **Flèches** : changer l'ordre. L'étape commencée finit d'abord, pour ne pas recharger les modèles sans cesse. La ligne dit quand la demande commencera.
- **Mettre en pause**, pour un film ou pour toute la file : le calcul en cours finit, ce qui prend plusieurs minutes pour une vidéo.
- **Croix** : annuler. Le calcul en cours s'arrête tout de suite ; ce qui est fini est gardé.
- **Une voix** : son nom ouvre sa page. Une voix créée au terminal n'a pas de page ; la croix l'annule aussi.

Un film qui attend ton accord sort de la file. Validé, il revient à la fin.

### Quand le disque du serveur se remplit

Un bandeau le dit en haut de Générer, Films, Agrandir et Voix.

- **À partir de 80 %** : un avertissement. Tout marche encore ; supprime ce qui ne sert plus.
- **À partir de 88 %** : plus aucun calcul ni dépôt n'est accepté, et aucun crédit n'est pris. Une demande déjà en file attend, puis repart seule quand la place revient.
- **Remplissage inconnu** : les gros calculs sont refusés par prudence, les images et les films passent.

L'administrateur voit les pourcentages dans le bandeau et dans la page **Administration**. Après une suppression, la place ne revient qu'au nettoyage de l'hôte, chaque heure : le chiffre ne baisse pas tout de suite.

Dans Générer, chaque image demandée a sa tuile :

| La tuile affiche | Cela veut dire |
|---|---|
| **En attente** | son tour arrive ; la tuile dit combien de demandes passent avant |
| **Chargement du modèle**, **Préparation** | le calcul va commencer |
| **Dessin 5/8**, puis **Finition** | le calcul avance |
| **Pause, carte trop chaude** ou **la carte refroidit** | la carte se repose ; le calcul reprend seul |
| une phrase et **Réessayer** | la création a échoué |

- **Pause, carte trop chaude** : elle est automatique et protège la carte graphique. L'attente peut être longue ; tu peux annuler pendant ce temps. Le fonctionnement est dans [architecture.md](architecture.md#gestion-de-la-vram).
- **Annuler**, sur une tuile : retire la création de la file, en attente comme en cours. Elle disparaît de la grille.
- **Réessayer** : relance une création en échec, avec la même graine. La phrase affichée dit quoi faire avant. Si elle est coupée, la flèche **Lire toute la cause** la montre en entier.
- **Carte occupée** par un autre programme : rien n'échoue. La file attend et réessaie seule.
- **Panne générale**, comme un moteur arrêté : la file s'arrête et rien n'est perdu. Règle la cause avec [depannage.md](depannage.md), puis clique sur **Relancer la file**, en haut de Générer ou dans Films.

## Parcourir un projet

En haut de Générer, de gauche à droite :

- **Nom du projet** : ouvre la liste des [projets](#projets).
- **Grille** : beaucoup d'images d'un coup.
- **Liste** : une image par bloc, avec son texte et les boutons **Modifier** et **Varier**. Sur grand écran, les miniatures de droite permettent de sauter à une image.
- **Rechercher** : tous les mots écrits doivent se trouver dans la description ou dans le nom du fichier importé.
- **Filtres** : par état, par format, ou favoris seulement. Le filtre de format ne trouve pas les images importées.
- **Importer des images** : voir [Importer](#importer-des-images).
- **Réglages d'affichage** : taille des images, cadrage et ordre. « Rempli » recadre les images en largeur et carrées ; une image en hauteur reste entière. « Image entière » ne coupe rien.

Lancer une création efface la recherche et les filtres, pour que tu la voies arriver.

## Vue agrandie

![Vue agrandie : image, texte, graine, projet, et boutons Varier, Refaire, Modifier, Réutiliser](captures/vue-agrandie-1440.webp)

*La vue agrandie d'une création. Le dégradé est une image factice du moteur simulé, pas un rendu d'Anima.*

Clique sur une image pour l'ouvrir. Les flèches, à l'écran ou au clavier, passent d'une image à l'autre. Échap ferme.

| Bouton | Effet | Graine |
|---|---|---|
| **Varier** | lance tout de suite une nouvelle image | nouvelle |
| **Refaire avec la même graine** | relance tout de suite la même image | la même |
| **Modifier** | remet le texte et les réglages dans la barre | la même |
| **Réutiliser** | remet le texte et les réglages dans la barre | au hasard |

Une image importée n'a pas ces quatre boutons : elle n'a ni texte ni graine.

Le menu **…** (« Autres actions ») permet aussi de **Déplacer vers un projet**, de **Créer un personnage** avec cette image comme portrait, et de **Supprimer**. Sur les tuiles, l'étoile et ce menu apparaissent au survol.

**Supprimer efface le fichier du disque, sans corbeille.** Une confirmation est demandée. Pour garder une copie : [sauvegarde.md](sauvegarde.md). Une suppression automatique existe aussi, désactivée au départ : [Nettoyage automatique](#nettoyage-automatique).

## Favoris

Clique sur l'étoile d'une image. Tu la retrouves dans **Favoris**, à l'Accueil et dans Ressources. Un second clic la retire. Un favori n'est jamais supprimé automatiquement.

## Télécharger

- **Une image** : bouton **Télécharger** de la vue agrandie, de la vue Liste ou du menu **…**. Une création est un fichier PNG. Une image importée garde son format.
- **Plusieurs images** : dans Ressources, clique sur **Sélectionner**, choisis les images, puis **Télécharger**. Tu reçois un seul fichier, `animeforge.zip`.

Un gros ZIP demande un peu de préparation. Un message le dit. Laisse la page ouverte jusqu'au début du téléchargement.

## Ressources

![Ressources, onglet Imports : trois images sélectionnées et barre d'actions en bas](captures/ressources-1440.webp)

*L'onglet Imports, avec trois images sélectionnées. Ce sont les vignettes de l'interface.*

Ressources réunit les images de tous les projets, dans quatre onglets : **Créations**, **Imports**, **Personnages** et **Favoris**.

**Sélectionner** ouvre une barre en bas : **Toutes**, **Déplacer**, **Garder**, **Télécharger**, **Supprimer**. **Garder** n'existe pas dans l'onglet Imports : tes imports ne sont jamais supprimés automatiquement. « Toutes » prend les images déjà chargées à l'écran, 200 au plus. La croix quitte la sélection.

### Importer des images

1. Ouvre d'abord le projet voulu dans Générer : l'import y sera rangé.
2. Clique sur **Importer des images**, dans Générer ou dans Ressources.
3. Choisis un ou plusieurs fichiers PNG, JPEG ou WebP, de 20 Mo et 50 mégapixels au plus chacun.

Un message confirme le nombre d'images et le projet. Les informations cachées du fichier, comme le lieu d'une photo, sont retirées de la copie. Une image importée peut être rangée, mise en favori ou servir de portrait. Elle ne peut pas encore servir de modèle à une création.

### Personnages

![Fiche d'un personnage : nom, description en anglais et choix du portrait](captures/personnage-1440.webp)

*La fiche d'un personnage inventé. Le portrait est une vignette de l'interface.*

1. Dans l'onglet **Personnages**, clique sur **Nouveau personnage**.
2. Écris son **Nom** et sa **Description, en anglais** : âge, cheveux, yeux, vêtements. 1000 caractères au plus.
3. Choisis un portrait si tu veux. Il sert seulement à le reconnaître dans les listes.
4. Clique sur **Enregistrer**, puis cite-le avec `@` dans une description.

Clique sur une fiche pour la modifier. Les images déjà faites ne changent pas, et **Varier** ou **Refaire** gardent l'ancienne description. Supprimer un personnage laisse aussi ses images, mais on ne peut plus le citer.

## Projets

Un projet est un dossier d'images. « Mes créations » existe toujours et ne peut être ni renommé ni supprimé.

1. Dans Générer, clique sur le nom du projet, en haut à gauche.
2. Clique sur **Nouveau projet**, donne un nom, puis **Créer**.
3. Le menu **…** d'un projet permet de le **Renommer** ou de le **Supprimer**.

Les nouvelles créations et les imports vont dans le projet ouvert. Pour ranger une image ailleurs : menu **…** de l'image, **Déplacer vers un projet**.

Un film est aussi un projet, avec le même nom. **Supprimer un projet efface toutes ses images**, et tout son film s'il en a un. C'est définitif.

## Nettoyage automatique

AnimeForge peut supprimer seul les créations anciennes, pour libérer de la place. **Cette fonction est désactivée au départ.** Tant que tu ne l'actives pas, rien n'est supprimé.

<img src="captures/nettoyage-reglages-390.webp" width="300" alt="Réglages : nettoyage désactivé, durées 7, 30, 90 jours ou jamais, place utilisée">

*Le nettoyage, désactivé, dans les Réglages sur téléphone.*

### L'activer

1. Ouvre le menu **…** de la barre, puis **Réglages**, et descends à **Nettoyage automatique**.
2. Choisis une durée : 7, 30 ou 90 jours. 30 est choisi au départ.
3. Clique sur **Voir la liste et activer**. Rien n'est encore activé.
4. Lis la liste. **Garder** protège une image, **Tout garder** les protège toutes. **Ce qui est gardé** montre le reste, avec la raison.
5. Clique sur **Activer la suppression**.

![Liste avant activation : trois créations à supprimer, deux gardées avec leur raison](captures/nettoyage-liste-1440.webp)

*La liste à lire avant d'activer.*

- Rien ne part dans les 7 jours qui suivent l'activation.
- Si la liste change pendant ta lecture, la nouvelle s'affiche et il faut confirmer de nouveau.
- Choisir une durée plus courte redemande cette confirmation. Une durée plus longue s'applique tout de suite.
- **Désactiver**, ou **Jamais**, arrête tout immédiatement.
- **Une création supprimée ne peut pas être récupérée.** Pour en garder une copie : [sauvegarde.md](sauvegarde.md).

### Ce qui est supprimé ou gardé

| Toujours gardé | Supprimé une fois l'âge atteint |
|---|---|
| tes images importées | les autres créations, réussies ou en échec |
| les favoris | les prises calculées dans le terminal, si le projet n'a pas de film |
| les images marquées **Garder** | |
| les portraits de personnages | |
| les images et les prises d'un projet monté en film | |
| toutes les prises d'un film, même inachevé ou annulé | |

**Favori** sert à retrouver une image, et la protège aussi. **Garder** la protège seulement, sans l'ajouter aux favoris.

### Voir les dates et garder une image

![Grille avec les dates de suppression, une image gardée et l'avertissement en haut](captures/nettoyage-dates-1440.webp)

*Le nettoyage activé : dates sur les images et avertissement en haut.*

- Chaque création montre sa date en haut à gauche. Dans les 7 derniers jours, un triangle et « dans 3 j » la remplacent. Une image protégée par **Garder** affiche « Gardée ». Une très petite tuile ne montre que le signe.
- La vue Liste et la vue agrandie donnent la date complète, avec le bouton **Garder** ou **Ne plus garder**.
- Le même choix est dans le menu **…** de l'image. Après **Ne plus garder**, il reste au moins 7 jours.
- Pour les prises du terminal : menu **…** du projet, **Garder les prises**.
- Quand une suppression approche, un avertissement s'affiche en haut de la page : **Voir la liste** ou **Tout garder**. Fermé, il revient à la prochaine ouverture. Avec une durée de 7 jours, il est presque toujours là.

Les dates sont au plus tôt : elles reculent si la machine est éteinte ou si un calcul est en cours.

### Journal et arrêt par prudence

**Journal**, dans les Réglages, liste ce qui a été supprimé, et ce qui ne l'a pas été avec la raison.

Si l'heure de la machine change brusquement, ou après un arrêt de plus de deux jours, le nettoyage s'arrête par prudence. Un message le dit. Vérifie la date de la machine, puis clique sur **Voir** et **Vérifier et réactiver**.

## Compte et déconnexion

Ouvre le menu **…** de la barre, puis **Compte**.

- **Crédits restants** : ton solde, ou **Illimité**. Il suit tes dépenses.
- **Mot de passe** : écris l'actuel, puis deux fois le nouveau (12 caractères au moins). Le changer ferme les autres sessions.
- **Sessions ouvertes** : les appareils connectés. **Fermer** en déconnecte un, **Fermer les autres** ne garde que celui-ci.

L'administrateur a aussi un bouton **Administration**, en haut de la page.

**Se déconnecter** est dans le même menu. Les textes en cours et le projet choisi sont alors oubliés par le navigateur, dans tous les onglets. Les images et la file restent. Si un autre compte se connecte ensuite, tes réglages d'affichage sont effacés aussi.

### Administration

Pour l'administrateur seulement : menu **…**, puis **Administration**. La page réunit les comptes, les crédits de base, les prix, le certificat, la réserve disque, la file et l'activité.

- **Certificat HTTPS** : sa date de fin. Il se renouvelle seul ; si cela échoue, une alerte s'affiche en haut de chaque page, et **Voir** mène ici.
- **Réserve disque du serveur** : son remplissage réel, l'âge du relevé et ce qui reste à écrire. Voir [Quand le disque du serveur se remplit](#quand-le-disque-du-serveur-se-remplit).
- **File d'attente** : la même que dans **Films**, avec le compte à qui est chaque demande. Le titre et le texte d'un autre ne s'affichent jamais. Voir [File d'attente](#file-dattente).
- **Activité** : comptes créés, désactivés ou supprimés, espaces ouverts, crédits donnés, dépensés et rendus, prix changés. La plus récente d'abord ; **Afficher la suite** remonte plus loin. Les connexions n'y sont pas.

### Comptes des autres personnes

La carte **Comptes**, en haut de la page **Administration**. Le tien est le premier.

- **Créer un compte**, pour inviter quelqu'un : choisis un identifiant et écris ton propre mot de passe. Un mot de passe provisoire s'affiche **une seule fois** : copie-le ou note-le, puis donne-le de la main à la main. Il est valable 7 jours. Le compte reçoit les [crédits de base](#donner-des-crédits) et peut créer dès que la personne a choisi son mot de passe.
- **Redonner un mot de passe** (menu **…** du compte) : s'il est perdu ou expiré. L'ancien ne marche plus et les sessions du compte se ferment.
- **Désactiver** : la personne est déconnectée et ne peut plus entrer. Ses créations restent. **Réactiver** lui rend l'accès.
- **Crédits** : donner, recharger ou rendre illimité. Voir [Donner des crédits](#donner-des-crédits).
- **Supprimer** : c'est définitif. Il faut retaper l'identifiant du compte et ton mot de passe. Ses créations restent, sous **Comptes supprimés**.

Chacun ne voit que ses créations, toi compris. Pour regarder celles d'un autre :

1. Menu **…** du compte, **Voir l'espace**. Pour un compte supprimé, le bouton est dans la liste **Comptes supprimés**.
2. Écris ton mot de passe. L'ouverture est notée.
3. Tu as 15 minutes, en lecture seule. Le bandeau du haut dit chez qui tu es et le temps qui reste.
4. **Quitter** ferme l'espace. Passé 15 minutes, il se ferme seul ; **Rouvrir** redemande ton mot de passe.

### Donner des crédits

Chaque nouveau compte reçoit des crédits de base : 100 au départ. La carte **Crédits de base**, sous les comptes, change ce nombre pour les comptes créés ensuite. Toi, tu ne paies rien.

Menu **…** du compte, puis **Crédits** :

- **Activer** : seulement pour un compte créé avant les crédits, dont la ligne affiche **Pas encore activé**. Écris son premier solde. Accueil, Générer et Films s'ouvrent chez lui aussitôt. 0 est permis : il voit tout, mais ne peut rien lancer de payant.
- **Recharger** : ajoute au solde. Le nouveau solde s'affiche avant de confirmer. Si la réponse se perd, renvoie la même recharge : elle ne compte qu'une fois.
- **Fixer le solde** : remplace le solde.
- **Rendre illimité** : tout devient gratuit pour lui. Il faut ton mot de passe. **Remettre la limite** lui rend le solde qu'il avait.

La carte **Prix, en crédits**, à côté, fixe ce que coûte chaque calcul, pour tous les comptes. Un changement vaut pour les prochaines demandes. 0 : gratuit. L'agrandissement se compte par minute de vidéo commencée.

### Première connexion

Connecte-toi avec l'identifiant et le mot de passe provisoire reçus. L'écran demande ensuite d'écrire le provisoire, puis deux fois ton nouveau mot de passe (12 caractères au moins).

### Ce que voit un utilisateur

- **Ressources** : ses images importées, ses personnages, ses favoris et ses projets. Il peut importer, ranger, télécharger et supprimer. L'onglet **Projets** crée, renomme et supprime les siens ; une image importée dans un projet ouvert y est rangée.
- **La jauge**, en haut : la place prise, sur 1 Go. Espace plein : supprimer des images pour en créer ou en importer d'autres.
- **Compte** : ses crédits, son mot de passe et ses sessions.
- **Générer** et **Films** : ouverts dès son mot de passe choisi, avec ses crédits de base. Un compte créé avant les crédits les voit marqués « Bientôt » tant que l'administrateur ne l'a pas activé. Ils s'ouvrent alors sans recharger la page, avec l'**Accueil**, la cloche et son solde.

Il ne voit rien des autres comptes. L'administrateur peut ouvrir son espace en lecture seule ; la page d'accueil le dit.

### Crédits

Ton solde est dans la barre, à toute heure. Un clic montre les prix et tes demandes. **Illimité** : tu ne paies rien, et aucun coût ne s'affiche.

- **Le coût est écrit sur le bouton**, avant de cliquer. Il est pris à l'envoi.
- Un film se paie en une fois, à sa création, selon sa longueur. Valider le storyboard ou les images ne coûte rien de plus.
- Se paient en plus : **3 de plus**, **Refaire la vidéo**, une réécriture, et ce qu'une correction oblige à refaire. Le coût est dit avant de confirmer.
- Changer une image déjà animée demande une nouvelle vidéo. Elle se paie quand tu valides, ou tout de suite si le film est en « sans arrêt ».
- **Réessayer** et **Reprendre** sont gratuits, même à zéro. **Supprimer** une image en échec rend ses crédits. Supprimer un film ne les rend que si rien n'a encore été calculé.
- **Annuler** une image qui n'a pas commencé rend ses crédits. Un calcul déjà commencé n'est pas rendu, un film annulé non plus : tu peux le reprendre sans payer.
- **Pas assez de crédits** : le bouton est grisé et la raison s'affiche. Ton texte reste. Demande une recharge à l'administrateur.

### Mes demandes

Dans **Films**, ou depuis ton solde : seulement tes demandes, avec le nombre de demandes devant toi, le début et la durée estimés. La **croix** annule. L'ordre et la pause de la file sont à l'administrateur. Si la file s'arrête, la page le dit : préviens-le, rien n'est perdu.

## Sur téléphone

<img src="captures/accueil-390.webp" width="300" alt="Accueil sur téléphone"> <img src="captures/generer-390.webp" width="300" alt="Générer sur téléphone, barre de création ouverte">

*Accueil et Générer sur téléphone. Moteur simulé et vignettes importées.*

<img src="captures/film-comparateur-390.webp" width="300" alt="Comparateur sur téléphone : les images d'un plan l'une sous l'autre">

*Le comparateur sur téléphone : touche une image, puis **Choisir**. Film fictif, vignettes de l'interface.*

Tout ce qui marche sur ordinateur est présent. Ce qui change :

- Le téléphone doit être sur le réseau local et faire confiance au certificat : [securite.md](securite.md).
- La navigation est en bas de l'écran.
- L'étoile et le menu **…** sont toujours visibles sur les images.
- Certaines rangées de boutons défilent avec le doigt, comme celle des réglages ou celle des outils.
- La liste des projets s'ouvre par-dessus la page.
- Dans la vue agrandie, les détails et les boutons sont sous l'image : fais défiler.

## Au clavier

| Touche | Effet |
|---|---|
| Ctrl+Entrée | générer, ou créer le film, depuis le texte |
| `@` | citer un personnage |
| Flèches gauche et droite | image précédente ou suivante, en vue agrandie et dans le comparateur |
| Flèches haut et bas | plan précédent ou suivant, dans le comparateur |
| 1 à 9 | montrer cette image, dans le comparateur |
| Entrée | choisir l'image montrée et passer au plan suivant, dans le comparateur |
| C | côte à côte, dans le comparateur |
| Flèches gauche et droite, Début, Fin | déplacer le trait, dans la comparaison d'Agrandir |
| Espace | écouter le passage, dans Doutes d'une voix |
| O, N | c'est lui, ce n'est pas lui, dans Doutes |
| 1 à 7, 0 | émotion, aucune émotion, dans Doutes |
| Flèches gauche et droite | passage précédent ou suivant, dans Doutes |
| Échap | fermer un menu, une boîte, la vue agrandie ou la barre de création |
| Tab | passer d'un bouton à l'autre |

## Ce qui n'est pas encore là

**Visible dans l'interface, marqué « À venir »** : aucun de ces éléments ne fonctionne.

- Vidéo (AniSora V3.2), Transfert de mouvement, Dialogue, Bruitages, Changement de style et Agent.
- **Timeline**, en haut de Générer.
- **Canvas** : la page s'ouvre, mais ne contient qu'une annonce.
- Le bouton **+** de la barre et « Références multiples » : partir d'une image existante.
- Prompt négatif.

**Pas encore pour les films** : voix, musique, bruitages, contrôle de qualité automatique, 1080p et montage sur une Timeline.

**Dans le terminal** : les mêmes films, avec la même file. Le site montre ce que le terminal change, et l'inverse.

| Commande | Effet |
|---|---|
| `animeforge write "IDÉE"` | crée un film et écrit son storyboard, puis attend ton accord |
| `animeforge read PROJET` | l'affiche : résumés et répliques en français, fiches en anglais |
| `animeforge shorten PROJET PLAN N "TEXTE"` | remplace la réplique N d'un plan |
| `animeforge split PROJET PLAN` | met la deuxième réplique d'un plan dans un nouveau plan |

Dans le container, le nom complet de la commande est `/home/forge/animeforge/.venv/bin/animeforge`. Le détail est dans [architecture.md](architecture.md#storyboard-af-09), et les modèles dans [moteurs.md](moteurs.md).

## Autres documents

- [README.md](../README.md) : présentation et état du projet.
- [CHANGELOG.md](../CHANGELOG.md) : ce qui a changé.
- [architecture.md](architecture.md) : comment AnimeForge est construit.
- [design.md](design.md) : règles de l'interface.
- [api.md](api.md) : échanges entre la page et le serveur.
