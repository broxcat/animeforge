# Contrat « voice pack » pour AnimeForge

Version 1 du format. Ce document fixe l'interface ; rien n'est encore codé, ni l'export
(`voice.py export`), ni la partie AnimeForge.

## Principe

AnimeForge fournit un **WAV déjà joué** (texte, rythme et émotion viennent de lui) et un
**identifiant de voix**. Il reçoit un **WAV converti** de même durée. Le pack change le
timbre, pas le jeu : une réplique criée doit être criée dans le WAV d'entrée.

## Contenu d'un pack

Un dossier par version, jamais modifié après l'export :

```
sukuna_vo-v001/
  pack.yaml       description et réglages
  model.pth       poids RVC v2
  model.index     index FAISS
  metrics.json    mesures de la version (minutes, émotions, comparaisons)
```

```yaml
format: 1
id: sukuna_vo
version: v001
personnage: Sukuna
langue: jpn
usage: private              # obligatoire, voir plus bas
sample_rate: 40000          # fréquence de sortie du modèle
engine:
  name: applio
  version: 3.7.2
  commit: 445b0f628ad2481415871325b7012d01cc9b52bc
inference:                  # réglages par défaut, choisis à l'écoute
  f0_method: rmvpe
  embedder: contentvec
  pitch: 0                  # demi-tons
  index_rate: 0.3
  protect: 0.33
  volume_envelope: 1.0
requires:                   # modèles communs, livrés une seule fois
  rmvpe.pt: {sha256: 6d62215f4306e3ca278246188607209f09af3dc77ed4232efdd069798c4ec193}
  contentvec/pytorch_model.bin: {sha256: d8dd400e054ddf4e6be75dab5a2549db748cc99e756a097c496c099f65a4854e}
files:                      # vérifiés au chargement
  model.pth: {sha256: ...}
  model.index: {sha256: ...}
```

Le pack ne contient **ni extrait source, ni dataset, ni réplique de test**.

## Appel

```
voice-convert --voice sukuna_vo[@v001] --in joue.wav --out converti.wav \
              --device rocm|cpu [--pitch N]
```

- Sans `@version`, la version la plus récente installée est utilisée.
- **Entrée :** WAV, une seule voix, sans musique. Le stéréo est réduit en mono.
- **Sortie :** WAV PCM 24 bits mono, à la fréquence `sample_rate` du pack.
- Le fichier de sortie n'apparaît qu'une fois complet.

La réponse est un objet JSON sur la sortie standard ; les messages vont sur la sortie d'erreur :

```json
{"ok": true, "voice": "sukuna_vo", "version": "v001", "usage": "private",
 "device": "rocm", "sample_rate": 40000, "duration_s": 3.482, "elapsed_s": 1.9,
 "output_sha256": "..."}
```

| Code | Sens |
|---|---|
| 0 | conversion réussie |
| 2 | appel ou fichier d'entrée invalide |
| 3 | voix ou version inconnue, empreinte incorrecte |
| 4 | appareil demandé indisponible |
| 5 | échec de la conversion |

En cas d'erreur : `{"ok": false, "error": "...", "usage": "private"}`.

## Durée conservée

- La sortie dure exactement comme l'entrée, à un échantillon près :
  `échantillons_sortie = arrondi(échantillons_entrée × fréquence_sortie / fréquence_entrée)`.
- Applio travaille par pas de 10 ms et peut rendre un fichier un peu plus court ou plus
  long. L'outil complète par du silence ou coupe la fin, au plus de 20 ms ; au-delà, il
  renvoie l'erreur 5 au lieu de masquer un problème.
- Aucun étirement temporel. Le début n'est jamais décalé, pour garder la synchronisation labiale.

## Appareils

| Appareil | État | Notes |
|---|---|---|
| CUDA (Windows) | inférence testée | machine d'entraînement |
| ROCm (Linux) | **non testé** | cible d'AnimeForge |
| CPU | **non testé** | plus lent, utile en secours |

- Les poids ne dépendent pas de l'appareil : Applio les charge sur CPU, puis calcule en FP32.
- PyTorch publie `torch 2.11.0+rocm7.2` pour Linux et Python 3.12, soit la version de
  PyTorch utilisée ici. ROCm s'y présente comme un appareil `cuda` ; `torch.version.hip`
  permet de le distinguer.
- **Aucun repli silencieux :** si `--device rocm` échoue ou passe sur CPU en cours de
  route, l'appel échoue (code 4 ou 5). C'est à AnimeForge de relancer avec `--device cpu`.
- Le résultat peut différer légèrement d'un appareil à l'autre. Il se compare à l'écoute
  et sur la durée, pas octet par octet.

## `usage: private`

Ces voix imitent celles de personnes réelles et restent dans un cadre privé.

- `usage` est obligatoire. Absent ou inconnu, il est traité comme `private`.
- Il suit la voix partout : `voice.yaml`, `pack.yaml`, puis chaque réponse JSON.
- AnimeForge le conserve avec chaque fichier produit et avec le projet qui l'utilise.
  Un projet contenant au moins un élément `private` est lui-même `private`.
- Pour un élément `private`, AnimeForge bloque la publication, le partage par lien et
  l'envoi vers un service en ligne. Il l'indique clairement dans l'interface.
- Le champ ne se modifie pas dans AnimeForge.
- Les packs se transfèrent directement entre vos machines, sans dépôt public ni stockage partagé.

## Vérifications avant la première intégration

1. Convertir les mêmes répliques de `test/` sur CUDA, ROCm et CPU.
2. Vérifier la durée à l'échantillon près et l'absence de repli CPU.
3. Mesurer vitesse et mémoire sur la carte AMD.

## À confirmer côté AnimeForge

- modèle de la carte AMD et version de ROCm ;
- fréquence attendue en entrée du montage (44,1 ou 48 kHz) ;
- appel en ligne de commande, ou service local gardant le modèle en mémoire. Le chargement
  compte pour chaque appel : un service local vaut mieux pour beaucoup de répliques courtes.
