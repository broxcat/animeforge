# Dépannage

Les messages sont recopiés du code. `…` remplace une valeur qui change. Les solutions n'ont pas toutes été essayées.

Commandes utiles, dans le container :

```
systemctl status animeforge-web
journalctl -u animeforge-web -n 50
systemctl status comfyui
journalctl -u comfyui -n 50
```

`animeforge` n'est pas dans le PATH : écris `/home/forge/animeforge/.venv/bin/animeforge`.

## Dans l'interface : connexion et accès

| Message | Cause | Solution |
|---|---|---|
| « Le serveur ne répond pas. Vérifie que le container est allumé, puis réessaie. » | container éteint, réseau coupé ou service arrêté | allumer le container, puis `systemctl status animeforge-web` |
| « Connexion perdue. » | la page ne reçoit plus les nouvelles du serveur | même chose ; sinon recharger la page |
| « Identifiant ou mot de passe incorrect. » | saisie fausse, compte désactivé ou mot de passe provisoire expiré | réessayer ; administrateur : `account reset` ; utilisateur : l'administrateur réactive le compte ou redonne un mot de passe |
| « Choisis d'abord un nouveau mot de passe : celui-ci est provisoire. » | première connexion, ou mot de passe redonné | le changer dans la page Compte |
| « Cette page est réservée à l'administrateur. » | compte utilisateur | se connecter avec le compte administrateur |
| « La création arrive bientôt pour ton compte. » | un utilisateur demande un calcul | rien à faire : pas encore ouvert aux utilisateurs |
| « Ton compte n'est pas reconnu. Déconnecte-toi puis reconnecte-toi… » | la session n'a pas d'identifiant de compte (base des comptes abîmée) | se reconnecter ; si cela recommence, l'administrateur vérifie le compte |
| « Ton espace est plein (1 Go au plus). Supprime des images, puis réessaie. » | quota d'un utilisateur atteint | supprimer des images |
| « Trop d'images à la fois. Réessaie dans un instant. » | plusieurs imports lourds en même temps | réessayer |
| « Ouvre d'abord cet espace. » | ouverture finie (15 min), ou service redémarré | rouvrir depuis la page Compte |
| « Choisis un mot de passe différent du provisoire. » | le même a été retapé | en choisir un autre |
| « Ton mot de passe est incorrect. » | action sur un compte : mot de passe de l'administrateur faux | le retaper |
| « Cet identifiant est déjà pris. … » | un compte porte ce nom | en choisir un autre |
| « Pour confirmer, retape l'identifiant du compte à supprimer. » | confirmation différente | retaper l'identifiant exact |
| « Ce compte n'existe plus. » | supprimé entre-temps | recharger la page |
| « Trop d'essais. Attends …, puis réessaie. » | essais répétés, les tiens ou ceux d'un autre | attendre ; voir [sécurité](securite.md), « Essais répétés et attaque » |
| « Le navigateur a refusé le cookie de connexion. Autorise les cookies pour cette adresse. » | cookies bloqués | les autoriser pour cette adresse |
| « Connexion nécessaire. » | session finie, fermée, ou mot de passe changé | se reconnecter |
| « Ta dernière action n'a pas été faite : la session était finie. Recommence. » | session finie | recommencer |
| « Tu es encore connecté. … » | la déconnexion n'a pas abouti ; la suite dit pourquoi | réessayer |
| « Accès réservé au réseau local. » | adresse hors des réseaux privés | se connecter depuis le réseau local |
| « Adresse inconnue. Ouvre l'interface par l'adresse IP du container. » | autre nom que `192.168.0.128` ou `animeforge.local` | ouvrir `https://192.168.0.128:8443` |
| « Requête sans origine. » ou « Requête venue d'un autre site. » | requête qui ne vient pas de l'interface | ouvrir l'interface directement, sans proxy |
| « Connexion en HTTPS obligatoire. » | accès sans HTTPS | utiliser `https://`, port 8443 |
| avertissement de certificat du navigateur (le texte dépend du navigateur) | autorité pas installée sur l'appareil | [sécurité](securite.md), « Installer l'autorité » |
| « Le certificat n'a pas pu être renouvelé. L'ancien reste servi jusqu'au … » | le renouvellement échoue | `journalctl -u animeforge-web`, puis `cert renew` et redémarrer le service |
| « Le certificat a expiré le … et n'a pas pu être renouvelé. » | idem, date passée | idem |
| « Le certificat n'a pas pu être fait. » ou « … n'a pas pu être vérifié. » | fichiers de `tls/` illisibles ou abîmés | `journalctl`, puis `cert show` et `cert create` |

## Dans l'interface : créations

Une panne générale (carte perdue, ComfyUI arrêté, disque plein, surchauffe) arrête la file sans rien mettre en échec : les demandes restent en attente jusqu'à « Relancer la file ».

