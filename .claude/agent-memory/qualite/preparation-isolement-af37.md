---
name: preparation-isolement-af37
description: Essais d'isolement par compte (AF-37, préparés le 29/12/2026, sans verdict) — pièges de mesure et façon de prouver que les essais trouvent les fuites
metadata:
  type: project
---

Phase 1 du 29/12/2026 : essais écrits d'après le contrat, éprouvés sur des copies figées du code en cours. Pas de verdict.

**Why:** plusieurs essais auraient réussi ou échoué pour une mauvaise raison.
**How to apply:**
- Défauts volontaires : douze, un par copie du code, tous trouvés. À refaire sur le code figé, sinon un essai vert ne prouve rien.
- `strace inject ... when=N` compte chaque appel système à part : une liste d'appels ne va jamais jusqu'à la fin. Un appel à la fois.
- Cache du navigateur : `fetch(url, {cache: 'only-if-cached', mode: 'same-origin'})` retrouve les images du compte parti, même quand l'écran et le stockage sont vides.
- Session finie : la page de l'ancien compte reste sous la Connexion. Attendre le nouveau nom dans le stockage avant de naviguer.
- `tests/conftest.py` vaut aussi pour `tests/e2e` : ses variables d'environnement passent aux serveurs d'essai.
- Un champ manquant dans une réponse (`uid`) a fait échouer une quarantaine d'essais sans rapport apparent : chercher la cause commune d'abord.

Voir [[controle-comptes-af36]] et [[controle-nettoyage-af31]].

**Repères d'écran :** l'ancienne page reste sous la Connexion. Un lien commun aux deux rôles ou la disparition de « Se connecter » ne prouvent pas l'entrée ; attendre le nom gardé dans le navigateur (`connected`).
**Temps :** l'ouverture d'un espace suit l'horloge monotone : `site.elapse`, pas `site.later`.
**ZIP unique :** la course ne se voit qu'avec des demandes simultanées, et pas à chaque fois ; répéter l'essai avant de conclure.
