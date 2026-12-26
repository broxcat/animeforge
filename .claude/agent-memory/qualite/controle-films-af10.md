---
name: controle-films-af10
description: Contrôle complet d'AF-10 le 26/12/2026 (films) - accord sur la partie simulée, défauts trouvés et pièges de contrôle
metadata:
  type: project
---

Verdict du 26/12/2026 sur gel-6 : accepté. 427 essais de bout en bout réussis, retour à l'ancien code prouvé dans les deux sens (version antérieure du même jour). Coupures sur la vraie carte prouvées par moteurs, relevé brut relu : `/srv/projects/af10/reprise-reelle`.

Non expliqué : « cadence irrégulière » sur un clip simulé, vu une seule fois. `films.check_video` garde maintenant le fichier fautif et ses écarts (`ANIMEFORGE_E2E_FAUTIFS`).

Trouvés puis corrigés : une boîte de correction ouverte effaçait ce qu'un autre onglet avait changé ; la page sautait à l'ancien film après « Refaire la vidéo » ; annonce fausse en « Sans arrêt » ; focus caché derrière la barre du film à 390 px ; « 5 minutes » par vidéo, démenti par nos mesures.

**Why:** aucun de ces défauts n'apparaissait dans les suites de backend et de designer ; ils venaient du parcours complet et de films plus grands que les 3 plans simulés.
**How to apply:** comparer chaque durée affichée à `docs/mesures.md`, chargement compris ; ouvrir les boîtes à deux onglets ; contrôler avec 10 plans et des textes longs. Un relevé de focus trop rapide donne de faux « visible à 0 % » : mesurer la position avant de conclure. Relever les empreintes avant et après chaque suite : le code « figé » a changé quatre fois pendant ce contrôle. Voir [[preparation-films-af10]].
