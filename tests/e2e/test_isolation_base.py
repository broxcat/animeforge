"""Passage de la base à l'isolement (AF-37), sur une COPIE de la vraie : rien de perdu, coupures, démarrages simultanés, retour.

Sautés sauf si ANIMEFORGE_E2E_VRAIE nomme une copie de la base, lue seulement ; les fichiers de /srv/projects aussi."""

import hashlib
import io
import os
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from comptes import Person, people, picture
from instance import PASSWORD, ROOT, USER, Instance
from monde import belongings
from test_comptes import before, command, dump  # noqa: F401 (before : base d'accès d'avant AF-36)

REAL = Path(os.environ.get("ANIMEFORGE_E2E_VRAIE", "/nonexistent"))
pytestmark = pytest.mark.skipif("ANIMEFORGE_E2E_VRAIE" not in os.environ, reason="copie une vraie base : seulement si le chef en nomme une dans ANIMEFORGE_E2E_VRAIE")
FILES = Path("/srv/projects")
PREVIOUS = "ba3f4f8"  # dernier commit avant l'isolement
TRUTH = {"projects": 5, "media": 127, "takes": 62, "films": 2, "characters": 0}  # constaté le 29/12/2026
START = Path(__file__).parent / "demarrage.py"


def content(path) -> dict:
    """Chaque ligne de chaque table, sans la colonne ajoutée. La lecture rejoue le journal d'un processus tué."""
    with closing(sqlite3.connect(path, timeout=30)) as db:
        found = {}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
            columns = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")') if r[1] != "owner"]
            found[table] = columns, db.execute(f'SELECT {", ".join(columns)} FROM "{table}" ORDER BY rowid').fetchall()
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and not db.execute("PRAGMA foreign_key_check").fetchall()
        return found


def missing(old: dict, new: dict) -> list:
    """Ce qui a changé ou disparu. Une version suivante peut ajouter des tables, et des colonnes encore vides (NULL ou 0, AF-38)."""
    def same(table):
        columns, rows = old[table]
        found, lines = new.get(table, ([], []))
        added = [n for n, c in enumerate(found) if c not in columns]
        kept = [n for n in range(len(found)) if n not in added]
        return [found[n] for n in kept] == columns and [tuple(r[n] for n in kept) for r in lines] == [tuple(r) for r in rows] \
            and all(r[n] in (None, 0) for r in lines for n in added)
    return [table for table in old if not same(table)]


