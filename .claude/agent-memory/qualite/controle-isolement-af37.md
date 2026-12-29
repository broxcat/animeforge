---
name: controle-isolement-af37
description: Contrôle final d'AF-37 (29/12/2026) — refus pour un site figé par des imports simultanés, puis accord après correction ; comment rejouer un retour arrière avec les vrais chemins
metadata:
  type: project
---

Refusé, puis accepté après correction, le 29/12/2026. Au premier contrôle : aucun accès croisé trouvé, mais 60 imports simultanés d'un utilisateur figent le site 15 s pour tous. L'attente de décodage occupe les fils du serveur.

**Why:** les essais d'isolement étaient tous verts ; le défaut venait de la protection elle-même. Une limite qui fait attendre dans un fil partagé devient une panne.
**How to apply:**
- Devant toute limite « N à la fois », mesurer ce que vivent les autres comptes pendant l'attente, avec plus de 40 demandes et un témoin de simples lectures.
- Retour arrière à la lettre : `unshare -m -n -c --keep-caps`, puis monter les copies jetables sur les vrais chemins (dépôt, projets, accès, sauvegardes, /etc/systemd/system) et vérifier un témoin avant toute commande. Faux `sudo` et `systemctl` dans le PATH. `install-web.sh` tourne alors tel quel, ports 8443 et 8080 compris.
- pip sans réseau : `PIP_NO_BUILD_ISOLATION=0` (la valeur est inversée).
- La copie de `/srv/projects` contient les images privées de Lucas : la supprimer à la fin, et prendre les captures sur des données d'essai.
- Lucas a accepté le 29/12/2026 l'écart de 0,01 ms et les flottements sous charge ; liste dans docs/qualite.md.
- Un échec sous charge n'est pas toujours de la lenteur : lire le journal des requêtes avant de le classer.

Suite de [[preparation-isolement-af37]].