| Message | Cause | Solution |
|---|---|---|
| « La carte graphique est occupée par un autre programme (… libres). La file attend et réessaie. » | pas assez de mémoire libre sur la carte | arrêter l'autre programme (container Ollama, par exemple) ; la file repart seule, sans rien à relancer |
| « Cette image demande … de mémoire graphique, mais un autre programme en prend : … sont libres. La file attend et réessaie ; pour la débloquer, annule cette image et recrée-la en 720p. » | image en 1080p, pas assez de mémoire libre, mais assez pour une 720p | arrêter l'autre programme (la file repart seule), ou annuler l'image et la recréer en 720p |
| « Cette image demande … de mémoire graphique, mais un autre programme en prend : … sont libres. La file attend et réessaie. » | image en 1080p, et pas assez de place même pour une 720p (ou place libre illisible) | arrêter l'autre programme ; la file repart seule |
| « Un autre rendu AnimeForge utilise la carte graphique. La file attend et réessaie. » | `demo` ou un script de mesure tient la carte | attendre : la file repart seule |
| « La carte graphique manque de place (…). Redémarre le service… » | un modèle d'AnimeForge ne rend pas la carte, ou n'y tient pas | `sudo systemctl restart animeforge-web`, puis « Relancer la file » |
| « Le modèle ne se charge pas… » ou « Qwen4 ne démarre pas… » | modèle ou moteur en panne | `journalctl -u animeforge-web`, corriger, puis « Relancer la file » |
| « Le moteur d'images est arrêté. Lance « sudo systemctl restart comfyui » dans le container, puis clique sur « Relancer la file ». » | ComfyUI ne répond pas | la commande du message |
| « La carte graphique ne répond plus. Redémarre le container, puis clique sur « Relancer la file ». » ou « La carte ne répond pas. Redémarre le container. » | le pilote ne répond pas | redémarrer le container ; si cela revient, redémarrer l'hôte (non essayé) |
| « La carte graphique a manqué de mémoire. Choisis 720p ou 480p, ou réessaie. » (ou « Choisis 480p… » depuis la 720p, ou « Ferme les autres programmes… » en 480p et pour un film) | image trop grande pour la place libre | une résolution plus basse, ou libérer la carte |
| « L'image n'a pas pu être créée… », « La vidéo n'a pas pu être créée… », « Le film n'a pas pu être monté… », « Qwen4 n'a pas écrit un storyboard valable… » | deux essais (trois pour le storyboard) ont échoué | lire le journal, puis relancer le plan ou le film |
| « L'état de cette création n'a pas pu être enregistré. Vérifie l'espace disque, puis réessaie. » | écriture de la base impossible | `df -h /srv/projects`, puis « Réessayer » |
| « La base des projets est illisible. Vérifie l'espace disque, puis clique sur « Relancer la file ». » | base occupée ou abîmée | vérifier le disque ; base abîmée : [restaurer](sauvegarde.md) |
| « Le disque des projets est plein. Supprime des créations, puis réessaie. » | `/srv/projects` plein | supprimer des créations |
| « Le disque du container est plein. Libère de la place, puis réessaie. » | disque système plein (compte, sessions) | `df -h /`, libérer de la place |
| « Erreur du serveur. Réessaie ; si elle revient, lance « journalctl -u animeforge-web » dans le container. » | panne imprévue | lire le journal |
| « Demande refusée. Vérifie les champs, puis réessaie. » | champ hors des limites | corriger ([API](api.md)) |

## Dans l'interface : films

| Message | Cause | Solution |
|---|---|---|
| « Cette correction écarte des prises. Confirme pour continuer. » | des images ou des vidéos ne correspondraient plus au texte | confirmer, ou annuler la correction |
| « Le storyboard a changé ailleurs. Recharge la page. » | corrigé depuis un autre appareil ou le terminal | recharger |
| « Le film n'en est plus à cette étape. Recharge la page. » | déjà validé (« Valider et lancer les images » ou « … les vidéos ») | recharger |
| « Choisis une image pour : … » | un plan n'a pas d'image retenue | choisir, puis « Valider et lancer les vidéos » |
| « Le plan … est en cours de calcul… » ou « Un calcul de ce film est en cours… » | correction pendant le calcul | attendre, ou mettre le film en pause |
| « Plan …, image : … » (ou vidéo, storyboard) | ce calcul a échoué | relancer le plan, ou « Réessayer » (film bloqué) ; « Reprendre » pour un film annulé ou en pause |
| « Le plan … n'a pas d'image choisie ou pas de vidéo… » | plan incomplet : aucun film n'est monté | refaire ses prises, ou supprimer le plan |
| « La file a changé entre-temps. Recharge la page. » | ordre modifié ailleurs | recharger |
| « Un calcul de ce film est en cours. Annule le film, puis réessaie. » | suppression pendant le calcul | annuler, puis supprimer |

## Dans l'interface : fichiers et projets

