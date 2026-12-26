---
name: audit-af27-depart
description: Notes de départ de l'interface AF-27 lot A (25/12/2026) et pièges rencontrés en testant
metadata:
  type: project
---

Notes de départ du 25/12/2026, avant corrections : clarté 3, cohérence 3, finition 2, rapidité 3, usage Kling 3.

**Why:** Lucas veut comparer avant et après ; un point sous 4 fait refuser le lot.
**How to apply:** reprendre ces notes comme base du verdict suivant. La copie figée de l'ancienne interface était dans un dossier temporaire : pour la refaire, compiler `web/` au commit 2f7562d.

Pièges : la politique de sécurité de la page interdit `wait_for_function` de Playwright (eval) ; utiliser `Camera.until`. Les captures « avant » viennent de `tests/e2e/captures.py` : ne pas changer ses données tant que la comparaison n'est pas finie.

Deuxième contrôle, 25/12/2026 vers minuit : clarté 4, cohérence 4, finition 3, rapidité 4, usage Kling 4. Refusé : la barre de création change de taille sans animation (`test_barre_animee`).

Une règle `animation` présente dans le CSS ne prouve rien : si React garde le même élément, elle ne rejoue pas. Mesurer avec `animationstart` ou image par image.

Troisième contrôle, 26/12/2026 vers 00 h 20 : clarté 4, cohérence 4, finition 4, rapidité 4, usage Kling 4. Accepté en simulation, sans défaut majeur ouvert. Restent mineurs : une iframe cachée laissée par téléchargement ZIP, contour de focus carré sur la ligne de la barre compacte.

Une capture qui fait défiler l'Accueil doit attendre les tuiles (`Camera.feed`), sinon la page est trop courte et le cadrage change.
