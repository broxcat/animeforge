---
name: af42-uv-torch-telechargement
description: uv peut télécharger la roue torch ROCm entière pendant un simple calcul de versions - recette hors ligne qui marche, coupure réseau automatique
metadata:
  type: project
---

Le 30/12/2026 (AF-42), un `uv pip compile` avec torch 2.14.1+rocm7.2 a reçu 1 059 Mo, pour un plafond de 150 Mo fixé par Lucas : pas de métadonnées séparées pour cette roue, donc uv la télécharge. Reprise le même jour sans réseau : verrou, installation et deux smoke tests réussis, 78,6 Mo reçus en tout.

Ce qui a marché :
- `UV_OFFLINE=1`, plus `unshare -cn` : aucun réseau possible, carte accessible, identité forge gardée. Applio a besoin de la boucle locale : l'activer avec `--keep-caps`, puis retirer les droits.
- `UV_CONFIG_FILE` avec des `dependency-metadata` lues dans les METADATA installées ; `UV_FIND_LINKS` vers les roues locales.
- Page d'index absente du cache (triton-rocm) : une page HTML lue par curl, servie en 127.0.0.1, mise en cache par uv, puis `UV_INDEX` vers la même adresse.
- Piège : si le cache d'uv a déjà la page PyPI d'un paquet, il préfère l'adresse distante à la roue locale et échoue hors ligne. Écarter `simple-v28/pypi`.

**Why:** le plafond était une condition de l'accord de Lucas, dépassée en deux minutes sans alerte.
**How to apply:** avant toute commande réseau sous plafond, poser l'arrêt automatique, pas une mesure après coup ; `02_setup.py --relock` en ligne peut refaire l'incident. Voir [[af28-page-voix]].
