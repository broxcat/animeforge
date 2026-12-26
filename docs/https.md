# HTTPS, compte et migration

L'interface répond sur `https://192.168.0.128:8443`. Le port 8080 ne fait que renvoyer vers elle. L'accès demande un identifiant et un mot de passe.

## Comment c'est fait

- AnimeForge a sa propre autorité de certification, créée sur le container. Ses contraintes de noms ne lui permettent de signer que pour `192.168.0.128` et `animeforge.local` (et les sous-noms de ce dernier).
- Le certificat du serveur dure 90 jours. Le service le refait seul 30 jours avant la fin, sans redémarrer. En cas d'échec, l'ancien reste servi et une alerte s'affiche dans l'interface.
- L'autorité dure 10 ans.
- Tout est dans `~/.config/animeforge/` : `access.db` (compte, sessions, essais, journal), `tls/` (autorité et certificat).

**Seul `animeforge-ca.crt` se copie.** `ca.key` et `server.pem` contiennent des clés privées : ils ne quittent jamais le container.

L'application des contraintes de noms à une autorité ajoutée à la main dépend de l'appareil ou du navigateur. Essayé sur le container avec une autorité jetable : un certificat pour un autre nom ou une autre adresse est refusé par `openssl`, `curl` et le Chromium 1260 de Playwright (Linux, magasin jetable). **Essayé sur aucun appareil réel** (Windows, Android, iPhone, Firefox). Traite donc la clé de l'autorité comme un secret.

## Installer l'autorité sur un appareil

Ce qui est marqué **non vérifié** n'a été ni essayé sur un appareil réel, ni trouvé dans une documentation officielle. Aucune des étapes ci-dessous n'a été essayée sur un appareil réel.

### Copier le fichier

Depuis l'ordinateur (PowerShell ou terminal), ce seul fichier :

```
scp forge@192.168.0.128:.config/animeforge/tls/animeforge-ca.crt .
```

Sur le container, `cert show` donne les empreintes à comparer : `/home/forge/animeforge-af29/.venv/bin/animeforge cert show` avant la bascule, `/home/forge/animeforge/.venv/bin/animeforge cert show` après.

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

`https://192.168.0.128:8443` marche toujours. `https://animeforge.local:8443` demande que l'appareil connaisse le nom : une ligne `192.168.0.128 animeforge.local` dans son fichier hosts (Windows : `C:\Windows\System32\drivers\etc\hosts`, en administrateur), ou mDNS. Rien n'est installé pour mDNS.

## Le compte

`animeforge` n'est pas dans le PATH du container : il faut le chemin complet. Après la bascule, c'est `/home/forge/animeforge/.venv/bin/animeforge` (tableau ci-dessous). Avant la bascule, remplace-le par `/home/forge/animeforge-af29/.venv/bin/animeforge`.

| Commande (dans le container) | Effet |
|---|---|
| `/home/forge/animeforge/.venv/bin/animeforge account create` | crée le compte, un seul |
| `/home/forge/animeforge/.venv/bin/animeforge account password` | change le mot de passe, demande l'ancien |
| `/home/forge/animeforge/.venv/bin/animeforge account reset` | mot de passe oublié ou compte bloqué : nouveau mot de passe, attentes effacées |
| `/home/forge/animeforge/.venv/bin/animeforge account rename` | change l'identifiant |
| `/home/forge/animeforge/.venv/bin/animeforge account show` | dit si le compte existe |
| `/home/forge/animeforge/.venv/bin/animeforge cert show` | fichier à copier, empreintes, dates |
| `/home/forge/animeforge/.venv/bin/animeforge cert renew` | refait le certificat du serveur (puis `sudo systemctl restart animeforge-web`) |

Changer ou réinitialiser le mot de passe ferme toutes les sessions. Trop d'essais faux font attendre (30 s à 15 min).

Si le service ne démarre pas et que `journalctl -u animeforge-web` dit que la base des comptes est abîmée : mettre le fichier de côté (`mv ~/.config/animeforge/access.db ~/.config/animeforge/access.db.abimee`), recréer le compte avec `/home/forge/animeforge/.venv/bin/animeforge account create`, puis `sudo systemctl restart animeforge-web`. Rien n'est effacé d'office et les projets ne sont pas touchés.

### Si quelqu'un du réseau enchaîne les faux mots de passe

