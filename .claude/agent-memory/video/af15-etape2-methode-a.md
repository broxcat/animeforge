---
name: af15-etape2-methode-a
description: AF-15 étape 2 - ajout de personnages par Qwen-Image-Edit refusé à l'aveugle, automatique (0/15) et avec rectangle (1/15) ; le second angle de pièce par maquette 3D est bon (4/5)
metadata:
  type: project
---

Fini le 28/12/2026, sans troisième mode. Notes à l'aveugle : automatique 0 essai accepté sur 15, semi-automatique 1 sur 15, aucune image choisie par le code acceptée. La pièce sous deux angles (maquette calculée, `scripts/piece.py`, puis nettoyée par le modèle) : 4 sur 5.

- Ce qui fait refuser : identité (chignon, bottes, grain de beauté absent ou double) et teint au-dessus de 9. Le côté « collé » n'a jamais refusé seul une image de la première série.
- Le code ne voit ni la coiffure, ni un objet qui flotte, ni un meuble prolongé : son choix ne remplace pas l'œil.
- Travailler dans une découpe agrandie tient mieux la place, l'échelle et la pièce que l'image entière. Il faut alors réécrire le texte : ne rien nommer que la découpe ne montre pas, sinon le modèle le dessine (feu, second bureau).
- Un bord fondu efface ce qui le touche : tête transparente, ombre coupée. Contrôler que tête et ombre restent loin du bord.
- Mannequin gris peint : suivi. Gros plan du visage en troisième référence : seconde tête possible. Une courbe par couleur rosit la peau.

**Why:** Lucas a accordé 2 h de carte (4 330 s prises) pour savoir si cette voie valait un développement ; elle ne passe pas le contrôle.
**How to apply:** ne pas reproposer cette méthode sans idée nouvelle sur l'identité et le teint. Détails dans docs/mesures.md. Voir [[af15-references-lecons]].
