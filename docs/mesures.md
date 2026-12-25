# Mesures

## llama-server avec Vulkan (AF-04, 25/12/2026)

llama.cpp b13708, RADV Mesa 25.2.8, RX 7900 XTX. Contexte de 4096 tokens, une seule requête à la fois.

Modèle de test : `Qwen3-1.7B-Q8_0.gguf` (1,83 Go, Apache 2.0), dans `/srv/models/llm/test`.

- Source : https://huggingface.co/Qwen/Qwen3-1.7B-GGUF, révision `90862c4b9d2787eaed51d12237eafdfe7c5f6077`
- SHA-256 : `061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`

Commande : `.venv/bin/python scripts/check-llama.py /srv/models/llm/test/Qwen3-1.7B-Q8_0.gguf 2.6`

- VRAM occupée : 129 Mo avant, 2491 Mo pendant, 129 Mo après l'arrêt.
- Prêt en 1,2 s. Vitesse : 283 tokens/s, médiane de 5 générations de 512 tokens (281 à 284).

Carte prise par un autre programme (essai avec un processus PyTorch de 24 à 25 Go) :

- Sans contrôle, llama-server démarre sans erreur, mais 1,5 Go passent en RAM : 23 tokens/s au lieu de 161 sur le même essai court (64 tokens, 4 requêtes possibles à la fois).
- Avec contrôle : refus avant le chargement si la carte est déjà prise, arrêt à la requête suivante si elle est prise en cours de route.

Ces chiffres ne disent rien de Qwen4-35B-A3B : à mesurer après AF-05.