| Message | Cause | Solution |
|---|---|---|
| « Ce fichier n'est pas une image PNG, JPEG ou WebP lisible. Choisis un autre fichier. » | format non admis ou fichier abîmé | convertir en PNG, JPEG ou WebP |
| « Image trop grande : 50 mégapixels au plus. » | trop de pixels | réduire l'image |
| « Fichier trop lourd : 20 Mo au plus. » ou « … est trop lourd » | fichier trop lourd | réduire le fichier |
| « Décris l'image avant de lancer la création. » | texte vide | écrire un texte |
| « Le personnage … n'existe plus. Retire-le du texte. » | fiche supprimée | retirer la mention |
| « Ce modèle ou ce format n'est pas disponible. » | modèle « À venir » ou format inconnu | choisir un autre |
| « Cette création n'existe plus. », « Ce projet n'existe plus. », « Ce personnage n'existe plus. » | supprimé entre-temps, souvent sur un autre appareil | recharger la page |
| « Une création est en cours. Annule-la avant de la supprimer. » | suppression pendant le calcul | annuler, puis supprimer |
| « Cette création est déjà terminée. » ou « Cette création n'est pas en échec. » | l'état a changé entre-temps | recharger la page |
| « Le projet par défaut ne peut pas être supprimé. » | c'est voulu | |
| « Un rendu est en cours dans le terminal. Attends sa fin, puis réessaie. » | suppression d'un projet rendu | attendre |
| « Une création vient d'être ajoutée à ce projet. Réessaie. » | ajout pendant la suppression | réessayer |
| « Aucune image à télécharger. » ou « Cette image n'est pas disponible. » | création pas terminée, ou fichier absent | attendre, ou refaire |
| « Ce téléchargement n'est plus disponible. Relance-le. » | ZIP déjà envoyé ou périmé | relancer le téléchargement |
| « Interface non compilée : lance scripts/install-web.sh » | pages absentes | la commande du message |

## Suppression automatique

Règles : [API](api.md), « Suppression automatique ». Elle est livrée désactivée.

| Message | Cause | Solution |
|---|---|---|
| « L'heure du serveur a changé brusquement : la suppression automatique est suspendue. … » | heure avancée ou reculée pendant que le service tournait | vérifier la date (`date`), puis relire l'aperçu et confirmer |
| « Le service est resté arrêté longtemps, ou l'heure a reculé : … » | plus de 48 heures d'arrêt, ou recul de l'heure | idem |
| « La suppression automatique s'est arrêtée sur une erreur : rien de plus n'est supprimé. … » | base occupée ou abîmée, disque, erreur imprévue | `journalctl -u animeforge-web` ; elle réessaie chaque minute |
| « La liste a changé depuis l'aperçu. Relis-la, puis confirme à nouveau. » | une création, un favori ou un fichier a changé | relire la liste, confirmer |
| « Une durée plus courte demande une confirmation : … » | durée raccourcie sans aperçu | passer par l'aperçu |
| « fichier refusé : … » (liste des gardés et journal) | lien, fichier introuvable, nom inattendu ou dossier réservé | l'élément est gardé ; regarder le fichier nommé |
| « La base des projets ne se lit pas (…). Rien n'est supprimé. » | `animeforge cleanup preview` sur une base illisible | vérifier le disque ; [restaurer](sauvegarde.md) |

Rien n'est supprimé tant qu'une image attend ou se calcule, que l'interface garde le modèle chargé, ou qu'un rendu tourne au terminal. Pendant une suppression, très courte, un rendu lancé au terminal peut répondre « Un rendu est déjà en cours » : relance-le.

## Compte, certificat et service (terminal)

