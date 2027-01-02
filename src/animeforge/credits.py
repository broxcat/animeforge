"""Crédits par compte (AF-38) : prix, débits, remboursements, réglages de l'administrateur.

Chaque fonction qui écrit est appelée dans la transaction de la demande qu'elle paie (`BEGIN IMMEDIATE`) : un refus
ou une coupure annule tout, demande comprise. Le fil de calcul ne débite ni ne refuse rien.

`payer` est ce qui porte `uid` et `admin` (owned.Space) ; None : le terminal, qui agit pour l'administrateur.
"""

import secrets
import sqlite3
import time

from animeforge.db import Refused

PRICES = {"image": 1, "writing": 1, "video": 5, "film_short": 20, "film_normal": 40,
          # Agrandir (AF-35) : par minute de vidéo commencée, selon la résolution (upscale : 1080p).
          "upscale": 1, "upscale_1440": 1, "upscale_4k": 2}
MAX_AMOUNT = 1_000_000
BASE = 100  # crédits d'un nouveau compte, tant que l'administrateur n'a pas choisi un autre nombre
GONE = "Cette recharge a déjà été faite avec d'autres valeurs. Recharge la page, puis recommence."


def new_job() -> str:
    """Identifiant d'une demande payante : `tasks.id` peut resservir après un effacement."""
    return secrets.token_hex(12)


def prices(conn: sqlite3.Connection) -> dict[str, int]:
    return {**PRICES, **{name: price for name, price in conn.execute("SELECT name, price FROM credit_prices")}}


def account(conn: sqlite3.Connection, uid: str | None) -> tuple[int, bool] | None:
    """(solde, illimité), ou None si l'administrateur n'a jamais réglé ce compte."""
    found = conn.execute("SELECT balance, unlimited FROM credit_accounts WHERE uid = ?", (uid,)).fetchone()
    return (found[0], bool(found[1])) if found else None


def closed(conn: sqlite3.Connection, uid: str | None) -> bool:
    return conn.execute("SELECT 1 FROM credit_accounts WHERE uid = ? AND closed = 1", (uid,)).fetchone() is not None


def free_of_charge(conn: sqlite3.Connection, payer) -> bool:
    if payer is None or payer.admin:
        return True
    found = account(conn, payer.uid)
    return bool(found and found[1])


def plural(number: int) -> str:
    return f"{number} crédit{'s' if number > 1 else ''}"


