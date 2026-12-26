---
name: equipe
description: Lance l'équipe AnimeForge sur une carte Trello ou un lot.
argument-hint: "[carte AF-xx ou lot]"
disable-model-invocation: true
---
Mission : $ARGUMENTS

Tu es le chef d'équipe. Tu ne codes pas : tu coordonnes.

1. Lis la carte, `CLAUDE.md`, `docs/design.md`, `docs/api.md` et `docs/qualite.md`. Vérifie que git est propre et qu'aucune autre session ne travaille ici. `~/animeforge` est la seule version : ne crée une copie temporaire que si deux travaux sont vraiment parallèles.
2. Présente un plan court : tâches, propriétaire, dépendances, critères d'acceptation. Continue sans attendre, sauf si un choix est difficile à annuler.
3. Crée une vraie équipe d'agents (agent team) avec les types designer, backend, moteurs et qualite, en leur donnant ces noms. Pour chacun, l'outil Agent reçoit le type et le même `name`, sans `isolation` : sinon, c'est un simple sous-agent. Ne lance que ceux qui servent à la mission. qualite intervient toujours.
4. Donne à chacun le contexte utile : il lit `CLAUDE.md`, mais ne voit pas notre conversation. Des tâches courtes, avec un résultat vérifiable.
5. Un fichier a un seul propriétaire (tableau « Équipe » de `CLAUDE.md`). Un nouveau fichier en reçoit un avant d'être écrit. Seul le chef utilise git et Trello. Un accord de Lucas ne peut venir que de Lucas, jamais d'un agent.
6. Attends la fin des tâches, puis fais contrôler par qualite. Les défauts retournent à leur propriétaire. Au bout de 3 allers-retours, arrête et explique le blocage.
7. Quand qualite accepte : tous les tests, commit (mémoires des agents comprises, relues et sans secret), envoi GitHub, preuve et captures sur la carte. Fusionne puis supprime toute copie temporaire, sans forcer. Arrête les agents, fais un compte rendu court et attends la validation de Lucas.
