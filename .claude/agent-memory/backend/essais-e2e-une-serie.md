---
name: essais-e2e-une-serie
description: Les essais tests/e2e ont des ports fixes ; une seule série à la fois, chacune dans son --basetemp
metadata:
  type: feedback
---

Lancer une seule série `tests/e2e/` à la fois, avec son propre `--basetemp`, et ne jamais en démarrer une avec `&` dans un appel ordinaire (utiliser `run_in_background`).

**Why:** pendant AF-38 (30/12/2026), deux séries sur le même dossier et les mêmes ports (8381, 8382, 8743, 8744) ont produit 272 erreurs et de faux échecs, que le chef a dû démêler.

**How to apply:** les fichiers `tests/test_*.py` se répartissent en parts parallèles ; les fichiers e2e, non. La suite e2e complète dépasse 10 minutes : la lancer en arrière-plan.