| Message | Cause | Solution |
|---|---|---|
| « Aucun compte. … » ou « Aucun compte : le service ne démarre pas. … » | pas encore d'administrateur | `account create` |
| « Un compte administrateur existe déjà… » | un seul permis | `account reset` ou `account rename` ; les utilisateurs se créent dans l'interface |
| « La base des comptes (…) contient … comptes … Rien n'est changé… » | ancienne base dans un état imprévu | restaurer une [sauvegarde](sauvegarde.md) |
| « La base contient des créations, mais il n'y a aucun compte administrateur à qui les donner. Rien n'est changé. … » | base d'avant AF-37 sans `access.db` (ou mauvais `ANIMEFORGE_CONFIG_DIR`) | restaurer `access.db`, ou `account create`, puis recommencer |
| « La base n'a pas pu être préparée pour séparer les créations par compte (…). Rien n'est changé. … » (le service ne démarre pas, code 78) | disque plein, droits, base occupée ou abîmée, copie impossible dans `~/sauvegardes` | corriger ce que dit la parenthèse, puis `sudo systemctl restart animeforge-web` |
| « Ce compte existe encore : ses créations restent à lui. » ou « Aucune création n'est à ce compte. » | `account adopt` avec un mauvais `UID` | `account adopt` sans `UID` donne la liste |
| « La base des comptes (…) vient d'une version plus récente… » | ancien code sur une base plus neuve | remettre la version récente, ou voir « Revenir avant les comptes multiples » |
| « Les deux saisies sont différentes. » | faute de frappe | recommencer |
| « Mot de passe trop court… », « … trop long… », « … contient ton identifiant… », « … parmi les plus courants… » | mot de passe refusé | en choisir un autre |
| « Identifiant refusé : … » | caractères non admis | 3 à 32 lettres sans accent, chiffres, `.`, `-`, `_` |
| « Mot de passe actuel incorrect. … » | ancien mot de passe faux | `account reset` si oublié |
| « Lance cette commande dans un terminal : la saisie ne peut pas être masquée ici. » | pas de vrai terminal | ouvrir un terminal (avec SSH : `ssh -t`) |
| « Annulé. Rien n'a changé. » | Ctrl+C ou fin de saisie | relancer |
| « La base des comptes est abîmée (…). Mets-la de côté… » | `access.db` cassée | restaurer la [sauvegarde](sauvegarde.md), ou suivre le message puis redémarrer le service |
| « La base des comptes est illisible (…) … » | droits du fichier | `sudo chown forge:forge` sur le fichier nommé |
| « La base des comptes ne répond pas (…) … » | occupée ou disque plein | libérer de la place, réessayer |
| « Aucun certificat… » | pas encore de certificat | `cert create` |
| « Aucun certificat utilisable : le service ne démarre pas. … » | certificat abîmé | `cert create` |
| « La clé de l'autorité manque (…). … » | `ca.key` disparue | la [restaurer](sauvegarde.md), sinon nouvelle autorité |
| « Autorité absente. Lance : … cert create » | `cert renew` sans autorité | `cert create` |
| « L'autorité a expiré : … » | après 10 ans | suivre le message |
| « openssl n'a pas pu être lancé : … » ou « openssl … a échoué : … » | openssl absent, ou fichier abîmé | lire la fin du message |
| « Impossible d'écouter sur … Le port est-il déjà pris ? » | un autre programme tient le port | `ss -ltnp`, fermer l'autre serveur |
| « [Errno 98] error while attempting to bind on address … address already in use » (code de sortie 3) | un autre programme tient le port HTTPS (8443) | `ss -ltnp`, fermer l'autre serveur |
| « Cette commande n'existe plus. … » | ancienne commande `password` | `account password` |

Code de sortie 78 : compte ou certificat manquant ou illisible. systemd ne relance pas le service. Après réparation : `sudo systemctl restart animeforge-web`.

## Films (terminal)

| Message | Cause | Solution |
|---|---|---|
| « Le film attend ton accord sur … : valide dans le site, ou relance avec … --auto » | arrêt prévu | valider dans le site, ou `animeforge resume PROJET --auto` |
| « Le service calcule : j'en suis l'avancement… » | le service tient la file | rien à faire ; Ctrl+C n'arrête que le suivi |
| « La file est arrêtée : … » | panne générale | corriger la cause, puis `animeforge resume PROJET` |
| « La file est en pause… » ou « Ce film est en pause… » | pause demandée | reprendre dans le site |
| « --simulate est impossible quand le service tourne… » | le service calcule avec les vrais modèles | retirer l'option, ou arrêter le service |
| « Les films sont muets : les voix viendront avec AF-11. » | `redo --from voice` | `--from image` ou `video` |
| « Un rendu est déjà en cours sur cette machine. » | `demo` pendant que la carte sert | attendre |
| « Erreur : impossible d'enregistrer (…). Vérifie la place libre… » | disque plein ou base illisible | `df -h /srv/projects`, puis relancer |
| « panne générale… », « film non monté, à relancer avec resume : … » | chaîne simulée `demo` | lire la liste, puis relancer |
| « storyboard toujours invalide après … essais : … » | le modèle n'a pas respecté les règles | reformuler l'idée et relancer |
| « projet inconnu : … », « plan inconnu : … » | identifiant faux | `animeforge status` |
| « Interrompu. Ce qui était terminé est gardé… » | Ctrl+C | `resume` |

## Dans l'interface : voix

| Message | Cause | Solution |
|---|---|---|
| « Pas assez de place : … car 10 Go libres sont toujours gardés… » | le disque du moteur voix (celui du dépôt, pas `/srv/projects`) doit garder 10 Go | supprimer une voix ou un dépôt inachevé, puis reprendre l'envoi ou « Relancer » le clip |
| « Le disque du moteur voix est plein… » | disque plein pendant une écriture | libérer de la place, puis reprendre ou « Relancer » |
| « Ce morceau n'est pas à la bonne place… » | envoi coupé ou repris ailleurs | la page repart de ce qui est reçu ; sinon recharger et redéposer le même fichier |
| « Ce fichier n'est pas une vidéo MP4, MKV ou MOV lisible. » ou « … aucune piste audio. » | contenu refusé, quel que soit le nom | réexporter le fichier ; le dépôt refusé est déjà supprimé |
| Clip « en échec » | la phrase dit pourquoi ; les autres clips continuent | corriger, puis « Relancer » ; journal dans `moteur-voix/logs/` |
| Clip « annulé » | calculs annulés | « Relancer » |
| Clip arrêté sur une question | la machine ne devine ni la piste, ni le nombre de personnes, ni la voix | répondre dans la page |

## Voix (terminal)

