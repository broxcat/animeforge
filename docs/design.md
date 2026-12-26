# Design de l'interface

Propriétaire : designer. Ce document décrit l'interface qui existe (AF-27, lot A). Les lots B et C le complètent avant de coder. Le mode d'emploi et les captures sont dans [utilisation.md](utilisation.md).

## Principes

- Référence d'usage : l'application web de Kling (kling.ai/app) pour les parcours, l'organisation et la densité. Ni logo, ni nom, ni slogan, ni icônes, ni images, ni code.
- Thème sombre seulement. Les images sont la couleur ; l'interface reste neutre.
- L'accent (`--accent`) sert à l'action principale et à l'élément actif, à rien d'autre. Une seule action principale visible par zone.
- Une fonction future est visible, grisée et marquée « À venir ». Jamais de bouton factice.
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
| `/ressources` | Ressources | `web/src/pages/Resources.tsx` |
| `/canvas` | Canvas, « À venir » (lot C) | `web/src/lots/Canvas.tsx` |
| `/compte` | Compte, depuis le menu « … » | `web/src/pages/Account.tsx` |

**Barre latérale** (tous les écrans sauf Connexion) : logo, Accueil, Générer, Canvas, Ressources ; en bas, notifications (une par demande terminée, avec pastille), état de la carte graphique (Libre, Calcul, Occupée, Absente), menu « … » : compte, réglages, déconnexion. Un point signale un certificat à vérifier.

