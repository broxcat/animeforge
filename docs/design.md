# Design de l'interface

Propriétaire : designer. Ce document décrit l'interface qui existe (AF-27, lot A ; Films, AF-10). Les lots B et C le complètent avant de coder. Le mode d'emploi et les captures sont dans [utilisation.md](utilisation.md).

## Principes

- Référence d'usage : l'application web de Kling (kling.ai/app) pour les parcours, l'organisation et la densité. Ni logo, ni nom, ni slogan, ni icônes, ni images, ni code.
- Thème sombre seulement. Les images sont la couleur ; l'interface reste neutre.
- L'accent (`--accent`) sert à l'action principale et à l'élément actif, à rien d'autre. Une seule action principale visible par zone.
- Une fonction future est visible, grisée et marquée « À venir ». Ce que l'administrateur n'a pas encore ouvert à un compte est marqué « Bientôt ». Jamais de bouton factice.
- Tutoiement, phrases courtes. Une erreur dit ce qui s'est passé et quoi faire.
- Tout est servi par la machine : police Inter, icônes Lucide, vignettes dessinées par Anima.

## Structure

| Largeur | Disposition |
|---|---|
| plus de 1240 px | barre latérale de 68 px, grille de 4 colonnes (3 grandes, 6 petites) |
| 1700 px et plus | petites images sur 8 colonnes |
| 1240 px et moins | grille de 3 colonnes (2, 5), détails sur 290 px |
| 1000 px et moins | grille de 2 colonnes (1, 3), détails sous l'image, panneau des projets par-dessus la page |
| 760 px et moins | barre latérale en bas, panneaux presque pleine largeur, vue agrandie en défilement |

Largeurs de contrôle : 1440, 1024 et 390 px.

## Écrans

| Adresse | Écran | Fichier |
|---|---|---|
| `/connexion` | Connexion | `web/src/pages/Login.tsx` |
| `/` | Accueil | `web/src/pages/Home.tsx` |
| `/generer` | Générer | `web/src/pages/Generate.tsx` |
| `/films` | Films : nouveau film, file, liste | `web/src/pages/Films.tsx` |
| `/films/{id}` | Un film, étape par étape | `web/src/pages/Film.tsx` |
| `/agrandir` | Agrandir : place, dépôt, vidéos, préparation de la carte (AF-35) | `web/src/pages/Upscale.tsx` |
| `/agrandir/{id}` | Une vidéo : essai, comparaison, réglages, agrandissements | `web/src/pages/Upscale.tsx` |
| `/voix` | Voix : liste, création (AF-43, administrateur seulement) | `web/src/pages/Voices.tsx` |
| `/voix/{id}` | Une voix : clips, doutes, passages, statistiques | `web/src/pages/Voice.tsx` |
| `/ressources` | Ressources | `web/src/pages/Resources.tsx` |
| `/canvas` | Canvas, « À venir » (lot C) | `web/src/lots/Canvas.tsx` |
| `/compte` | Compte, depuis le menu « … » (dans la barre pour un compte pas encore activé) | `web/src/pages/Account.tsx` |
| `/administration` | Administration, administrateur seulement, depuis le menu « … » ou Compte | `web/src/pages/Administration.tsx` |
| `/espace/{uid}` | Espace d'un autre compte, administrateur, lecture seule | `web/src/pages/Space.tsx` |
| toutes, avec un mot de passe provisoire | Première connexion | `web/src/pages/FirstPassword.tsx` |

