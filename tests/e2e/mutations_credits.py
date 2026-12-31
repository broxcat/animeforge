"""Prouve que les essais de crédits trouvent de vraies fautes : le code est abîmé dans une COPIE jetable, jamais dans le dépôt.

    python tests/e2e/mutations_credits.py DOSSIER_JETABLE [--src DOSSIER_SRC] [--port 10200] [--plus] [--admin] [--seulement a,b]

Cahier d'AF-38, paragraphe 9, point 7 : (a) sans le CHECK du solde, (b) sans la condition `balance >= ?` du débit, (c) sans les deux.
`--plus` ajoute d'autres fautes, celles du lot 2 comprises (droits, crédits de base, comptes fermés, file de chacun). Pour chacune : les essais de backend et de qualite qui échouent, avec leur message.
Un témoin sans mutation doit d'abord tout réussir. Une mutation qui ne change pas le fichier attendu, ou que personne ne trouve, fait échouer
le script ; une collecte ratée ou un essai jamais lancé aussi : ce n'est pas une faute trouvée.
Copies et dossiers d'essai sont effacés à la fin, même en cas d'échec : seuls restent les journaux."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree

from menage import enough, run as launch, tidy, wipe

ROOT = Path(__file__).parents[2]
CHECK = ("db.py", r"(balance INTEGER NOT NULL DEFAULT 0) CHECK \(balance >= 0\)", r"\1")
ENOUGH = ("credits.py", r"AND balance >= \?", "AND ? >= 0")  # même nombre de paramètres : seule la condition disparaît
MUTATIONS = {
    "temoin": ("aucune mutation", []),
    "a": ("sans le CHECK du solde", [CHECK]),
    "b": ("sans la condition « balance >= ? » du débit", [ENOUGH]),
    "c": ("sans le CHECK ni la condition", [CHECK, ENOUGH]),
}
MORE = {
    "d": ("sans UNIQUE (demande, sorte)", [("db.py", r"(author TEXT NOT NULL),\s*UNIQUE \(request, kind\)", r"\1")]),
    "e": ("registre modifiable", [("db.py", r"SELECT RAISE\(ABORT, 'le registre des crédits ne se modifie pas'\)", "SELECT 1")]),
    "f": ("image annulée pendant son calcul remboursée", [("studio.py", r"AND status IN \('queued', 'failed'\)\", idents", "AND status IN ('queued', 'failed', 'running')\", idents")]),
    "g": ("aucun remboursement", [("credits.py", r"(\n    if found is None:\n        return)\n    uid, amount, render", r"\n    if True:\n        return\n    uid, amount, render")]),
}
NEW, APART = "test_credits_nouveaux.py", "test_credits_isolation.py"
# Lot 2 : activation, crédits de base, « court » et « normal », comptes fermés, file de chacun. Troisième élément : les essais de qualite visés.
LOT2 = {
    "h": ("compte ancien crédité d'office", [("accounts.py", r"WHERE base_credits IS NOT NULL", "WHERE role = 'user'"), ("accounts.py", r'row\["base_credits"\] for', '(row["base_credits"] or 100) for')], [NEW]),
    "i": ("crédits de base redonnés", [("credits.py", r"(\(uid, balance\) VALUES \(\?, \?\)\", \(uid, amount\)\)\.rowcount)", r'\1 or conn.execute("UPDATE credit_accounts SET balance = balance + ? WHERE uid = ?", (amount, uid)).rowcount')], [NEW]),
    "j": ("sans rattrapage au démarrage", [("studio.py", r"self\.sync_accounts\(\)  # une coupure", "pass  # une coupure")], [NEW, APART]),
    "k": ("nombre de base ouvert aux utilisateurs", [("auth.py", r"ACTIVATED_ROUTES = \(\*COMPUTING, ", 'ACTIVATED_ROUTES = (*COMPUTING, ("PUT", "/api/credits/base"), ')], [NEW]),
    "l": ("nombre de base ignoré", [("api.py", r"amount = await run_in_threadpool\(base\)", "amount = 100")], [NEW]),
    "m": ("« resume » d'un utilisateur efface la panne", [("filmapi.py", r"if space_of\(request\)\.admin:  # une panne", "if True:  # une panne")], [NEW]),
    "n": ("différence jamais rendue à la suppression", [("films.py", r'credits\.refund\(db\.conn, film\["upgrade"\]\)  # NULL', "pass  # NULL")], [NEW]),
    "o": ("différence rendue après un calcul", [("films.py", r"SET upgrade = NULL (WHERE project = \? AND written = 'normal')", r"SET upgrade = upgrade \1")], [NEW]),
    "p": ("différence rendue dès la demande du court", [("films.py", r'length == "short" and film\["written"\] != "normal":', 'length == "short":')], [NEW]),
    "q": ("différence rendue en retard", [("films.py", r"(failed_only=True\))\n    settle_upgrade\(db, ident\)(\n    if stage)", r"\1\2")], [NEW]),
    "r": ("demande partie avant la désactivation acceptée, et calculée", [("owned.py", r"if not self\.admin and credits\.closed\(db\.conn, self\.uid\):", "if False:"), ("studio.py", r"self\._retire\(db\)  # ce qu'un compte fermé", "pass  # ce qu'un compte fermé")], [APART]),
    "s": ("compte fermé retiré sans remboursement", [("owned.py", r"credits\.refund\(db\.conn, ident\)\n(        db\.conn\.execute\(\"DELETE FROM media)", r"pass\n\1")], [APART]),
    "t": ("tout compte activé", [("api.py", r"if uid not in accounts\.base_credits\(\):\n            return False", "if uid not in accounts.base_credits():\n            return True")], [APART]),
    "u": ("file d'un utilisateur avec celles des autres", [("filmqueue.py", r'elif shown\["mine"\] and entry', "elif entry")], [APART]),
    "v": ("erreurs non censurées dans les événements", [("api.py", r"data if admin else censored\(data\)", "data")], [APART]),
}
# Calculs gratuits : les suites au hasard comptent les forfaits d'après le registre ; elles doivent encore voir ces fuites-ci.
FREE = ["test_credits_gratuits.py"]
LEAKS = {
    "w": ("vidéo de plus calculée, jamais payée", [("films.py", r"lines = \[\(credits\.new_job\(\), shot, kind, amount\) for", 'lines = [(credits.new_job(), shot, kind, 0 if kind == "video" and not by else amount) for')], FREE),
    "x": ("forfait rendu deux fois", [("db.py", r"(author TEXT NOT NULL),\s*UNIQUE \(request, kind\)", r"\1"), ("credits.py",
        r'(    _move\(conn, uid, "remboursement", amount, uid, request, render\)\n)', r'''\1    if render.startswith("film_"):
        conn.execute("UPDATE credit_accounts SET balance = balance + ? WHERE uid = ?", (amount, uid))
\1''')], FREE),
    "y": ("forfait calculé, puis rendu quand tout est réécrit", [("films.py", r'(        credits\.release\(db\.conn, "project = \?", \(ident,\)\))(  # payé pour l.ancienne histoire)',
        r'''        credits.refund(db.conn, db.conn.execute("SELECT job FROM films WHERE project = ?", (ident,)).fetchone()[0])
\1\2''')], FREE),
}
# AF-39 : mot de passe pour l'illimité, activité, nom du compte dans la file. `--plus` ne les lance pas : `--admin`.
DESK = ["test_admin_api.py"]
ADMIN = {
    "39a": ("illimité sans mot de passe", [("api.py", r'await managed\(request, accounts\.confirm_admin, "password"\)', "pass")], DESK),
    "39b": ("mot de passe vérifié après l'écriture", [("api.py", r'        if body\.action == "unlimited":\n            await managed\(request, accounts\.confirm_admin, "password"\)\n', ""),
        ("api.py", r"return await run_in_threadpool\(apply\)", 'done = await run_in_threadpool(apply)\n        if body.action == "unlimited":\n            await managed(request, accounts.confirm_admin, "password")\n        return done')], DESK),
    "39c": ("essais jamais comptés", [("accounts.py", r'        self\._attempt\(address, key, account\["uid"\]\)\n        if not self\.matches', "        if not self.matches")], DESK),
    "39d": ("422 qui répète le corps", [("api.py", r"include_input=False", "include_input=True")], DESK),
    "39e": ("mot de passe écrit au journal", [("accounts.py", r"(        confirmed = self\._confirm\(current, password, address\)\n)(        with self\.database\(write=True\) as db:\n            self\._still\(db, current, confirmed, admin=True\)  # la)",
        r'\1        logging.getLogger("animeforge").warning("confirmation %s", password)\n\2')], DESK),
    "39f": ("activité ouverte aux utilisateurs", [("auth.py", r'USER_ROUTES = \(', 'USER_ROUTES = (("GET", "/api/activity"), ')], [*DESK, "test_comptes.py"]),
    "39g": ("route d'administration oubliée du contrat", [("api.py", r'(    @app\.get\("/api/activity"\)\n)', r'    @app.get("/api/activity/export")\n\1')], DESK),
    "39h": ("identifiant de demande dans l'activité", [("credits.py", r"balance, render, author FROM credit_moves", "balance, render, author, request FROM credit_moves"),
        ("activity.py", r"""f"\{'ac'\[source\]\}\{row\['id'\]\}\"""", """f"{'ac'[source]}{row['id']}-{row['request'] if source else ''}\"""")], DESK),
    "39i": ("débits de l'administrateur montrés", [("activity.py", r'\("", admin or ""\)', '("", "")')], DESK),
    "39j": ("page suivante qui répète", [("credits.py", r"\(\? IS NULL OR id < \?\)", "(? IS NULL OR id <= ?)")], DESK),
    "39k": ("page suivante qui saute", [("activity.py", r'"next": f"\{below\[0\]\}', '"next": f"{max(below[0] - 1, 0)}')], DESK),
    "39l": ("texte des autres dans la file", [("filmqueue.py", r'film=None, batch=None, name=""', "film=None, batch=None")], DESK),
    "39m": ("nom des comptes dans la file d'un utilisateur", [("filmqueue.py", r"None if own else names", "names"), ("studio.py", r"names = None if user or not self\.names", "names = None if not self.names")], DESK),
    "39n": ("compte neuf qui hérite de l'activité de son homonyme", [("activity.py", r'"username": None if name == UNKNOWN_NAME else name, "deleted": True', '"username": name, "deleted": name not in names.values()')], DESK),
}
ENDLESS = {"39j"}  # la pagination ne finit plus : nos essais s'arrêtent d'eux-mêmes, ceux de backend non
# Ce que chaque mutation peut casser : l'outillage (base seule), les courses, les coupures, les remboursements.
OURS = ["test_credits_outils.py", "test_credits_courses.py", "test_credits_remboursements.py"]


