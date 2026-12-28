"""Durée d'une connexion refusée : identifiant connu, inconnu ou malformé. À lancer seul, sans autre essai en parallèle.

    python tests/e2e/durees.py [ESSAIS_PAR_CAS] [--adresses | --etats]

--adresses : identifiant connu ou inconnu, depuis une adresse déjà connectée ou neuve.

--etats : mot de passe faux, inconnu, désactivé et provisoire expiré (avec leur bon mot de passe), supprimé.

Ordre mélangé, une connexion neuve par essai, horloge avancée pour ne jamais tomber sur une attente.
"""

import json
import os
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

from comptes import SECRET, Admin
from instance import HOST, USER, Instance

CASES = {"connu": USER, "inconnu": "personne", "vide": "", "long": "n" * 5000, "accents": "éèà" * 20, "nul": "a\0b", "liste": ["a"], "absent": None}


def main():
    global CASES
    places = "--adresses" in sys.argv
    numbers = [int(a) for a in sys.argv[1:] if a.isdigit()]
    count = numbers[0] if numbers else 150
    source = {}
    if places:
        CASES = {"connu": USER, "inc.": "personne", "connu/n": USER, "inc./n": "personne"}  # /n : adresse neuve
        source = {name: "127.0.0.99" if name.endswith("/n") else "127.0.0.98" for name in CASES}
    states = "--etats" in sys.argv
    if states:
        CASES = {"connu": USER, "inconnu": "personne", "désact.": "desactive", "expiré": "expire", "supprimé": "supprime"}
    order = [name for name in CASES for _ in range(count)]
    random.Random(29).shuffle(order)
    took = {name: [] for name in CASES}
    with tempfile.TemporaryDirectory(prefix="animeforge-durees-") as folder, Instance(Path(folder), empty=True) as site:
        right = {}
        if places:
            site.token(source="127.0.0.98")
        if states:
            admin = Admin(site)
            for what, name in (("désactiver", "desactive"), ("supprimer", "supprime")):
                admin.act(what, admin.user(name)[0], name)
            right = {"désact.": SECRET, "supprimé": SECRET, "expiré": admin.create("expire")[1]}
        for i, name in enumerate(order):
            if places:
                site.later(4_000 * (i + 1))  # reste sous 90 jours : l'adresse demeure connue
            elif i % 4 == 0:
                site.later(100_000 * (i // 4 + 8))  # au-delà de sept jours : le provisoire a expiré
            body = {"password": right.get(name, "faux mot de passe"), "remember": False}
            if CASES[name] is not None:
                body["username"] = CASES[name]
            link = site.link(source.get(name, HOST))
            link.connect()
            start = time.perf_counter()
            link.request("POST", "/api/session", json.dumps(body), {"Origin": site.url, "Content-Type": "application/json"})
            code = link.getresponse().status
            took[name].append((time.perf_counter() - start) * 1000)
            link.close()
            assert code == 401, (name, code)
    known, worst = took["connu"], 0
    print(f"{count} essais par cas, charge {os.getloadavg()[0]:.1f}")
    for name, times in took.items():
        quarters = statistics.quantiles(times, n=4)
        # Intervalle à 95 % de l'écart des médianes, par rééchantillonnage.
        dice = random.Random(1)
        gaps = sorted(statistics.median(dice.choices(times, k=count)) - statistics.median(dice.choices(known, k=count)) for _ in range(1000))
        gap = statistics.median(times) - statistics.median(known)
        print(f"{name:8} médiane {statistics.median(times):6.2f} ms, quartiles {quarters[0]:6.2f} à {quarters[2]:6.2f}, "
              f"écart {gap:+.2f} ms [{gaps[25]:+.2f} ; {gaps[975]:+.2f}]")
        worst = max(worst, abs(gap))
    print(f"écart le plus grand entre médianes : {worst:.2f} ms")


if __name__ == "__main__":
    main()
