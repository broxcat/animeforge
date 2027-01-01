-- Schéma de la base avant AF-10 (src/animeforge/db.py au commit 985d730), pour tester la migration.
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
ALTER TABLE projects ADD COLUMN name TEXT;
ALTER TABLE media ADD COLUMN keep INTEGER NOT NULL DEFAULT 0;
ALTER TABLE projects ADD COLUMN keep INTEGER NOT NULL DEFAULT 0;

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
