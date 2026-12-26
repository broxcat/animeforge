---
name: controle-acces-af29
description: Pièges rencontrés en contrôlant la connexion et HTTPS (AF-29, 26/12/2026)
metadata:
  type: project
---

Premier contrôle AF-29 du 26/12/2026 : accepté, notes 5, 4, 4, 4, 4 (clarté, cohérence, finition, rapidité, usage Kling).

**Why:** ces pièges ont donné de faux échecs ou failli toucher à des dossiers interdits.
**How to apply:**
- Lancer une copie figée écrit des `.pyc` dedans : mettre `PYTHONDONTWRITEBYTECODE=1`.
- « Figé » ne suffit pas : vérifier les empreintes juste avant les suites, et chercher un gel plus récent.
- Au clavier ou en capture sur Compte, attendre un champ : `main` existe avant les données.
- `install-web.sh` et le script de retour ne s'exécutent qu'en réseau isolé avec de faux `sudo` et `systemctl`, et avec l'accord du chef.
- Un essai à blanc ne remplace pas l'essai « à la lettre » : la commande de secours affichée n'était pas dans le PATH.

Voir [[audit-af27-depart]].
