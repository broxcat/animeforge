---
name: essai-uv-roues-factices
description: essais avec le vrai uv et un index local - des roues factices au contenu identique sont confondues entre paquets (échec une fois sur quelques-unes)
metadata:
  type: project
---

uv reconnaît une roue à son empreinte : deux fausses roues aux mêmes octets mélangent leurs dépendances, au hasard de l'ordre des réponses (AF-42, `tests/test_voix_engine.py`, dépendance `triton-rocm` absente du verrou une fois sur trois).

**Why:** l'essai passait seul et échouait dans la suite ; `RUST_LOG=uv=debug` l'a montré.
**How to apply:** donner à chaque paquet factice un contenu distinct, et répéter un essai de ce genre une dizaine de fois.
