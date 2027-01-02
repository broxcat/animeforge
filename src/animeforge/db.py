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
-- Suppression automatique (cleanup.py). Aucune clé étrangère : une version précédente doit pouvoir
-- supprimer un projet ou un média sans connaître ces tables.
CREATE TABLE IF NOT EXISTS cleanup (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    days INTEGER DEFAULT 30,                    -- NULL : jamais
    active INTEGER NOT NULL DEFAULT 0,          -- livrée désactivée : il faut confirmer
    suspended TEXT,                             -- phrase, après un saut d'horloge
    counter REAL NOT NULL DEFAULT 0,            -- secondes d'horloge monotone, service en marche
    last_wall REAL,
    generation INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS announcements (      -- suppressions annoncées
    kind TEXT NOT NULL, item TEXT NOT NULL, signature TEXT NOT NULL DEFAULT '', counter REAL NOT NULL,
    PRIMARY KEY (kind, item)
);
CREATE TABLE IF NOT EXISTS deletions (          -- journal, jamais vidé
    seq INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, item TEXT NOT NULL, project TEXT NOT NULL,
    title TEXT NOT NULL, created REAL, size INTEGER NOT NULL, days INTEGER NOT NULL,
    files TEXT NOT NULL,                        -- JSON : [dossiers, nom, identité du fichier]
    state TEXT NOT NULL, reason TEXT
);
-- Films (AF-10). Aucune clé étrangère, pour la même raison que ci-dessus.
CREATE TABLE IF NOT EXISTS films (
    project TEXT PRIMARY KEY,                   -- un film est un projet
    idea TEXT NOT NULL,
    length TEXT NOT NULL,                       -- short ou normal
    auto INTEGER NOT NULL DEFAULT 0,            -- « sans arrêt »
    approved INTEGER NOT NULL DEFAULT 0,        -- 0 : rien, 1 : storyboard, 2 : images
    rebuild INTEGER NOT NULL DEFAULT 0,         -- film à remonter
    revision INTEGER NOT NULL DEFAULT 0,        -- change à chaque modification du storyboard
    paused INTEGER NOT NULL DEFAULT 0,
    cancelled INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    phase TEXT NOT NULL DEFAULT '',             -- « étape/état » vu au dernier passage, depuis `since`
    since REAL NOT NULL DEFAULT 0,
    dirty INTEGER NOT NULL DEFAULT 1            -- modifié depuis ce passage
);
CREATE TABLE IF NOT EXISTS tasks (              -- un calcul demandé ; la ligne part quand sa prise est enregistrée
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,                         -- storyboard, shot, image, video, film
    shot TEXT NOT NULL DEFAULT '',
    params TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',      -- queued, running, failed
    error TEXT
);
CREATE TABLE IF NOT EXISTS queue (              -- ordre commun des films et des images de la page Générer
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                         -- film (ref : projet) ou images (ref : lot)
    ref TEXT NOT NULL,
    position INTEGER NOT NULL,
    UNIQUE (kind, ref)
);
CREATE TABLE IF NOT EXISTS queue_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    paused INTEGER NOT NULL DEFAULT 0,
    error TEXT,                                 -- panne générale : la file est arrêtée
    waiting TEXT,                               -- carte prise : la file réessaie
    holder INTEGER,                             -- demande dont l'étape est commencée
    stage TEXT
);
-- Voix (AF-42). Table à part : une version précédente l'ignore. AUTOINCREMENT : le numéro d'une demande annulée
-- ne sert jamais à une autre, pendant qu'un calcul la termine encore.
CREATE TABLE IF NOT EXISTS voice_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voice TEXT NOT NULL,                        -- identifiant de la voix, dossier de moteur-voix/voices
    scene TEXT NOT NULL,                        -- empreinte SHA-256 de la scène
    name TEXT NOT NULL,                         -- nom du fichier, pour l'affichage
    step TEXT NOT NULL,                         -- separation (étape 05) ou speakers (étape 06)
    speakers INTEGER,                           -- nombre de personnes, s'il est connu
    target TEXT,                                -- groupe choisi comme la voix cherchée
    status TEXT NOT NULL DEFAULT 'queued',      -- queued, running, question, done, failed
    question TEXT,                              -- JSON {kind, text, choices}
    error TEXT,
    result TEXT,                                -- JSON
    created REAL NOT NULL,
    updated REAL NOT NULL,
    UNIQUE (voice, scene, step)
);
-- Page Voix (AF-43). Tables à part : une version précédente les ignore, et ne voit donc jamais les étapes qu'elle
-- ne sait pas calculer (`voice_work`).
CREATE TABLE IF NOT EXISTS voices (
    id TEXT PRIMARY KEY,                        -- dossier de moteur-voix/voices
    owner TEXT NOT NULL,                        -- uid du compte
    name TEXT NOT NULL,
    lang TEXT NOT NULL,
    refs TEXT,                                  -- JSON {usable, needed, missing}, dernier rapport du moteur
    deleted INTEGER NOT NULL DEFAULT 0,         -- ses fichiers restent à effacer
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_clips (
    id TEXT PRIMARY KEY,
    voice TEXT NOT NULL,
    name TEXT NOT NULL,                         -- nom d'origine, pour l'affichage
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    head TEXT NOT NULL,                         -- SHA-256 du premier et du dernier Mo, calculée par la page
    digest TEXT,                                -- SHA-256 entier : le dépôt est terminé et vérifié
    duration REAL,
    speakers INTEGER,
    track INTEGER,
    analysed INTEGER NOT NULL DEFAULT 0,        -- audio extrait et enregistré : la vidéo n'a plus à rester
    cleared INTEGER NOT NULL DEFAULT 0,         -- la vidéo est effacée
    finished INTEGER NOT NULL DEFAULT 0,
    chosen_by TEXT,                             -- user ou auto
    forget INTEGER NOT NULL DEFAULT 0,          -- « Refaire » : oublier la personne choisie
    result TEXT,                                -- JSON
    deleted INTEGER NOT NULL DEFAULT 0,         -- sa vidéo reste à effacer
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS voice_clips_voice ON voice_clips (voice);
CREATE TABLE IF NOT EXISTS voice_work (         -- étapes analysis, review et drop
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    voice TEXT NOT NULL,
    scene TEXT NOT NULL,                        -- empreinte du clip ; vide pour review
    name TEXT NOT NULL,
    step TEXT NOT NULL,
    track INTEGER,
    status TEXT NOT NULL DEFAULT 'queued',
    question TEXT,
    error TEXT,
    result TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    UNIQUE (voice, scene, step)
);
CREATE TABLE IF NOT EXISTS voice_answers (      -- réponses sur les passages : l'état voulu, en entier
    voice TEXT NOT NULL,
    segment TEXT NOT NULL,
    validated INTEGER,                          -- 1, 0 ou NULL (à écouter)
    emotion TEXT,
    applied INTEGER NOT NULL DEFAULT 0,         -- écrite dans le jeu de données
    updated REAL NOT NULL,
    PRIMARY KEY (voice, segment)
);
-- Crédits (AF-38). Tables à part, et colonnes ajoutées avec une valeur par défaut : une version précédente les ignore.
CREATE TABLE IF NOT EXISTS credit_accounts (    -- la ligne existe dès que l'administrateur a réglé ce compte
    uid TEXT PRIMARY KEY,
    balance INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
    unlimited INTEGER NOT NULL DEFAULT 0 CHECK (unlimited IN (0, 1))
);
CREATE TABLE IF NOT EXISTS credit_moves (       -- registre : on ajoute, rien ne change ni ne part
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    uid TEXT NOT NULL,                          -- compte concerné ; vide pour un prix
    kind TEXT NOT NULL,                         -- débit, remboursement, fixé, recharge, illimité, limité, prix
    amount INTEGER NOT NULL,                    -- signé : solde = somme des montants du compte
    balance INTEGER NOT NULL,                   -- solde après
    request TEXT,                               -- demande payée ; au plus un débit et un remboursement
    render TEXT NOT NULL DEFAULT '',            -- clé du prix
    author TEXT NOT NULL,
    UNIQUE (request, kind)
);
CREATE TRIGGER IF NOT EXISTS credit_moves_kept BEFORE UPDATE ON credit_moves
BEGIN SELECT RAISE(ABORT, 'le registre des crédits ne se modifie pas'); END;
CREATE TRIGGER IF NOT EXISTS credit_moves_stay BEFORE DELETE ON credit_moves
BEGIN SELECT RAISE(ABORT, 'le registre des crédits ne s''efface pas'); END;
CREATE TABLE IF NOT EXISTS credit_base (          -- crédits d'un nouveau compte, s'ils ont été réglés
    id INTEGER PRIMARY KEY CHECK (id = 1), amount INTEGER NOT NULL CHECK (amount >= 0));
CREATE TABLE IF NOT EXISTS credit_prices (name TEXT PRIMARY KEY, price INTEGER NOT NULL CHECK (price >= 0));
CREATE TABLE IF NOT EXISTS credit_held (        -- payé d'avance : sa demande (`tasks`) n'est pas encore créée
    job TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,                         -- image, video, ou film (forfait d'une réécriture)
    shot TEXT NOT NULL DEFAULT '',
    by TEXT                                     -- NULL : attend sa tâche ; sinon la réécriture qui l'a demandé
);
CREATE TABLE IF NOT EXISTS credit_used (        -- droits du forfait consommés, par plan
    project TEXT NOT NULL,
    shot TEXT NOT NULL,
    kind TEXT NOT NULL,                         -- image ou video
    used INTEGER NOT NULL,
    PRIMARY KEY (project, shot, kind)
);
-- Agrandir (AF-35). Tables à part : une version précédente les ignore.
CREATE TABLE IF NOT EXISTS upscales (           -- une vidéo source, dans projects/upscales/<id>
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,                        -- uid du compte
    name TEXT NOT NULL,
    ext TEXT NOT NULL,
    origin TEXT NOT NULL,                       -- upload ou film
    film TEXT,
    film_take INTEGER,
    size INTEGER NOT NULL,                      -- annoncée par le dépôt
    head TEXT,
    state TEXT NOT NULL,                        -- uploading, checking, ready, refused
    error TEXT,
    code TEXT,
    info TEXT,                                  -- JSON de Source, une fois contrôlée
    progress REAL,
    touched REAL NOT NULL,                      -- dernier morceau reçu
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS upscale_samples (    -- un essai : ses calculs sont dans upscale_jobs
    id TEXT PRIMARY KEY,
    video TEXT NOT NULL,
    start_s REAL NOT NULL,
    seconds REAL NOT NULL,
    resolution TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS upscale_jobs (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    video TEXT NOT NULL,                        -- vide pour une préparation
    kind TEXT NOT NULL,                         -- render, sample, prepare
    sample TEXT,
    choice TEXT NOT NULL,                       -- JSON de Choice
    source TEXT,                                -- préparation : « 832x480 »
    state TEXT NOT NULL,                        -- queued, running, pausing, paused, done, failed, cancelled
    started INTEGER NOT NULL DEFAULT 0,         -- un calcul a commencé : annuler ne rend plus rien
    cost INTEGER NOT NULL DEFAULT 0,
    paid TEXT,                                  -- demande au registre des crédits
    refunded INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    width INTEGER,
    height INTEGER,
    container TEXT,
    estimate REAL,                              -- secondes annoncées, marge comprise
    out_bytes INTEGER,                          -- haut de la sortie annoncée : réservé dans la place du compte
    assembly REAL,                              -- secondes d'assemblage annoncées par le moteur, sans marge
    work_bytes INTEGER,                         -- tout ce qu'il écrira : compté dans la réserve de l'hôte (AF-44)
    frames_done INTEGER,
    frames_total INTEGER,
    chunks_done INTEGER,
    chunks_total INTEGER,
    elapsed REAL NOT NULL DEFAULT 0,
    phase TEXT,
    result TEXT,
    warnings TEXT,
    play TEXT,                                  -- copie de lecture d'un .mkv : preparing, ready, failed
    play_error TEXT,
    play_at REAL,                               -- préparée ou regardée pour la dernière fois
    created REAL NOT NULL,
    finished REAL
);
CREATE TABLE IF NOT EXISTS storyboards (        -- storyboards remplacés, gardés
    project TEXT NOT NULL, revision INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY (project, revision)
);
"""

# Après l'ajout des colonnes. Ce qui protège ou relâche un élément annule son annonce, qui que ce soit qui écrive,
# version précédente comprise : il repassera par les 7 jours d'avertissement.
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS media_changed AFTER UPDATE OF favorite, keep, status, project ON media
BEGIN DELETE FROM announcements WHERE kind = 'media' AND item = NEW.id; END;
CREATE TRIGGER IF NOT EXISTS media_gone AFTER DELETE ON media
BEGIN DELETE FROM announcements WHERE kind = 'media' AND item = OLD.id; END;
CREATE TRIGGER IF NOT EXISTS portrait_added AFTER INSERT ON characters
BEGIN DELETE FROM announcements WHERE kind = 'media' AND item = NEW.portrait; END;
CREATE TRIGGER IF NOT EXISTS portrait_changed AFTER UPDATE OF portrait ON characters
BEGIN DELETE FROM announcements WHERE kind = 'media' AND item IN (OLD.portrait, NEW.portrait); END;
CREATE TRIGGER IF NOT EXISTS portrait_removed AFTER DELETE ON characters
BEGIN DELETE FROM announcements WHERE kind = 'media' AND item = OLD.portrait; END;
CREATE TRIGGER IF NOT EXISTS take_added AFTER INSERT ON takes
BEGIN DELETE FROM announcements WHERE kind = 'takes' AND item = NEW.project; END;
CREATE TRIGGER IF NOT EXISTS project_keep AFTER UPDATE OF keep ON projects
BEGIN DELETE FROM announcements WHERE kind = 'takes' AND item = NEW.id; END;
"""


class Refused(ValueError):
    """Demande impossible ; le texte est montré tel quel dans l'interface. `extra` complète la réponse."""

    def __init__(self, text: str, code: int = 422, **extra):
        super().__init__(text)
        self.code, self.extra = code, extra


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # AF-35 : le prix `upscale` change de sens (par minute). Une seule fois, avant que les tables d'Agrandir
        # existent : l'ancien défaut (5) enregistré ne devient pas 5 crédits par minute. Un autre prix choisi reste.
        tables = {row["name"] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "credit_prices" in tables and "upscales" not in tables:
            self.conn.execute("DELETE FROM credit_prices WHERE name = 'upscale' AND price = 5")
        self.conn.executescript(SCHEMA)
        # Bases créées avant l'ajout de ces colonnes.
        for table, name, kind in (("takes", "cause", "TEXT"), ("takes", "source", "INTEGER REFERENCES takes(id)"),
                                  ("projects", "name", "TEXT"), ("media", "keep", "INTEGER NOT NULL DEFAULT 0"),
                                  ("projects", "keep", "INTEGER NOT NULL DEFAULT 0"),
                                  ("takes", "settings", "TEXT"), ("takes", "duration", "REAL"),
                                  ("takes", "chosen", "TEXT"), ("takes", "discarded", "TEXT"),
                                  # AF-38 : débit d'une tâche ou d'un forfait ; `spent` : calcul coupé par son
                                  # propriétaire, plus de remboursement.
                                  ("tasks", "job", "TEXT"), ("tasks", "spent", "INTEGER NOT NULL DEFAULT 0"),
                                  ("films", "job", "TEXT"), ("films", "spent", "INTEGER NOT NULL DEFAULT 0"),
                                  ("films", "upgrade", "TEXT"),  # débit du passage de « court » à « normal »
                                  # `closed` : compte désactivé ou supprimé (access.db) ; `finishing` : film annulé
                                  # pour cette raison, dont le calcul en cours finit.
                                  ("credit_accounts", "closed", "INTEGER NOT NULL DEFAULT 0"),
                                  ("films", "finishing", "INTEGER NOT NULL DEFAULT 0"),
                                  ("films", "written", "TEXT"),  # durée du dernier storyboard écrit
                                  ("upscale_jobs", "out_bytes", "INTEGER"),
                                  ("upscale_jobs", "work_bytes", "INTEGER"),
                                  ("upscale_jobs", "assembly", "REAL")):  # AF-35
            if name not in {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        self.conn.executescript(TRIGGERS)
        # Lu d'abord : ouvrir la base ne doit pas demander à écrire.
        if not self.conn.execute("SELECT 1 FROM cleanup").fetchone():
            self.conn.execute("INSERT OR IGNORE INTO cleanup (id) VALUES (1)")
        if not self.conn.execute("SELECT 1 FROM queue_state").fetchone():
            self.conn.execute("INSERT OR IGNORE INTO queue_state (id) VALUES (1)")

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
    def reading(self):
        """Plusieurs lectures du même instant : un calcul fini entre deux ne se voit pas à moitié."""
        if self.conn.in_transaction:
            yield
            return
        self.conn.execute("BEGIN")
        try:
            yield
        finally:
            self.conn.execute("COMMIT")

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
