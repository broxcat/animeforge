---
name: controle-nettoyage-af31
description: Contrôle AF-31 (suppression automatique) - le défaut trouvé, et les pièges qui font réussir un essai pour rien
metadata:
  type: project
---

Un défaut bloquant trouvé le 26/12/2026 puis corrigé : un fichier remplacé après l'annonce partait sans avoir été annoncé.

**Why:** principe de Lucas : au doute, garder, car une suppression ne se rattrape pas.

**How to apply:** un essai de suppression peut réussir sans rien éprouver. Trois causes rencontrées : images d'exemple à plusieurs liens physiques (refusées), modèle encore chargé 5 minutes après une création, durée d'avertissement non écoulée. Toujours vérifier que la suppression a bien lieu une fois l'obstacle levé. Une mutation qui survit n'est pas forcément un trou : chercher d'abord la seconde protection. Voir [[controle-doc-af30]].
