---
name: controle-voix-phase2-af42
description: Contrôle AF-42 phase 2 (séparation, découpage, voix dans la file) du 30/12/2026 - refus puis accord au 2e contrôle ; pièges de méthode
metadata:
  type: project
---

Refusé le 30/12/2026 : `09_train.py` sans `--dataset` lit `data/05_dataset`, où `refuse_test_data` ne voit pas un recouvrement avec test/. File, base, reprise et exclusion : bonnes.

Accepté au second contrôle le même jour : contenu (SHA-256) contrôlé partout, `--resume` compris. Restent deux trous mineurs : liste `files` vide, null ou raccourcie à la main dans `preparation.json` ; scène renommée avant son premier passage dans 06 puis remplacée. Reprise réelle d'Applio jamais essayée.

Pièges à retenir :
- La carte ne sert pas : copier `moteur-voix/scripts` et `config`, lier `.venv-prep` et `models`, fabriquer une séparation « finie » à partir d'une scène propre. Un faux ComfyUI est obligatoire, sinon la reprise de la carte parle au vrai.
- Une assertion dans un faux moteur est avalée par la file, qui la prend pour un échec de scène : l'essai d'annulation passait quoi qu'il arrive.
- Les essais voix passaient encore sans aucun refus dans `09_train.py` : toujours essayer l'erreur volontaire, et toujours avec un témoin non modifié (une copie incomplète fait croire que tout est détecté).
- L'extrait de l'essai perd 10 % de la parole ; mes scènes de LibriSpeech, 17 à 49 %, à cause des pauses de plus de 300 ms.
- Comparer deux manifestes par leur contenu : un ancien manifeste mis à niveau n'a pas ses champs dans le même ordre.
- Voix d'essai clonées de la même scène : les répliques de test de l'une valent pour l'autre, les isoler entre deux cas.
- `test_isolation_base.py` lit les vrais fichiers : une image supprimée par Lucas le faisait échouer, corrigé.

**Why:** un résultat correct sur l'extrait de l'auteur ne dit rien des autres voix, et un essai vert ne prouve rien sans erreur volontaire.
**How to apply:** au prochain contrôle, rejouer ces cas d'abord. Voir [[controle-moteur-voix-af42]].