**Barre latérale** (administrateur, tous les écrans sauf Connexion) : logo, Accueil, Générer, Films, Agrandir, Voix, Canvas, Ressources (sur téléphone, Agrandir, Voix et Canvas sont dans le menu « … », faute de place) ; en bas, notifications (une par demande d'images terminée, et une par film qui attend un accord, se termine ou se bloque, avec pastille), état de la carte graphique (Libre, Calcul, Occupée, Absente), menu « … » : compte, administration, réglages, déconnexion. Un point signale un certificat à vérifier. Celle d'un utilisateur : voir « Rôles ».

**Connexion** : identifiant, mot de passe (« Afficher » ou « Masquer »), case « Rester connecté » (30 jours ; sinon 12 heures au plus, ou jusqu'à la fermeture du navigateur), décochée au départ.
- Le bouton reste actif quand un champ est vide : un gestionnaire de mots de passe peut remplir les champs sans prévenir la page. Un champ vide est signalé à l'envoi ; ici comme dans Compte, l'erreur d'un champ disparaît dès qu'on y écrit.
- Refus : message sous les champs, identifiant gardé, mot de passe vidé, curseur dans le mot de passe, et la commande complète qui le réinitialise dans le terminal (`/home/forge/animeforge/.venv/bin/animeforge account reset`) : un clic la sélectionne en entier, elle va à la ligne sans déborder.
- Trop d'essais : le bouton est grisé et compte à rebours ; les champs gardent leur contenu. À zéro, il redevient actif et la page le dit.
- Serveur injoignable : message, tout est gardé. Verr. Maj : avertissement sous le mot de passe, tant que le curseur y est.
- Les mots de passe restent dans leur champ : ni état React, ni stockage, ni adresse.

**Session finie** (expirée, ou fermée ailleurs) : la Connexion se pose par-dessus la page, opaque, sans la fermer. Adresse, vue, défilement, boîtes ouvertes et textes saisis sont donc retrouvés tels quels après la connexion ; il n'existe aucune adresse de retour à contrôler. Échap ne la ferme pas. L'identifiant est déjà écrit. Une action refusée pendant ce temps est signalée au retour, jamais rejouée.
- Quand le direct se coupe, la page demande d'abord si la session vaut encore : « Connexion perdue » ne s'affiche que si le serveur ne répond pas.
- Déconnexion volontaire, dans tous les onglets : tout ce que l'interface gardait dans le navigateur est effacé, sauf trois réglages sans contenu (affichage, côte à côte, date des notifications lues). Autre compte : tout est effacé, ces réglages compris. Dans les deux cas la page se recharge, pour vider aussi la mémoire.
- « Autre compte » se juge à l'`uid`, jamais au nom : un compte supprimé puis recréé sous le même nom est un autre. L'`uid` est noté dans le navigateur, où il reste après une déconnexion, et dans chaque onglet : un onglet resté ouvert se vide quand un autre compte entre par un autre onglet. Un utilisateur garde donc ses réglages tant que c'est lui.

**Rôles** (AF-36) : `admin` et `must_change_password` choisissent l'écran montré. Ils ne donnent aucun droit : le serveur vérifie chaque demande.
- **Utilisateur pas encore activé** (AF-37 ; depuis AF-38, seulement un compte d'avant, jamais réglé) : Ressources et Compte ; Générer et Films sont dans la barre, grisés, « Bientôt », sans lien ni bouton. Ni file, ni carte graphique, ni notifications, ni Canvas, ni nettoyage. Toute autre adresse mène à `/ressources`. Aucune action de calcul (varier, refaire, réessayer, annuler) ni « Garder » n'est montrée : `can_render` pour les calculs, le rôle pour le reste. L'interface n'appelle aucune route interdite à ce compte.
- **Utilisateur activé** (AF-38, `can_render`) : Accueil, Générer, Films, Ressources, les actions de calcul et les notifications ; Compte passe dans le menu « … ». À la place de la carte graphique, son solde. Toujours ni Canvas, ni carte graphique, ni nettoyage, ni « Garder » ; une adresse interdite mène à `/`. L'activation s'affiche sans recharger : un message le dit, et ce qui était ouvert ou saisi reste en place.
- **Première connexion** : dans le cadre de la Connexion, le mot de passe provisoire, le nouveau, la confirmation, et « Se déconnecter ». Rien d'autre. Refus sous le champ en cause ; attente avec compte à rebours ; session perdue : retour à la Connexion. Si le mot de passe est changé mais que le serveur ne répond plus, l'écran le dit et propose « Continuer ».

**Compte**, pour chacun : à gauche, crédits restants puis mot de passe (actuel, nouveau, confirmation) ; à droite, sessions. Sur une colonne : crédits, mot de passe, sessions, car la liste peut être longue (dix, puis « Afficher les autres »). Rien sur les autres comptes ; l'administrateur a en tête un lien vers Administration.
- Crédits restants : le solde (jaune à zéro, avec quoi faire), « Illimité », ou « Pas encore activé » avec la raison. Suivi en direct.
- Mot de passe : l'erreur se place sous le champ en cause. Réussi : champs vidés, message, autres sessions fermées.
- Sessions : appareil, adresse, dernière activité ; la session en cours en premier, marquée « Cette session » et sans bouton. En fermer une est immédiat ; fermer toutes les autres demande une confirmation.

**Administration** (AF-39, administrateur seulement) : une seule page, dans cet ordre : comptes ; crédits de base et certificat à gauche, prix à droite ; file ; activité. Un utilisateur n'en voit ni lien ni entrée de menu, et l'adresse suit la règle des adresses interdites (« Rôles »). Chaque carte charge et montre ses erreurs seule : une panne de l'une ne cache pas les autres.
- **Certificat** : date de fin, ou cause de l'échec du renouvellement. En échec, sa carte passe en tête de page : c'est là que mène « Voir ».
- **Comptes** : l'administrateur en premier (« Ton compte », Administrateur, Illimité, sans menu), puis les autres : identifiant, état, rôle, date de création, crédits, menu « … ». Le nombre du titre les compte tous. L'état est toujours écrit : « Actif » (vert), « Désactivé », « Mot de passe provisoire jusqu'au… », « Mot de passe provisoire expiré le… » (jaune). Dix comptes en plus du sien, puis « Afficher les autres ». Vide, chargement et erreur dans la carte ; si une relecture échoue, la liste reste et le dit.
- Créer (« inviter », c'est créer le compte et remettre le mot de passe provisoire : l'app n'envoie rien), redonner un mot de passe, supprimer, rendre illimité et voir l'espace passent par une même boîte (`Guarded`) qui demande le mot de passe de l'administrateur ; supprimer fait aussi retaper l'identifiant. Pendant l'envoi, la boîte ne se ferme pas : la réponse porte le mot de passe provisoire. Désactiver demande une confirmation, réactiver est direct. Compte supprimé ailleurs : la boîte se ferme, la liste est relue, un message le dit.
- **Mot de passe provisoire** : montré une fois, avec « Copier » (qui a le focus). Exception à la règle d'Échap : tant qu'il n'est pas copié, ni Échap, ni la croix, ni un clic à côté ne ferment la boîte ; seul « C'est noté, fermer » le fait. Copie refusée : il est sélectionné. Il ne va ni dans le stockage, ni dans l'adresse, ni dans la console, et il est effacé de la mémoire à la fermeture.
- **Crédits d'un compte** (administrateur) : le solde est sur la ligne du compte, ou « Illimité », et suit les dépenses. « Pas encore activé » ne concerne que les comptes d'avant AF-38, jamais réglés. Menu « … », « Crédits » : recharger (le nouveau solde s'écrit sous le champ), fixer, rendre illimité, remettre la limite. Rendre illimité demande le mot de passe de l'administrateur, dans la même boîte que la suppression ; « Revenir » ramène aux crédits. Réponse perdue : la liste est relue, et la boîte montre « Illimité » si c'était fait. Pour un compte d'avant, donner un solde l'active, et la boîte le dit. Réponse perdue : renvoyer la même recharge ne la compte qu'une fois, et le message le dit.
- **Crédits de base** (administrateur) : une carte sous les comptes, un champ, un bouton grisé tant que rien n'a changé. La boîte « Créer un compte » dit combien le compte recevra et quand il pourra créer ; à 0, elle dit de le recharger. Un nouveau compte est ouvert d'emblée : jamais « Pas encore activé » ni « Bientôt ».
- **Prix** (administrateur) : une carte à côté des crédits de base, un champ par prix, un seul bouton, grisé tant que rien n'a changé.
- **File** : celle de Films, avec le compte à qui est chaque demande (« Images de copain », « nom (toi) » pour les siennes), jamais le titre d'un autre. Longue, elle défile dans sa carte, pour que l'activité reste à portée.
- **Activité** : une phrase par action, une icône, la date, le solde après, l'auteur. La plus récente d'abord, 20 à la fois, puis « Afficher la suite » : le focus va à la première ligne ajoutée. Les images d'un même lot font une ligne. Relue après une action, quand la file bouge et au retour sur la page, sans perdre la suite déjà affichée. Ni titre, ni texte, ni projet de personne. Une action inconnue de l'écran s'affiche « Autre action ».

**Alerte de certificat** : bande en tête de page, avec « Voir » vers Administration ; le focus passe au titre de la page. Elle est dans le flux, pas flottante : elle peut durer des semaines et ne doit recouvrir aucun bouton. Fermée, elle ne revient qu'au prochain chargement ou si la cause change ; le point du menu « … » reste.

**Accueil** : titre, barre de création, étagère (reprise du dernier projet, puis outils, ceux qui marchent en premier), et « Mes créations » en mur d'images avec les onglets Récentes, Favoris et Projets, et une recherche. Créer mène à Générer.

**Générer** : bande haute (projet, vue Grille ou Liste, recherche, filtres, import, affichage, Timeline « À venir »), panneau des projets, créations du projet, barre de création en bas.
- Grille : barre de création sur une ligne, agrandie au clic, refermée au clic dehors ou par Échap. Elle change de taille en 170 ms dans les deux sens : le cadre s'anime, le contenu garde sa taille et apparaît en fondu. Le focus revient sur la ligne ; à la réouverture, le texte et la place du curseur sont rendus.
- Cadrage : « Rempli » recadre les images en largeur et les carrées ; une image en hauteur est toujours montrée entière, sur le fond neutre de la tuile (décision de Lucas). « Image entière » ne recadre rien. Même règle dans Ressources. Le mur de l'Accueil donne à chaque tuile le format de son image et ne recadre rien. Les couvertures de projet, les portraits et les miniatures restent recadrés : ce sont des repères, pas l'image.
- Liste : une création par bloc, image et détails côte à côte, rail de miniatures à droite. Barre de création ouverte au-dessus de 1240 px ; à 1240 px et moins, elle est sur une ligne comme en grille, pour ne pas cacher la création relue.
- Lancer une création efface la recherche et les filtres, pour qu'elle soit visible.

**Crédits** (AF-38), pour un utilisateur activé seulement. L'administrateur ne voit ni solde ni coût ; un compte illimité voit « Illimité », et aucun coût.
- **Solde** : toujours dans la barre latérale. Il ouvre un panneau : solde, prix, mes demandes. Il passe au jaune à zéro.
- **Coût** : écrit dans le bouton qui le dépense, après son nom, avec l'icône des crédits. « 4 crédits » sur une action principale, le nombre seul là où la place manque ; un lecteur d'écran entend toujours « crédits ». « Gratuit » quand la reprise d'un échec ne coûte rien.
- Tous les prix viennent du serveur. L'interface multiplie par le nombre demandé et retire les prises gratuites ; elle ne connaît aucun prix.
- **Trop cher** : bouton grisé mais atteignable au clavier (`aria-disabled`), et la raison écrite à côté, dans les mots du serveur. Cliquer la répète, sans rien envoyer. Un refus du serveur (402) s'affiche de la même façon ; le texte reste et le solde est relu.
- **Échec** : la tuile dit « Réessayer : gratuit. Supprimer : crédits rendus. » À 250 px et moins, la phrase n'apparaît que dans la tuile agrandie ; elle reste lue par le lecteur d'écran, et la confirmation de suppression dit que les crédits reviennent. La barre d'un film en échec dit que réessayer est gratuit. Annuler et supprimer un film disent ce qui est rendu.
- Une action gratuite n'est jamais bloquée, même à zéro : réessayer, reprendre, annuler, choisir.
- **Payer plus tard se dit tout de suite** : changer une image dont la vidéo existe annonce le prix de la nouvelle vidéo ; il se paie à la validation. Une correction qui écarte des prises montre son coût dans la boîte qui les liste.
- **Le coût affiché part avec l'action** (`cost`), pour un compte qui paie seulement. Si le prix a augmenté entre-temps, le serveur refuse (409) : rien n'est lancé, l'écran montre le nouveau coût, garde la saisie et attend un nouveau clic. Une correction ou une réécriture le dit dans sa boîte, avec l'ancien coût et le nouveau, focus sur « Revenir au texte » ; les autres actions, par un message. Une réécriture qui n'écarte rien part du premier coup.

**Films** : barre « nouveau film » en haut (idée en français, durée, arrêts), file d'attente si elle n'est pas vide, puis les films en cartes, filtrés par « Tous », « À toi », « Terminés » et une recherche.
- Un film n'apparaît pas dans les projets de Générer, ni dans « Déplacer vers », tant qu'il ne contient aucune image de Générer : deux mots, deux endroits.
- « Sans arrêt » dit toujours sa contrepartie : la première image réussie est prise, sans contrôle de qualité.

**Un film** : bande haute (retour, nom, étapes, file, menu), contenu de l'étape, **barre du film** en bas.
- Étapes : Storyboard, Images, Vidéos, Film. Une étape faite porte une coche, celle en cours un signe qui tourne, celle qui attend Lucas un point d'accent. Une étape sans contenu est grisée. La page suit le film quand il avance, sauf si une boîte est ouverte ou si une autre étape est relue.
- Barre du film : toujours visible, à la place de la barre de création. Elle dit où on en est, ce qui est attendu, le temps restant (« environ »), et porte **la seule action principale** de l'écran. Pause et annulation sont à côté.

| Situation | Titre de la barre | Action principale |
|---|---|---|
| en file | « En file », rang, attente estimée | aucune |
| calcul | étape, n sur m, pas, temps écoulé | images : « Choisir » s'il en reste ; sinon aucune |
| storyboard écrit | « Relis le storyboard » | « Valider et lancer les images » |
| images prêtes, choix à faire | « n images à choisir » | « Choisir les images » |
| images choisies | « Toutes les images sont choisies » | « Valider et lancer les vidéos » |
| film monté | « Ton film est prêt » | « Télécharger » |
| choix changés depuis | « Le film ne suit plus tes choix » | « Refaire le film » |
| plan en échec | cause | « Réessayer » |
| pause du film, de la file | « En pause » | « Reprendre », « Reprendre la file » |
| carte prise ailleurs | phrase du serveur, « rien n'est perdu » | aucune : la file réessaie seule |
| panne générale | phrase du serveur | « Relancer la file » |
| annulé | « Film annulé » | « Reprendre » |

Pour un utilisateur : une pause de la file ou une panne n'a pas d'action, la barre dit que l'administrateur s'en charge ou qu'il faut le prévenir. Une validation payante porte son coût ; si le solde ne suffit pas, la barre le dit.

- **Storyboard** : titre et idée, plans à gauche, fiches à droite (dessous à 1240 px et moins). Un plan montre d'abord le français : résumé, répliques, durée. Les textes anglais envoyés aux modèles sont repliés dessous. Corriger, réécrire et supprimer passent par une boîte.
- **Dire avant d'écarter** : quand une correction écarte des prises, la même boîte montre la liste, plan par plan, et demande de confirmer. Les textes saisis restent si on revient en arrière. Rien n'est effacé, et la boîte le dit.
- **Boîtes de correction** : seuls les champs touchés sont envoyés, les autres suivent ce qui change ailleurs. Si un champ touché a aussi changé ailleurs, la boîte le dit et demande un second « Enregistrer ». Un texte trop long pour sa limite est refusé avec la raison, jamais coupé.
- **Images** : une rangée par plan, ses images côte à côte, la choisie entourée et cochée. Cliquer ouvre le comparateur.
- **Comparateur** (plein écran) : la liste des plans avec ce qui reste à choisir, une grande image, les candidates dessous. Les images se remplacent au même endroit, sans fondu, pour voir les différences. Flèches gauche et droite : image. Haut et bas : plan. Chiffres : image directe. Entrée : choisir et passer au prochain plan sans choix. C : côte à côte. Échap : fermer. Le dernier choix fait n'approuve rien : le bouton de validation apparaît, sans prendre le focus. Le choix s'affiche et le plan suivant arrive sans attendre le serveur ; un refus ramène au plan, avec le message. Un double clic ne choisit qu'un plan.
- **Vidéos** : une carte par plan, lecture sur place, prises dessous, refaire, choisir, détails. **Film** : lecteur, montages précédents. Lecteur : l'image et un seul bouton de lecture ; les commandes du navigateur arrivent à la lecture. Une vidéo refaite s'affiche dans sa carte dès qu'elle arrive, avec « Choisir cette vidéo » ; la page reste sur Vidéos.
- **Détails d'une prise** : texte envoyé, graine, modèle, réglages, temps de calcul, durée, et pourquoi elle est écartée.
- **File** : dans Films et, partout ailleurs, dans une boîte ouverte depuis la carte graphique ou un film. Monter, descendre, pause, annulation, au clavier aussi. Deux phrases fixes : un nouvel ordre vaut à la fin de l'étape en cours ; une pause laisse finir le calcul en cours. Une demande placée avant l'étape commencée d'une autre dit quand elle commencera (`holding`). Le focus suit la demande déplacée. La demande d'un autre compte s'affiche « Film de copain » ou « Images de copain », sans titre, lien ni annulation ; « Demande d'un autre compte » si le compte n'existe plus. Dans Générer, si la file est arrêtée, en pause ou si la carte est prise alors que des demandes attendent, un encart en haut de la grille donne la phrase du serveur, avec « Relancer la file » (panne) ou « Reprendre la file » (pause) ; les tuiles disent « File arrêtée », « File en pause » ou « Carte occupée, la file réessaie ». Une demande d'images porte le début de son texte, personnages cités par leur nom.
- **Mes demandes** (la file d'un utilisateur) : seulement les siennes, avec « n demandes devant toi », le début et la durée estimés, et l'annulation. Ni ordre, ni pause de la file, ni relance, et rien sur les demandes des autres. File arrêtée, en pause ou carte prise : la phrase, sans bouton, et plus aucune heure de début.
- Tant qu'il n'y a ni voix ni musique, le film est dit « muet » là où les répliques se lisent et là où il se regarde.

**Vue agrandie** : image (sa vignette en attendant l'original), puis détails, favori, téléchargement, menu. Actions : Varier (dé, nouvelle graine), Refaire avec la même graine (flèches en rond), Modifier (garde la graine), Réutiliser (graine au hasard). Ces mots et ces icônes sont les mêmes partout. Flèches gauche et droite pour changer d'image, y compris au-delà de la page chargée.

**Voix** (AF-43, administrateur seulement) : ni entrée de menu, ni requête pour un autre compte ; l'adresse suit la règle des adresses interdites (« Rôles »). « Usage privé » est écrit sur la liste et sur chaque voix. Aucun bouton de partage ni de téléchargement, même grisé : la fonction n'est pas prévue.
- **Liste** : une carte par voix (nom, langue, minutes propres sur l'objectif, ce qui attend une réponse, ce qui se calcule ou s'envoie). « Nouvelle voix » ouvre une boîte : nom libre, langue « VO japonais » ou « VF » ; un refus s'écrit sous le nom. La recherche apparaît avec la première voix.
- **Une voix** : retour, nom, langue, « Annuler les calculs » s'il y en a (une croix seule sur téléphone, pour que la page ne bouge pas quand un calcul commence), menu (renommer, supprimer). Dessous, un résumé toujours visible : minutes propres sur l'objectif, références, et la phrase de conseil du serveur. Puis quatre vues : Clips, Doutes, Passages, Statistiques. Celles qui attendent une réponse portent leur nombre.
- **Dépôt** : une zone où glisser des fichiers, et un bouton. Les limites, la place disponible, qui compter comme « personne » et « garde l'original : la vidéo est effacée du serveur une fois son audio extrait » sont écrits avant tout choix. Les fichiers choisis se relisent d'abord, avec un nombre de personnes facultatif chacun ; un fichier refusé dit pourquoi et ne part pas, les autres si.
- **Envoi** : un fichier à la fois. Il continue quand on change de page dans AnimeForge ; fermer ou recharger la page prévient, se déconnecter aussi. Réseau coupé : la ligne le dit et reprend seule. Disque plein : la ligne attend « Réessayer », les suivants continuent. Après un rechargement, le navigateur n'a plus le fichier : la ligne « Dépôt interrompu » demande de choisir à nouveau le même, et l'envoi repart de ce qui est reçu.
- **Clip** : une ligne par clip, dans cet ordre : question, échec, en cours, dépôt, attente, annulé, terminé. L'étape est toujours écrite (« Étape 2 sur 3 : séparation des voix »), avec une barre seulement si le serveur donne l'avancement, sinon le temps écoulé. Carte trop chaude : la pause est écrite après l'étape, avec la phrase du serveur ; l'icône ne tourne plus et le temps ne défile plus. Seules les actions données par le serveur sont montrées. Dix clips terminés, puis « Afficher les autres ».
- **Questions** : dans la ligne du clip. Piste audio, nombre de personnes, ou « Laquelle est X ? » : chaque personne a ses extraits à écouter et « C'est lui » ; « Personne de ce clip » est toujours proposé. L'écran dit combien de passages de référence manquent avant la reconnaissance automatique. Après une réponse, le focus passe à la question suivante, sinon au titre de la liste.
- **Doutes** : un passage à la fois. Espace : écouter. O : c'est lui. N : ce n'est pas lui. 1 à 9 : émotion, 0 : aucune. Flèches : précédent, suivant. Une réponse affiche le suivant aussitôt et le joue (réglable) ; un refus du serveur ramène au passage, avec le message. Revenir en arrière permet de corriger. Après chaque réponse le focus est sur le bouton d'écoute : Espace ne valide jamais rien. L'écran dit que le moteur n'entend pas les émotions et que c'est à l'utilisateur de les indiquer.
- **Passages** : retenus ou rejetés, 50 à la fois. Écouter, changer l'émotion, changer d'avis. Sous « Retenus », l'écran dit qu'indiquer une émotion confirme aussi la personne, et que le passage peut alors servir de référence. « Pas encore écrit » tant que `applied` est faux.
- **Statistiques** : barres d'une seule teinte neutre, celle des jauges ; l'accent reste à l'action. Émotions : chacune sur son propre objectif. Hauteurs : même échelle pour toutes. La valeur est toujours écrite à côté. « Non précisée » et « non mesurée » sont des phrases, pas des barres. Objectif atteint : une coche et le mot, jamais la couleur seule.
- **Écoute** : un seul son à la fois dans toute la page ; quitter la page l'arrête.
- **Supprimer une voix** dit ce qui disparaît et que les vidéos de l'ordinateur ne sont pas touchées.
- **File** : une voix y a son nom, qui ouvre sa page (sauf une voix du terminal, qui n'en a pas), et sa propre confirmation d'annulation. Ni pause ni durée : le serveur n'en donne pas.

**Ressources** : onglets Créations, Imports, Personnages, Favoris ; recherche, filtres, import, sélection de plusieurs images (déplacer, télécharger, supprimer).

- **Utilisateur** : un onglet de plus, Projets (cartes, créer, renommer, supprimer). Un projet s'ouvre sur place ; un import fait là y va, sinon dans le projet par défaut (`default`, jamais un identifiant écrit dans le code).
- **Place** : à droite du titre, « 312 Mo sur 1 Go » et une jauge. À 90 % elle passe au jaune et le dit ; pleine, elle dit quoi faire. Un import refusé faute de place arrête les suivants du même envoi.
- **Espace vide** d'un utilisateur pas encore activé : « Bienvenue » à la place des onglets. Trois cartes (images, personnages, projets), une seule action principale, « Importer des images », puis ce qui arrive bientôt. La page dit que l'administrateur peut ouvrir l'espace. Au premier contenu, les onglets reviennent et le focus passe au titre.

**Espace d'un autre compte** (AF-37, administrateur) : page à part, sans barre latérale, pour ne jamais la confondre avec la sienne.
- Ouverture depuis Administration, « Voir l'espace », par une boîte qui demande le mot de passe et dit que l'ouverture est notée. Les comptes supprimés qui ont encore des créations sont listés sous les autres.
- Bandeau permanent, présent aussi au-dessus de la vue agrandie : « Tu regardes l'espace de X, lecture seule », temps restant, « Quitter ». Trait jaune, et temps en jaune la dernière minute, annoncée au lecteur d'écran.
- Créations, Imports, Projets, Personnages, recherche, vue agrandie. Aucune action, aucun téléchargement proposé.
- Aucun flux direct sur cette page : les événements parlent des créations de l'administrateur. L'état est relu chaque minute, au retour sur la page et après une reconnexion.
- « Quitter » et « Précédent » ferment l'espace sur le serveur. Si « Quitter » échoue, la page reste et le dit.
- Fin des 15 minutes, fermeture ailleurs ou redémarrage : images et noms quittent l'écran, « Espace fermé » donne la raison, avec « Rouvrir » (mot de passe) et « Revenir à Administration ».

**Nettoyage automatique** (AF-31, désactivé à la livraison), dans les Réglages : état, durée (7, 30, 90 jours, jamais), place utilisée et libérée, liste, journal.
- Activer ou raccourcir passe toujours par la liste : nombre, taille, projet et date de chaque élément, puis ce qui est gardé et pourquoi. Le bouton de confirmation est rouge plein ; si la liste a changé, la nouvelle s'affiche avec un avertissement et rien n'est activé. Allonger et désactiver sont immédiats.
- Sur une tuile, en haut à gauche : date (calendrier), « dans 3 j » pendant les 7 derniers jours (triangle), « Gardée » (épingle). Toujours un signe différent, jamais la couleur seule. Sous 140 px, le signe reste seul et le texte est lu par le lecteur d'écran. Sur une création en échec, l'étiquette disparaît sous 250 px : la date est dans la liste.
- Étoile (favori) et épingle (garder) sont deux gestes : le premier range et protège, le second protège seulement.
- L'avertissement et l'arrêt par prudence utilisent la même bande en tête de page que le certificat, dans le flux. Fermés, ils reviennent au prochain chargement.
- Quand les dates changent, la liste relit seulement « Garder » et la date : ni sa longueur ni le défilement ne bougent.

**Téléchargement** : le serveur prépare le fichier et dit s'il refuse ; le navigateur l'enregistre ensuite. Après 0,6 s d'attente, un message dit que le téléchargement se prépare. Rien ne reste dans la page.

**Réglages d'une image** : 480p, 720p (au départ) et 1080p, pour les 8 formats.
- La vraie taille est écrite sur la pastille des réglages et sous chaque format du panneau. Sur téléphone, la pastille donne la résolution (« 1080p · 16:9 · 4 ») et les pastilles perdent leur signe de gauche, pour que les réglages restent visibles sans faire défiler.
- Un brouillon gardé dont la résolution ou le format n'existe plus revient à 720p et 16:9.
- Conseil sur les passants : une ampoule à droite du texte ouvre une bulle. Rien ne s'affiche sans la demander. La bulle dit ce qui a été mesuré (« solo », 2 images sur 3), sans promettre plus, et n'a aucun bouton : l'interface ne modifie jamais le texte écrit par Lucas.

**Temps annoncé** sur Générer : nombre d'images × temps par image (`model.seconds[résolution][format]`), plus le chargement du modèle seulement s'il n'est pas chargé. Il suit l'état de la carte en direct.

## Variables

Toutes dans `web/src/styles/variables.css`, seule source. Une valeur absente s'y ajoute d'abord, avec sa raison ici.

| Rôle | Variables |
|---|---|
| Fonds, du plus sombre au plus clair | `--bg`, `--panel-1`, `--panel-2`, `--panel-3`, `--raised` |
| Verre et voile | `--glass` (92 %, pour que le texte se lise même sur une image blanche), `--glass-dark`, `--shade` |
| Sur une image | `--fade` (dégradé sous un texte), `--drop` (ombre d'un signe) |
| Traits | `--line`, `--line-strong`, `--focus-line` ; épaisseurs `--hair` 1, `--stroke` 1,5, `--ring` 2 px |
| Survol et appui | `--hover`, `--pressed` |
| Texte | `--text`, `--text-2` (9,4:1 sur le fond), `--text-3` (5,4:1 au moins sur les panneaux) |
| Accent | `--accent`, `--accent-hover`, `--on-accent`, `--accent-glow`, `--accent-wash` (création en cours) |
| États | `--warn`, `--bad`, `--bad-solid`, `--good` |
| Halo de l'Accueil et de la Connexion | `--halo-1` à `--halo-4`, `--halo`, `--blur-halo` |
| Flou du verre | `--blur-sm`, `--blur` |
| Polices | `--font` (Inter), `--mono` (commandes) |
| Texte, tailles | `--t-xs` 11 (minimum), `--t-sm` 12, `--t-md` 13 (défaut), `--t-lg` 14, `--t-xl` 17, `--t-2xl` 22, `--t-hero` 30 à 42 px |
| Rayons | `--r-xs` 6, `--r-sm` 8, `--r-md` 10, `--r-lg` 12, `--r-xl` 16 px, `--r-full` |
| Espaces | `--s-2` à `--s-64`, voir plus bas ; `--gap` 10, `--wall-gap` 4, `--gutter` 24 px (12 px sur téléphone) |
| Petits éléments (signes, boutons, miniatures) | `--z-12`, `16`, `20`, `28`, `32`, `36`, `40`, `48`, `64`, `96` ; `--control` 34 px (40 px sur téléphone) |
| Largeurs des panneaux | `--pop-sm`, `--pop-md`, `--pop-lg` (choisies par `width` de `Popover`), `--dialog`, `--dialog-wide`, `--toast`, `--login`, `--drawer` ; `--account` 1040 px, largeur des pages Compte et Administration, pour que les lignes restent lisibles |
| Hauteurs qui défilent | `--box-sm`, `--box-md`, `--pop-max` |
| Mise en page | `--sidebar`, `--nav-mobile`, `--panel`, `--details`, `--rail`, `--bar`, `--bar-compact`, `--band`, `--top` (hauteur réelle de la bande haute), `--shelf`, `--shelf-tool`, `--resume-min`, `--resume-max`, `--card-min`, `--character-min` ; `--dock` et `--dock-open`, place laissée sous la page pour la barre de création ou la barre du film ; `--compare-rail` 210 px, liste des plans du comparateur ; `--shot-meta` 250 px, texte d'un plan à côté de ses images |
| Mouvement | `--speed` 170 ms, `--ease` ; `--turn` et `--breath`, attentes en boucle |
| Ombre | `--shadow` |

## Échelle d'espacement

**2, 4, 6, 8, 10, 12, 14, 18, 24 px** dans un composant (`--s-2` à `--s-24`), **32, 48, 64 px** entre les sections. 2 px sert seulement à coller deux éléments d'un même bloc.

`app.css` ne contient plus aucune valeur en px, sauf les largeurs des `@media` et `@container` : CSS n'y accepte pas de variable. Les mêmes limites servent dans `useBelow` (`store.tsx`).

Icônes : tailles données à Lucide, de 13 à 28 px selon le bouton.

## Composants

| Composant | Fichier | États |
|---|---|---|
| Bouton `.button` | `app.css` | normal, survol, désactivé, `primary`, `on`, `danger`, `danger-solid`, `small` |
| Bouton icône `.icon-button` | `app.css` | normal, survol, ouvert, désactivé, `glass` (sur image), `framed`, `on` ; toujours un `aria-label` |
| `Segmented` | `ui.tsx` | choix actif par `aria-pressed` |
| `Popover`, `Menu` | `ui.tsx` | ouvert, élément coché, « À venir », dangereux ; Échap ferme et rend le focus ; flèches dans le menu |
| `Dialog`, `Confirm`, `NameDialog` | `ui.tsx` | ouvert, demande en cours ; focus sur Annuler avant une suppression ; `firm` : un clic à côté ne ferme pas |
| `Empty`, `Failure` | `ui.tsx` | vide, erreur avec « Réessayer » |
| `Loading` | `ui.tsx` | tuiles vides à la place des images ; visibles seulement après 170 ms d'attente |
| `Picture` | `ui.tsx` | invisible, puis en fondu une fois chargée |
| `Messages` | `ui.tsx` | information 3,5 s, erreur 9 s, « Connexion perdue » tant qu'elle dure ; trois au plus, jamais deux fois le même ; un refus de solde s'efface dès que le solde change |
| `More` | `ui.tsx` | charge la suite 800 px avant le bas |
| `CreationBar` | `CreationBar.tsx` | ouverte, compacte, envoi en cours, connexion perdue, texte en français signalé (rien ne s'affiche sinon) |
| `PromptInput` | `PromptInput.tsx` | vide, personnage cité, personnage supprimé (barré), liste ouverte après @ |
| `Tile` | `media.tsx` | terminée, survol, favorite, sélectionnée, en attente, en cours, en échec |
| `Pending` | `media.tsx` | en attente, en cours (étape, pas, temps écoulé), carte trop chaude (étape au nom long : dans une petite tuile elle prend la place du temps écoulé), annulation, en échec avec la cause (coupée dans une petite tuile : la toucher, ou la flèche « Lire toute la cause », agrandit la tuile pour la montrer entière ; « Réessayer » toujours visible) |
| `Details`, `Viewer` | `media.tsx` | création ou import ; première et dernière image |
| `CleanupSettings`, `CleanupDialog` | `Cleanup.tsx` | désactivé, activé, arrêté par prudence, en erreur ; liste en chargement, vide, longue (par 100), changée |
| `KeepBadge`, `KeepLine`, `CleanupNotice` | `Cleanup.tsx` | datée, bientôt supprimée, gardée, protégée ; avertissement affiché, fermé |
| `CertificateNotice` | `ui.tsx` | absente, affichée, fermée |
| `PasswordField` | `Access.tsx` | masqué, affiché, en erreur, Verr. Maj |
| `PasswordForm` | `Access.tsx` | vide, en cours, refus par champ, trop d'essais ; page Compte et première connexion |
| `Guarded` | `Access.tsx` | action confirmée par le mot de passe de l'administrateur : saisie, champ vide, envoi (la boîte ne se ferme pas), mot de passe faux, trop d'essais, réponse perdue, compte supprimé entre-temps ; tout est effacé à la fermeture |
| `Accounts` | `Accounts.tsx` | chargement, erreur, vide, liste, longue liste ; boîtes : saisie, envoi, refus, trop d'essais, mot de passe provisoire (affiché, copié, copie refusée) |
| `ProjectCards`, `useProjectDialogs` | `Projects.tsx` | cartes de projets ; créer, renommer, supprimer |
| `Gauge`, `Welcome` | `Resources.tsx` | place : normale, presque pleine, pleine ; espace vide |
| `VisitDialog` | `Accounts.tsx` | ouvrir ou rouvrir l'espace d'un compte |
| `SpacePage` | `Space.tsx` | chargement, ouvert, dernière minute, fermé (raison), erreur, vide, recherche sans résultat |
| `Login` | `Login.tsx` | page ou par-dessus l'app ; vide, en cours, refusé, trop d'essais, serveur injoignable |
| `CharacterDialog` | `CharacterDialog.tsx` | nouveau, modification, avec ou sans portrait |
| `FilmsProvider`, `useFilms` | `films.tsx` | films et file tenus à jour en direct ; chargement, erreur |
| `Queue`, `QueueDialog` | `Queue.tsx` | vide, en cours, en pause, carte occupée, panne générale, un ordre refusé car la file a changé ; toute la file ou « Mes demandes » |
| `Balance` | `Credits.tsx` | solde, zéro, illimité ; panneau ouvert |
| `Cost`, `Lacking` | `Credits.tsx` | coût long, court, « Gratuit », absent (administrateur, illimité) ; solde insuffisant |
| `CreditsDialog` | `Credits.tsx` | pas encore activé, recharger, fixer, confirmer l'illimité par mot de passe, illimité, envoi, réponse perdue, recharge déjà comptée |
| `CreditsCard` | `Credits.tsx` | page Compte : solde, zéro, illimité, administrateur, pas encore activé |
| `ActivityCard` | `Activity.tsx` | chargement, erreur, vide, liste, suite en chargement ou en panne (la liste reste), action inconnue |
| `BaseCard`, `BaseNote` | `Credits.tsx` | chargement, inchangé, modifié, champ refusé, envoi, erreur ; phrase de la boîte de création : nombre connu, inconnu, zéro |
| `PriceCard` | `Credits.tsx` | chargement, inchangé, modifié, champ refusé, envoi, erreur |
| `useVoices`, `useVoice`, `Listen` | `voices.tsx` | liste et voix tenues à jour en direct ; chargement, erreur, supprimée ; écoute : arrêtée, en cours, extrait disparu |
| `uploads.ts` | `uploads.ts` | file d'envoi, hors de React : en attente, lecture, envoi, contrôle, réseau coupé, session finie, disque plein, refusé |
| `ClipsView` | `VoiceClips.tsx` | dépôt : vide, survolé, fichiers à relire, disque plein ; clip : tous les états du contrat ; questions |
| `DoubtsView`, `PassagesView` | `VoicePassages.tsx` | chargement, erreur, vide, à écouter, répondu, tout écouté, longue liste |
| `Minutes`, `StatsView` | `VoiceStats.tsx` | chargement, erreur, vide, valeurs, objectif atteint |
| `useUpscales`, `useUpscale`, `useEstimate` | `upscales.tsx` | liste, vidéo et estimation tenues à jour en direct ; chargement, erreur, supprimée, ancienne estimation grisée |
| `UpscaleSettings` | `UpscaleSettings.tsx` | modèle, résolution, débruitage, couleurs d'origine ; estimation ; modèle lent, solde ou place insuffisants |
| `UpscaleSample` | `UpscaleSample.tsx` | à préparer, en cours modèle par modèle, prêt, en échec, essai déjà en cours ailleurs |
| `UpscaleCompare` | `UpscaleCompare.tsx` | image fixe, lecture, zoom x2 et x4, plein écran |
| `JobRow`, `CancelUpscale` | `UpscaleJobs.tsx` | en file, attend la carte, préparation, calcul, carte trop chaude, laisse passer un rendu, pause demandée, en pause, en échec, terminé ; lecture : à préparer, en préparation, ouverte, en échec |
| `FilmBar` | `FilmBar.tsx` | les situations du tableau ci-dessus |
| `Storyboard`, `ShotDialog`, `SheetDialog` | `Storyboard.tsx` | en écriture, écrit, plan en réécriture, avertissement, confirmation de ce qui est écarté |
| `Picks`, `Compare` | `Picks.tsx` | place vide, en calcul, à choisir, choisie, en échec, écartée ; une par une ou côte à côte |
| `Clips`, `FinalFilm`, `TakeDialog` | `Clips.tsx` | pas encore de vidéo, en calcul, prise choisie ou non, écartée, film périmé |

## Agrandir (AF-35)

- **Ordre** : à gauche, l'essai puis la comparaison, et dessous les agrandissements ; à droite, les réglages, collés en haut. À 1000 px et moins, une colonne, et une barre de lancement fixe en bas : modèle, résolution, durée, poids, coût.
- **Modèles** : deux groupes, Anime et Images réelles. Chaque ligne donne la durée pour cette vidéo. « Par défaut », « à confirmer », « Lent » sont écrits. Un modèle indisponible reste visible, avec sa raison.
- **Modèle lent** : une boîte donne la durée avant de lancer. Le focus est sur « Revenir ».
- **Nom d'un modèle** : il va à la ligne, jamais « … » dans le comparateur : sa fin le distingue des autres.
- **Comparateur** : un trait à glisser à la souris, au doigt ou aux flèches. Les deux vidéos restent sur la même image.
- **Durée** : celle du serveur, marge et préparation comprises. L'écran n'ajoute rien.
- **Annuler** : la confirmation dit si les crédits reviennent, d'après `refundable`.
- **Taille** : une fourchette, « entre 1,4 et 1,9 Go », et « 1,4 à 1,9 Go » dans la barre du téléphone. Une seule valeur si les bornes s'affichent pareil ou s'écartent de moins de 10 %. « 11 Mo au plus » si le haut dépasse quatre fois le bas. Un essai n'annonce pas de taille.
- **Étapes** : « Préparation de la carte » tant qu'aucune image n'est faite, puis « Agrandissement, 35 % », puis « Assemblage du fichier ». Un temps restant nul ou inconnu ne s'écrit pas.
- **Suivi** : ce qui calcule d'abord, puis ce qui attend, puis le reste. Un seul trait de couleur : ce qui calcule.

## Réserve disque du serveur (AF-44)

Code : `web/src/disk.tsx`. Le serveur décide ; l'écran relit `GET /api/disk` à l'ouverture, au retour sur l'onglet, toutes les minutes et après un refus.

- **Bandeau** en haut de Générer, Films, Agrandir et Voix, avec la phrase du serveur. Un avertissement (80 %, ou chiffre non fiable) se ferme et revient si l'état change. Un refus (88 %) ne se ferme pas.
- **Au lancement** : à 88 %, le bouton est grisé mais reste atteignable, avec une phrase à côté. Un clic redemande l'état : si la place est revenue, le calcul part. Un refus propre à un agrandissement reste écrit près de son bouton.
- **Dans la file** : la phrase d'attente du serveur, puis « Attend de la place » sur l'agrandissement.
- **Chiffres** : pour l'administrateur seulement, dans le bandeau et dans la carte « Réserve disque du serveur » de la page Administration. À 88 %, les deux ajoutent que la place supprimée ne revient qu'après le nettoyage de l'hôte, chaque heure.

## États obligatoires d'un écran

Vide, chargement, en cours, terminé, erreur, connexion perdue, recherche sans résultat, très longue liste, texte très long.

## Accessibilité et mouvement

- Tout se fait au clavier. Ce qui se ferme (boîte, vue agrandie, menu, barre, panneau des projets) rend le focus à son point de départ ; Échap ferme. Focus visible : contour blanc de 2 px, qui suit l'arrondi de l'élément. Il passe à l'intérieur quand un bord le couperait (tuiles, menus, barre latérale, rangées qui défilent). Sur la barre de création compacte, il entoure la barre entière. Ce que le clavier atteint n'est jamais caché sous une barre fixe (`scroll-padding`), ni sous le voile du panneau des projets.
- Contraste de 4,5:1 au moins pour le texte.
- Animations d'interface de 150 à 200 ms (`--speed`), coupées par `prefers-reduced-motion`, défilement compris (`smooth()`).
- Ce qui s'ouvre apparaît en mouvement. Ce qui se ferme disparaît aussitôt, sauf la barre de création.
- Un texte trop long est coupé par « … » ou défile dans sa zone. Il n'élargit jamais la page. Un titre fixe de l'interface va à la ligne, il n'est jamais coupé.
- Sans survol (tactile), les actions des tuiles restent visibles.

## Écarts connus

- La fermeture d'un panneau ou de la vue agrandie n'est pas animée (accepté le 25/12/2026).
