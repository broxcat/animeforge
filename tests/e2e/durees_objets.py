"""Durée des réponses : objet d'un autre compte contre objet inexistant. À lancer seul, machine calme.

    python tests/e2e/durees_objets.py [ESSAIS_PAR_CAS]

Deux inexistants différents servent de témoin : leur écart est le bruit de la mesure. Ordre mélangé, une connexion neuve par essai.
"""

import json
import os
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from instance import HOST, Instance
from monde import UNKNOWN, build
from test_isolation import PNG, put

OTHER = {**UNKNOWN, "project": "20200102-000000-0001", "home": f"defaut-{'1' * 32}", "media": "ba9876543210", "made": "ba9876543210",
         "character": "ba9876543210", "token": "1" * 32}
ASKS = [("GET", "/api/media/<media>", None), ("GET", "/api/media/<made>/file", None), ("GET", "/api/media/<media>/thumb", None), ("PATCH", "/api/media/<media>", {"favorite": True}),
        ("GET", "/api/media?after=<media>", None), ("GET", "/api/media?project=<project>", None), ("GET", "/api/media/archive/<token>", None),
        ("POST", "/api/media/delete", {"ids": ["<media>"]}), ("POST", "/api/media/downloads", {"ids": ["<media>"]}), ("POST", "/api/media/move", {"ids": ["<mon-media>"], "project": "<project>"}),
        ("GET", "/api/projects/<project>", None), ("DELETE", "/api/projects/<film>", {}), ("POST", "/api/imports?name=x&project=<project>", PNG),
        ("PUT", "/api/characters/<character>", {"name": "x", "description": "y", "portrait": None}), ("DELETE", "/api/characters/<character>", {})]


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    with tempfile.TemporaryDirectory(prefix="animeforge-durees-") as folder, Instance(Path(folder) / "site") as site:
        _, ana, bob = build(site)
        cases = {"autre": bob.ids, "inconnu": UNKNOWN, "témoin": OTHER}
        order = [(n, name) for n in range(len(ASKS)) for name in cases for _ in range(count)]
        random.Random(37).shuffle(order)
        took, codes = {key: [] for key in order}, {}
        for n, name in order:
            method, path, body = ASKS[n]
            sent = put(body, ana.ids, cases[name])
            link = site.link(ana.source)
            link.connect()
            start = time.perf_counter()
            link.request(method, put(path, ana.ids, cases[name]), sent if isinstance(sent, bytes) else sent is not None and json.dumps(sent) or None,
                         {"Host": f"{HOST}:{site.port}", "Origin": site.url, "Content-Type": "application/json", "Cookie": ana.cookie})
            reply = link.getresponse()
            reply.read()
            took[n, name].append((time.perf_counter() - start) * 1000)
            link.close()
            codes.setdefault(n, set()).add(reply.status)
    print(f"{count} essais par cas, charge {os.getloadavg()[0]:.1f}")
    dice = random.Random(1)
    for n, (method, path, _) in enumerate(ASKS):
        def gap(a, b):
            one, two = took[n, a], took[n, b]
            many = sorted(statistics.median(dice.choices(one, k=count)) - statistics.median(dice.choices(two, k=count)) for _ in range(1000))
            return statistics.median(one) - statistics.median(two), many[5], many[994]  # intervalle à 99 % : quinze routes comparées
        real, noise = gap("autre", "inconnu"), gap("témoin", "inconnu")
        mark = "ÉCART" if real[1] > 0 or real[2] < 0 else "  -  "
        print(f"{mark} {method:6} {path:38} {codes[n]} {statistics.median(took[n, 'inconnu']):6.2f} ms, écart {real[0]:+.2f} [{real[1]:+.2f} ; {real[2]:+.2f}], témoin {noise[0]:+.2f} [{noise[1]:+.2f} ; {noise[2]:+.2f}]")


if __name__ == "__main__":
    main()
