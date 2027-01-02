---
name: controle-agrandir-page-af35
description: AF-35 phase B - défauts de la page Agrandir trouvés en simulé puis sur la carte (02/01/2027), et pièges de mes essais et de mes mesures
metadata:
  type: project
---

Trouvés en simulé le 01/01/2027, tous invisibles aux tests des auteurs :
- Toute sortie .mkv refusée par le contrôle du moteur : sans cadence écrite dans le fichier, ffprobe la devine sur des instants arrondis à la ms.
- `frames_done: null` avant le premier morceau : la page disparaît au lancement. L'API et la page étaient justes chacune de son côté.
- Température envoyée à un utilisateur par l'événement en direct, alors que la réponse de l'API la cachait : lire aussi le flux d'événements.

**Why:** chaque partie passait ses propres tests ; seul l'assemblage montrait le défaut.
**How to apply:** ouvrir la vraie page sur le vrai serveur dès que les deux existent, sans attendre la fin de l'assemblage. Voir [[controle-agrandissement-af35]].

Pièges de mes essais :
- Une faute volontaire peut rester cachée si quatre contrôles se recouvrent : les retirer tous, sinon on croit l'essai aveugle.
- Retenir une réponse se fait par un script dans la page ; `route.fetch` suivi d'une attente bloque Playwright.
- Après une lecture, attendre 1,5 s avant de comparer les deux côtés : le décodage sur processeur est lent.
- Un film annulé n'est pas remboursé (règle AF-38), une image et un agrandissement non commencés le sont.

Sur la carte : `tests/e2e/instance.py` remplace les capteurs de température par des faux. Ne jamais y mettre le vrai moteur sans un lanceur qui remet les vrais capteurs, et le vérifier avant le premier calcul.

Sur la carte, le 02/01/2027, refus pour deux défauts majeurs :
- Un seul `fsync` de 8 Go en fin d'assemblage fige les écritures des deux disques, donc le site, jusqu'à 75 s. La protection contre la coupure de courant a créé ce gel.
- Taille annoncée sans tenir compte du modèle : jusqu'à +53 % en 4K.

Mes erreurs, à ne pas refaire :
- J'ai annoncé +70 % en comparant à une annonce gardée d'avant la correction. Redemander l'annonce à la version contrôlée.
- Mon suivi est tombé deux fois et le calcul a continué sans veilleur : lancer le veilleur dans un programme séparé (`garde.py`), pas dans celui qui mesure.
- Essais d'écriture de plusieurs Go : ils usent le stockage commun de l'hôte, que `df` ne montre pas. En faire le moins possible, et ailleurs que sur disque (`/dev/shm`).
- `episode1.mkv` est une mire bruitée, pas un épisode : sa taille de sortie ne dit rien d'un vrai épisode.

Pointes de puissance jusqu'à 544 W malgré la limite de 272 W, surtout avec un modèle léger de 832x480 vers la 4K. Lien avec la coupure du 01/01/2027 non prouvé.

Pièges du 02/01/2027, après le refus :
- Le dossier de travail change pendant mes essais : les lancer sur une copie de `src/` en mémoire (`PYTHONPATH`), et l'interface compilée à part.
- Le moteur piloté de `instance.py` hérite du vrai moteur simulé : une méthode du même nom ajoutée par video donnait des erreurs 500 partout. Lire la trace du serveur avant de parler de défaut.
- AF-44 : une réserve d'essai minuscule est toujours « à moins de 10 Go », donc rien n'y part ; la remettre grande après le refus.
- Chaque Go écrit dans un bloc neuf remplit la réserve de l'hôte, même effacé ensuite, jusqu'au `fstrim` fait sur l'hôte : le compter dans un plan d'essais.
