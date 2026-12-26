"""Films : base d'avant AF-10 migrée sans perte, et suppression automatique qui ne touche pas un film en attente."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from films import Films, check
from test_nettoyage import DAY, activate, files, gone, sql, tree, warned

OLD = (Path(__file__).parent / "base-af31.sql").read_text()
TABLES = ("projects", "takes", "failures", "media", "characters", "cleanup", "deletions")


def old_base(folder: Path) -> Path:
    """Dossier de projets laissé par AF-31 : un rendu du terminal fini, un autre en échec, des créations."""
    root = folder / "projets"
    (root / "media").mkdir(parents=True)
    path = root / "animeforge.db"
    from animeforge.engines.fake import demo_storyboard
    from animeforge.storyboard import ShortDraft, parse_draft
    board = parse_draft(demo_storyboard("Ancien"), ShortDraft).model_dump_json()
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(OLD)
        db.execute("INSERT INTO projects (id, idea, name) VALUES ('defaut', '', 'Mes créations')")
        for ident in ("20261225-101010-aaaa", "20261225-111111-bbbb"):
            db.execute("INSERT INTO projects (id, idea, storyboard, created) VALUES (?, 'Une vieille idée', ?, '2026-12-25 10:10:10')", (ident, board))
            for number, (step, shot, end) in enumerate([("voice", "p1", "wav"), ("image", "p1", "png"), ("video", "p1", "mp4"), ("film", "", "mp4")]):
                if ident.endswith("b") and step in ("video", "film"):
                    continue
                name = f"{step}{shot and '-' + shot}-1.{end}"
                (root / ident).mkdir(exist_ok=True)
                (root / ident / name).write_bytes(f"{ident} {name}".encode() * 50)
                db.execute("INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds, active, created) "
                           "VALUES (?, ?, ?, 1, ?, 'texte', ?, 'ancien', 2.5, ?, '2026-12-25 10:10:10')", (ident, step, shot, name, number, int(step != "voice")))
        db.execute("INSERT INTO failures VALUES ('20261225-111111-bbbb', 'p1', 'video', 'panne')")
        for number, status in enumerate(("done", "queued", "failed")):
            db.execute("INSERT INTO media (id, project, origin, kind, status, batch, prompt, full_prompt, model, ratio, resolution, width, height, seed, created) "
                       "VALUES (?, 'defaut', 'creation', 'image', ?, 'c00000000001', 'a cat', 'a cat', 'anima-turbo-v1.2', '16:9', '720p', 1248, 720, 7, 1)",
                       (f"b0000000000{number}", status))
        (root / "media/b00000000000.png").write_bytes(b"png")
    return path


def columns(path):
    with closing(sqlite3.connect(path)) as db:
        return {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")] for t in TABLES}


def content(path, known):
    with closing(sqlite3.connect(path)) as db:
        return {t: db.execute(f"SELECT {', '.join(known[t])} FROM {t} ORDER BY rowid").fetchall() for t in TABLES}


@pytest.fixture
def old(tmp_path, tls):
    """Instance posée sur une base ancienne : le démarrage la migre."""
    import shutil

    from conftest import PORT, start
    from instance import prepare, set_mode, set_vram, settings
    folder = tmp_path / "ancien"
    path = old_base(folder)
    config = settings(folder)
    config.config_dir.mkdir(mode=0o700)
    shutil.copytree(tls, config.config_dir / "tls")
    prepare(config)
    set_vram(folder, 600_000_000)
    set_mode(folder, "hold")  # la création en attente ne finit pas pendant les relevés
    return start(folder, PORT + 1, tls, empty=True), path


def test_ancienne_base(old):
    site, path = old
    known = columns(path)
    before, disk = content(path, known), tree(site.folder / "projets")
    with site:
        f = Films(site)
        projects = {p["id"]: p for p in f.ok("GET", "/api/projects")}
        assert projects["20261225-101010-aaaa"]["shots"] == 3 and not projects["20261225-101010-aaaa"]["film"]
        time.sleep(1)
    with site:  # second démarrage : la migration ne se refait pas
        pass
    after = content(path, known)
    for table in TABLES:
        if table == "cleanup":  # relevés d'horloge
            continue
        if table == "media":  # la création en attente a commencé : son état peut changer, rien d'autre
            state = known[table].index("status")
            assert [[v for i, v in enumerate(r) if i != state] for r in after[table]] == [[v for i, v in enumerate(r) if i != state] for r in before[table]]
            continue
        assert after[table] == before[table], table
    now = tree(site.folder / "projets")
    assert {k: v for k, v in now.items() if k in disk and ".db" not in k} == {k: v for k, v in disk.items() if ".db" not in k}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",) and not db.execute("PRAGMA foreign_key_check").fetchall()


def test_ancienne_base_puis_nouveau_film(old):
    """Après migration : un film se fait en entier, et la création qui attendait se termine aussi."""
    site, path = old
    site.mode("flash")
    with site:
        f = Films(site)
        f.until(f.make(auto=True), "done")
        assert sql(site, "SELECT COUNT(*) FROM media WHERE status = 'done'") == [(2,)]
        check(site)


def test_retour_a_la_version_precedente(old):
    """docs/depannage.md permet de revenir en arrière : les écritures d'AF-31 passent encore sur la base migrée."""
    site, path = old
    site.mode("flash")
    with site:
        f = Films(site)
        ident = f.make(auto=True)
        f.until(ident, "done")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("INSERT INTO projects (id, idea) VALUES ('vieux', 'x')")
        db.execute("INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds) VALUES ('vieux', 'image', 'p1', 1, 'a.png', '', 1, 'm', 1)")
        db.execute("INSERT OR REPLACE INTO failures VALUES ('vieux', 'p1', 'video', 'panne')")
        for table in ("takes", "failures", "media"):
            db.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
        db.execute("DELETE FROM projects WHERE id = ?", (ident,))
    with site:  # et la version nouvelle rouvre ce que l'ancienne a laissé
        f = Films(site)
        assert ident not in [x["id"] for x in f.ok("GET", "/api/films")] and f.call("GET", f"/api/films/{ident}")[0] == 404


