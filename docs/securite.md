# Sécurité : comptes, HTTPS, appareils

L'interface répond sur `https://192.168.0.128:8443`, depuis le réseau local. Le port 8080 ne fait que renvoyer vers elle. Un identifiant et un mot de passe sont demandés.

Voir aussi : [sauvegarde](sauvegarde.md), [dépannage](depannage.md), [API](api.md).

## Ce qui est protégé, et ce qui ne l'est pas

Protégé :

- Toute l'API demande une session. Seules les pages vides de l'interface sont servies sans connexion, pour afficher l'écran de connexion.
- Chaque compte ne voit, ne change et ne supprime que **ses** créations : projets, images, personnages, films. L'objet d'un autre répond exactement comme un objet inexistant. Un utilisateur ne lance aucun calcul ; la file, la carte, la suppression automatique et les comptes sont réservés à l'administrateur.
- L'administrateur peut regarder l'espace d'un autre, en lecture seule, après avoir retapé son mot de passe (voir « Regarder l'espace d'un utilisateur »).
- Une requête venue d'une adresse hors du réseau local, sans HTTPS, sous un autre nom ou depuis un autre site est refusée.
- Le mot de passe n'est pas gardé : seule son empreinte scrypt l'est, avec un sel.
- Les jetons de session sont gardés sous forme d'empreinte.
- Les essais répétés font attendre.
- Une image importée est décodée puis réencodée, sans ses métadonnées.
- ComfyUI et llama-server n'écoutent que sur `127.0.0.1`.
- Page Voix : réservée à l'administrateur, et filtrée par propriétaire. Le navigateur n'envoie que des identifiants. Un clip n'est accepté que si son contenu est réellement un MP4, MKV ou MOV avec une piste audio ; la vidéo est effacée dès que son audio est extrait. Les effacements restent dans le dossier du moteur voix et ne suivent aucun lien. Usage privé : aucune route ne partage ni ne fait télécharger une voix, un jeu de données ou un modèle.

**Pas** protégé :

- Les fichiers ne sont **pas chiffrés**. Qui a un accès au container (ou à la machine hôte) lit les images, les projets, la base et les clés.
- Les commandes `account` et `cert` ne demandent aucun mot de passe (sauf `account password`). Qui a un terminal `forge` peut prendre le compte.
- ComfyUI ne demande aucune connexion aux programmes du container.
- Pas de second facteur.
- La séparation entre comptes est celle du **site**. Les fichiers et la base sont communs : qui a un terminal `forge` ou un accès au container lit et change les créations de tous, et les sauvegardes les contiennent toutes.
- Seule la place des images d'un utilisateur est limitée (1 Go). Le nombre de ses projets et personnages ne l'est pas, ni le trafic qu'il peut provoquer.
- La durée d'une réponse n'a pas été mesurée : elle pourrait, en théorie, distinguer un objet d'un autre d'un objet inexistant. Les identifiants sont tirés au hasard, sauf les numéros de prise.
- Un clip déposé est lu par FFmpeg : une faille de FFmpeg face à un fichier piégé n'est pas exclue. Ne dépose que des fichiers dont tu connais l'origine.
- La place libre du disque est commune : un disque plein se voit de tous (message « Le disque des projets est plein »).
- Aucune alerte en cas d'attaque : il faut lire le journal.
- Aucune sauvegarde automatique.
- AnimeForge ne règle ni pare-feu, ni SSH, ni mises à jour du système. N'ouvre pas les ports 8443 et 8080 vers Internet.

## Rôles

| Rôle | Combien | Créé par | Peut |
|---|---|---|---|
| administrateur | un seul, garanti par la base | le terminal (`account create`) | tout sur ses créations, les calculs, les utilisateurs, et regarder leur espace |
| utilisateur | autant qu'on veut | l'administrateur, dans l'interface | gérer son compte ; importer, ranger, télécharger et supprimer ses images, ses projets et ses personnages (1 Go) ; aucun calcul |

- Le droit est relu dans la base à chaque requête. La liste des routes permises à un utilisateur est fermée ([API](api.md), « Rôles ») : une route nouvelle ou oubliée est refusée.
- Créer un utilisateur ou lui redonner un mot de passe : le serveur tire un **mot de passe provisoire** (20 signes, environ 99 bits), affiché **une seule fois**, valable 7 jours, à changer à la première connexion. Il n'est gardé qu'en empreinte et n'est écrit dans aucun journal. Transmets-le de la main à la main.
- Créer, redonner et supprimer redemandent le mot de passe de l'administrateur. Désactiver et réactiver ne le redemandent pas.
- Redonner un mot de passe et désactiver ferment aussitôt les sessions du compte. Désactiver ou supprimer ne touche aucune création.
- Un compte désactivé, ou au provisoire expiré, reçoit à la connexion la même réponse qu'un identifiant inconnu.
- Chaque action de l'administrateur est tracée dans `access.db` (table `actions`, 1000 dernières) : date, auteur, action, compte visé, adresse. Aucun écran ne l'affiche :

