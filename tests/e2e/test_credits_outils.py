"""Le vérificateur d'invariants trouve chaque faute, et la base elle-même refuse un solde négatif et un registre retouché.

Sans serveur : une base du produit, remplie à la main, puis abîmée d'une seule façon à chaque essai."""

import sqlite3

import pytest
from caisse import audit
from instance import settings

ANA, BOB = "a" * 32, "b" * 32
MOVE = "INSERT INTO credit_moves (at, uid, kind, amount, balance, request, render, author) VALUES (1, ?, ?, ?, ?, ?, 'image', 'x')"
IMAGE = ("INSERT INTO media (id, project, origin, kind, status, batch, title, prompt, full_prompt, model, ratio, resolution, width, height, ext, created) "
         "VALUES (?, 'pa', 'creation', 'image', ?, ?, '', '', '', '', '', '', 1, 1, 'png', 1)")


@pytest.fixture
def db(tmp_path):
    """Ana : 10 crédits, une image en attente (payée 1), une annulée (rendue), un film payé 5 dont une prise payée 1, une payée d'avance."""
    from animeforge.accounts import Accounts
    from animeforge.owned import migrate
    config = settings(tmp_path)
    config.projects_dir.mkdir(parents=True)
    migrate(config, Accounts(config.config_dir))
    conn = sqlite3.connect(config.db_path, isolation_level=None)
    conn.execute("INSERT INTO projects (id, idea, name, owner) VALUES ('pa', '', 'a', ?), ('fa', '', 'f', ?)", (ANA, ANA))
    for uid in (ANA, BOB):
        conn.execute("INSERT INTO credit_accounts (uid, balance) VALUES (?, 0)", (uid,))
    for move in [("fixé", 10, 10, None), ("débit", -1, 9, "0123456789a1"), ("débit", -1, 8, "0123456789a2"), ("remboursement", 1, 9, "0123456789a2"),
                 ("débit", -5, 4, "film"), ("débit", -1, 3, "prise"), ("débit", -1, 2, "avance")]:
        conn.execute(MOVE, (ANA, *move))
    conn.execute("UPDATE credit_accounts SET balance = 2 WHERE uid = ?", (ANA,))
    conn.execute(IMAGE, ("0123456789a1", "queued", "lot"))
    conn.execute("INSERT INTO films (project, idea, length, auto, created, updated, since, job) VALUES ('fa', '', 'short', 0, 1, 1, 1, 'film')")
    conn.execute("INSERT INTO tasks (project, kind, shot, job) VALUES ('fa', 'image', 'p1', 'prise')")
    conn.execute("INSERT INTO credit_held (job, project, kind, shot) VALUES ('avance', 'fa', 'video', 'p1')")
    conn.execute("INSERT INTO queue (kind, ref, position) VALUES ('images', 'lot', 1), ('film', 'fa', 2)")
    yield conn
    conn.close()


def test_une_base_juste_est_acceptee(db, tmp_path):
    assert audit(tmp_path) == []