def state(path, uid) -> str:
    """« ancienne », « nouvelle », ou ce qui est à moitié fait."""
    with closing(sqlite3.connect(path, timeout=30)) as db:
        owned = {t: "owner" in {r[1] for r in db.execute(f"PRAGMA table_info({t})")} for t in ("projects", "characters", "media", "takes", "films")}
        indexes = [s for (s,) in db.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND sql LIKE '%(owner%'")]
        if not any(owned.values()) and not indexes:
            return "ancienne"
        owners = db.execute("SELECT DISTINCT owner FROM projects UNION SELECT DISTINCT owner FROM characters").fetchall() if owned["projects"] and owned["characters"] else None
    good = owned == {"projects": True, "characters": True, "media": False, "takes": False, "films": False} and len(indexes) >= 2 and owners == [(uid,)]
    return "nouvelle" if good else f"à moitié : {owned}, {indexes}, {owners}"


def boot(folder, source=None, **options):
    """Un démarrage complet jusqu'à l'écoute."""
    home = folder / "maison"
    home.mkdir(exist_ok=True)
    env = {**os.environ, "HOME": str(home), "TMPDIR": str(home)} | ({"PYTHONPATH": str(source)} if source else {})
    env.pop("ANIMEFORGE_BACKUPS", None)  # le vrai défaut, ~/sauvegardes, sous le HOME jetable
    prefix = options.pop("prefix", [])
    return subprocess.run([*prefix, sys.executable, START, folder], env=env, capture_output=True, text=True, timeout=120, **options)


def backups(folder) -> list[Path]:
    return sorted(p for p in (folder / "maison/sauvegardes").glob("*") if p.is_dir())


@pytest.fixture(scope="module")
def real(tmp_path_factory, tls):
    """La vraie base et la vraie base des comptes, copiées ; certificats d'essai. Rend (dossier modèle, uid de l'administrateur)."""
    assert REAL.is_dir(), f"copie de la vraie base absente : {REAL}"
    folder = tmp_path_factory.mktemp("vraie")
    (folder / "projets").mkdir()
    (folder / "acces").mkdir(mode=0o700)
    shutil.copyfile(REAL / "animeforge.db", folder / "projets/animeforge.db")
    shutil.copyfile(REAL / "access.db", folder / "acces/access.db")
    (folder / "acces/access.db").chmod(0o600)
    shutil.copytree(tls, folder / "acces/tls")
    with closing(sqlite3.connect(folder / "acces/access.db")) as db:
        [(uid,)] = db.execute("SELECT uid FROM accounts WHERE role = 'admin'").fetchall()
        first = db.execute("SELECT value FROM meta WHERE key = 'first_admin'").fetchone()[0]
        assert (first.decode() if isinstance(first, bytes) else first) == uid
    with closing(sqlite3.connect(folder / "projets/animeforge.db")) as db:
        assert {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TRUTH} == TRUTH
    return folder, uid


@pytest.fixture(scope="module")
def previous(tmp_path_factory):
    """Le vrai code d'avant, tiré de git. Rend son dossier `src`."""
    folder = tmp_path_factory.mktemp("precedent")
    data = subprocess.run(["git", "archive", PREVIOUS, "src"], cwd=ROOT, capture_output=True, check=True).stdout
    tarfile.open(fileobj=io.BytesIO(data)).extractall(folder, filter="data")
    assert not (folder / "src/animeforge/owned.py").exists()
    return folder / "src"


def copied(real, tmp_path, name="copie"):
    return Path(shutil.copytree(real[0], tmp_path / name))


# --- la vraie base

def test_tout_revient_a_l_administrateur(real, tmp_path):
    """Mêmes identifiants, mêmes lignes ; une sauvegarde complète et privée avant ; le second démarrage ne refait rien."""
    folder, uid = copied(real, tmp_path), real[1]
    base, old, accounts = folder / "projets/animeforge.db", content(real[0] / "projets/animeforge.db"), dump(real[0] / "acces/access.db")
    done = boot(folder)
    assert done.returncode == 0 and "prêt à écouter" in done.stdout, done.stderr[-2000:]
    assert state(base, uid) == "nouvelle" and not missing(old, content(base))
    assert re.findall(r"INSERT INTO \"?meta\"? VALUES\('version'.*", dump(folder / "acces/access.db")) == re.findall(r"INSERT INTO \"?meta\"? VALUES\('version'.*", accounts)
    [saved] = backups(folder)
    assert saved.stat().st_mode & 0o777 == 0o700 and saved.name.startswith("af37-")
    copies = {p.name: p for p in saved.iterdir() if p.suffix == ".db"}
    assert copies.keys() == {"animeforge.db", "access.db"} and all(p.stat().st_mode & 0o777 == 0o600 for p in saved.iterdir())
    assert dump(copies["animeforge.db"]) == dump(real[0] / "projets/animeforge.db") and dump(copies["access.db"]) == accounts
    first = dump(base)
    assert boot(folder).returncode == 0 and dump(base) == first and backups(folder) == [saved]


def test_dans_l_application(real, tmp_path, tls):
    """La copie servie pour de bon, avec les vrais fichiers : tout est là pour l'administrateur, rien pour les autres comptes."""
    folder, uid = copied(real, tmp_path, "site"), real[1]
    projects = [i for (i,) in sqlite3.connect(folder / "projets/animeforge.db").execute("SELECT id FROM projects")]
    for name in ("media", *(p for p in projects if (FILES / p).is_dir())):
        shutil.copytree(FILES / name, folder / "projets" / name)

    def prints():
        return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for name in ("media", *projects) for p in (folder / "projets" / name).rglob("*") if p.is_file()}
    before = prints()
    change = f"import sys; from pathlib import Path; from animeforge.accounts import Accounts; a = Accounts(Path(sys.argv[1])); a.set_password({PASSWORD!r}); print(a.account()['username'])"
    name = subprocess.run([sys.executable, "-c", change, folder / "acces"], capture_output=True, text=True, check=True).stdout.strip()
    from conftest import PORT, STATIC
    try:
        with Instance(folder, PORT + 1, Path(STATIC) if STATIC else None, tls=tls) as site:
            admin = Person(site, name, uid, site.token(username=name), "127.0.0.200")
            listed = admin.ok("GET", "/api/projects")
            assert {p["id"] for p in listed} == {*projects} and [p["id"] for p in listed if p["default"]] == ["defaut"]
            media = admin.all_media()
            assert len(media) == len(set(media)) == TRUTH["media"] and len(admin.ok("GET", "/api/films")) == TRUTH["films"]
            for ident in media:
                for kind, name in (("file", f"{ident}.png"), ("thumb", f"{ident}.thumb.webp")):
                    # Image supprimée du vrai site depuis la copie de la base : son fichier manque, 404 attendu.
                    wanted = 200 if (FILES / "media" / name).is_file() else 404
                    assert admin.raw("GET", f"/api/media/{ident}/{kind}")[0] == wanted, (ident, kind)
            for (take, project, path) in site.rows("SELECT id, project, path FROM takes"):
                wanted = 200 if (folder / "projets" / project / path).is_file() else 404
                assert admin.raw("GET", f"/api/takes/{take}/file", Range="bytes=0-9")[0] in ((200, 206) if wanted == 200 else (404,)), take
            assert site.rows("SELECT COUNT(*) FROM takes") == [(TRUTH["takes"],)]
            made = admin.ok("POST", "/api/accounts", {"username": "essai-neuf", "password": PASSWORD})
            from comptes import choose
            cookie = choose(site, "essai-neuf", made["temporary_password"])
            user = Person(site, "essai-neuf", made["account"]["uid"], cookie, "127.0.0.201")
            assert user.all_media() == [] and [p["count"] for p in user.ok("GET", "/api/projects")] == [0]
            assert user.raw("GET", f"/api/media/{media[0]}/file")[0] == 404
        assert prints() == before
    finally:
        shutil.rmtree(folder / "projets/media", ignore_errors=True)