| Message | Cause | Solution |
|---|---|---|
| « Le service en cours est d'une version qui ne traite pas les voix… » | le site n'a pas été réinstallé depuis AF-42 | `scripts/install-web.sh`, ou arrêter le service, `animeforge voice run`, puis le relancer |
| « La voix … n'existe pas » ou « n'a aucune scène analysée » | bibliothèque vide | la commande `voice.py` indiquée dans le message |
| « question » dans `voice status` | nombre de personnes ou voix cherchée inconnus | la commande `voice answer` affichée sous la question |
| « attend la séparation, qui a échoué » | la scène n'a pas été séparée | lire l'erreur de la séparation, puis `animeforge voice prepare ID` |
| « L'étape voix s'est arrêtée sans rapport… Journal : … » | le script a planté | lire le journal indiqué, dans `moteur-voix/logs/` |
| « ComfyUI calcule déjà… », « Carte limitée à … W » ou « La carte graphique a atteint la température de coupure… » | panne générale, file arrêtée | corriger la cause, puis « Relancer la file » dans le site |

## Installation de l'interface (`scripts/install-web.sh`)

| Message | Cause | Solution |
|---|---|---|
| « à lancer en tant que forge, sans sudo » | mauvais utilisateur | relancer en `forge` |
| « Option inconnue : … » | option inexistante | `--verifier` ou `--unite`, ou rien |
| « pas de compte : … » / « pas de certificat : … » | préparation incomplète | la commande du message |
| « le port … est déjà pris par un autre programme… » | un serveur d'essai est resté ouvert, le plus souvent | Ctrl+C dans son terminal, ou `ss -ltnp` |
| « le démarrage d'essai a échoué (HTTPS …, redirection …). Le service n'a pas été touché. » | la nouvelle version ne démarre pas | lire le journal affiché au-dessus |
| « … existe avec une autre version : déplace-le, puis relance » | autre Node dans `/home/forge/node` | renommer ce dossier |
| « l'interface ne se compile pas. Le service n'est pas redémarré… » | erreur de compilation | lire l'erreur ; au besoin, revenir en arrière |
| « l'interface ne répond pas : journalctl… » | le service redémarré ne répond pas | lire le journal ; au besoin, revenir en arrière |

## Revenir à la version précédente

Le site tourne depuis `/home/forge/animeforge`. Revenir en arrière, c'est reprendre un ancien commit, puis réinstaller. **Garde cette page ouverte** : l'ancien commit peut ne pas la contenir.

Avant la page Voix (AF-43), une ancienne version ouvre la base et ignore les tables des voix : les clips pas encore analysés attendent la nouvelle version.

Avant : aucune création en cours, et une [sauvegarde](sauvegarde.md). Une ancienne version devant une base plus récente n'a pas été essayée.

```
cd /home/forge/animeforge
git status --short          # s'il affiche des fichiers, arrête-toi : ne les perds pas
git log --oneline -10       # choisis le commit qui marchait
git switch --detach COMMIT
scripts/install-web.sh
```

Pour revenir à la dernière version :

```
git switch main
scripts/install-web.sh
```

Limites :

- Pour le commit `a7bc369` et les plus anciens, le script exige une copie qui n'existe plus : lance `scripts/install-web.sh --sans-retour`.
- Ne reviens pas avant le commit `3501a6d` : les versions plus anciennes n'ont ni le compte ni le HTTPS actuels.

Essayé le 26/12/2026 sans toucher au service : le commit `a7bc369`, copié dans un dossier temporaire, a passé `install-web.sh --verifier` avec un compte et des certificats jetables. **Non essayé** : `git switch`, la compilation et le redémarrage du service sur un ancien commit.

### Revenir avant les comptes multiples (AF-36)

Au premier démarrage (ou à la première commande `account`), la nouvelle version transforme `access.db`. **Avant de l'installer**, gardes-en une copie :

```
umask 077
python3 - ~/.config/animeforge/access.db ~/access-avant-comptes.db <<'PY'
import sqlite3, sys
a, b = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True), sqlite3.connect(sys.argv[2])
a.backup(b)
print(b.execute("PRAGMA integrity_check").fetchone()[0])
PY
```

**Ne lance jamais l'ancien code sur la base transformée.** Il ne connaît ni les rôles ni la désactivation : tout compte qui s'y connecte, utilisateur ou désactivé compris, a **tous les droits**.

Pour revenir, dans cet ordre :

```
sudo systemctl stop animeforge-web
cd ~/.config/animeforge
mv access.db access.db.comptes-multiples
[ ! -e access.db-journal ] || mv access.db-journal access.db.comptes-multiples-journal
cp ~/access-avant-comptes.db access.db
chmod 600 access.db
cd /home/forge/animeforge
git log --oneline -15            # choisis le dernier commit avant AF-36
git switch --detach COMMIT
scripts/install-web.sh           # redémarre le service
```

Ce que tu perds ou retrouves :