```
sqlite3 ~/.config/animeforge/access.db "SELECT datetime(at, 'unixepoch', 'localtime'), action, target_name, address FROM actions ORDER BY id DESC"
```

(`sqlite3` n'est pas forcément installé ; les actions paraissent aussi dans `journalctl -u animeforge-web`, lignes « compte : … ».)

## Regarder l'espace d'un utilisateur

L'administrateur ne voit pas les créations des autres en passant : il ouvre leur espace depuis la page Compte, avec son mot de passe (essais limités comme une connexion).

- Lecture seule : projets, personnages, images. Rien ne s'y change, rien ne s'y calcule.
- 15 minutes, pour la session qui l'a ouvert. Se déconnecter, « Quitter » ou redémarrer le service le ferme.
- Chaque ouverture est écrite dans la table `actions` (« ouvrir l'espace », avec le compte visé et l'adresse) **avant** de valoir : sans trace, pas d'accès. Le journal ne garde que les 1000 dernières actions, et ne dit pas quels fichiers ont été regardés.
- Les utilisateurs ne sont pas prévenus par l'interface : dis-le-leur.
- Supprimer un compte ne supprime aucune de ses créations. Elles restent sur le disque **sans limite de durée** (la suppression automatique ne les touche pas), listées dans la page Compte sous les comptes supprimés. Pour les effacer, il faut d'abord les rattacher à l'administrateur (`account adopt UID`), puis les supprimer dans le site.

## Le compte administrateur

Les commandes `account` ne concernent que lui : un utilisateur se gère dans l'interface.

`animeforge` n'est pas dans le PATH du container : il faut le chemin complet. Toutes ces commandes se lancent dans le container, en tant que `forge`.

| Commande | Effet |
|---|---|
| `/home/forge/animeforge/.venv/bin/animeforge account create` | crée l'administrateur, un seul |
| `/home/forge/animeforge/.venv/bin/animeforge account password` | change le mot de passe, demande l'ancien |
| `/home/forge/animeforge/.venv/bin/animeforge account reset` | mot de passe oublié ou attente trop longue : nouveau mot de passe |
| `/home/forge/animeforge/.venv/bin/animeforge account rename` | change l'identifiant |
| `/home/forge/animeforge/.venv/bin/animeforge account show` | dit si l'administrateur existe |

- Identifiant : 3 à 32 lettres sans accent, chiffres, points, tirets ou soulignés. La casse ne compte pas.
- Mot de passe : 12 caractères au moins, pas parmi les plus courants, sans l'identifiant.
- La saisie est masquée. Ne mets jamais un mot de passe dans une commande.
- La page Compte de l'interface permet aussi de changer le mot de passe et de fermer des sessions.
- Changer le mot de passe dans le terminal ferme toutes les sessions. Depuis la page Compte, la session en cours reste.
- Une session dure 30 jours si « rester connecté » est coché, sinon 12 heures.

### Mot de passe oublié

```
/home/forge/animeforge/.venv/bin/animeforge account reset
```

L'ancien n'est pas demandé. Les sessions de l'administrateur sont fermées, les échecs faits contre son compte et ses adresses connues sont effacés. Rien ne change pour les autres comptes. Les projets ne changent pas. Si tu as aussi oublié l'identifiant, `account show` le donne.

Un utilisateur qui a oublié le sien : l'administrateur lui en redonne un dans l'interface.

## Essais répétés et attaque

Après 5 échecs depuis une adresse, ou 10 contre un compte, il faut attendre 30 s, puis 60, 120, 240, 480 et 900 s au plus. L'attente reste après un redémarrage. Retaper son mot de passe (changement, actions de l'administrateur) compte comme une connexion. Sont des actions de ce genre : créer un compte, lui redonner un mot de passe, le supprimer, ouvrir son espace et **le rendre illimité** (AF-39) ; une session ouverte et oubliée ne suffit donc pas à donner des calculs sans limite à un compte. Fixer ou recharger un solde ne le demande pas.

