---
name: controle-comptes-af36
description: Contrôle des comptes multiples (AF-36, 28/12/2026) — pièges de mesure et défaut ancien trouvé dans la page d'un film
metadata:
  type: project
---

Contrôle du 28/12/2026 des rôles admin et utilisateur : accepté, notes 5, 5, 4, 4, 4 (clarté, cohérence, finition, rapidité, usage Kling).

**Why:** plusieurs de mes essais auraient réussi ou échoué pour de mauvaises raisons.
**How to apply:**
- « Précédent » : la version allégée de Chromium ne garde jamais une page quittée. Sans témoin (`pageshow.persisted`), l'essai ne prouve rien.
- Horloge figée : des lignes à la même heure s'effacent au hasard. La faire avancer un peu à chaque essai.
- Avancer l'horloge de plus de 12 h ferme la session de la page : ce n'est pas un défaut.
- Échecs au même instant dans plusieurs serveurs indépendants : disque bloqué. Comparer les heures du journal des connexions avant de conclure.
- Un échec isolé peut cacher un vrai défaut ancien : la page d'un film restait figée (`films.tsx`). Le reproduire en retardant une réponse, sur l'ancienne et la nouvelle interface.

- Essai qui arrête le serveur juste après `goto` : attendre d'abord un élément de la page, sinon il échoue une fois sur beaucoup.

Voir [[controle-acces-af29]] et [[controle-films-af10]].
