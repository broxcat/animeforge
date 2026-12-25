# Design de l'interface

Propriétaire : designer. Ce document décrit l'interface qui existe (AF-27, lot A). Les lots B et C le complètent avant de coder.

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

**Barre latérale** (tous les écrans sauf Connexion) : logo, Accueil, Générer, Canvas, Ressources ; en bas, notifications (une par demande terminée, avec pastille), état de la carte graphique (Libre, Calcul, Occupée, Absente), réglages et déconnexion.

**Connexion** : un seul champ. L'erreur s'affiche sous le champ et le vide. Le bouton est désactivé tant que le champ est vide ou que la demande part.

**Accueil** : titre, barre de création, étagère (reprise du dernier projet, puis outils), et « Mes créations » en mur d'images avec les onglets Récentes, Favoris et Projets, et une recherche. Créer mène à Générer.

**Générer** : bande haute (projet, vue Grille ou Liste, recherche, filtres, import, affichage, Timeline « À venir »), panneau des projets, créations du projet, barre de création en bas.
- Grille : barre de création sur une ligne, agrandie au clic, refermée au clic dehors ou par Échap.
- Liste : une création par bloc, image et détails côte à côte, rail de miniatures à droite, barre de création ouverte.
- Lancer une création efface la recherche et les filtres, pour qu'elle soit visible.

**Vue agrandie** : image, puis détails, favori, téléchargement, menu. Actions : Varier, Refaire avec la même graine, Modifier (garde la graine), Réutiliser (graine au hasard). Flèches gauche et droite pour changer d'image, y compris au-delà de la page chargée.

**Ressources** : onglets Créations, Imports, Personnages, Favoris ; recherche, filtres, import, sélection de plusieurs images (déplacer, télécharger, supprimer).

## Variables

Toutes dans `web/src/styles/variables.css`, seule source. Une valeur absente s'y ajoute d'abord, avec sa raison ici.

| Rôle | Variables |
|---|---|
| Fonds, du plus sombre au plus clair | `--bg`, `--panel-1`, `--panel-2`, `--panel-3`, `--raised` |
| Verre et voile | `--glass`, `--glass-dark`, `--shade` |
| Traits | `--line`, `--line-strong`, `--focus-line` |
| Survol et appui | `--hover`, `--pressed` |
| Texte | `--text`, `--text-2` (9,4:1 sur le fond), `--text-3` (5,4:1 au moins sur les panneaux) |
| Accent | `--accent`, `--accent-hover`, `--on-accent`, `--accent-glow` |
| États | `--warn`, `--bad`, `--bad-solid`, `--good` |
| Halo de l'Accueil et de la Connexion | `--halo-1` à `--halo-4` |
| Texte, tailles | `--t-xs` 11, `--t-sm` 12, `--t-md` 13 (défaut), `--t-lg` 14, `--t-xl` 17, `--t-hero` 30 à 42 px |
| Rayons | `--r-sm` 8, `--r-md` 10, `--r-lg` 12, `--r-xl` 16 px, `--r-full` |
| Dimensions | `--sidebar`, `--nav-mobile`, `--panel`, `--details`, `--rail`, `--bar`, `--bar-compact`, `--band`, `--control` |
| Espaces | `--gap` 10, `--wall-gap` 4, `--gutter` 24 px (12 px sur téléphone) |
| Mouvement | `--speed` 170 ms, `--ease` |
| Ombre | `--shadow` |

## Échelle d'espacement

Pour tout nouveau style : **4, 6, 8, 10, 12, 14, 18, 24 px** dans un composant, **32, 48, 64 px** entre les sections. Ce sont les valeurs les plus utilisées aujourd'hui, complétées pour les grands espaces. Seuls 4, 10 et 24 px ont une variable.

## Composants

| Composant | Fichier | États |
|---|---|---|
| Bouton `.button` | `app.css` | normal, survol, désactivé, `primary`, `on`, `danger`, `danger-solid`, `small` |
| Bouton icône `.icon-button` | `app.css` | normal, survol, ouvert, désactivé, `glass` (sur image), `framed`, `on` ; toujours un `aria-label` |
| `Segmented` | `ui.tsx` | choix actif par `aria-pressed` |
| `Popover`, `Menu` | `ui.tsx` | ouvert, élément coché, « À venir », dangereux ; Échap ferme et rend le focus ; flèches dans le menu |
| `Dialog`, `Confirm`, `NameDialog` | `ui.tsx` | ouvert, demande en cours ; focus sur Annuler avant une suppression |
| `Empty`, `Loading`, `Failure` | `ui.tsx` | vide, chargement, erreur avec « Réessayer » |
| `Messages` | `ui.tsx` | information 3,5 s, erreur 9 s, « Connexion perdue » tant qu'elle dure ; trois au plus |
| `More` | `ui.tsx` | charge la suite 800 px avant le bas |
| `CreationBar` | `CreationBar.tsx` | ouverte, compacte, envoi en cours, connexion perdue, texte en français signalé |
| `PromptInput` | `PromptInput.tsx` | vide, personnage cité, personnage supprimé (barré), liste ouverte après @ |
| `Tile` | `media.tsx` | terminée, survol, favorite, sélectionnée, en attente, en cours, en échec |
| `Pending` | `media.tsx` | en attente, en cours (étape, pas, temps écoulé), annulation, en échec avec la cause |
| `Details`, `Viewer` | `media.tsx` | création ou import ; première et dernière image |
| `CharacterDialog` | `CharacterDialog.tsx` | nouveau, modification, avec ou sans portrait |

## États obligatoires d'un écran

Vide, chargement, en cours, terminé, erreur, connexion perdue, recherche sans résultat, très longue liste, texte très long.

## Accessibilité et mouvement

- Tout se fait au clavier. Focus visible : contour blanc de 2 px.
- Contraste de 4,5:1 au moins pour le texte.
- Animations d'interface de 150 à 200 ms (`--speed`), coupées par `prefers-reduced-motion`.
- Un texte trop long est coupé par « … » ou défile dans sa zone. Il n'élargit jamais la page.
- Sans survol (tactile), les actions des tuiles restent visibles.

## Écarts connus

Relevés dans `app.css` le 25/12/2026, à corriger par designer quand il touche ces zones :
- tailles de texte en dur : 10, 20, 22 et 24 px ;
- rayons en dur : 3, 4, 6 et 7 px ;
- couleurs en dur : dégradés noirs sur les images, fond orangé d'une création en cours, ombre de l'étoile ;
- espaces hors échelle : surtout 1, 2, 3, 5, 7, 9, 11, 13, 16 et 20 px ;
- durées de 300 et 400 ms : zoom des vignettes, barre de progression, jauge de la carte.
