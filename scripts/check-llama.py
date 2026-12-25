#!/usr/bin/env python3
"""Mesure llama-server sur la vraie carte : VRAM avant, pendant et après, vitesse, réponse.

.venv/bin/python scripts/check-llama.py MODELE.gguf VRAM_NECESSAIRE_EN_GO
"""

import statistics
import sys
import tempfile
import time
from pathlib import Path

from animeforge.config import Settings
from animeforge.gpu import GpuArbiter
from animeforge.llama import LlamaServer
from animeforge.vram import read_vram

QUESTION = "Décris en deux phrases une héroïne d'anime qui court sur les toits au crépuscule. /no_think"


def used(moment):
    print(f"VRAM {moment:<18} {read_vram().used / 1e6:8.0f} Mo occupés")


def main():
    settings = Settings()
    model, needed = Path(sys.argv[1]), int(float(sys.argv[2]) * 1e9)
    with GpuArbiter(settings.gpu_lock), tempfile.TemporaryDirectory() as folder:
        server = LlamaServer(settings.llama_server, model, needed, Path(folder) / "llama.log",
                             settings.llama_port, ["--ctx-size", "4096", "--parallel", "1"])
        used("avant")
        started = time.monotonic()
        with server:
            print(f"prêt en {time.monotonic() - started:.1f} s")
            reply = server.request("/v1/chat/completions", {
                "messages": [{"role": "user", "content": QUESTION}], "max_tokens": 200,
                "temperature": 0.7, "seed": 1})
            # Longueur fixe, répétée : une réponse courte ne donne pas une vitesse fiable.
            speeds = [server.request("/completion", {
                "prompt": "Il était une fois", "n_predict": 512, "ignore_eos": True, "seed": n,
            })["timings"]["predicted_per_second"] for n in range(5)]
            used("pendant")
        used("après l'arrêt")
    print(f"vitesse : {statistics.median(speeds):.0f} tokens/s (médiane de 5 x 512 tokens, "
          f"de {min(speeds):.0f} à {max(speeds):.0f})")
    print("réponse :", reply["choices"][0]["message"]["content"].strip())


if __name__ == "__main__":
    main()