FAULTS = {
    "solde changé sans mouvement": ("UPDATE credit_accounts SET balance = 9", "somme des mouvements"),
    "mouvement sans solde": (MOVE.replace("?, ?, ?, ?, ?", f"'{ANA}', 'recharge', 5, 7, 'r1'"), "somme des mouvements"),
    "solde noté faux": (MOVE.replace("?, ?, ?, ?, ?", f"'{BOB}', 'fixé', 0, 4, NULL"), "solde noté"),
    "débit sans demande": (MOVE.replace("?, ?, ?, ?, ?", f"'{BOB}', 'débit', 0, 0, NULL"), "sans demande"),
    "débit qui crédite": (MOVE.replace("?, ?, ?, ?, ?", f"'{BOB}', 'débit', 3, 3, 'z'"), "mauvais signe"),
    "remboursement sans débit": (MOVE.replace("?, ?, ?, ?, ?", f"'{BOB}', 'remboursement', 0, 0, 'jamais'"), "remboursée sans débit"),
    "remboursement à un autre": (MOVE.replace("?, ?, ?, ?, ?", f"'{BOB}', 'remboursement', 1, 1, '0123456789a1'"), "rendue 1 à"),
    "remboursé et toujours en file": (MOVE.replace("?, ?, ?, ?, ?", f"'{ANA}', 'remboursement', 1, 3, '0123456789a1'"), "toujours là"),
    "image en file sans débit": (IMAGE.replace("?, 'pa'", "'0123456789a9', 'pa'").replace("'image', ?, ?", "'image', 'queued', 'lot'"), "sans débit"),
    "image en échec sans débit": (IMAGE.replace("?, 'pa'", "'0123456789a9', 'pa'").replace("'image', ?, ?", "'image', 'failed', 'lot'"), "sans débit"),
    "image payée et perdue": ("DELETE FROM media", "sans ligne ni remboursement"),
    "film sans débit": ("UPDATE films SET job = NULL", "film fa : sans débit"),
    "prise payée par un inconnu": ("UPDATE tasks SET job = 'inconnu'", "calcul image p1 de fa : sans débit"),
    "un paiement pour deux calculs": ("UPDATE tasks SET job = 'avance'", "employé 2 fois"),
    "image absente de la file": ("DELETE FROM queue WHERE kind = 'images'", "absente de la file"),
    "film absent de la file": ("DELETE FROM queue WHERE kind = 'film'", "absente de la file"),
}


@pytest.mark.parametrize("name", FAULTS)
def test_chaque_faute_est_trouvee(db, tmp_path, name):
    statement, told = FAULTS[name]
    assert db.execute(statement).rowcount > 0, "l'essai n'a rien abîmé"
    found = audit(tmp_path)
    assert any(told in line for line in found), found


def test_deux_debits_ou_un_solde_negatif_sont_trouves(tmp_path, db):
    """La base du produit les refuse : ils sont écrits dans une copie des tables sans ses protections."""
    for table in ("credit_moves", "credit_accounts"):
        db.execute(f"CREATE TABLE libre AS SELECT * FROM {table}")
        db.execute(f"DROP TABLE {table}")
        db.execute(f"ALTER TABLE libre RENAME TO {table}")
    db.execute("INSERT INTO credit_moves (id, at, uid, kind, amount, balance, request, render, author) VALUES (99, 1, ?, 'débit', -3, -1, '0123456789a1', '', '')", (ANA,))
    db.execute("UPDATE credit_accounts SET balance = -1 WHERE uid = ?", (ANA,))
    found = " ; ".join(audit(tmp_path))
    assert "deuxième débit" in found and "solde négatif -1" in found, found


# --- les protections de la base, sans passer par le code : le dernier filet

def test_la_base_refuse_un_solde_negatif(db):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("UPDATE credit_accounts SET balance = balance - 3 WHERE uid = ?", (ANA,))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("INSERT INTO credit_accounts (uid, balance) VALUES ('neuf', -1)")
    assert db.execute("SELECT balance FROM credit_accounts WHERE uid = ?", (ANA,)).fetchone() == (2,)


@pytest.mark.parametrize("statement", ["UPDATE credit_moves SET amount = 0", "UPDATE credit_moves SET author = 'autre' WHERE id = 1", "DELETE FROM credit_moves",
                                       "DELETE FROM credit_moves WHERE id = 1"])
def test_le_registre_ne_se_retouche_pas(db, statement):
    before = db.execute("SELECT * FROM credit_moves").fetchall()
    with pytest.raises(sqlite3.DatabaseError):
        db.execute(statement)
    assert db.execute("SELECT * FROM credit_moves").fetchall() == before


@pytest.mark.parametrize("kind", ["débit", "remboursement"])
def test_un_seul_debit_et_un_seul_remboursement_par_demande(db, kind):
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        db.execute(MOVE, (ANA, kind, 0, 2, "0123456789a2"))


def test_remplacer_une_ligne_du_registre(db):
    """INSERT OR REPLACE efface sans déclencheur DELETE, sauf si « recursive_triggers » est actif : le produit ne doit pas s'en servir."""
    from pathlib import Path

    import animeforge
    for path in Path(animeforge.__file__).parent.glob("*.py"):
        text = path.read_text()
        assert "REPLACE INTO credit_moves" not in text and "REPLACE INTO credit_accounts" not in text, path