def mutate(src: Path, changes):
    for name, pattern, new in changes:
        path = src / "animeforge" / name
        old = path.read_text()
        text, count = re.subn(pattern, new, old)
        if count != 1 or text == old:
            raise SystemExit(f"MUTATION SANS EFFET : « {pattern} » trouvé {count} fois dans {name}, 1 attendue. Le code a changé : revoir le script.")
        path.write_text(text)
        compile(text, str(path), "exec")


def run(folder: Path, src: Path, name: str, files, port=None):
    """Lance pytest sur la copie. Rend {essai: message} pour les échecs, et le nombre d'essais lancés."""
    env = {**os.environ, "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1"}
    if port:
        env |= {"ANIMEFORGE_E2E": "1", "ANIMEFORGE_E2E_PORT": str(port)}
    loaded = subprocess.run([sys.executable, "-c", "import animeforge.credits as c; print(c.__file__)"], env=env, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if not Path(loaded).is_relative_to(src):
        raise SystemExit(f"Le code chargé n'est pas la copie : {loaded}")
    if tidy.stopped:
        raise SystemExit("Interrompu.")
    enough(folder)
    report = folder / f"{name}.xml"
    done = launch(["nice", "-n", "19", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={folder / name}", f"--junitxml={report}", *map(str, files)],
                          env=env, cwd=ROOT)
    (folder.parent / f"{folder.name}-{name}.log").write_text(done.stdout + done.stderr)
    wipe(folder / name)
    if done.returncode not in (0, 1):
        raise SystemExit(f"{name} : pytest n'a pas pu lancer les essais (code {done.returncode}), voir {folder.parent / f'{folder.name}-{name}.log'}")
    failed, names = {}, set()
    for case in ElementTree.parse(report).iter("testcase"):  # un essai qui échoue deux fois (essai, puis vérification) y est deux fois
        title = f"{case.get('classname').rsplit('.', 1)[-1]}::{case.get('name')}"
        names.add(title)
        problem = next((case.find(k) for k in ("failure", "error") if case.find(k) is not None), None)
        if problem is not None:
            failed.setdefault(title, " ".join((problem.get("message") or "").split())[:220])
    return failed, len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--src", type=Path, default=ROOT / "src")
    parser.add_argument("--port", type=int, default=10200)
    parser.add_argument("--plus", action="store_true")
    parser.add_argument("--admin", action="store_true", help="les fautes d'AF-39 seules")
    parser.add_argument("--seulement", default="")
    args = parser.parse_args()
    folder = args.folder.resolve()
    if folder.is_relative_to(ROOT):
        raise SystemExit("Dossier refusé : la copie mutée ne se fait jamais dans le dépôt.")
    theirs = sorted((ROOT / "tests").glob("test_credits*.py")) + [ROOT / "tests" / f"test_{n}.py" for n in ("accounts", "films", "owned", "activity")]
    known = MUTATIONS | (MORE | LOT2 | LEAKS if args.plus or args.seulement else {}) | (ADMIN if args.admin or args.seulement else {})
    if args.admin and not args.seulement:
        known = {"temoin": MUTATIONS["temoin"], **ADMIN}
    known = {k: v for k, v in known.items() if not args.seulement or k in ("temoin", *args.seulement.split(","))}
    if unknown := set(filter(None, args.seulement.split(","))) - known.keys():
        raise SystemExit(f"Mutation inconnue : {', '.join(sorted(unknown))}")
    enough(folder)
    with tidy([folder / key for key in known]):
        judge(args, folder, known, theirs)


def judge(args, folder, known, theirs):
    before = {p: p.read_bytes() for p in (args.src / "animeforge").glob("*.py")}
    jobs = []
    port = args.port
    for key, (_, changes, *aimed) in known.items():
        src = folder / key / "src"
        shutil.rmtree(folder / key, ignore_errors=True)
        shutil.copytree(args.src, src, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
        mutate(src, changes)
        jobs.append((key, "backend", folder / key, src, [] if key in ENDLESS else theirs, None))
        for name in aimed[0] if aimed else (DESK + ["test_comptes.py"] if args.admin else OURS + [NEW, APART] * (key == "temoin") + DESK * any(k in ADMIN for k in known)) + FREE * (key == "temoin" and not known.keys().isdisjoint(LEAKS)):
            jobs.append((key, "qualite", folder / key, src, [ROOT / "tests/e2e" / name], port))
            port += 3
    with ThreadPoolExecutor(6) as pool:
        done = list(pool.map(lambda j: (j[0], j[1], *(run(j[2], j[3], f"{j[1]}-{Path(j[4][0]).stem if j[4] else ''}", j[4], j[5]) if j[4] else ({}, 0))), jobs))
    wrong = []
    for key, (what, *_) in known.items():
        print(f"\n({key}) {what}")
        found = False
        for who in ("backend", "qualite"):
            parts = [(failed, count) for k, w, failed, count in done if (k, w) == (key, who)]
            failed, count = {k: v for f, _ in parts for k, v in f.items()}, sum(c for _, c in parts)
            print(f"  {who} : {len(failed)} échec(s) sur {count} essai(s)" + ("" if count else " : AUCUN ESSAI, rien n'est prouvé de ce côté"))
            for name, message in failed.items():
                print(f"    {name}\n        {message}")
            found |= bool(failed)
        if found == (key == "temoin"):
            wrong.append("le témoin échoue : les autres résultats ne prouvent rien" if key == "temoin" else f"({key}) n'est trouvée par personne")
    if {p: p.read_bytes() for p in before} != before:
        wrong.append("le code de départ a changé pendant l'essai (quelqu'un l'écrit ?) : recommencer sur une copie figée, avec --src")
    print("\n" + ("ÉCHEC : " + " ; ".join(wrong) if wrong else "Chaque mutation est trouvée, et le témoin réussit."))
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
