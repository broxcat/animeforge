# Sauvegarde et restauration

**Il n'y a aucune sauvegarde automatique.** Rien n'est copié tant que tu ne le fais pas. Commandes à lancer dans le container, en tant que `forge`.

## Quoi copier

| Quoi | Contenu | Remarque |
|---|---|---|
| `/srv/projects` | projets, images, vidéos, base `animeforge.db` | la seule copie de tes créations |
| `~/.config/animeforge` | comptes (`access.db`), autorité et certificat (`tls/`) | **secret** : avec `tls/ca.key`, on peut imiter le site |
| le code | dépôt privé sur GitHub | ce qui n'est pas commité et envoyé n'y est pas |
| `/srv/models` | modèles | pas à copier : ils se retéléchargent ([installation](installation.md)) |
| `moteur-voix/voices`, `moteur-voix/data` (dans le dépôt) | voix : clips déposés, audio extrait, jeux de données, références | **pas sauvegardées** par les commandes ci-dessous ; la seule copie |

La sauvegarde n'est pas chiffrée. Garde-la dans un endroit que toi seul peux lire, ou chiffre-la. Elle contient les créations de **tous** les comptes.

**Les deux bases vont ensemble.** `animeforge.db` dit à quel compte (`uid`) est chaque projet et chaque personnage ; les comptes sont dans `access.db`. Sauvegarde-les et restaure-les toujours en même temps. Si les deux ne correspondent pas, des créations n'apparaissent plus à personne : `animeforge account adopt` ([dépannage](depannage.md)).

### La copie faite par AnimeForge (une seule fois)

Juste avant de séparer les créations par compte (AF-37), AnimeForge copie lui-même les deux bases dans `~/sauvegardes/af37-<date>-…/` (dossier 0700, fichiers 0600, contrôle `integrity_check`). Si la copie échoue, rien n'est changé. Elle ne contient **que les bases**, pas les images : ce n'est pas une sauvegarde complète. `ANIMEFORGE_BACKUPS` change le dossier pour une commande du terminal.

## Les voix ne sont pas sauvegardées

La procédure de cette page ne copie **pas** les voix : leurs fichiers sont dans `moteur-voix/`, ignorés par git, et absents de GitHub. La base `animeforge.db` garde leur nom, leurs clips et tes réponses, mais sans les fichiers elles sont inutilisables. Pour les garder, copie aussi `moteur-voix/voices` et `moteur-voix/data` dans la sauvegarde, aucune voix en cours de calcul (copie non essayée).

## Pourquoi ne pas copier la base avec `cp`

Une base SQLite copiée pendant une écriture peut être abîmée. La commande `backup` de SQLite, utilisée ci-dessous, en fait une copie cohérente, même service en marche.

## Sauvegarder

Choisis un dossier de destination hors de `/srv/projects`, avec assez de place (`du -sh /srv/projects`). Ne lance et ne supprime aucune création pendant la copie : les fichiers sont copiés d'abord, les bases ensuite.

```
PROJETS=/srv/projects
CONF=$HOME/.config/animeforge
SAUVE=$HOME/sauvegardes/animeforge-$(date +%Y%m%d-%H%M%S)
```

```
umask 077
mkdir -p "$SAUVE/projets" "$SAUVE/config"

# Les fichiers, sans les deux bases ni les fichiers à moitié écrits.
tar -C "$PROJETS" --exclude=./lost+found --exclude=./animeforge.db --exclude=./animeforge.db-journal \
    --exclude='*.part' -cf - . | tar -C "$SAUVE/projets" -xpf -
tar -C "$CONF" --exclude=./access.db --exclude=./access.db-journal -cf - . | tar -C "$SAUVE/config" -xpf -

# Les deux bases, par la copie de SQLite.
python3 - "$PROJETS/animeforge.db" "$SAUVE/projets/animeforge.db" "$CONF/access.db" "$SAUVE/config/access.db" <<'PY'
import sqlite3, sys
for source, copie in zip(sys.argv[1::2], sys.argv[2::2]):
    a, b = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30), sqlite3.connect(copie)
    a.backup(b)
    print(copie, b.execute("PRAGMA integrity_check").fetchone()[0])
    a.close(); b.close()
PY

# Les sommes de contrôle, pour vérifier la copie plus tard.
(cd "$SAUVE" && find . -type f ! -name SOMMES -exec sha256sum {} + > SOMMES)
```

Chaque base doit répondre `ok`.

La base est copiée après les fichiers : une création finie pendant la copie peut donc manquer de fichier. La vérification ci-dessous le dit. Pour l'éviter, ne lance rien pendant la sauvegarde, ou arrête le service (`sudo systemctl stop animeforge-web`, puis `start`).

## Vérifier

Après la copie, et après chaque transfert vers un autre disque :

