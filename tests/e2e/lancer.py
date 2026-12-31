"""Toute la suite de bout en bout, en parts parallèles, sans rien sauter.

    python tests/e2e/lancer.py DOSSIER_JETABLE [--parts 6] [--port 8800] [--static DOSSIER] [fichier...]

Les gros fichiers sont découpés. Le total collecté est comparé au total réussi : un test oublié fait échouer le lancement.
Un échec sous charge se relance seul avant de conclure.
Le dossier de chaque part est effacé dès sa fin : seuls restent son journal `PART.log` et, en cas d'échec, les journaux du serveur.
"""

import argparse
import os
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from menage import enough, run as launch, tidy, wipe

ROOT = Path(__file__).parents[2]
CUT = {"test_thermique": 6, "test_securite": 4, "test_connexion": 4, "test_nettoyage": 4, "test_focus": 3, "test_pannes": 3,
       "test_films_coupures": 3, "test_films_pannes": 3, "test_telechargement": 2, "test_visuel": 2, "test_parcours": 2,
       "test_films_ecran": 2, "test_films_parcours": 2, "test_films_longs": 3, "test_films_lucas": 2, "test_resolutions": 4, "test_annulation": 3,
       "test_comptes": 6, "test_comptes_ecran": 4,
       "test_isolation": 5, "test_isolation_admin": 3, "test_isolation_base": 4, "test_isolation_ecran": 4,
       "test_admin_api": 4, "test_admin_ecran": 4,
       "test_credits_courses": 2, "test_credits_coupures": 2, "test_credits_coupures_calcul": 2, "test_credits_prix": 2, "test_credits_corrections": 2,
       "test_credits_isolation": 3, "test_credits_nouveaux": 3, "test_credits_gratuits": 5, "test_credits_ecran": 8, "test_credits_coupes": 3, "test_credits_melange": 3,
       "test_voix_depot": 5, "test_voix_isolation": 3, "test_voix_ecran": 4}


def pytest(*args, **env):
    command = ["nice", "-n", "19", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *map(str, args)]
    return launch(command, cwd=ROOT, env={**os.environ, "ANIMEFORGE_E2E": "1", **env})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("files", nargs="*", default=["tests/e2e"])
    parser.add_argument("--parts", type=int, default=6)
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument("--static", type=Path)
    args = parser.parse_intermixed_args()
    folder = args.folder.resolve()
    enough(folder)
    folder.mkdir(parents=True, exist_ok=True)
    env = {"ANIMEFORGE_E2E_STATIC": str(args.static.resolve())} if args.static else {}
    tests = [line for line in pytest("--collect-only", *args.files).stdout.splitlines() if "::" in line]
    files = defaultdict(list)
    for test in tests:
        files[Path(test.split("::")[0]).stem].append(test)
    parts = [(f"{name}-{i}", found[i::CUT.get(name, 1)]) for name, found in files.items() for i in range(CUT.get(name, 1))]
    parts = sorted((p for p in parts if p[1]), key=lambda p: -CUT.get(p[0].rsplit("-", 1)[0], 1))
    if not tests or sorted(t for _, found in parts for t in found) != sorted(tests):
        raise SystemExit("Des tests manquent dans le découpage.")
    if 3 * len(parts) > 363:
        raise SystemExit("Trop de parts : les ports HTTPS et HTTP se chevaucheraient.")

    def run(item):
        number, (name, found) = item
        if tidy.stopped:
            return 0
        enough(folder)
        started, work = time.monotonic(), folder / name
        listed = folder / f"{name}.liste"
        listed.write_text("\n".join(found) + "\n")
        done = pytest(f"--basetemp={work}", f"@{listed}", ANIMEFORGE_E2E_PORT=str(args.port + 3 * number), **env)
        (folder / f"{name}.log").write_text(done.stdout + done.stderr)
        passed, skipped = (int(m[1]) if (m := re.search(rf"(\d+) {word}", done.stdout)) else 0 for word in ("passed", "skipped"))
        wipe(work, None if passed == len(found) else folder / f"{name}-journaux")
        listed.unlink()
        print(f"{'ok   ' if passed == len(found) else 'ÉCHEC'} {name} : {passed} sur {len(found)}"
              f"{f', {skipped} sautés' if skipped else ''}, {time.monotonic() - started:.0f} s", flush=True)
        for line in done.stdout.splitlines():
            if line.startswith(("FAILED", "ERROR")):
                print("   ", line[:200], flush=True)
        return passed

    with tidy([p for name, _ in parts for p in (folder / name, folder / f"{name}.liste")]), ThreadPoolExecutor(args.parts) as pool:
        total = sum(pool.map(run, enumerate(parts)))
    print(f"{total} réussis sur {len(tests)}")
    sys.exit(total != len(tests))


if __name__ == "__main__":
    main()
