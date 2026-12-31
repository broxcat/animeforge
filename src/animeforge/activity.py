"""Activité vue par l'administrateur (AF-39) : ce qui est déjà enregistré, réuni, sans rien écrire.

Deux sources dans deux bases : les actions sur les comptes (access.db) et le registre des crédits (animeforge.db).
Chacune est lue dans l'ordre de ses numéros, qui ne font que croître, puis les deux sont mêlées par date. Le curseur
`<action>-<mouvement>` dit sous quel numéro continuer dans chaque source : rien n'est perdu ni répété, même à dates
égales, et ce qui arrive après la première page reste au-dessus d'elle.

Aucun titre, texte, projet, identifiant de demande ni adresse ne sort d'ici (AF-37).
"""

from animeforge import credits
from animeforge.accounts import Accounts
from animeforge.db import Database

ACTIONS = {"créer": "account_created", "nouveau mot de passe": "password_reset", "désactiver": "account_disabled",
           "réactiver": "account_enabled", "supprimer": "account_deleted", "ouvrir l'espace": "space_opened"}
MOVES = {"débit": "debit", "remboursement": "refund", "base": "credits_base", "fixé": "credits_set",
         "recharge": "credits_added", "illimité": "credits_unlimited", "limité": "credits_limited",
         "prix": "price_changed", "nombre de base": "base_changed"}
SPENDING = {"debit", "refund"}
AMOUNTS = SPENDING | {"credits_base", "credits_set", "credits_added"}
SETTINGS = {"price_changed", "base_changed"}  # aucun compte visé
UNKNOWN_NAME = "compte supprimé"  # noté par le journal quand le nom était déjà perdu


def page(accounts: Accounts, db: Database, admin: str | None, limit: int, after: str | None) -> dict:
    below = [int(number) for number in after.split("-")] if after else [None, None]
    # Une ligne de plus par source : savoir s'il en reste.
    found = [accounts.actions(below[0], limit + 1),
             credits.moves(db.conn, below[1], limit + 1, ("", admin or ""))]
    if not after:  # une source dont rien n'est pris sur cette page garde son plafond d'aujourd'hui
        below = [rows[0]["id"] + 1 if rows else 1 for rows in found]
    taken, used = [], [0, 0]
    while len(taken) < limit:
        heads = [(rows[used[n]]["at"], -n) for n, rows in enumerate(found) if used[n] < len(rows)]
        if not heads:
            break
        source = -max(heads)[1]
        row = found[source][used[source]]
        used[source] += 1
        below[source] = row["id"]
        taken.append((source, row))
    more = any(used[n] < len(rows) for n, rows in enumerate(found))
    return {"items": _shown(accounts, taken), "next": f"{below[0]}-{below[1]}" if more else None}


def _shown(accounts: Accounts, taken: list) -> list[dict]:
    names = accounts.names()  # lus après les lignes : un compte tout neuf est connu
    wanted = {row["target"] if source == 0 else row["uid"] for source, row in taken}
    wanted |= {row["actor"] if source == 0 else row["author"] for source, row in taken}
    former = accounts.former_names(wanted - names.keys())

    def who(uid: str | None) -> dict | None:
        if not uid:
            return None
        if uid in names:
            return {"uid": uid, "username": names[uid], "deleted": False}
        name = former.get(uid)
        return {"uid": uid, "username": None if name == UNKNOWN_NAME else name, "deleted": True}

    items = []
    for source, row in taken:
        item = dict.fromkeys(("account", "by", "amount", "balance", "item", "value"))
        if source == 0:
            kind = ACTIONS.get(row["action"], "other")
            item.update(account=who(row["target"]), by=who(row["actor"]))
        else:
            kind = MOVES.get(row["kind"], "other")
            name, _, value = row["render"].partition("=")
            if kind not in SETTINGS:
                item.update(account=who(row["uid"]), balance=row["balance"])
            if kind not in SPENDING:
                item["by"] = who(row["author"])
            if kind in AMOUNTS:
                item["amount"] = row["amount"]
            if kind in SPENDING or kind == "price_changed":
                item["item"] = name if name in credits.PRICES else None
            if kind in SETTINGS:
                item["value"] = int(value)
        items.append({"id": f"{'ac'[source]}{row['id']}", "at": row["at"], "type": kind, **item})
    return items