L'écran d'activité de l'administrateur (`GET /api/activity`) ne montre ni création, ni texte, ni nom de projet, ni adresse, ni secret.

Une réussite ne retire que les échecs faits **contre ce compte** : ceux de l'adresse contre d'autres comptes ou d'autres noms restent. Se connecter à son propre compte ne permet donc pas de recommencer à deviner celui d'un autre. Sinon, les compteurs s'oublient après 24 heures sans essai. Conséquence : après plusieurs identifiants mal tapés, une adresse peut encore devoir attendre 30 s ou plus après une connexion réussie.

Une adresse d'où une connexion à un compte a réussi depuis moins de 90 jours n'attend pas pour **ce** compte. Elle reste soumise à sa propre attente. La limite : **pendant une attaque continue, un nouvel appareil (ou un appareil qui a changé d'adresse) peut être retardé tant qu'elle dure.** Les sessions déjà ouvertes ne sont pas touchées.

Une limite : après 10 échecs contre un nom depuis d'autres adresses, et tant que l'attente dure, une adresse connue pour ce compte (connexion réussie depuis moins de 90 jours, compte utilisable) répond 401 à un faux mot de passe, là où un nom inventé répond 429. Qui se sert de cette adresse peut donc apprendre que ce compte s'y est connecté ; pour les noms jamais connectés depuis elle, réels ou inventés, les réponses sont les mêmes.

### Quelqu'un du réseau enchaîne les faux mots de passe

1. Connecte-toi depuis un appareil déjà utilisé.
2. Repère l'adresse de l'intrus : `journalctl -u animeforge-web` (lignes « connexion refusée depuis … »).
3. Coupe cet appareil du réseau (box ou routeur).

Sans aucun appareil connu (administrateur) : lance `account reset`, puis connecte-toi aussitôt.

L'adresse n'est pas une preuve d'identité. Un appareil qui prend l'adresse d'un appareil connu n'échappe qu'à l'attente de ce compte, pas à la sienne.

### Quelqu'un a peut-être ton mot de passe

1. Pour l'administrateur : lance `account reset` et choisis un mot de passe neuf. Ses sessions sont fermées. Pour un utilisateur : redonne-lui un mot de passe (ou désactive le compte) dans l'interface.
2. Regarde les connexions réussies : `journalctl -u animeforge-web | grep "connexion réussie"`.
3. Si le doute porte sur le container lui-même, coupe-le du réseau, puis change aussi la clé de l'autorité (ci-dessous).

### La clé de l'autorité a peut-être fuité

Qui a `ca.key` peut fabriquer un faux site pour `192.168.0.128` ou `animeforge.local`. Il faut changer d'autorité.

1. Enlève l'ancienne autorité de chaque appareil (voir plus bas).
2. Mets l'ancien dossier de côté, crée le nouveau, redémarre :

```
mv ~/.config/animeforge/tls ~/.config/animeforge/tls.ancien
/home/forge/animeforge/.venv/bin/animeforge cert create
sudo systemctl restart animeforge-web
```

3. Installe la nouvelle autorité sur chaque appareil.
4. Supprime `~/.config/animeforge/tls.ancien` et les sauvegardes qui contiennent l'ancienne clé.

## HTTPS : comment c'est fait

- AnimeForge a sa propre autorité de certification, créée sur le container. Ses contraintes de noms ne lui permettent de signer que pour `192.168.0.128` et `animeforge.local` (et les sous-noms de ce dernier).
- Le certificat du serveur dure 90 jours. Le service le refait seul 30 jours avant la fin, sans redémarrer. En cas d'échec, l'ancien reste servi et une alerte s'affiche dans l'interface.
- L'autorité dure 10 ans.
- Tout est dans `~/.config/animeforge/` : `access.db` (comptes, sessions, essais, journaux) et `tls/` (autorité et certificat). Un fichier `password` peut rester d'une ancienne version : la version actuelle ne le lit pas.

**Seul `animeforge-ca.crt` se copie sur les appareils.** `ca.key` et `server.pem` contiennent des clés privées. La seule autre copie permise est la [sauvegarde](sauvegarde.md), à garder secrète.

| Commande | Effet |
|---|---|
| `/home/forge/animeforge/.venv/bin/animeforge cert create` | crée l'autorité si elle manque, et le certificat s'il le faut |
| `/home/forge/animeforge/.venv/bin/animeforge cert show` | fichier à copier, empreintes, dates |
| `/home/forge/animeforge/.venv/bin/animeforge cert renew` | refait le certificat du serveur (puis `sudo systemctl restart animeforge-web`) |

L'application des contraintes de noms à une autorité ajoutée à la main dépend de l'appareil ou du navigateur. Essayé sur le container avec une autorité jetable : un certificat pour un autre nom ou une autre adresse est refusé par `openssl`, `curl` et le Chromium 1260 de Playwright (Linux, magasin jetable). **Essayé sur aucun appareil réel** (Windows, Android, iPhone, Firefox). Traite donc la clé de l'autorité comme un secret.

## Installer l'autorité sur un appareil

Ce qui est marqué **non vérifié** n'a été ni essayé sur un appareil réel, ni trouvé dans une documentation officielle. Aucune des étapes ci-dessous n'a été essayée sur un appareil réel.

### Copier le fichier

Depuis l'ordinateur (PowerShell ou terminal), ce seul fichier :

```
scp forge@192.168.0.128:.config/animeforge/tls/animeforge-ca.crt .
```

Sur le container, `cert show` donne les empreintes à comparer.

### Windows (Chrome, Edge)

1. Vérifier : double clic sur le fichier, onglet « Détails », « Empreinte numérique » : elle doit égaler l'empreinte SHA-1 donnée par `cert show` (affichage **non vérifié**).
2. Installer pour ton compte Windows seulement : `certutil -user -addstore Root animeforge-ca.crt`, puis accepter la question de Windows.
3. Contrôler : `certutil -user -store Root`.
4. Fermer complètement le navigateur, puis le rouvrir.
5. Enlever : `certutil -user -delstore Root EMPREINTE`, où `EMPREINTE` est l'empreinte SHA-1 (ou le numéro de série).

Que Windows accepte ce fichier au format PEM est **non vérifié**.

Référence : https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/certutil

### Android

1. Envoyer le fichier sur le téléphone.
2. Paramètres > Sécurité et confidentialité > Autres paramètres de sécurité > Chiffrement et identifiants > Installer un certificat > **Certificat CA**. L'aide officielle (Pixel) ne décrit par ce chemin que « Certificat Wi-Fi » : le choix « Certificat CA », qui est celui qu'il nous faut, et l'acceptation du fichier PEM sont **non vérifiés**. Les menus changent selon la marque.
3. Vérifier : Identifiants de confiance > Utilisateur, ouvrir le certificat et comparer l'empreinte SHA-256 (**non vérifié**).
4. Enlever : Chiffrement et identifiants > Identifiants utilisateur, choisir ce certificat. **Ne pas** utiliser « Effacer les identifiants », qui enlève tout.

Référence : https://support.google.com/pixelphone/answer/2844832

### iPhone et iPad : deux étapes

Les noms des menus ci-dessous sont traduits de pages lues en anglais.

1. Envoyer le fichier sur l'appareil (par e-mail à toi-même ; AirDrop **non vérifié**) et l'ouvrir : « Profil téléchargé ». L'acceptation d'un `.crt` au format PEM est **non vérifiée**.
2. **Étape 1, installer** : dans les 8 minutes (ensuite le profil est effacé), Réglages > « Profil téléchargé » > Installer. Avant d'installer, « Plus de détails » permet de comparer l'empreinte (**non vérifié**). Hors d'un lieu familier, la Protection en cas de vol de l'appareil peut bloquer : la désactiver le temps de l'installation, puis la réactiver.
3. **Étape 2, faire confiance** : Réglages > Général > Informations > Réglages des certificats > activer la confiance totale pour « AnimeForge autorite locale ». Sans cette étape, le site reste refusé.
4. Enlever : Réglages > Général > VPN et gestion de l'appareil, supprimer le profil (**non vérifié**).

Références : https://support.apple.com/en-us/102400 et https://support.apple.com/en-us/102390

### Firefox

Firefox a sa propre liste d'autorités (**non vérifié**, sa page d'aide n'a pas pu être lue) : Paramètres > Vie privée et sécurité > Certificats > Afficher les certificats > Autorités > Importer, cocher la confiance pour les sites web. Pour l'enlever : même fenêtre, sélectionner « AnimeForge », « Supprimer ou ne plus faire confiance ».

## L'adresse

`https://192.168.0.128:8443` est l'adresse normale. `https://animeforge.local:8443` demande que l'appareil connaisse le nom : une ligne `192.168.0.128 animeforge.local` dans son fichier hosts (Windows : `C:\Windows\System32\drivers\etc\hosts`, en administrateur). Rien n'est installé pour mDNS.
