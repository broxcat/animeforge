"""Un site à trois comptes bien remplis (AF-37) : l'administrateur, ana et bob. Et de quoi prouver qu'aucun n'atteint les autres.

Un utilisateur ne sait qu'importer : ses créations, son film et ses prises sont écrits dans la base, service arrêté.
Sans eux, rien ne dirait si les routes à venir (AF-38) protègent autre chose que des imports.
"""

import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import closing

from comptes import people, picture
from films import Films
from instance import set_mode

# Mêmes formes que les vrais, et jamais donnés à rien.
UNKNOWN = {"project": "20200101-000000-0000", "home": f"defaut-{'0' * 32}", "media": "0123456789ab", "made": "0123456789ab", "failed": "0123456789ab",
           "character": "0123456789ab", "film": "20200101-000000-0000", "take": "987654321", "token": "0" * 32}
OF = {"projects": "SELECT * FROM projects WHERE owner = :uid ORDER BY id", "characters": "SELECT * FROM characters WHERE owner = :uid ORDER BY id"}
OF |= {table: f"SELECT * FROM {table} WHERE project IN (SELECT id FROM projects WHERE owner = :uid) ORDER BY rowid"
       for table in ("media", "takes", "films", "tasks", "failures", "storyboards")}


def base(site):
    db = sqlite3.connect(site.folder / "projets/animeforge.db", timeout=20)
    db.row_factory = sqlite3.Row
    return db


