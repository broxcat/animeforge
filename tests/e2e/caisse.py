"""Outils des essais de crédits (AF-38) : vérificateur d'invariants, demandes vraiment simultanées, deux processus.

Écrits d'après le cahier et docs/api.md, sans lire les essais de backend. `audit` relit la base seule, sans le code du produit.
"""

import http.client
import json
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing, contextmanager

import films
from comptes import Person, access, people, veteran
from instance import HOST, PASSWORD, Instance

PRICES = {"image": 1, "writing": 1, "video": 5, "upscale": 1, "upscale_1440": 1, "upscale_4k": 2, "film_short": 20, "film_normal": 40}  # recopiés du cahier ; agrandir : par minute de vidéo commencée (AF-35)
OPEN = ("queued", "running", "failed")
GIFT = 100  # crédits d'un compte neuf, tant que l'administrateur n'a pas changé ce nombre
# (méthode, adresse, champ) du réglage de ce nombre : nulle part ailleurs.
GIFT_ROUTE = ("PUT", "/api/credits/base", "amount")


# --- le vérificateur

def audit(folder, unpaid=(), dropped=0) -> list[str]:
    """Les invariants du paragraphe 3 du cahier. Rend les fautes, en toutes lettres.

    `unpaid` : images d'avant AF-38, sans débit. `dropped` : débits d'images dont la ligne est partie sans remboursement,
    parce que leur calcul était fini ou commencé ; l'essai qui en laisse le dit."""
    with closing(sqlite3.connect(folder / "projets/animeforge.db", timeout=20)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")  # tout au même instant
        return _audit(db, set(unpaid), dropped)


def _audit(db, unpaid, dropped) -> list[str]:
    bad, sums, debits, refunds = [], defaultdict(int), {}, {}
    accounts = {r["uid"]: r for r in db.execute("SELECT * FROM credit_accounts")}
    owners = {r["id"]: r["owner"] for r in db.execute("SELECT id, owner FROM projects")}
    for move in db.execute("SELECT * FROM credit_moves ORDER BY id"):
        uid, kind, amount = move["uid"], move["kind"], move["amount"]
        sums[uid] += amount
        what = f"mouvement {move['id']} ({kind} {amount}, demande {move['request']})"
        if uid in accounts and move["balance"] != sums[uid]:
            bad.append(f"{what} : solde noté {move['balance']}, somme {sums[uid]}")
        if move["balance"] < 0 or sums[uid] < 0:
            bad.append(f"{what} : solde négatif")
        if kind in ("débit", "remboursement"):
            book = debits if kind == "débit" else refunds
            if move["request"] is None:
                bad.append(f"{what} : sans demande")
            elif move["request"] in book:
                bad.append(f"{what} : deuxième {kind} de cette demande")
            else:
                book[move["request"]] = move
            if amount * (1 if kind == "débit" else -1) > 0:
                bad.append(f"{what} : mauvais signe")
        elif kind == "recharge" and amount < 0:
            bad.append(f"{what} : mauvais signe")
    for uid, account in accounts.items():
        if account["balance"] != sums[uid]:
            bad.append(f"compte {uid} : solde {account['balance']}, somme des mouvements {sums[uid]}")
        if account["balance"] < 0:
            bad.append(f"compte {uid} : solde négatif {account['balance']}")
    for uid, total in sums.items():
        if uid not in accounts and total:
            bad.append(f"compte {uid or '(vide)'} : {total} crédits en mouvements, sans ligne de crédits")
    for request, refund in refunds.items():
        debit = debits.get(request)
        if debit is None:
            bad.append(f"demande {request} : remboursée sans débit")
        elif (debit["uid"], -debit["amount"]) != (refund["uid"], refund["amount"]):
            bad.append(f"demande {request} : payée {-debit['amount']} par {debit['uid']}, rendue {refund['amount']} à {refund['uid']}")

    def covered(request, who, what):
        if request not in debits:
            bad.append(f"{what} : sans débit")
        elif request in refunds:
            bad.append(f"{what} : remboursé, et toujours là")
        elif debits[request]["uid"] != who:
            bad.append(f"{what} : payé par {debits[request]['uid']}, à {who}")

    # Toute demande payante a son débit. L'administrateur est tracé à 0 : comptes connus des crédits seulement.
    images = {r["id"]: r for r in db.execute("SELECT * FROM media WHERE origin = 'creation'")}
    for ident, row in images.items():
        if owners.get(row["project"]) in accounts and row["status"] in OPEN and ident not in unpaid:
            covered(ident, owners[row["project"]], f"image {ident} ({row['status']})")
    for film, job, upgrade in db.execute("SELECT project, job, upgrade FROM films").fetchall():
        if owners.get(film) in accounts:
            covered(job, owners[film], f"film {film}")
            upgrade and covered(upgrade, owners[film], f"passage en « normal » du film {film}")
    for task in db.execute("SELECT * FROM tasks WHERE job IS NOT NULL"):
        if owners.get(task["project"]) in accounts:
            covered(task["job"], owners[task["project"]], f"calcul {task['kind']} {task['shot']} de {task['project']}")
    seen = Counter(r["job"] for r in db.execute("SELECT job FROM tasks WHERE job IS NOT NULL UNION ALL SELECT job FROM credit_held"))
    bad += [f"paiement {job} employé {n} fois" for job, n in seen.items() if n > 1]
    for held in db.execute("SELECT * FROM credit_held"):
        if owners.get(held["project"]) in accounts:
            covered(held["job"], owners[held["project"]], f"payé d'avance {held['kind']} {held['shot']} de {held['project']}")
        elif held["project"] not in owners:
            bad.append(f"payé d'avance {held['job']} : son film n'existe plus")
    # Rien de payé puis perdu : le débit d'une image (12 signes, comme son identifiant) a sa ligne, ou son remboursement.
    lost = [r for r, d in debits.items() if r not in images and r not in refunds and d["amount"] and len(r) == 12]
    if len(lost) != dropped:
        bad.append(f"{len(lost)} image(s) payée(s) sans ligne ni remboursement, {dropped} attendue(s) : {lost}")
    # Toute demande qui attend est dans la file, une fois.
    places = Counter((r["kind"], r["ref"]) for r in db.execute("SELECT kind, ref FROM queue"))
    wanted = {("images", r["batch"]) for r in images.values() if r["status"] in ("queued", "running")}
    wanted |= {("film", r["project"]) for r in db.execute("SELECT DISTINCT t.project FROM tasks t JOIN films f ON f.project = t.project "
                                                         "WHERE t.status != 'failed' AND f.cancelled = 0")}
    bad += [f"{what} : absente de la file" for what in wanted if not places[what]]
    bad += [f"{what} : {n} fois dans la file" for what, n in places.items() if n > 1]
    return bad


def ledger(folder) -> dict:
    """Tout ce qu'un refus doit laisser identique : crédits, demandes, file, films et prises."""
    with closing(sqlite3.connect(folder / "projets/animeforge.db", timeout=20)) as db:
        db.execute("BEGIN")
        tables = ("credit_accounts", "credit_moves", "credit_prices", "credit_held", "credit_used", "media", "tasks", "takes", "queue", "storyboards")
        found = {name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall() for name in tables}
        found["films"] = db.execute("SELECT project, idea, length, auto, paused, cancelled, approved, revision, job, upgrade, spent FROM films ORDER BY project").fetchall()
        return found


# --- demandes simultanées

def salvo(calls, delays=None) -> list[tuple[int, dict]]:
    """Envoie toutes les demandes ensemble. `calls` : (site, compte, méthode, adresse, corps).

    Chaque connexion TLS est ouverte et sa demande envoyée avant le départ, sauf la fin : le dernier octet du corps, ou la fin des
    en-têtes quand le corps est vide (`cancel`, `retry`, DELETE n'attendent pas de corps : elles partiraient avant le signal)."""
    gate, found, wrong = threading.Barrier(len(calls)), [None] * len(calls), []

    def one(number, site, person, method, path, body):
        link = site.link(person.source, 60)
        try:
            data = json.dumps(body if body is not None else {}).encode()
            link.connect()
            lines = {"Host": f"{HOST}:{site.port}", "Origin": site.url, "Cookie": person.cookie, "Content-Type": "application/json",
                     "Content-Length": str(len(data))}
            whole = "".join([f"{method} {path} HTTP/1.1\r\n", *(f"{k}: {v}\r\n" for k, v in lines.items()), "\r\n"]).encode() + data
            kept = 1 if body else len(data) + 2
            link.sock.sendall(whole[:-kept])
            gate.wait(30)
            delays and time.sleep(delays[number])
            link.sock.sendall(whole[-kept:])
            reply = http.client.HTTPResponse(link.sock, method=method)
            reply.begin()
            found[number] = reply.status, json.loads(reply.read())
        except (OSError, ValueError, http.client.HTTPException, threading.BrokenBarrierError) as error:
            wrong.append((number, repr(error)))
            gate.abort()
        finally:
            link.close()
    threads = [threading.Thread(target=one, args=(n, *call)) for n, call in enumerate(calls)]
    [t.start() for t in threads]
    [t.join(90) for t in threads]
    assert not wrong and None not in found, (wrong, found)
    return found


@contextmanager
def second(site, port):
    """Un deuxième processus du produit sur les mêmes bases : il sert les mêmes routes, sans calculer (verrou de la file)."""
    with Instance(site.folder, port, tls=site.folder / "acces/tls") as other:
        assert other.process.pid != site.process.pid
        yield other


# --- un site avec des comptes et des crédits

class Bank:
    """L'administrateur et des utilisateurs, leurs crédits, et la vérification finale."""

    def __init__(self, site, *names, credits=0):
        self.site = site
        self.admin, *self.users = people(site, *names)
        self.unpaid, self.dropped = set(), 0
        self.told, self.read = set(), 0
        for user in self.users:
            self.fix(user, credits)
            user.ok("GET", "/api/projects")  # crée son projet par défaut

    def join(self, name, credits=0):
        """Un utilisateur neuf : chaque essai a le sien."""
        from comptes import Admin
        source = f"127.0.{1 + len(self.users) // 200}.{1 + len(self.users) % 200}"
        boss = Admin.__new__(Admin)
        boss.site, boss.cookie = self.site, self.admin.cookie
        user = Person(self.site, name, *boss.user(name, source), source)
        self.users.append(user)
        self.fix(user, credits)
        user.ok("GET", "/api/projects")
        return user

    def old(self, name):
        """Un compte d'avant AF-38, dont l'administrateur n'a jamais réglé les crédits."""
        source = f"127.0.8.{1 + len(self.users)}"
        user = Person(self.site, name, *veteran(self.site, name, source), source)
        self.users.append(user)
        user.ok("GET", "/api/projects")
        return user

    def gift(self, amount, who=None):
        """Règle les crédits de base des comptes à venir. Rend (code, réponse)."""
        assert GIFT_ROUTE, "docs/api.md ne dit pas encore comment régler les crédits de base"
        method, path, field = GIFT_ROUTE
        return (who or self.admin).call(method, path, {field: amount})

    def opened(self, *names) -> dict:
        """{nom: (solde, mouvements)} des comptes de ces noms, d'après les deux bases ; solde `None` : jamais réglé."""
        found = {}
        for uid, name in access(self.site, "SELECT uid, username FROM accounts WHERE role = 'user'"):
            if not names or name in names:
                balance = self.site.rows("SELECT balance FROM credit_accounts WHERE uid = ?", uid)
                found[name] = balance[0][0] if balance else None, [a for a, in self.site.rows("SELECT amount FROM credit_moves WHERE uid = ? ORDER BY id", uid)]
        return found

    def settle(self, user, **body):
        """Illimité demande le mot de passe administrateur (AF-39) ; `password=None` l'envoie absent."""
        if body.get("action") == "unlimited":
            body = {"password": PASSWORD, **body}
        body = {k: v for k, v in body.items() if (k, v) != ("password", None)}
        return self.admin.call("PUT", f"/api/accounts/{user.uid}/credits", body)

    def fix(self, user, amount):
        code, found = self.settle(user, action="set", amount=amount)
        assert (code, found) == (200, {"uid": user.uid, "balance": amount, "unlimited": found.get("unlimited")}), (code, found)

    def limit(self, user, unlimited: bool):
        code, found = self.settle(user, action="unlimited" if unlimited else "limited")
        assert code == 200 and found["unlimited"] is unlimited, (code, found)

    def prices(self, **values):
        code, found = self.admin.call("PUT", "/api/credits/prices", values or PRICES)
        assert code == 200 and found == {**found, **values}, (code, found)

    def pause(self, paused=True):
        self.admin.ok("PATCH", "/api/queue", {"paused": paused})

    def balance(self, user) -> int:
        return user.ok("GET", "/api/studio")["credits"]["balance"]

    def moves(self, user, *kinds):
        """[(sorte, montant, demande)] de ce compte."""
        found = self.site.rows("SELECT kind, amount, request FROM credit_moves WHERE uid = ? ORDER BY id", user.uid)
        return [m for m in found if not kinds or m[0] in kinds]

    def debits(self, user):
        return self.moves(user, "débit")

    def refunds(self, user):
        return self.moves(user, "remboursement")

    def media(self, user, status=None):
        found = self.site.rows("SELECT id, status FROM media WHERE origin = 'creation' AND project IN (SELECT id FROM projects WHERE owner = ?)", user.uid)
        return [i for i, s in found if status in (None, s)]

    def until(self, user, status, count, seconds=30):
        films.wait(lambda: len(self.media(user, status)) == count, seconds, f"{count} image(s) « {status} » ; vu : "
                   f"{self.site.rows('SELECT status, COUNT(*) FROM media GROUP BY status')}")

    def quiet(self):
        """La file est vide : une demande finie en sort juste après son enregistrement."""
        films.wait(lambda: not self.site.rows("SELECT 1 FROM queue"), 20, "file jamais vide")

    def check(self):
        """Invariants, moteurs et journal du serveur. Chaque faute n'est dite qu'une fois : le site sert à plusieurs essais, et
        celui qui suit une faute ne doit pas échouer pour elle."""
        found = audit(self.site.folder, self.unpaid, self.dropped)
        # « refait » : deux films de la même idée se ressemblent ; les essais de coupure le contrôlent eux-mêmes.
        found += [f for f in films.faults(self.site.computed()) if not f.startswith("refait")]
        with open(self.site.folder / "serveur.txt") as log:
            log.seek(self.read)
            found += [f"la base a refusé ce que le code devait refuser : {line.strip()}" for line in log if line.startswith("sqlite3.IntegrityError")]
            self.read = log.tell()
        new = [f for f in found if f not in self.told]
        self.told.update(found)
        assert not new, new


def image(person, count=1, prompt="a quiet street", **more) -> list[str]:
    return [m["id"] for m in person.ok("POST", "/api/creations", {"prompt": prompt, "count": count, **more})["items"]]


def refused(answer, cost, balance):
    """Le refus du contrat, au mot près."""
    code, found = answer
    assert code == 402 and (found["cost"], found["balance"]) == (cost, balance), answer
    assert re.fullmatch(rf"Il te faut {cost} crédits?, il t'en reste {balance}\. Demande une recharge à l'administrateur\.", found["detail"]), found


def started(site, prompt) -> int:
    """Nombre de calculs commencés pour ce texte, d'après le journal des moteurs."""
    return sum(line["event"] == "start" and line["prompt"] == prompt for line in site.computed())


class Studio(films.Films):
    """Les outils de films, au nom d'un utilisateur."""

    def __init__(self, person):
        self.site, self.person, self.cookie = person.site, person, person.cookie

    def call(self, method, path, body=None, **headers):
        return self.person.call(method, path, body, **headers)

    def accept(self, method, path, body):
        """Comme la page : demander, lire le coût du 409, puis confirmer en le renvoyant. Rend (coût annoncé ou None, code, réponse).

        Un second 409 qui redemande un prix ou une confirmation est une faute : rien n'a changé entre les deux."""
        code, found = self.call(method, path, body)
        if code != 409 or "affected" not in found:
            return None, code, found
        cost = found["affected"]["cost"]
        code, found = self.call(method, path, {**body, "confirm": True, "cost": cost})
        assert not (code == 409 and "affected" in found), ("le coût annoncé n'est pas accepté", cost, found)
        return cost, code, found

    def fix(self, method, path, body) -> int | None:
        """`accept`, qui doit réussir. Rend le coût annoncé."""
        cost, code, found = self.accept(method, path, body)
        assert code == 200, (method, path, code, found)
        return cost

    def file(self, take, **headers):
        return self.person.raw("GET", f"/api/takes/{take}/file", **headers)
