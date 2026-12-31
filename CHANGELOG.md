# Historique

Une entrée par carte Trello, la plus récente en haut. Le détail est dans les commits (`git log --grep AF-09`), les chiffres dans [docs/mesures.md](docs/mesures.md).

## AF-47 · Équipe recentrée sur la voix et la vidéo (31/12/2026)

- Aucun changement dans l'application : seulement l'équipe d'agents et sa documentation.
- Le rôle « moteurs » est remplacé par **voix** et **video**. Le chef choisit 2 ou 3 rôles par carte, 4 au plus, et attribue seul la carte graphique.
- Un seul propriétaire par fichier, tenu à jour dans `CLAUDE.md`. qualite juge aussi le résultat produit, pas seulement les tests.
- Nouveaux documents : [voix](docs/moteurs/voix.md) et [images et vidéos](docs/moteurs/video.md), avec les mesures, les réglages retenus, les échecs et ce qui n'est pas mesuré.

## AF-43 · Page Voix, lot 1 (31/12/2026)

- Page **Voix**, pour l'administrateur seulement et sans crédit : créer la voix d'un personnage (VO japonais ou VF), déposer des clips, suivre les calculs, répondre aux questions, écouter les doutes, lire les statistiques.
- **Dépôt** de .mp4, .mkv et .mov en morceaux, 8 Go et 45 min au plus : il reprend après une coupure ou un rechargement. Un fichier refusé n'arrête pas les autres. La vidéo est effacée dès que son audio est extrait ; aucune image n'en est tirée.
- **Disque** : 10 Go restent toujours libres, vérifiés avant le dépôt, à chaque morceau et avant chaque étape.
- **« C'est lui »** au début, puis le personnage est reconnu seul dès 5 passages de référence. Le nombre de personnes est demandé, jamais deviné.
- **Annuler** une voix depuis la page ou la file arrête vraiment le calcul.
- Une voix appartient à un compte ; celle d'un autre répond comme si elle n'existait pas. Usage privé : ni partage, ni téléchargement.
- `scripts/calibrate-voice.py` compare les réglages de découpage sur un extrait, sans changer la configuration.
- Éprouvé par la page avec le vrai moteur, sur des extraits fabriqués ; 17 fautes introduites exprès, toutes trouvées.
- Limites : aucun vrai anime essayé, seuils à régler. Les émotions sont indiquées à la main. Page rechargée pendant l'écriture des réponses : l'en-tête ne dit pas ce qui se calcule.

## AF-39 · Écrans d'administration et de compte (31/12/2026)

- Page **Administration**, pour l'administrateur seulement : comptes avec rôle et solde, crédits, prix, certificat, file et **activité**. Un utilisateur n'en voit ni lien ni menu, et toute route d'administration lui répond 403.
- Page **Compte**, pour chacun : crédits restants en direct, mot de passe, sessions. Plus rien sur les autres comptes.
- **Rendre illimité** demande maintenant le mot de passe de l'administrateur, vérifié par le serveur, comme supprimer un compte.
- La file de l'administrateur dit **à qui** est chaque demande, jamais son titre. L'activité dit qui, quoi, combien et quand, sans titre ni texte.
- Éprouvé par 977 essais de bout en bout et 22 fautes introduites exprès, toutes trouvées.
- Limites : « inviter », c'est remettre soi-même le mot de passe provisoire. Les connexions ne sont pas dans l'activité, et seules les 1000 dernières actions sur les comptes y restent. Serveur et interface s'installent ensemble.

## AF-38 · Crédits par compte et file partagée (31/12/2026)

- Les **utilisateurs créent** enfin des images et des films, avec des crédits. Le coût est écrit sur le bouton avant de lancer, et pris à l'envoi. Sans assez de crédits, la demande est refusée avant d'occuper la carte, et la saisie reste.
- Un **nouveau compte** reçoit 100 crédits, nombre réglable. Un compte créé avant reste fermé tant que l'administrateur n'a pas réglé ses crédits.
- L'**administrateur** recharge, fixe ou rend illimité, et règle les prix. Lui ne paie rien. Un prix qui monte entre l'affichage et le clic redemande l'accord.
- **Remboursements** : annulé avant le calcul, rendu ; en plein calcul, non. « Réessayer » est gratuit, et un échec supprimé est rendu. Film court passé à normal puis abandonné : la différence est rendue si rien du film normal n'est calculé.
- **File commune**, un rendu à la fois. Chacun voit ses demandes et son rang, rien des autres. Compte désactivé : ses images en attente sont remboursées, ses films annulés.
- Éprouvé par des courses sur deux processus, des coupures à chaque étape et 25 fautes introduites exprès : jamais de solde négatif ni de double débit.
- Limites : moteurs simulés seulement, pas encore la vraie carte. L'agrandissement a un prix, mais n'existe pas encore. Les numéros de prises, communs à tous, laissent deviner l'activité des autres comptes. À 360 px, de petits débordements dans Ressources.

