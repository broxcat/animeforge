---
name: controle-page-voix-af43
description: Contrôle de la page Voix (AF-43, lot 1), 31/12/2026 ; six défauts corrigés, vrai moteur éprouvé par la page, lot accepté, pièges de mes essais
metadata:
  type: project
---

Accepté le 31/12/2026 après un premier refus (preuve du vrai moteur manquante). Par la page : processus mort 0,14 s après l'annulation, VRAM rendue en 0,39 s.

**Why:** l'instance simulée ne se comporte pas comme le vrai moteur voix sur deux points : processus réel, et coupure thermique (le vrai ne relance jamais seul).
**How to apply:** pour un prochain contrôle d'écran ou de voix :
- À 390 px, `innerWidth` grandit avec une page qui déborde : comparer `scrollWidth` à `screen.width`. Mes essais étaient aveugles depuis le début ; vu seulement en regardant les captures.
- Travailler sur une copie figée de `src/` (`PYTHONPATH`) : un fichier modifié par backend en pleine série donne de faux échecs.
- `rmtree` et `unlink` ne suivent pas un lien final : pour éprouver une suppression, mettre le lien sur un dossier parent.
- `test_isolation_base.py` copie une vraie base : relancé par erreur avec « tous les e2e » malgré la consigne. Il est maintenant sauté sans `ANIMEFORGE_E2E_VRAIE`.
- `lancer.py` refuse plus de 121 parts : deux moitiés.
- Demander le créneau de la carte dès le début du contrôle, pas à la fin.
- Coupure thermique d'une étape de voix : créer `DOSSIER/protege`, sinon l'instance relance seule et l'essai prouve le contraire de la règle.
- Vrai moteur : l'interface ne répond que sous l'adresse du certificat ; écouter sur 127.0.0.1 et ajouter `--host-resolver-rules` à Chromium. « Annuler les calculs » demande une confirmation.
- Pendant un créneau, le vrai site attend la carte et réessaie toutes les 30 s ; son journal écrit « en échec », mais la demande reste en file.
- Les réponses des autres agents n'arrivent qu'à la fin de mon tour : rendre la main plutôt qu'attendre en boucle.

Voir [[controle-voix-phase2-af42]] et [[accord-liste-fichiers]].
