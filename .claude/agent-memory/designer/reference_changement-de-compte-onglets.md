---
name: changement-de-compte-onglets
description: Juger « autre compte » à l'uid et marquer aussi chaque onglet ; piège d'essai avec l'écran de connexion posé par-dessus l'app
metadata:
  type: reference
---
Vu le 29/12/2026 (AF-37) : quand un autre compte entre par un second onglet, le localStorage dit déjà « bon compte » au premier ; seul un repère dans son propre sessionStorage révèle qu'il est à l'ancien. Le nom ne suffit pas (compte recréé sous le même nom).
Piège d'essai : sous la Connexion posée par-dessus, l'app reste montée et ses liens sont « visibles » pour Playwright, et « Se connecter » devient « Connexion… » dès l'envoi. Attendre un élément propre au nouveau compte.
Voir aussi [[essais-designer]].
