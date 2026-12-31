---
name: essais-designer
description: Pièges rencontrés en testant l'interface pendant que l'équipe travaille (dossier temporaire partagé, focus retardé, static absent)
metadata:
  type: feedback
---
Travailler dans un sous-dossier à soi du dossier temporaire, et préparer les changements dans une copie de web/ avec une instance qui sert ce static-là.
**Why:** le dossier temporaire est commun à tous les agents (un script du même nom y a été écrasé le 25/12/2026), et src/animeforge/static est servi en direct par le service de Lucas : une compilation y est visible aussitôt.
**How to apply:** le dossier static doit exister avant de démarrer le serveur, sinon page vide. Ne pas poser le focus avec setTimeout : un test au clavier rapide l'attrape parfois ; utiliser flushSync. Relancer tests/e2e plusieurs fois avant de conclure.
Vu le 30/12/2026 (AF-38) : Playwright refuse de cliquer un bouton `aria-disabled` (il faut `force=True`). Pour un prix changé « entre l'affichage et le clic », changer le prix dans `page.route` juste avant `continue_()` : sinon le direct met l'écran à jour avant le clic. `Instance` ouvre aussi un port HTTP, port moins 363 : le déplacer si une plage est imposée.
Vu le 31/12/2026 (AF-43) : la limite de débit du navigateur (CDP) n'a pas ralenti les envois vers l'instance locale. Pour voir un envoi en cours, le couper ou le reprendre, retarder les morceaux avec `page.route`. Une API factice à qui l'on donne un mode inconnu répond comme d'habitude : regarder la capture, pas seulement l'absence d'erreur.