def test_tue_a_chaque_ecriture(real, tmp_path):
    """Processus tué net à chaque écriture du disque : base ancienne ou nouvelle, jamais entre les deux ; le démarrage suivant finit."""
    uid, old = real[1], content(real[0] / "projets/animeforge.db")
    # strace compte chaque appel à part : un par un, sinon seuls les plus nombreux iraient jusqu'à la fin.
    calls = ("pwrite64", "write", "fdatasync", "fsync", "ftruncate", "unlink", "rename", "mkdir")

    def cut(what):
        call, step = what
        folder = copied(real, tmp_path, f"coupe-{call}-{step}")
        (folder / "maison").mkdir()
        killed = boot(folder, prefix=["strace", "-f", "-o", "/dev/null", "-e", f"trace={call}", "-e", f"inject={call}:signal=KILL:when={step}"]).returncode != 0
        base = folder / "projets/animeforge.db"
        lost, found = missing(old, content(base)), state(base, uid)
        again = boot(folder)
        whole = [p for p in backups(folder) if (p / "animeforge.db").is_file() and missing(old, content(p / "animeforge.db")) == []]
        good = again.returncode == 0 and state(base, uid) == "nouvelle" and not missing(old, content(base)) and bool(whole)
        shutil.rmtree(folder)
        return what, killed, found, not lost, good, again.stderr[-300:]
    seen = []
    with ThreadPoolExecutor(6) as pool:
        for call in calls:
            step, last = 1, []
            while not last or all(s[1] for s in last):
                last = [*pool.map(cut, [(call, n) for n in range(step, step + 6)])]
                seen, step = seen + last, step + 6
                assert step < 600, "le démarrage écrit sans fin"
    bad = [s for s in seen if s[2] not in ("ancienne", "nouvelle") or not s[3] or not s[4]]
    dead = [s[2] for s in seen if s[1]]
    print(len(dead), "coupures :", dead.count("ancienne"), "avant,", dead.count("nouvelle"), "après")
    assert not bad, bad[:5]
    assert {"ancienne", "nouvelle"} <= {*dead}