- les comptes créés depuis la copie sont **perdus** ;
- le mot de passe de l'administrateur redevient celui du jour de la copie ;
- les sessions ouvertes ce jour-là et pas encore expirées **redeviennent valables**, même fermées depuis. En cas de doute, lance `account reset` juste après.

Essayé le 28/12/2026 sur une base jetable : créée par l'ancien code, transformée par un service simulé, puis la copie restaurée et relue par l'ancien code. **Non essayé** : sur la vraie base, avec le vrai service.

### Revenir avant l'isolement des créations (AF-37)

**Aucune base à restaurer** : l'ancienne version (commit `5bfb6bb`) marche sur la base migrée, elle ignore la colonne `owner`.

Ce que l'administrateur voit alors : **tout**, sans retaper de mot de passe et sans aucune trace dans le journal des actions : les projets, images et personnages de tous les comptes mélangés aux siens (les projets par défaut des autres s'appellent aussi « Mes créations »). Les utilisateurs ne voient plus rien à eux : tout leur est refusé. Plus de quota. Et **la suppression automatique, si elle est active, s'applique alors aussi à leurs créations**.

1. Si un utilisateur a des créations : **avant de revenir**, mets la suppression automatique sur « jamais » dans le site.
2. Attends qu'aucune création ne soit en cours. Fais une [sauvegarde](sauvegarde.md).
3. Reviens, dans cet ordre :

```
sudo systemctl stop animeforge-web
cd /home/forge/animeforge
git status --short          # s'il affiche des fichiers, arrête-toi : ne les perds pas
git switch --detach 5bfb6bb
scripts/install-web.sh      # compile l'ancienne interface et redémarre
```

Pendant ce temps, ne déplace pas l'image d'un autre dans un de tes projets (elle deviendrait tienne au retour), et ne supprime pas ce qui n'est pas à toi.

Revenir à AF-37 ensuite :

```
cd /home/forge/animeforge
git switch main
scripts/install-web.sh
```

Chacun retrouve ses créations. Ce que l'ancienne version a créé n'a pas de propriétaire : c'est attribué à l'administrateur au démarrage, avec une ligne au journal (« … sans propriétaire attribués à l'administrateur »). La copie des bases n'est pas refaite. Remets alors la suppression automatique comme tu la veux.

**Essayé** le 29/12/2026, moteurs simulés, sur une copie jetable des vraies bases et des fichiers qu'elles désignent : migration ; puis le code `5bfb6bb` (extrait dans un dossier temporaire) a tout listé et lu, créé un projet, importé, créé une image, ajouté un personnage et un film, supprimé une image et un projet ; puis le code AF-37 a tout retrouvé et attribué les nouvelles lignes. La procédure entière a aussi été suivie, sur un clone du dépôt et une copie des bases et des fichiers : `git switch`, la compilation par `install-web.sh` et l'ancienne interface dans un navigateur ont réussi, comme le retour à AF-37. **Non essayé** : le vrai systemd et le vrai service (`sudo` et `systemctl` étaient simulés), la vraie carte graphique, `pip` et `npm` en ligne, et la suppression automatique active pendant le retour (elle était sur « jamais »).

### Des créations ont disparu après une restauration (nouvel `uid`)

Au démarrage, le journal le signale : « des créations appartiennent à un compte qui n'existe plus, et l'administrateur n'en a aucune… account adopt ». Sous l'ancien code (ci-dessus), un `access.db` restauré ne cache rien : tout reste visible de l'administrateur ; `adopt` se fait après le retour à AF-37.

Restaurer un `access.db` d'avant les comptes multiples (AF-36), ou recréer le compte, donne à l'administrateur un **nouvel** identifiant interne. Ses créations sont toujours là, mais à l'ancien. Rien n'est perdu :

```
/home/forge/animeforge/.venv/bin/animeforge account adopt          # liste les propriétaires sans compte
/home/forge/animeforge/.venv/bin/animeforge account adopt UID      # les rend à l'administrateur
```

La première commande donne, pour chaque propriétaire sans compte, son `uid`, son nom s'il est connu, et ses nombres de projets, d'images et de personnages. Choisis bien : un compte utilisateur supprimé y figure aussi. Le service peut rester en marche ; recharge la page ensuite. Essayé sur des bases jetables (tests), pas sur les vraies.

## Carte graphique, ComfyUI, llama.cpp et chaleur

Ces messages se lisent dans le terminal, dans `journalctl` ou dans les journaux. « Vu » : arrivé sur cette carte. « Testé » : test simulé ou essai provoqué. Sans mention : lu dans le code seulement. Ces mentions portent sur l'apparition du message, pas toujours sur son texte exact, ni sur la solution. Comme remèdes, seuls ont servi `download-models.py start` après une interruption, et l'attente automatique après une coupure thermique (seuil abaissé). Les autres solutions n'ont pas été essayées.

### ComfyUI

Après un arrêt brutal d'AnimeForge, ComfyUI continue son calcul sans surveillance de la température : le service l'arrête à son redémarrage, même file en pause. Il laisse les calculs des autres programmes.

| Message | Cause | Solution |
|---|---|---|
| « ComfyUI est arrêté : … » ou « ComfyUI ne répond pas (…) : … » (testé) | service arrêté ou en démarrage | `systemctl status comfyui`, `journalctl -u comfyui -n 50`, `sudo systemctl restart comfyui` |
| « ComfyUI n'a pas répondu en 60 s : … » | mémoire vive remplie par de grosses lectures de fichiers : un modèle se charge très lentement | attendre la fin du chargement ; éviter `download-models.py verify` en même temps ; puis relancer |
| « workflow refusé : … », suivi d'une liste (testé) | fichier de modèle absent, ou autre version de ComfyUI | `scripts/download-models.py status`, puis `start` ; sinon `scripts/install-comfyui.sh`, sans calcul en cours (il peut redémarrer ComfyUI) |
| « échec dans ComfyUI, … » (testé) | erreur pendant le calcul | `journalctl -u comfyui -n 50` ; avec « out of memory », prendre une résolution plus basse |
| « ComfyUI garde … Go de VRAM après le déchargement » (testé) | mémoire non rendue | `sudo systemctl restart comfyui`, sans calcul en cours |
| « ComfyUI n'a pas fini en 1800 s » | un calcul dépasse 30 minutes | lire le journal |
| « le processus … n'est pas le ComfyUI du port 8188 : calcul refusé… » (testé) | ComfyUI lancé à la main, ou service modifié | fermer ce ComfyUI, puis `sudo systemctl restart comfyui` |
| dans le journal : « memory allocation failed with OOM », puis « … retrying with tiled VAE encoding » (vu) | manque de VRAM à l'encodage ; ComfyUI réessaie par morceaux | rien, si le calcul se termine |

### llama.cpp (`animeforge write`)

| Message | Cause | Solution |
|---|---|---|
| « fichier absent : … » | binaire ou modèle manquant | `scripts/install-llamacpp.sh` pour llama-server ; `scripts/download-models.py start` pour un `.gguf` |
| « port 8190 indisponible : … » (testé) | un autre programme tient le port ; AnimeForge le laisse en paix | `ss -ltnp \| grep 8190`, puis fermer ce programme toi-même |
| « llama-server s'est arrêté (code …), … Go de VRAM libres. Journal … » (testé) | arrêt de llama-server ; un code négatif veut dire qu'il a été tué | lire `/srv/projects/journaux/llama-server.log` |
| « llama-server n'est pas prêt après 300 s, journal : … » (testé) | disque ou mémoire vive très chargés (d'habitude 5 à 23 s) | attendre que la machine soit libre, relancer |
| « llama-server refuse la demande (…) : … » (testé) ou « llama-server ne répond plus : … » | demande refusée ou serveur perdu | lire le même journal, relancer |