Deux attentes existent : une par adresse, et une pour le compte. Une adresse d'où une connexion a réussi depuis moins de 90 jours n'attend plus pour le compte (elle reste soumise à sa propre attente). La limite, telle qu'elle est : **pendant une attaque continue, un NOUVEL appareil (ou un appareil qui a changé d'adresse) peut être retardé tant qu'elle dure**. Un appareil déjà connu et les sessions déjà ouvertes ne le sont pas.

1. Se connecter depuis un appareil connu.
2. Repérer l'adresse de l'intrus : `journalctl -u animeforge-web` (lignes « connexion refusée depuis … »).
3. Couper cet appareil du réseau (box ou routeur).

Sans aucun appareil connu : `/home/forge/animeforge/.venv/bin/animeforge account reset` efface les attentes et la liste des adresses connues ; se connecter aussitôt. Changer le mot de passe efface aussi cette liste (depuis la page Compte, l'adresse en cours est gardée). L'adresse n'est pas une preuve d'identité : un appareil du réseau qui prendrait celle d'un appareil connu n'échapperait qu'à l'attente du compte.

## Migration depuis le mot de passe seul (http, port 8080)

Les commandes se lancent dans le container, en tant que `forge`, dans cet ordre. Les trois premières étapes ne touchent pas au service en marche.

**À savoir avant de basculer** : pour le navigateur, `http://192.168.0.128:8080` et `https://192.168.0.128:8443` sont deux sites différents. Les créations et les projets suivent, mais **pas le texte en cours de saisie ni les réglages d'affichage**. Lance ou copie un texte en cours avant la bascule.

**0. Préparer le retour en arrière**

```
/home/forge/animeforge-af29/scripts/install-web.sh --preparer-retour
```

La commande doit répondre « Retour en arrière possible ». Sinon elle dit ce qui manque (la copie figée, ou l'ancien mot de passe).

**1. Créer le compte et les certificats**

```
cd /home/forge/animeforge-af29
/home/forge/animeforge-af29/.venv/bin/animeforge account create
/home/forge/animeforge-af29/.venv/bin/animeforge cert create
```

**2. Copier l'autorité et l'installer** sur les appareils (voir plus haut).

**3. Essayer la nouvelle version**, avec le vrai compte et le vrai certificat, mais un moteur simulé et des projets jetables. Ne jamais lancer deux serveurs sur les mêmes projets : chacun remettrait en file les créations de l'autre. Les deux variables ci-dessous ne sont donc pas facultatives.

```
cd /home/forge/animeforge-af29/web && PATH=/home/forge/node/bin:$PATH npm run build   # l'interface de cette copie
cd /home/forge/animeforge-af29
essai=$(mktemp -d)
ANIMEFORGE_PROJECTS=$essai/projets ANIMEFORGE_GPU_LOCK=$essai/gpu.lock \
    /home/forge/animeforge-af29/.venv/bin/animeforge serve --simulate --https-port 8443 --http-port 8081
```

Ouvrir `https://192.168.0.128:8443`, se connecter. Arrêter avec Ctrl+C, puis `rm -rf "$essai"`.

**4. Basculer**, une fois la branche dans `main`. Ferme d'abord l'essai de l'étape 3 (Ctrl+C) : il tient le port 8443.

```
cd /home/forge/animeforge
git merge --ff-only af-29
scripts/install-web.sh
```

Si `git merge` refuse, ne force rien et arrête-toi là : le service n'est pas touché et continue de tourner.

`install-web.sh` s'arrête avant de toucher au service s'il manque le compte ou les certificats, si le port 8443 ou 8080 est pris par un autre programme (arrête d'abord l'essai de l'étape 3), ou si le démarrage d'essai échoue. L'installation refuse aussi si le retour en arrière n'est pas possible ; `scripts/install-web.sh --sans-retour` passe outre, à ne faire que si tu acceptes de ne pas pouvoir revenir. Lance-le tout de suite après `git merge` : entre les deux, un redémarrage du container démarrerait la nouvelle version.

## Revenir en arrière

Une commande :

```
~/retour-animeforge.sh
```

Elle remet l'interface précédente (copie figée `/home/forge/animeforge-avant-af29`, http, port 8080, ancien mot de passe), même si la nouvelle ne démarre pas, sans rien supprimer. Le compte, les certificats et les créations restent. Pour repasser à la nouvelle : `/home/forge/animeforge/scripts/install-web.sh`.

Ne supprime pas `/home/forge/animeforge-avant-af29` ni `~/.config/animeforge/password` tant que tu veux pouvoir revenir.