def test_deux_demarrages_a_la_fois(real, tmp_path):
    """Deux services et une commande du terminal ensemble : une seule migration, personne n'échoue."""
    old = content(real[0] / "projets/animeforge.db")
    for turn in range(4):
        folder = copied(real, tmp_path, f"ensemble{turn}")
        (folder / "maison").mkdir()
        env = {**os.environ, "HOME": str(folder / "maison"), "ANIMEFORGE_CONFIG_DIR": str(folder / "acces"), "ANIMEFORGE_PROJECTS": str(folder / "projets"),
               "ANIMEFORGE_GPU_LOCK": str(folder / "gpu.lock"), "ANIMEFORGE_BACKUPS": str(folder / "maison/sauvegardes")}
        with ThreadPoolExecutor(5) as pool:
            jobs = [pool.submit(boot, folder) for _ in range(3)]
            jobs += [pool.submit(subprocess.run, [ROOT / ".venv/bin/animeforge", "status"], env=env, capture_output=True, text=True, timeout=120) for _ in range(2)]
        done = [j.result() for j in jobs]
        assert [d.returncode for d in done] == [0] * 5, [d.stderr[-500:] for d in done]
        base = folder / "projets/animeforge.db"
        assert state(base, real[1]) == "nouvelle" and not missing(old, content(base))
        assert all((p / n).is_file() for p in backups(folder) for n in ("animeforge.db", "access.db"))


@pytest.mark.parametrize("cause", ["sauvegarde impossible", "disque plein", "base occupée"])
def test_echec_sans_rien_changer(real, tmp_path, cause):
    """Pas de copie, pas de migration ; en panne, rien n'est changé, une phrase le dit et le service n'écoute pas."""
    folder = copied(real, tmp_path)
    base, options, held = folder / "projets/animeforge.db", {}, None
    (folder / "maison").mkdir()
    before = base.read_bytes()
    if cause == "sauvegarde impossible":
        (folder / "maison/sauvegardes").write_text("un fichier à la place du dossier")
    elif cause == "disque plein":  # aucun fichier plus grand que la base : la copie passe, la migration non
        options["preexec_fn"] = lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (len(before), len(before)))
    else:
        held = sqlite3.connect(base, isolation_level=None)
        held.execute("BEGIN EXCLUSIVE")
    done = boot(folder, **options)
    if held:
        held.close()
    assert done.returncode != 0 and "prêt à écouter" not in done.stdout, done.stdout
    assert "Traceback" not in done.stderr and len(done.stderr.strip()) > 40, done.stderr[-1500:]
    print(cause, ":", done.stderr.strip()[-400:])
    assert state(base, real[1]) == "ancienne" and dump(base) == dump(real[0] / "projets/animeforge.db")
    shutil.rmtree(folder / "maison")
    assert boot(folder).returncode == 0 and state(base, real[1]) == "nouvelle"


def test_personnages_aussi(real, tmp_path):
    """La vraie base n'a aucun personnage : on en ajoute, avec portrait, pour éprouver l'autre table."""
    folder = copied(real, tmp_path)
    with closing(sqlite3.connect(folder / "projets/animeforge.db")) as db, db:
        portrait = db.execute("SELECT id FROM media LIMIT 1").fetchone()[0]
        db.executemany("INSERT INTO characters (id, name, description, portrait, created) VALUES (?, ?, 'x', ?, 1)", [("eeee00000001", "Un", portrait), ("eeee00000002", "Deux", None)])
    old = content(folder / "projets/animeforge.db")
    assert boot(folder).returncode == 0
    assert state(folder / "projets/animeforge.db", real[1]) == "nouvelle" and not missing(old, content(folder / "projets/animeforge.db"))


# --- ancien code

