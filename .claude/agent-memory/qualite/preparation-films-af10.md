---
name: preparation-films-af10
description: Essais de films AF-10 préparés le 26/12/2026 pendant le codage - pièges de l'instance et ce qui reste à juger
metadata:
  type: project
---

Essais de films écrits et réussis en simulation le 26/12/2026, sur du code encore en mouvement. Ce n'est pas un verdict : aucune note donnée, aucun essai avec les vrais moteurs, aucune capture regardée.

**Why:** le chef rappelle qualite pour le contrôle complet ; une réussite simulée ne vaut pas la carte.

**How to apply:**
- Tout relancer sur le code figé, puis suivre la section 9 de `docs/qualite.md`, colonne « Carte » comprise.
- Un essai qui échoue pendant que backend écrit peut venir d'un fichier modifié entre-temps : relancer avant d'annoncer.
- Le dossier temporaire de la session est commun à tous les agents : sous-dossier à son nom, sinon effacements croisés.
- La commande `animeforge` sur un film d'essai, service arrêté, charge les vrais modèles : passer par `tests/e2e/terminal_essai.py`.
- Point de clarté à regarder : dans Générer, « File arrêtée » sans la cause, visible seulement dans la file.

Voir [[controle-nettoyage-af31]] et [[audit-af27-depart]].