```
(cd "$SAUVE" && sha256sum --check --quiet SOMMES) && echo "sommes : ok"
python3 - "$SAUVE/projets" <<'PY'
import pathlib, sqlite3, sys
racine = pathlib.Path(sys.argv[1])
base = sqlite3.connect(f"file:{racine}/animeforge.db?mode=ro", uri=True)
voulus = [racine / "media" / f"{i}.{e}" for i, e in base.execute("SELECT id, ext FROM media WHERE status = 'done'")]
voulus += [racine / p / chemin for p, chemin in base.execute("SELECT project, path FROM takes WHERE active = 1")]
manquants = [str(f) for f in voulus if not f.is_file()]
print(f"{len(voulus)} fichiers attendus, {len(manquants)} manquant(s)", *manquants, sep="\n")
PY
openssl verify -CAfile "$SAUVE/config/tls/animeforge-ca.crt" "$SAUVE/config/tls/server.pem"
```

Attendu : `sommes : ok`, `0 manquant(s)` et `server.pem: OK`. Un certificat expiré n'est pas grave : le service le refait à partir de l'autorité.

## Restaurer

Sur une machine neuve, installe d'abord AnimeForge ([installation](installation.md)), sans créer de compte ni de certificat. Puis suis ces étapes. L'ancien contenu est mis de côté, jamais supprimé.

1. Arrête le service, et vérifie qu'aucun rendu ne tourne dans un terminal.

```
sudo systemctl stop animeforge-web
```

2. Indique la sauvegarde à restaurer, puis vérifie-la (section « Vérifier »).

```
PROJETS=/srv/projects
CONF=$HOME/.config/animeforge
SAUVE=$HOME/sauvegardes/animeforge-AAAAMMJJ-HHMMSS
```

3. Mets l'ancien contenu de côté, puis copie. Il faut de la place pour les deux.

```
DATE=$(date +%Y%m%d-%H%M%S)
mkdir -p "$PROJETS" "$PROJETS/ancien-$DATE"
find "$PROJETS" -mindepth 1 -maxdepth 1 ! -name lost+found ! -name 'ancien-*' -exec mv -t "$PROJETS/ancien-$DATE" {} +
cp -a "$SAUVE/projets/." "$PROJETS/"
[ ! -e "$CONF" ] || mv "$CONF" "$CONF.ancien-$DATE"
mkdir -p "$(dirname "$CONF")"
cp -a "$SAUVE/config" "$CONF"
chmod 700 "$CONF"
```

4. Redémarre et contrôle.

```
sudo systemctl start animeforge-web
systemctl status animeforge-web
/home/forge/animeforge/.venv/bin/animeforge account show
/home/forge/animeforge/.venv/bin/animeforge cert show
```

Puis connecte-toi et ouvre quelques créations. Sur une machine neuve, c'est `scripts/install-web.sh` qui pose et démarre le service.

À savoir :

- Les comptes et les mots de passe sont ceux du jour de la sauvegarde : un compte supprimé ou désactivé depuis revient actif, un compte créé depuis est perdu.
- Une sauvegarde faite avant l'isolement des créations est migrée au démarrage suivant, et tout est attribué à l'administrateur.
- Un `access.db` d'avant les comptes multiples, restauré seul, donne un nouvel `uid` à l'administrateur : ses créations semblent avoir disparu. Lance `account adopt` ([dépannage](depannage.md)).
- Une sauvegarde faite avant les comptes multiples est transformée au démarrage. Pour revenir à l'ancien code, voir [dépannage](depannage.md), « Revenir avant les comptes multiples ».
- Les sessions de ce jour-là redeviennent valables. En cas de doute, change le mot de passe ([sécurité](securite.md)).
- L'autorité est restaurée : les appareils n'ont rien à réinstaller. Elle ne vaut que pour `192.168.0.128` et `animeforge.local`. Avec une autre adresse, il faut une nouvelle autorité (non essayé).
- Une création « en cours » au moment de la copie repasse en attente au démarrage.
- Quand tout va bien, tu peux supprimer les dossiers `ancien-…`.

## Suppression automatique

Elle est désactivée tant que tu ne l'as pas confirmée. **Fais une sauvegarde avant de l'activer** : un fichier supprimé ne se récupère pas autrement.

- Le réglage, les annonces et le journal des suppressions sont dans `animeforge.db` : la sauvegarde les emporte.
- Restaurer une sauvegarde remet aussi son réglage. Si elle date de plus de 48 heures, la suppression est suspendue au démarrage, jusqu'à ta confirmation. Si elle est plus récente et que la suppression était active, elle reprend : ouvre l'aperçu aussitôt, ou passe le réglage sur « jamais ».
- Pour voir ce qui partirait, sans rien changer : `/home/forge/animeforge/.venv/bin/animeforge cleanup preview`.

## Ce qui a été essayé

Le 26/12/2026, sur une instance simulée jetable, dans un dossier temporaire : sauvegarde pendant que le serveur tournait, vérification, mise de côté, restauration, redémarrage, connexion avec le même mot de passe, mêmes créations, mêmes fichiers, même autorité. `PROJETS`, `CONF` et `SAUVE` désignaient des dossiers temporaires, et le serveur était lancé à la main à la place de `systemctl`.

**Non essayé** : sur les vrais dossiers, avec le vrai service, sur une machine neuve, ou après un transfert vers un autre disque.
