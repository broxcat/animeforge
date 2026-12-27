---
name: af15-references-lecons
description: Leçons de l'essai AF-15 (planches de référence, Qwen-Image-Edit) - ce qui marche pour corriger une image, et pourquoi la méthode C est écartée
metadata:
  type: project
---

Essai du 26 et 27/12/2026. Poser le repère sur l'image avant la passe (ceinture peinte, objet effacé) marche mieux que l'écrire : après une consigne seule, la ceinture de p1 restait par-dessus le manteau. Une consigne trop littérale crée des objets (« both ends disappear under the coat » a donné des bandes de tissu). Un petit détail latéral (grain de beauté) est mal suivi : le poser à la main après la passe. C (léger passage d'Anima à 0.2 ou 0.3) tache les aplats et change la couleur des yeux.

Étape 1 (27/12/2026) : faire redessiner le personnage seul sur un fond uni gris, puis le poser sur la pièce d'origine, a ÉCHOUÉ au test des cinq images : le redessin change la pose, et le collage troue visages et bras (0 image acceptée sur 5 par qualite à l'aveugle ; j'en croyais une bonne, chignon absent et carnet changé m'avaient échappé : comparer chaque accessoire à la planche). Le premier ajout était souvent bon. Les contrôles du code acceptaient ces images : toujours regarder. Ne pas nommer ce qu'on ne veut pas (« watch », « wristwatch », « empty » sont dessinés ou exécutés). Deux planches en référence pour une correction : le modèle rend la planche.

**Why:** plusieurs passes perdues à reformuler ce qu'un rectangle peint réglait en une fois.
**How to apply:** une seule graine par méthode : indication, pas preuve. Le choix de la méthode appartient à Lucas. Voir [[epreuves-comfyui-cache]].