def test_ancien_code_sur_la_base_migree(real, previous, tmp_path, tls):
    """ba3f4f8 lit et écrit la base migrée ; ce qu'il y ajoute revient à l'administrateur au retour, avec une ligne au journal."""
    folder, uid = copied(real, tmp_path, "site"), real[1]
    base = folder / "projets/animeforge.db"
    assert boot(folder).returncode == 0
    moved = content(base)
    assert boot(folder, source=previous).returncode == 0 and not missing(moved, content(base)) and state(base, uid) == "nouvelle"
    change = f"import sys; from pathlib import Path; from animeforge.accounts import Accounts; a = Accounts(Path(sys.argv[1])); a.set_password({PASSWORD!r}); print(a.account()['username'])"
    name = subprocess.run([sys.executable, "-c", change, folder / "acces"], capture_output=True, text=True, check=True).stdout.strip()
    from conftest import PORT
    with Instance(folder, PORT + 1, tls=tls, source=previous) as site:
        old = Person(site, name, uid, site.token(username=name), "127.0.0.200")
        assert len(old.all_media()) == TRUTH["media"], "témoin : c'est bien l'ancien code"
        assert "can_render" not in old.ok("GET", "/api/studio")
        project = old.ok("POST", "/api/projects", {"name": "écrit par l'ancien code"})["id"]
        item = old.add(picture(3), "ancien", project)["id"]
        character = old.ok("POST", "/api/characters", {"name": "ancien", "description": "x", "portrait": item})["id"]
        assert site.rows("SELECT owner FROM projects WHERE id = ?", project) == [(None,)]
    size = (folder / "serveur.txt").stat().st_size
    with Instance(folder, PORT + 1, tls=tls) as site:
        admin = Person(site, name, uid, site.token(username=name), "127.0.0.200")
        assert item in admin.all_media() and character in str(admin.ok("GET", "/api/characters")) and project in str(admin.ok("GET", "/api/projects"))
        assert site.rows("SELECT DISTINCT owner FROM projects") == [(uid,)]
        said = (folder / "serveur.txt").read_bytes()[size:].decode()
        assert [line for line in said.splitlines() if "propriétaire" in line and re.search(r"\d", line)], said[-1500:]


