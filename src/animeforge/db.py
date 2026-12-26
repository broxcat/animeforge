"""État des rendus. Une prise n'est enregistrée qu'une fois son fichier complet."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    idea TEXT NOT NULL,
    storyboard TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS takes (
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id),
    step TEXT NOT NULL,
    shot TEXT NOT NULL DEFAULT '',      -- vide pour une étape de toute la scène
    part INTEGER NOT NULL DEFAULT 0,    -- numéro de réplique pour les voix
    number INTEGER NOT NULL,
    path TEXT NOT NULL,                 -- relatif au dossier du projet
    prompt TEXT NOT NULL,
    seed INTEGER NOT NULL,
    model TEXT NOT NULL,
    seconds REAL NOT NULL,              -- temps de calcul
    score REAL,                         -- contrôle qualité, image et vidéo
    cause TEXT,                         -- cause du refus d'une vidéo : motion ou image
    source INTEGER REFERENCES takes(id), -- image clé d'où part une vidéo
    active INTEGER NOT NULL DEFAULT 1,  -- 0 si le plan a été refait depuis
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (project, step, shot, part, number)
);
CREATE TABLE IF NOT EXISTS failures (   -- plans en échec au dernier passage
    project TEXT NOT NULL REFERENCES projects(id),
    shot TEXT NOT NULL,                 -- vide pour une étape de toute la scène
    step TEXT NOT NULL,
    error TEXT NOT NULL,
    PRIMARY KEY (project, shot)
);
CREATE TABLE IF NOT EXISTS media (      -- créations et imports de l'interface, et file d'attente
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL REFERENCES projects(id),
    origin TEXT NOT NULL,               -- creation ou import
    kind TEXT NOT NULL,                 -- image ; video avec le lot B
    status TEXT NOT NULL,               -- queued, running, done, failed
    batch TEXT NOT NULL,                -- images demandées ensemble
    title TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',    -- texte saisi, personnages cités par identifiant
    full_prompt TEXT NOT NULL DEFAULT '', -- texte envoyé au modèle, descriptions insérées
    model TEXT NOT NULL DEFAULT '',
    ratio TEXT NOT NULL DEFAULT '',
    resolution TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    seed INTEGER,
    ext TEXT NOT NULL DEFAULT 'png',
    favorite INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    seconds REAL,                       -- temps de calcul
    created REAL NOT NULL,
    finished REAL
);
CREATE INDEX IF NOT EXISTS media_project ON media (project, seq);
CREATE INDEX IF NOT EXISTS media_status ON media (status);
CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    portrait TEXT,                      -- identifiant d'un média, s'il existe encore
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    digest TEXT PRIMARY KEY,
    tag TEXT NOT NULL,
    created REAL NOT NULL
);
"""


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        # Bases créées avant l'ajout de ces colonnes.
        for table, name, kind in (("takes", "cause", "TEXT"), ("takes", "source", "INTEGER REFERENCES takes(id)"),
                                  ("projects", "name", "TEXT")):
            if name not in {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    def close(self):
        self.conn.close()

    def create_project(self, ident: str, idea: str):
        self.conn.execute("INSERT INTO projects (id, idea) VALUES (?, ?)", (ident, idea))

    def project(self, ident: str):
        return self.conn.execute("SELECT * FROM projects WHERE id = ?", (ident,)).fetchone()

    def projects(self):
        return self.conn.execute("SELECT * FROM projects ORDER BY created, id").fetchall()

    def set_storyboard(self, ident: str, text: str):
        self.conn.execute("UPDATE projects SET storyboard = ? WHERE id = ?", (text, ident))

    def takes(self, project: str, step=None, shot=None, part=None, active_only=True):
        query, args = "SELECT * FROM takes WHERE project = ?", [project]
        for column, value in (("step", step), ("shot", shot), ("part", part)):
            if value is not None:
                query += f" AND {column} = ?"
                args.append(value)
        if active_only:
            query += " AND active = 1"
        return self.conn.execute(query + " ORDER BY id", args).fetchall()

    def add_take(self, **values):
        columns = ", ".join(values)
        marks = ", ".join("?" * len(values))
        self.conn.execute(f"INSERT INTO takes ({columns}) VALUES ({marks})", [*values.values()])

    def set_score(self, take_id: int, score: float, cause: str | None = None):
        self.conn.execute("UPDATE takes SET score = ?, cause = ? WHERE id = ?", (score, cause, take_id))

    def add_failure(self, project: str, shot: str, step: str, error: str):
        self.conn.execute("INSERT OR REPLACE INTO failures VALUES (?, ?, ?, ?)",
                          (project, shot, step, error))

    def failures(self, project: str):
        return self.conn.execute("SELECT * FROM failures WHERE project = ? ORDER BY rowid",
                                 (project,)).fetchall()

    def clear_failures(self, project: str):
        self.conn.execute("DELETE FROM failures WHERE project = ?", (project,))

    @contextmanager
    def transaction(self):
        """Tout ou rien, même si le processus est coupé au milieu."""
        self.conn.execute("BEGIN IMMEDIATE")
        with self.conn:
            yield

    def deactivate(self, project: str, targets: list[tuple[str, str]]):
        """Écarte les prises de chaque (étape, plan), en une seule transaction."""
        with self.transaction():
            for step, shot in targets:
                self.drop_takes(project, step, shot)

    def drop_takes(self, project: str, step: str, shot: str, part: int | None = None):
        query, args = "UPDATE takes SET active = 0 WHERE project = ? AND step = ? AND shot = ?", [project, step, shot]
        if part is not None:
            query, args = query + " AND part = ?", [*args, part]
        self.conn.execute(query, args)

    def move_voice(self, project: str, shot: str, part: int, to: str):
        """Rattache les prises d'une réplique à un autre plan, comme première réplique."""
        self.conn.execute("UPDATE takes SET shot = ?, part = 0 WHERE project = ? AND step = 'voice' "
                          "AND shot = ? AND part = ?", (to, project, shot, part))