### Carte graphique

| Message | Cause | Solution |
|---|---|---|
| « VRAM insuffisante pour … : … libres, … nécessaires. … » (testé) | la carte est occupée, par exemple par un autre container | libérer la carte, puis relancer (`resume` pour un film). Besoins : Anima 13,0 Go jusqu'en 720p (15 à 24,3 Go en 1080p, selon le format), Qwen4 20,8 Go, AniSora 21,0 Go. AnimeForge n'arrête jamais le programme d'un autre |
| « … ne tient plus en VRAM : … Un autre programme a pris la carte. » (testé) | un programme est arrivé après le chargement. Contrôlé pour llama-server seulement, pas pour ComfyUI | idem |
| « VRAM illisible : … » (testé) | carte perdue, ou non transmise au container | `ls -l /dev/kfd /dev/dri`, redémarrer le container, puis vérifier l'hôte |
| « Un rendu est déjà en cours sur cette machine. » | le site garde la carte jusqu'à 5 minutes après la dernière image | attendre. Ne pas supprimer `/var/lock/animeforge-gpu.lock` |

**Carte pleine alors que rien ne tourne dans ce container.** Les processus des autres containers ne se voient pas d'ici : chercher depuis l'hôte Proxmox, en commençant par les autres containers qui utilisent la carte. Ces commandes, à lancer en root, ne font que lire (non essayées sur l'hôte) :

```
grep -lE 'kfd|dri' /etc/pve/lxc/*.conf                          # containers qui reçoivent la carte ; `pct list` donne leurs noms
ls /sys/class/kfd/kfd/proc                                      # PID des programmes qui utilisent ROCm
grep -H drm-resident-vram /proc/[0-9]*/fdinfo/* 2>/dev/null     # VRAM tenue, par PID, Vulkan compris
cat /proc/PID/cgroup                                            # le numéro du container est dans le chemin
ps -o pid,lstart,args -p PID                                    # quel programme, et depuis quand
```

Vu le 01/01/2027 : 25,1 Go tenus par un programme extérieur, puis rendus. Cause non prouvée.

### Chaleur

Coupure à 109 °C, pause après 30 s à 106 °C, reprise après 30 s de suite sous 70 °C. Aucune coupure réelle à 109 °C n'a été vue : les essais utilisaient un seuil abaissé.

| Message | Cause | Solution |
|---|---|---|
| « Pause, carte trop chaude (… °C) » ou « Pause, la carte refroidit (… °C) » | protection normale | attendre : la reprise est automatique |
| « La carte graphique surchauffe : calcul coupé 3 fois de suite (…). … » (testé) | refroidissement insuffisant | vérifier ventilateurs, poussière, aération du boîtier |
| « La carte graphique reste à … °C après 60 minutes de pause… » (testé) | elle ne refroidit pas | idem |
| « La température de la carte graphique est illisible : le calcul est arrêté par sécurité. … » (testé) | capteurs muets | réessayer ; sinon redémarrer le container |
| dans le journal : « carte graphique, … °C : coupure décidée : … », puis « SIGKILL envoyé au processus … » | protection normale, pas une panne | attendre : le calcul est refait avec la même graine, systemd relance ComfyUI |

### Téléchargement des modèles (journal `/srv/models/download.log`)

| Message | Cause | Solution |
|---|---|---|
| « ARRÊT, disque : … » (testé) | moins de 30 Go resteraient libres sur `/srv/models` | libérer de la place, puis `start` |
| « SHA-256 faux … Fichier supprimé. », puis « ÉCHEC … deux fois de suite » (testé) | fichier reçu différent de celui attendu | relancer `start` plus tard ; si cela revient, c'est une anomalie : ne la contourne pas |
| « coupure à … Go (…), nouvel essai » (testé) | réseau | rien : reprise automatique. Après un redémarrage du container, relancer `start` |

Pour « forge n'a pas accès à /dev/kfd », « Vulkan ne voit pas la RX 7900 XTX » ou « PyTorch ne voit pas le GPU », voir [installation](installation.md). Réglages et mesures des moteurs : [moteurs](moteurs.md).

## La réserve disque de l'hôte (AF-44)

**Symptômes** : bandeau « La réserve disque du serveur… », calcul « En attente de place », ou, sans protection, « No space left on device » alors que `df` montre de la place. Les disques du container sont pris dans une réserve commune de l'hôte (pool LVM thin) qui peut être pleine avant eux.

**Voir le chiffre** dans le container : `.venv/bin/animeforge disk` (code 0 : correct, 1 : avertissement, 2 : plein).

- *avertissement* (80 %) : supprimer ce qui ne sert plus ;
- *plein* (88 %) : rien de nouveau n'est accepté ; libérer de la place, puis attendre l'heure suivante ou relancer le passage sur l'hôte ;
- *pas connu* : le fichier `/var/lib/animeforge/reserve.json` manque, est abîmé ou a plus de 2 h. Les images restent possibles, ce qui écrit plus de 1 Go est refusé. Vérifier sur l'hôte : `systemctl status animeforge-reserve.timer` et `journalctl -u animeforge-reserve`.

Après avoir supprimé des fichiers, la réserve ne se vide qu'au passage suivant (`pct fstrim`). Pour le lancer tout de suite, sur l'hôte : `systemctl start animeforge-reserve`.

### Installer le passage horaire sur l'hôte Proxmox (en root)

Ce script **n'a pas été essayé sur un vrai hôte** : seulement avec de faux `pct` et `lvs`. Le lire avant de l'installer. Depuis le dépôt du container (numéro 400) :

```
pct pull 400 /home/forge/animeforge/scripts/hote/reserve.sh /usr/local/sbin/animeforge-reserve --perms 0755
pct pull 400 /home/forge/animeforge/scripts/hote/animeforge-reserve.service /etc/systemd/system/animeforge-reserve.service
pct pull 400 /home/forge/animeforge/scripts/hote/animeforge-reserve.timer /etc/systemd/system/animeforge-reserve.timer
/usr/local/sbin/animeforge-reserve --essai
systemctl daemon-reload
systemctl start animeforge-reserve && journalctl -u animeforge-reserve -n 20
pct exec 400 -- cat /var/lib/animeforge/reserve.json
systemctl enable --now animeforge-reserve.timer
```

Commencer par `--essai` : il lit `lvs`, essaie `pct exec` sans effet et affiche la ligne qu'il écrirait, sans `fstrim` ni écriture.

**Non vérifiés** dans la documentation officielle : la forme `pct exec 400 -- commande` (le synopsis de `pct(1)` ne montre pas le `--`), et `pct status`, dont le script se passe. Le script essaie `pct exec 400 -- true` et s'arrête avant toute écriture si cela échoue.

Nom de la réserve : `pve/data` par défaut (`lvs` pour le vérifier). Sinon, `systemctl edit animeforge-reserve` et ajouter sous `[Service]` : `Environment=POOL=groupe/volume CTID=400`.

**Désactiver l'ancien nettoyage horaire** : ce passage fait déjà le `pct fstrim`. Retrouver l'ancien avec `crontab -l`, `ls /etc/cron.d /etc/cron.hourly` et `systemctl list-timers`, puis retirer sa ligne ou `systemctl disable --now NOM.timer`. S'il faisait autre chose que `fstrim`, garder ce reste.