def _move(conn, uid: str, kind: str, amount: int, author: str, request: str | None = None, render: str = ""):
    found = account(conn, uid)
    conn.execute("INSERT INTO credit_moves (at, uid, kind, amount, balance, request, render, author) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (time.time(), uid, kind, amount, found[0] if found else 0, request, render, author))


def accepted(payer) -> int | None:
    """Le prix que la page a montré et que la personne a accepté (`cost` de sa demande)."""
    return getattr(payer, "accepted", None)


def charge(conn: sqlite3.Connection, payer, wanted: list[tuple[str, str, int]]):
    """La seule porte des débits. `wanted` : (demande, clé du prix, montant) ; tout est payé, ou rien.

    Illimité : chaque demande est tracée à 0, et le solde ne bouge pas. Un prix monté au-dessus de celui qui a été
    accepté refuse la demande.
    """
    if not wanted:
        return
    uid = (payer and payer.uid) or ""
    free = free_of_charge(conn, payer)
    total = 0 if free else sum(amount for _, _, amount in wanted)
    before = (account(conn, uid) or (0, False))[0]
    if accepted(payer) is not None and total > accepted(payer):
        raise Refused(f"Le prix a changé : {plural(total)} au lieu de {accepted(payer)}. Rien n'a été lancé.", 409,
                      cost=total)
    if total and conn.execute("UPDATE credit_accounts SET balance = balance - ? "
                              "WHERE uid = ? AND unlimited = 0 AND balance >= ?", (total, uid, total)).rowcount != 1:
        raise Refused(f"Il te faut {plural(total)}, il t'en reste {before}. Demande une recharge à l'administrateur.",
                      402, cost=total, balance=before)
    for request, render, amount in wanted:
        amount = 0 if free else amount
        before -= amount
        conn.execute("INSERT INTO credit_moves (at, uid, kind, amount, balance, request, render, author) "
                     "VALUES (?, ?, 'débit', ?, ?, ?, ?, ?)",
                     (time.time(), uid, -amount, before, request, render, uid))


def paid(conn: sqlite3.Connection, request: str) -> bool:
    return conn.execute("SELECT 1 FROM credit_moves WHERE request = ? AND kind = 'débit'",
                        (request,)).fetchone() is not None


def refund(conn: sqlite3.Connection, request: str | None):
    """Rend à celui qui a payé ce qu'il a payé, une fois. Sans débit, ou déjà rendu : rien."""
    found = conn.execute("SELECT uid, amount, render FROM credit_moves WHERE request = ? AND kind = 'débit' AND NOT "
                         "EXISTS (SELECT 1 FROM credit_moves WHERE request = ? AND kind = 'remboursement')",
                         (request, request)).fetchone()
    if found is None:
        return
    uid, amount, render = found[0], -found[1], found[2]
    if amount:
        conn.execute("UPDATE credit_accounts SET balance = balance + ? WHERE uid = ?", (amount, uid))
    _move(conn, uid, "remboursement", amount, uid, request, render)


# --- payé d'avance : une prise qui sera recalculée, avant que sa tâche existe

def hold(conn: sqlite3.Connection, job: str, project: str, kind: str, shot: str = "", by: str | None = None):
    conn.execute("INSERT OR REPLACE INTO credit_held (job, project, kind, shot, by) VALUES (?, ?, ?, ?, ?)",
                 (job, project, kind, shot, by))


def held(conn: sqlite3.Connection, project: str, kind: str, shot: str) -> list[str]:
    """Ce qui attend une tâche de ce plan ; la part d'une réécriture en cours n'en est pas."""
    return [row[0] for row in conn.execute(
        "SELECT job FROM credit_held WHERE project = ? AND kind = ? AND shot = ? AND by IS NULL ORDER BY rowid",
        (project, kind, shot))]


def use(conn: sqlite3.Connection, project: str, kind: str, shot: str) -> str | None:
    """Le paiement d'avance que prend une tâche qu'on crée."""
    found = held(conn, project, kind, shot)
    if not found:
        return None
    conn.execute("DELETE FROM credit_held WHERE job = ?", (found[0],))
    return found[0]


def release(conn: sqlite3.Connection, where: str, args: tuple):
    """Ce qui était payé d'avance et ne sera pas calculé : remboursé."""
    for (job,) in conn.execute(f"SELECT job FROM credit_held WHERE {where}", args).fetchall():
        refund(conn, job)
        conn.execute("DELETE FROM credit_held WHERE job = ?", (job,))


# --- réglages de l'administrateur

def settle(conn: sqlite3.Connection, uid: str, action: str, author: str, amount: int = 0,
           request: str | None = None) -> dict:
    """`set`, `add`, `unlimited` ou `limited`. Une recharge rejouée ne compte qu'une fois."""
    if action == "add":
        found = conn.execute("SELECT uid, amount FROM credit_moves WHERE request = ? AND kind = 'recharge'",
                             (request,)).fetchone()
        if found:
            if (found[0], found[1]) != (uid, amount):
                raise Refused(GONE, 409)
            balance, unlimited = account(conn, uid)
            return {"uid": uid, "balance": balance, "unlimited": unlimited}
    conn.execute("INSERT OR IGNORE INTO credit_accounts (uid) VALUES (?)", (uid,))
    before = account(conn, uid)[0]
    kind = {"set": "fixé", "add": "recharge", "unlimited": "illimité", "limited": "limité"}[action]
    if action in ("set", "add"):
        conn.execute("UPDATE credit_accounts SET balance = ? WHERE uid = ?",
                     (amount if action == "set" else before + amount, uid))
    else:
        conn.execute("UPDATE credit_accounts SET unlimited = ? WHERE uid = ?", (int(action == "unlimited"), uid))
    balance, unlimited = account(conn, uid)
    _move(conn, uid, kind, balance - before, author, request if action == "add" else None)
    return {"uid": uid, "balance": balance, "unlimited": unlimited}


def base(conn: sqlite3.Connection) -> int:
    found = conn.execute("SELECT amount FROM credit_base").fetchone()
    return found[0] if found else BASE


def set_base(conn: sqlite3.Connection, amount: int, author: str) -> int:
    """Pour les comptes créés ensuite."""
    if amount != base(conn):
        conn.execute("INSERT OR REPLACE INTO credit_base VALUES (1, ?)", (amount,))
        _move(conn, "", "nombre de base", 0, author, render=f"base={amount}")
    return amount


def grant(conn: sqlite3.Connection, uid: str, amount: int, author: str):
    """Les crédits de base d'un nouveau compte, une seule fois : la ligne du compte ne part jamais."""
    if conn.execute("INSERT OR IGNORE INTO credit_accounts (uid, balance) VALUES (?, ?)", (uid, amount)).rowcount:
        _move(conn, uid, "base", amount, author)


def set_prices(conn: sqlite3.Connection, wanted: dict[str, int], author: str) -> dict[str, int]:
    for name, price in wanted.items():
        if price != prices(conn)[name]:
            conn.execute("INSERT OR REPLACE INTO credit_prices VALUES (?, ?)", (name, price))
            _move(conn, "", "prix", 0, author, render=f"{name}={price}")
    return prices(conn)


def moves(conn: sqlite3.Connection, below: int | None, limit: int, unspent: tuple[str, str]) -> list:
    """Le registre, du dernier au premier, sous ce numéro. `unspent` : les comptes dont les débits et les
    remboursements, toujours à 0, ne sont pas montrés (terminal et administrateur)."""
    return conn.execute("SELECT id, at, uid, kind, amount, balance, render, author FROM credit_moves "
                        "WHERE (? IS NULL OR id < ?) AND NOT (kind IN ('débit', 'remboursement') AND uid IN (?, ?)) "
                        "ORDER BY id DESC LIMIT ?", (below, below, *unspent, limit)).fetchall()


def shown(conn: sqlite3.Connection, uid: str | None, admin: bool = False) -> dict:
    """Ce qu'un compte voit des siens."""
    if admin:
        return {"balance": None, "unlimited": True}
    balance, unlimited = account(conn, uid) or (0, False)
    return {"balance": balance, "unlimited": unlimited}
