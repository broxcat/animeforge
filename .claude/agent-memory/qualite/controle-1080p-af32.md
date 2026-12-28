---
name: controle-1080p-af32
description: Contrôle AF-32 (28/12/2026) - images 1080p, refus pour la phrase d'attente puis accord ; tuile fantôme après annulation et piège du cache de ComfyUI
metadata:
  type: project
---

Premier contrôle du 28/12/2026 refusé : pour un 1080p 21:9 (24,3 Go exigés sur 25,15 libres), la phrase d'attente trompait. Second contrôle le même jour : accepté, phrase et annulation corrigées. La vraie carte n'a servi qu'au premier.

Défaut mineur laissé ouvert, plus ancien que ce lot : annuler dans les millisecondes où le calcul finit peut laisser une tuile « En attente » jusqu'au rechargement (`cancel_one` annonce l'image hors du verrou, donc parfois après son retrait).

**Why:** les essais de backend passent par l'API et ne voient pas ce que la page garde à l'écran ; seul le nombre de tuiles comparé à la base l'a montré.
**How to apply:** pour toute course, répéter l'action des dizaines de fois autour de la fin, puis comparer base, fichiers et page. Si le défaut est corrigé, retirer les deux `page.reload()` de `tests/e2e/test_annulation.py`. Pour « même graine, même fichier », calculer une autre image entre les deux : refaite aussitôt, elle revient en 0,8 s du cache de ComfyUI. Voir [[controle-films-af10]] et [[controle-images-af15]].