## AF-42 · Moteur voix isolé (30/12/2026)

- ML-Anime-Voice vit dans `moteur-voix/`, avec ses propres environnements Python. Il tourne sous ROCm ; le chemin CUDA n'a pas changé.
- **Séparation** (BS-RoFormer) puis **découpage** : parole détectée, empreinte de voix, regroupement par personne, contrôle qualité. Commande : `animeforge voice`.
- Sans le nombre de personnes, ou sans extraits de référence, l'étape pose une question au lieu de deviner.
- Les voix passent par la file commune : jamais pendant un rendu, reprise après une coupure. Après une coupure thermique, rien n'est relancé.
- L'entraînement n'accepte que des segments validés, reconnus à leur contenu. Les répliques de `test/` en sont exclues, reprise comprise.
- Limites : éprouvé sur un extrait fabriqué et facile, aucun son écouté. Selon les scènes, 10 à 49 % de la parole est écartée : seuils à régler. Une voix en file ne s'annule qu'au terminal.

## AF-37 · Chaque utilisateur ne voit que ses créations (29/12/2026)

- Chaque projet et chaque personnage appartient à un compte ; images, films et prises suivent leur projet. La création d'un autre répond comme si elle n'existait pas.
- Un utilisateur ouvre maintenant **Ressources** : ses projets, ses images importées (1 Go au plus), ses personnages. Générer et Films sont annoncés « Bientôt » : aucun calcul avant les crédits (AF-38).
- L'administrateur ne voit que les siennes. Pour regarder l'espace d'un autre : son mot de passe, 15 minutes, lecture seule, et une trace.
- Événements en direct, file, ZIP et suppression automatique séparés par compte. Les images privées ne restent plus dans le cache du navigateur.
- Tout ce qui existait revient à l'administrateur. Les deux bases sont copiées avant la migration.
- Supprimer un compte garde ses créations. `animeforge account adopt` rattache à l'administrateur celles d'un compte disparu.
- Retour à une version plus ancienne : l'administrateur y voit les créations de tous ([dépannage](docs/depannage.md)).

## AF-36 · Comptes multiples (28/12/2026)

- Un **administrateur** et des **utilisateurs**. L'administrateur les crée, désactive et supprime depuis la page Compte. Personne ne s'inscrit seul.
- Mot de passe provisoire tiré par le serveur, montré une fois, valable 7 jours, à changer à la première connexion.
- Pour l'instant, un utilisateur n'ouvre que sa page Compte : il ne voit aucune création (la suite avec AF-37).
- L'ancien compte devient l'administrateur, avec son mot de passe et ses sessions.
- Faille corrigée : se connecter à son propre compte remettait à zéro les essais faits contre un autre.
- Retour à une version plus ancienne : il faut d'abord remettre l'ancienne base des comptes ([dépannage](docs/depannage.md)).

## AF-32 · Images en 1080p (28/12/2026)

- Page Image : 480p, 720p (par défaut) ou **1080p**, pour les 8 formats. La vraie taille et le temps estimé sont affichés avant de lancer.
- Calcul direct par Anima au multiple de 16 supérieur, puis recadrage : rien n'est étiré. Environ 9 s par image en 16:9, contre 3,6 s en 720p.
- Choisi par Lucas après un essai noté à l'aveugle contre le 720p et l'agrandissement par SeedVR2.
- La place sur la carte est contrôlée avant chaque image, selon sa taille. En 21:9, le 1080p occupe presque toute la carte.
- Conseil dans la barre : « solo » peut retirer les passants non demandés, sans garantie.
- Images clés des films inchangées, en 1248x720. Vidéos en 1080p, 2K et 4K : pas encore.

## AF-10 · D'une idée à une scène muette (26/12/2026)