def belongings(site, *persons) -> dict:
    """Tout ce que possèdent ces comptes : lignes de la base, et empreinte de chaque fichier."""
    found, root = {}, site.folder / "projets"
    with closing(base(site)) as db:
        for person in persons:
            rows = {table: [tuple(r) for r in db.execute(query, {"uid": person.uid})] for table, query in OF.items()}
            files = [p for r in db.execute(OF["media"], {"uid": person.uid}) for p in root.glob(f"media/{r['id']}.*")]
            files += [p for r in db.execute(OF["projects"], {"uid": person.uid}) for p in (root / r["id"]).rglob("*") if p.is_file()]
            found[person.name] = rows, {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
    return found


def copy_row(db, table, row, **changes):
    values = {**dict(row), **changes}
    return db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", [*values.values()]).lastrowid


def enrich(site, person, film, tag):
    """Une copie du film de l'administrateur, une création finie et une en échec, au nom de ce compte. Service arrêté."""
    root, ident = site.folder / "projets", f"20260101-000000-{tag * 4}"
    with closing(base(site)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        row = db.execute("SELECT * FROM projects WHERE id = ?", (film,)).fetchone()
        copy_row(db, "projects", row, id=ident, name=f"SECRET film de {person.name}", idea=f"SECRET idée de {person.name}", owner=person.uid)
        copy_row(db, "films", db.execute("SELECT * FROM films WHERE project = ?", (film,)).fetchone(), project=ident, idea=f"SECRET idée de {person.name}")
        numbers = {}
        for take in db.execute("SELECT * FROM takes WHERE project = ? ORDER BY id", (film,)).fetchall():
            numbers[take["id"]] = copy_row(db, "takes", take, id=None, project=ident, source=numbers.get(take["source"]))
        for take in db.execute("SELECT id, settings FROM takes WHERE project = ? AND step = 'film'", (ident,)).fetchall():
            settings = json.loads(take["settings"] or "{}")
            if settings.get("sources"):
                settings["sources"] = [numbers[n] for n in settings["sources"]]
                db.execute("UPDATE takes SET settings = ? WHERE id = ?", (json.dumps(settings), take["id"]))
        model = db.execute("SELECT * FROM media WHERE origin = 'creation' AND status = 'done' LIMIT 1").fetchone()
        made, failed = f"{tag * 4}00000001", f"{tag * 4}00000002"
        for name, status in ((made, "done"), (failed, "failed")):
            copy_row(db, "media", model, seq=None, id=name, project=ident, batch=name, status=status, favorite=0,
                     prompt=f"SECRET texte de {person.name}", full_prompt=f"SECRET texte de {person.name}")
        for kind in (".png", ".thumb.webp"):
            shutil.copyfile(root / f"media/{model['id']}{kind}", root / f"media/{made}{kind}")
    shutil.copytree(root / film, root / ident)
    person.ids |= {"film": ident, "made": made, "failed": failed, "take": str(numbers[min(numbers)])}
    person.takes = sorted(numbers.values())


def furnish(person, shade):
    """Ce qu'un compte fait par lui-même : un projet, trois images et un personnage."""
    home = next(p["id"] for p in person.ok("GET", "/api/projects") if p["default"])
    project = person.ok("POST", "/api/projects", {"name": f"SECRET projet de {person.name}"})["id"]
    items = [person.add(picture(shade + i), f"SECRET image {i} de {person.name}", project if i else None)["id"] for i in range(3)]
    character = person.ok("POST", "/api/characters", {"name": f"SECRET {person.name}", "description": f"SECRET allure de {person.name}", "portrait": items[1]})["id"]
    person.ids = {"home": home, "project": project, "media": items[1], "character": character, "token": ticket(person, items)}
    person.items = items


def ticket(person, ids) -> str:
    url = person.ok("POST", "/api/media/downloads", {"ids": ids})["url"]
    assert "/archive/" in url, url
    return url.rsplit("/", 1)[1]


def build(site):
    """Rend (administrateur, ana, bob). `ids` : un vrai identifiant de chaque sorte ; `items` : ses imports."""
    set_mode(site.folder, "flash")
    films = Films(site)
    film = films.make(auto=True)
    films.until(film, "done")
    admin, ana, bob = people(site, "ana", "bob", old=True)  # non activés : ce qu'AF-37 garantit ; activés : test_credits_isolation.py
    for shade, person in enumerate((admin, ana, bob)):
        furnish(person, 10 * shade + 1)
    site.stop()
    admin.ids["film"] = film
    with closing(base(site)) as db, db:
        admin.takes = [r["id"] for r in db.execute("SELECT id FROM takes WHERE project = ?", (film,))]
        [made], [failed] = (db.execute("SELECT id FROM media WHERE origin = 'creation' AND status = ? LIMIT 1", (s,)).fetchone() for s in ("done", "failed"))
    admin.ids |= {"take": str(admin.takes[0]), "made": made, "failed": failed}
    enrich(site, ana, film, "a")
    enrich(site, bob, film, "b")
    site.start()
    for person in (admin, ana, bob):  # un ZIP jamais demandé est effacé au démarrage
        person.ids["token"] = ticket(person, person.items)
        assert person.ids.keys() == UNKNOWN.keys()
    return admin, ana, bob


def marks(site, person) -> list[bytes]:
    """Ce qui trahirait ce compte dans la réponse faite à un autre : ses identifiants, ses textes, son numéro."""
    with closing(base(site)) as db:
        found = [r["id"] for table in ("projects", "media", "characters") for r in db.execute(OF[table], {"uid": person.uid})]
    # Les projets d'exemple ont pour identifiant un mot courant (« vide ») : cherché entre guillemets, comme en JSON.
    return [(w if any(c.isdigit() for c in w) or " " in w else f'"{w}"').encode() for w in (*found, f"de {person.name}", person.uid) if w != "defaut"]


# --- la file, écrite dans la base : un utilisateur ne peut pas encore y mettre quelque chose

def enqueue(site, person, film: str | None = None) -> str:
    """Une demande d'images de ce compte dans la file, ou son film. À faire file en pause. Rend l'identifiant du lot ou du film."""
    batch = hashlib.sha256(f"{person.uid}{time.time()}".encode()).hexdigest()[:12]
    with closing(base(site)) as db, db:
        if not film:
            row = db.execute("SELECT * FROM media WHERE project IN (SELECT id FROM projects WHERE owner = ?) LIMIT 1", (person.uid,)).fetchone()
            copy_row(db, "media", row, seq=None, id=batch, batch=batch, status="queued", origin="creation", title="", model="anima-turbo-v1.2", ratio="16:9",
                     resolution="720p", seed=7, prompt=f"SECRET demande de {person.name}", full_prompt="SECRET demande", finished=None, seconds=None)
        else:
            db.execute("INSERT INTO tasks (project, kind, shot) VALUES (?, 'image', 'p1')", (film,))
        last = db.execute("SELECT COALESCE(MAX(position), 0) FROM queue").fetchone()[0]
        db.execute("INSERT INTO queue (kind, ref, position) VALUES (?, ?, ?)", ("film" if film else "images", film or batch, last + 1))
    return film or batch