**Connexion** : identifiant, mot de passe (« Afficher » ou « Masquer »), case « Rester connecté » (30 jours ; sinon 12 heures au plus, ou jusqu'à la fermeture du navigateur), décochée au départ.
- Le bouton reste actif quand un champ est vide : un gestionnaire de mots de passe peut remplir les champs sans prévenir la page. Un champ vide est signalé à l'envoi ; ici comme dans Compte, l'erreur d'un champ disparaît dès qu'on y écrit.
- Refus : message sous les champs, identifiant gardé, mot de passe vidé, curseur dans le mot de passe, et la commande complète qui le réinitialise dans le terminal (`/home/forge/animeforge/.venv/bin/animeforge account reset`) : un clic la sélectionne en entier, elle va à la ligne sans déborder.
- Trop d'essais : le bouton est grisé et compte à rebours ; les champs gardent leur contenu. À zéro, il redevient actif et la page le dit.
- Serveur injoignable : message, tout est gardé. Verr. Maj : avertissement sous le mot de passe, tant que le curseur y est.
- Les mots de passe restent dans leur champ : ni état React, ni stockage, ni adresse.

**Session finie** (expirée, ou fermée ailleurs) : la Connexion se pose par-dessus la page, opaque, sans la fermer. Adresse, vue, défilement, boîtes ouvertes et textes saisis sont donc retrouvés tels quels après la connexion ; il n'existe aucune adresse de retour à contrôler. Échap ne la ferme pas. L'identifiant est déjà écrit. Une action refusée pendant ce temps est signalée au retour, jamais rejouée.
- Quand le direct se coupe, la page demande d'abord si la session vaut encore : « Connexion perdue » ne s'affiche que si le serveur ne répond pas.
- Déconnexion volontaire : brouillons effacés, dans tous les onglets, et retour à l'Accueil. Autre compte : tout ce que l'interface gardait dans le navigateur est effacé.

**Compte** : à gauche, mot de passe (actuel, nouveau, confirmation) puis certificat ; à droite, sessions. Sur une colonne : mot de passe, certificat, sessions, car la liste peut être longue (dix, puis « Afficher les autres »).
- Mot de passe : l'erreur se place sous le champ en cause. Réussi : champs vidés, message, autres sessions fermées.
- Sessions : appareil, adresse, dernière activité ; la session en cours en premier, marquée « Cette session » et sans bouton. En fermer une est immédiat ; fermer toutes les autres demande une confirmation.
- Certificat : date de fin, ou cause de l'échec du renouvellement.

**Alerte de certificat** : bande en tête de page, avec « Voir » vers Compte. Elle est dans le flux, pas flottante : elle peut durer des semaines et ne doit recouvrir aucun bouton. Fermée, elle ne revient qu'au prochain chargement ou si la cause change ; le point du menu « … » reste.

**Accueil** : titre, barre de création, étagère (reprise du dernier projet, puis outils, ceux qui marchent en premier), et « Mes créations » en mur d'images avec les onglets Récentes, Favoris et Projets, et une recherche. Créer mène à Générer.

**Générer** : bande haute (projet, vue Grille ou Liste, recherche, filtres, import, affichage, Timeline « À venir »), panneau des projets, créations du projet, barre de création en bas.
- Grille : barre de création sur une ligne, agrandie au clic, refermée au clic dehors ou par Échap. Elle change de taille en 170 ms dans les deux sens : le cadre s'anime, le contenu garde sa taille et apparaît en fondu. Le focus revient sur la ligne ; à la réouverture, le texte et la place du curseur sont rendus.
- Cadrage : « Rempli » recadre les images en largeur et les carrées ; une image en hauteur est toujours montrée entière, sur le fond neutre de la tuile (décision de Lucas). « Image entière » ne recadre rien. Même règle dans Ressources. Le mur de l'Accueil donne à chaque tuile le format de son image et ne recadre rien. Les couvertures de projet, les portraits et les miniatures restent recadrés : ce sont des repères, pas l'image.
- Liste : une création par bloc, image et détails côte à côte, rail de miniatures à droite. Barre de création ouverte au-dessus de 1240 px ; à 1240 px et moins, elle est sur une ligne comme en grille, pour ne pas cacher la création relue.
- Lancer une création efface la recherche et les filtres, pour qu'elle soit visible.

**Vue agrandie** : image (sa vignette en attendant l'original), puis détails, favori, téléchargement, menu. Actions : Varier (dé, nouvelle graine), Refaire avec la même graine (flèches en rond), Modifier (garde la graine), Réutiliser (graine au hasard). Ces mots et ces icônes sont les mêmes partout. Flèches gauche et droite pour changer d'image, y compris au-delà de la page chargée.

**Ressources** : onglets Créations, Imports, Personnages, Favoris ; recherche, filtres, import, sélection de plusieurs images (déplacer, télécharger, supprimer).

**Nettoyage automatique** (AF-31, désactivé à la livraison), dans les Réglages : état, durée (7, 30, 90 jours, jamais), place utilisée et libérée, liste, journal.
- Activer ou raccourcir passe toujours par la liste : nombre, taille, projet et date de chaque élément, puis ce qui est gardé et pourquoi. Le bouton de confirmation est rouge plein ; si la liste a changé, la nouvelle s'affiche avec un avertissement et rien n'est activé. Allonger et désactiver sont immédiats.
- Sur une tuile, en haut à gauche : date (calendrier), « dans 3 j » pendant les 7 derniers jours (triangle), « Gardée » (épingle). Toujours un signe différent, jamais la couleur seule. Sous 140 px, le signe reste seul et le texte est lu par le lecteur d'écran. Sur une création en échec, l'étiquette disparaît sous 250 px : la date est dans la liste.
- Étoile (favori) et épingle (garder) sont deux gestes : le premier range et protège, le second protège seulement.
- L'avertissement et l'arrêt par prudence utilisent la même bande en tête de page que le certificat, dans le flux. Fermés, ils reviennent au prochain chargement.
- Quand les dates changent, la liste relit seulement « Garder » et la date : ni sa longueur ni le défilement ne bougent.

**Téléchargement** : le serveur prépare le fichier et dit s'il refuse ; le navigateur l'enregistre ensuite. Après 0,6 s d'attente, un message dit que le téléchargement se prépare. Rien ne reste dans la page.

**Temps annoncé** sur Générer : nombre d'images × temps par image, plus le chargement du modèle seulement s'il n'est pas chargé. Il suit l'état de la carte en direct.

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
| Largeurs des panneaux | `--pop-sm`, `--pop-md`, `--pop-lg` (choisies par `width` de `Popover`), `--dialog`, `--dialog-wide`, `--toast`, `--login`, `--drawer` ; `--account` 1040 px, largeur de la page Compte, pour que les lignes restent lisibles |
| Hauteurs qui défilent | `--box-sm`, `--box-md`, `--pop-max` |
| Mise en page | `--sidebar`, `--nav-mobile`, `--panel`, `--details`, `--rail`, `--bar`, `--bar-compact`, `--band`, `--top` (hauteur réelle de la bande haute), `--shelf`, `--shelf-tool`, `--resume-min`, `--resume-max`, `--card-min`, `--character-min` ; `--dock` et `--dock-open`, place laissée sous la page pour la barre de création |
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
| `Dialog`, `Confirm`, `NameDialog` | `ui.tsx` | ouvert, demande en cours ; focus sur Annuler avant une suppression |
| `Empty`, `Failure` | `ui.tsx` | vide, erreur avec « Réessayer » |
| `Loading` | `ui.tsx` | tuiles vides à la place des images ; visibles seulement après 170 ms d'attente |
| `Picture` | `ui.tsx` | invisible, puis en fondu une fois chargée |
| `Messages` | `ui.tsx` | information 3,5 s, erreur 9 s, « Connexion perdue » tant qu'elle dure ; trois au plus |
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
| `Login` | `Login.tsx` | page ou par-dessus l'app ; vide, en cours, refusé, trop d'essais, serveur injoignable |
| `CharacterDialog` | `CharacterDialog.tsx` | nouveau, modification, avec ou sans portrait |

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