- Nouvel écran **Films** : idée, storyboard, images clés, vidéos, film. Le film s'arrête après le storyboard, puis pour choisir une image sur trois par plan. « Sans arrêt » pour la nuit.
- Corriger, réécrire ou supprimer un plan ; refaire une image ou une vidéo. Les prises écartées sont annoncées avant, jamais effacées.
- Une seule file pour les films, les images et le terminal : ordre, pause, annulation, temps restant estimé.
- Une panne générale arrête la file sans rien mettre en échec. Si un autre programme occupe la carte, la file attend et repart seule.
- Reprise prouvée sur un vrai rendu coupé pendant une image, pendant une vidéo et entre deux étapes : rien de fini n'est refait.
- Film en 832x480, 16 images/s, sans son. `resume` respecte les arrêts, sauf avec `--auto`.
- Limites : pas de contrôle automatique des images, personnages et objets qui changent d'un plan à l'autre.

## AF-31 · Suppression automatique des anciennes créations (26/12/2026)

- Après 7, 30 ou 90 jours, ou jamais. **Livrée désactivée** : rien ne part avant que la liste ait été vue et confirmée.
- Favoris, « À garder », portraits, projets montés et images importées ne partent jamais.
- Avertissement 7 jours avant, « Garder » en un clic, date visible sur chaque création, journal des suppressions.
- `animeforge cleanup preview` montre la liste dans le terminal, sans rien changer.

## AF-30 · Une seule copie et une vraie documentation (26/12/2026)

- `~/animeforge` est la seule version du projet. Les trois copies de travail et le script de retour à l'ancienne interface sont supprimés.
- Nouveaux documents : installation, utilisation, moteurs et licences, sécurité, sauvegarde, dépannage, et cet historique.
- `docs/https.md` est remplacé par `docs/securite.md`.

## AF-09 · Une idée devient un storyboard (26/12/2026)

- `animeforge write "idée"` fait écrire les plans par Qwen4, puis rend la mémoire de la carte. `read` relit un storyboard, `shorten` et `split` corrigent un plan trop long.
- Les fiches des personnages, décors et objets sont insérées mot pour mot par le code.
- Trois séries de 10 idées : 10 storyboards valides à chaque fois, en 49 à 100 s par idée.
- `scripts/make-keyframes.py` dessine les images clés d'un storyboard et les réunit sur une planche.
- Protection thermique de tous les calculs : pause à 106 °C, coupure à 109 °C, reprise après 30 s de suite sous 70 °C.
- Interface : images en hauteur affichées entières, temps annoncé avec le chargement du modèle, ZIP et contour de focus corrigés.
- Limites : français parfois maladroit, raccords parfois faux, personnages qui changent d'une image à l'autre. Suite dans AF-34.

## AF-29 · Compte et HTTPS (26/12/2026)

- Connexion par identifiant et mot de passe, essais limités, sessions de 30 jours ou 12 heures, page Compte.
- HTTPS sur le port 8443 avec une autorité locale. Le port 8080 ne fait que rediriger.

## AF-08 · Banc de 20 plans (26/12/2026)

- 20 vidéos sur 20 réussies, 290 s en médiane, 19,5 Go de mémoire vidéo, reprise prouvée après une coupure.
- Estimation pour une scène de 30 s : 39 min avec une prise par plan, 117 min avec trois.

## AF-07 · Vidéo depuis une image (25 et 26/12/2026)

- AniSora V3.2 par l'API de ComfyUI, en 832x480.
- Réglages comparés sur 17 essais. Le 1280x720 est écarté : 34 minutes par vidéo.

## AF-27 · Interface web (25 et 26/12/2026, en cours)

- Lot A : connexion, Accueil, Générer en image, projets, Ressources, personnages. Une file garde les demandes après un arrêt.
- Restent à faire : vidéo et Timeline (lot B), Canvas et Agent (lot C).

## AF-06 · Images clés (25/12/2026)

- Anima par l'API de ComfyUI, en 1248x720. Chaque nœud et chaque fichier de modèle est vérifié avant le chargement.

## AF-05 · Modèles (25/12/2026)

- 38 fichiers, 102 Go, versions figées et empreintes SHA-256 vérifiées. Le téléchargement reprend où il s'était arrêté.

## AF-04 · llama.cpp (25/12/2026)

- `llama-server` compilé avec Vulkan, lancé à la demande puis arrêté. La mémoire libre de la carte est contrôlée avant chaque chargement.

## AF-03 · ComfyUI et PyTorch ROCm (25/12/2026)

- Installation par un script qu'on peut relancer, versions figées, service systemd.

## AF-02 · Cadre du projet (25/12/2026)

- Chaîne complète avec des moteurs simulés : voix, images, vidéos, contrôle, montage. Reprise après une coupure, plan refait seul.

## AF-01 · Container (25/12/2026)

- Container Ubuntu 24.04 non privilégié, avec accès à la carte graphique.