def test_retour_a_la_lettre(real, previous, tmp_path):
    """Les blocs de docs/depannage.md sur le retour avant AF-37, tels quels, sauf le service, git et l'installation. HOME jetable."""
    text = (ROOT / "docs/depannage.md").read_text()
    found = re.search(r"^### [^\n]*AF-37[^\n]*\n(.*?)(?=^##|\Z)", text, re.S | re.M)
    assert found, "docs/depannage.md ne dit pas encore comment revenir avant AF-37"
    folder, blocks = copied(real, tmp_path), re.findall(r"```\w*\n(.*?)```", found[1], re.S)
    assert blocks
    assert boot(folder).returncode == 0
    home = folder / "maison"
    (home / ".config").mkdir()
    (home / ".config/animeforge").symlink_to(folder / "acces")
    saved, skipped = backups(folder)[0], ("sudo ", "git ", "scripts/install-web.sh", "cd /home/forge/animeforge")
    script = "\n".join(line for block in blocks for line in block.splitlines() if not line.startswith(skipped))
    script = script.replace("/srv/projects", str(folder / "projets")).replace("/home/forge/", f"{home}/")
    script = re.sub(r"af37-(AAAAMMJJ-HHMMSS|<?DATE>?|\.\.\.|…)", saved.name, script)
    print(script)
    done = subprocess.run(["bash", "-euc", script], env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, cwd=home, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    base = folder / "projets/animeforge.db"
    assert not missing(content(real[0] / "projets/animeforge.db"), content(base))
    assert boot(folder, source=previous).returncode == 0
    assert boot(folder).returncode == 0 and state(base, real[1]) == "nouvelle"


# --- base des comptes remplacée

def test_adopter(alone, before):  # noqa: F811
    """Une base des comptes d'avant AF-36 remise en place donne un nouvel identifiant à l'administrateur : rien n'est perdu, `adopt` rend tout."""
    admin, ana = people(alone, "ana")
    kept = ana.add(picture(1), "SECRET de ana")["id"]
    media, owner = admin.all_media(), belongings(alone, admin)
    alone.stop()
    shutil.copyfile(before[1] / "access.db", alone.folder / "acces/access.db")
    alone.start()
    token = alone.token(source=admin.source)
    fresh = sqlite3.connect(alone.folder / "acces/access.db").execute("SELECT uid FROM accounts").fetchone()[0]
    again = Person(alone, USER, fresh, token, admin.source)
    assert fresh != admin.uid and again.all_media() == [] and again.raw("GET", f"/api/media/{media[0]}")[0] == 404
    again.ok("GET", "/api/projects")
    env = {"ANIMEFORGE_CONFIG_DIR": str(alone.folder / "acces"), "ANIMEFORGE_PROJECTS": str(alone.folder / "projets"), "ANIMEFORGE_GPU_LOCK": str(alone.folder / "gpu.lock"),
           "HOME": str(alone.folder / "maison"), "ANIMEFORGE_BACKUPS": str(alone.folder / "maison/sauvegardes")}

    def adopt(*args):
        return subprocess.run([ROOT / ".venv/bin/animeforge", "account", "adopt", *args], env={**os.environ, **env}, capture_output=True, text=True, timeout=60)
    listed = adopt()
    assert listed.returncode == 0 and admin.uid in listed.stdout and ana.uid in listed.stdout and fresh not in listed.stdout, listed.stdout + listed.stderr
    assert again.all_media() == [], "lister ne change rien"
    for wrong in ("0" * 32, "x", fresh):
        assert adopt(wrong).returncode != 0, wrong
    done = adopt(admin.uid)
    assert done.returncode == 0, done.stderr
    assert again.all_media() == media and again.raw("GET", f"/api/media/{media[0]}/file")[0] == 200
    assert kept not in again.all_media(), "une seule personne à la fois"
    assert belongings(alone, admin)[admin.name][0]["media"] == [] and owner[admin.name][0]["media"] == belongings(alone, again)[USER][0]["media"]
    projects = again.ok("GET", "/api/projects")
    assert [p["default"] for p in projects].count(True) == 1


def test_adopter_refuse_un_compte_vivant(alone):
    """Les créations d'une personne qui a encore son compte, même désactivé, ne se prennent pas."""
    from comptes import Admin
    admin, ana = people(alone, "ana")
    ana.add(picture(1), "SECRET de ana")
    Admin(alone).act("désactiver", ana.uid, "ana")
    before = belongings(alone, ana)
    env = {**os.environ, "ANIMEFORGE_CONFIG_DIR": str(alone.folder / "acces"), "ANIMEFORGE_PROJECTS": str(alone.folder / "projets"),
           "ANIMEFORGE_GPU_LOCK": str(alone.folder / "gpu.lock"), "HOME": str(alone.folder / "maison"), "ANIMEFORGE_BACKUPS": str(alone.folder / "maison/sauvegardes")}
    done = subprocess.run([ROOT / ".venv/bin/animeforge", "account", "adopt", ana.uid], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and belongings(alone, ana) == before, done.stdout


def test_terminal_reste_chez_l_administrateur(alone):
    """Le terminal ne liste, ne lit et ne modifie que les projets de l'administrateur ; ce qu'il crée est à lui."""
    alone.mode("flash")
    admin, ana = people(alone, "ana")
    project = ana.ok("POST", "/api/projects", {"name": "SECRET de ana"})["id"]
    env = {**os.environ, "ANIMEFORGE_CONFIG_DIR": str(alone.folder / "acces"), "ANIMEFORGE_PROJECTS": str(alone.folder / "projets"),
           "ANIMEFORGE_GPU_LOCK": str(alone.folder / "gpu.lock"), "HOME": str(alone.folder / "maison"), "ANIMEFORGE_BACKUPS": str(alone.folder / "maison/sauvegardes")}

    def run(*args):
        return subprocess.run([ROOT / ".venv/bin/animeforge", *args], env=env, capture_output=True, text=True, timeout=120)
    seen = run("status")
    assert seen.returncode == 0 and "toits" in seen.stdout and project not in seen.stdout and "SECRET" not in seen.stdout
    before = belongings(alone, ana)
    for args in (("status", project), ("read", project), ("resume", project), ("redo", project, "p1", "--from", "image"), ("shorten", project, "p1", "1", "x"), ("split", project, "p1")):
        there, nowhere = run(*args), run(*(a if a != project else "20200101-000000-0000" for a in args))
        assert there.returncode == nowhere.returncode != 0 and there.stderr.replace(project, "X") == nowhere.stderr.replace("20200101-000000-0000", "X"), (args, there.stderr)
    assert belongings(alone, ana) == before
    count = len(admin.ok("GET", "/api/projects"))
    alone.stop()
    done = run("write", "Une idée.", "--simulate")
    assert done.returncode == 0, done.stderr
    alone.start()
    assert len(admin.ok("GET", "/api/projects")) == count + 1 and len(ana.ok("GET", "/api/projects")) == 2
    assert alone.rows("SELECT COUNT(*) FROM projects WHERE owner IS NULL") == [(0,)]
