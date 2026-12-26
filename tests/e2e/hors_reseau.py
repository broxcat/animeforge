"""Adresse hors du réseau local, dans un réseau privé jetable (unshare) : rien ne sort de la machine, rien n'y est changé.

    unshare -rn .venv/bin/python tests/e2e/hors_reseau.py
"""

import http.client
import subprocess
import tempfile
from pathlib import Path

from instance import HOST, Instance

ADDRESSES = {"10.0.0.7": True, "172.16.3.4": True, "192.168.7.7": True, "203.0.113.5": False, "100.64.0.9": False, "172.32.0.1": False}

subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
for address in (HOST, *ADDRESSES):
    subprocess.run(["ip", "addr", "add", f"{address}/32", "dev", "lo"], check=True)
with tempfile.TemporaryDirectory(prefix="animeforge-reseau-") as folder, Instance(Path(folder), empty=True) as site:
    cookie = site.token()
    for address, local in ADDRESSES.items():
        code = [site.ask("GET", "/", source=address)[0], site.ask("GET", "/api/projects", source=address, Cookie=cookie)[0],
                site.session(source=address)[0], site.session("faux", source=address)[0]]
        link = http.client.HTTPConnection(HOST, site.http_port, timeout=5, source_address=(address, 0))
        link.request("GET", "/")
        code.append(link.getresponse().status)
        good = code == ([200, 200, 200, 401, 308] if local else [403] * 5)
        print("bon " if good else "FAUX", address, code)