# --- suppression automatique

@pytest.mark.parametrize("state", ["queued", "waiting", "cancelled", "blocked"])
def test_nettoyage_garde_un_film_en_attente(tmp_path, tls, monkeypatch, state):
    """Prises vieilles de 100 jours, annonce passée : un film non terminé garde tout. Témoin : une création part au même passage."""
    from conftest import PORT, start
    from instance import set_mode
    monkeypatch.setenv("ANIMEFORGE_E2E_CLEANUP", "0.3")
    monkeypatch.setenv("ANIMEFORGE_E2E_IDLE", "1")
    folder = tmp_path / "films"
    folder.mkdir()
    set_mode(folder, "error:image:p2" if state == "blocked" else "flash")
    with start(folder, PORT + 2, tls, empty=True) as site:
        f = Films(site)
        code, made = f.call("POST", "/api/creations", {"prompt": "a cat", "count": 1})
        ident = f.make(auto=state == "blocked")
        if state == "blocked":
            f.until(ident, "blocked")
        else:
            f.to_images(ident)
            state == "cancelled" and f.ok("POST", f"/api/films/{ident}/cancel")
            if state == "queued":
                f.ok("PATCH", "/api/queue", {"paused": True})
                f.pick(ident)
                assert f.approve(ident, "images")[0] == 200
        assert f.get(ident)["state"] == state
        prints = f.prints(ident)
        assert prints
        sql(site, "UPDATE takes SET created = datetime('now', '-100 days')")
        sql(site, "UPDATE projects SET created = datetime('now', '-100 days') WHERE id != 'defaut'")
        sql(site, "UPDATE media SET created = created - ?", 100 * DAY)
        activate(site, f.cookie)
        before = tree(site.folder / "projets" / ident) if (site.folder / "projets" / ident).is_dir() else {}
        warned(site)
        end = time.monotonic() + 20
        while state != "queued" and not gone(site, [made["items"][0]["id"]]) and time.monotonic() < end:
            time.sleep(.1)
        time.sleep(1.5)
        if state != "queued":  # une demande en attente suspend toute suppression : pas de témoin
            assert gone(site, [made["items"][0]["id"]]) and not any(p.exists() for p in files(site, made["items"][0]["id"])), "le nettoyage n'a pas tourné"
        assert f.prints(ident) == prints
        assert not before or tree(site.folder / "projets" / ident) == before
