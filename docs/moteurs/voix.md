# Voix : ce qu'on sait

À lire par l'agent `voix` au départ. Il propose ses ajouts à la fin, avec leur source ; le chef les inscrit. Rien sans source : sinon, « non mesuré ». État au 31/12/2026. Détail : [mesures](../mesures.md). Contrat des étapes : [moteurs](../moteurs.md#étapes-dune-voix-af-43).

**Le point le plus important : aucun vrai extrait d'anime n'a été essayé, et aucun son n'a été écouté** (AF-28, AF-42, AF-43). Toutes les mesures viennent de voix lues calmement (LibriSpeech, en anglais) ou de signaux fabriqués.

## Faits mesurés

Carte limitée à 272 W.

| Calcul | Résultat | Source |
|---|---|---|
| Séparation BS-RoFormer ep 317, 108 s / 15 min / 45 min | 50 / 388 / 1150 s ; 4,2 Go quelle que soit la durée ; 93 °C au plus | mesures, AF-43 |
| Qualité de la séparation, extrait fabriqué | SI-SDR de 6,3 à 22,3 dB en stéréo, de 16,9 à 24,4 dB en 5.1 | mesures, AF-42 |
| Découpage et locuteurs, processeur | 20 s pour 108 s ; à 45 min : 290 s de parole et d'empreintes, 90 s de jugement | mesures, AF-42 et AF-43 |
| Parole mal attribuée, nombre de personnes donné | 2,2 % ; 0 % sur 12 autres scènes propres, de 2 à 4 personnes | mesures AF-42 ; carte AF-42 |
| Parole perdue | 10 % sur l'extrait ; **17 à 49 %** sur 12 autres scènes | mesures, AF-42 |
| Reconnaissance d'un second clip après un « c'est lui » | 8 passages sur 8 justes, mais même scène et même micro | mesures, AF-43 |
| Disque pour 45 min, stéréo 44,1 kHz | 1,6 Go ; plus en 5.1 | mesures, AF-43 |
| Préparer 6 min 40 s de voix pour l'entraînement | 51 s, 2,9 Go | mesures, AF-28 |
| Entraînement Applio, 20 époques | 398 s ; environ 8 Go le plus souvent, **23,6 Go pendant moins d'une seconde par tranche** | mesures, AF-28 |
| Conversion d'une phrase de 3 s | 15 à 20 s, chargement compris ; 3,6 Go | mesures, AF-28 |
| Ressemblance ECAPA, 8 phrases | sans entraînement 0,21 ; 20 époques 0,55 ; avec index 0,59 | mesures, AF-28 |
| Repères ECAPA | même voix : 0,87 dans le même chapitre, 0,59 dans un autre ; autres personnes : 0,40 au plus | mesures, AF-28 |
| Puissance | limite à 272 W, pointes brèves jusqu'à 373 W | mesures, AF-43 |

## Réglages retenus

| Réglage | Valeur | Source |
|---|---|---|
| Séparation | `model_bs_roformer_ep_317_sdr_12.9755.ckpt`, fp32, lot de 1 ; 8 Go libres exigés | `config.yaml`, moteurs |
| Empreintes ECAPA et silero-vad | sur processeur, **8 fils** | mesures, AF-28 et AF-42 |
| Durée d'un passage, silence qui coupe | 3 à 10 s, 300 ms : **à calibrer** | `config.yaml` |
| Ressemblance | accepté à 0,60, à écouter dès 0,45 : **à calibrer** | `config.yaml` |
| Silence dans un passage | 30 % au plus : trop serré, **à calibrer** | mesures, AF-42 |
| Références | 5 passages propres | `config.yaml` |
| Fréquence d'entraînement | **48 kHz décidé** pour le lot 2, pour les préentraînés présents ; `config.yaml` dit encore 40 000 | carte AF-42, 30/12/2026 |
| Entraînement | 24 Go libres exigés par le script d'essai ; bf16 mesuré | mesures, AF-28 |

Un seuil ne change qu'après `scripts/calibrate-voice.py` sur un vrai extrait, écoute et accord de Lucas. L'outil demande le nombre de personnes et accepte un son, pas seulement une vidéo.

## Échecs déjà rencontrés

- **ECAPA sur la carte** : 25 et 30 s contre 7 et 12 s sur processeur, et 107 °C. (mesures, AF-28)
- **ECAPA avec 24 fils** : 1,85 s au lieu de 0,06 s pour 5 s de son. (mesures, AF-42)
- **Deviner le nombre de personnes** : aucun des quatre seuils essayés ne trouve 3 personnes dans les deux groupes. (mesures, AF-28)
- **Silence plus long** : deux personnes se retrouvent dans un même passage ; 10 passages à deux voix sur 13 à 800 ms. Baisser la durée minimale perd moins. (mesures, AF-43)
- **Seconde voix courte** : la ressemblance moyenne d'un segment ne la voit pas ; des fenêtres de 1,5 s la voient 7 à 8 fois sur 10 dès 1 s. (mesures, AF-42)
- **Réverbération estimée** : fausse au-delà de 0,5 s, une phrase propre sur 12 signalée à tort. Elle demande une écoute, ne rejette jamais. (mesures, AF-42)
- **Gardien thermique aveugle 23 s** : son fil écrivait sur le disque pendant une sauvegarde de 1,3 Go. Rien n'écrit dans ce fil. (mesures, AF-28)
- **uv a téléchargé torch**, 1 059 Mo pour un plafond de 150 : toujours `--torch-from`, et coupure automatique posée avant. (mesures, AF-42)
- **ONNX Runtime** reste sur le processeur sous ROCm : « non testable », jamais « réussi ». (mesures, AF-42)
- **Reprise ratée d'Applio** : repart du modèle préentraîné sans erreur ; vérifier l'époque au journal. (mémoire de voix, AF-28)
- **`--resume`** fait confiance à `preparation.json` : refuser un fichier vide ou abîmé avant le premier vrai entraînement. À faire. (carte AF-42)
- **Passages de plus de 6,75 s** : Applio 3.7.2 les écarte sans avertir en mode « Skip » ; garder `cut_preprocess: Automatic`. (`config.yaml`)
- **Copies de `moteur-voix/`** dans le scratchpad : une des causes du disque plein du 30/12, qui a mis le site hors service environ 1 h 30. (carte AF-44)

## Non mesuré

- Vrai anime : cris, murmures, voix superposées, bruitages, génériques chantés ; japonais et français.
- Reconnaître quelqu'un d'un épisode à l'autre ; un vrai clip de 45 min ; la RAM de la séparation à 45 min.
- Qualité à l'oreille, à toutes les étapes. Entraînement en 48 kHz sur une vraie voix, en 40 kHz, en fp16.
- Synthèse Qwen3-TTS (AF-11) : jamais exécutée, programme pas installé. Estimation de 14 caractères par seconde : une hypothèse.
- Musique ACE-Step : un seul essai (AF-28), son non jugé (AF-13). Bruitages MMAudio : pas téléchargé (AF-19) ; poids interdits à l'usage commercial.
- Synchronisation labiale, côté son : rien. Une vraie coupure à 109 °C : jamais vue.
