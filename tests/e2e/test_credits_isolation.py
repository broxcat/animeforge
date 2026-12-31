"""Activation, file commune et événements par compte, quota, comptes désactivés (AF-38, lot 2 : cahier, paragraphes 7 et 8).."""

import json
import sqlite3
import time
from collections import Counter
from contextlib import closing, nullcontext

import pytest
from caisse import Bank, Studio, image, ledger, salvo, second, started
from comptes import FOR_ACTIVATED, FOR_USERS, PASSWORD, access, model
from conftest import PORT, start
from films import wait
from monde import UNKNOWN, belongings, build, marks
from test_credits_direct import heard
from test_isolation import ATTEMPTS, alike, put
from test_isolation import told as whole
from test_securite import stream

SOON = {"detail": "La création arrive bientôt pour ton compte."}
WAITS, STOPPED = "La file attend : préviens l'administrateur.", "La file est arrêtée : préviens l'administrateur."
TECHNICAL = ("sudo", "systemctl", "journalctl", " Go", "mémoire graphique", "comfyui", "ComfyUI", "container", "Qwen", "Relancer la file")


@pytest.fixture(scope="module")
def opened(tmp_path_factory, tls):
    """Trois comptes remplis, chacun avec un film et des images ; ana est activée, bob est d'avant AF-38 et ne l'a jamais été."""
    with start(tmp_path_factory.mktemp("ouvert"), PORT + 2, tls) as site:
        persons = build(site)
        admin, ana, _ = persons
        for person in persons:  # leur projet par défaut et leurs vignettes naissent à la première visite
            person.ok("GET", "/api/projects")
        admin.ok("PUT", f"/api/accounts/{ana.uid}/credits", {"action": "set", "amount": 1000})
        site.persons = {p.name: p for p in persons}
        yield site


def secret(bank, person) -> list[str]:
    """Ce qui trahirait ce compte : ses identifiants, ses textes et son numéro."""
    rows = bank.site.rows("SELECT id, batch FROM media WHERE project IN (SELECT id FROM projects WHERE owner = ?)", person.uid)
    films = [i for i, in bank.site.rows("SELECT project FROM films WHERE project IN (SELECT id FROM projects WHERE owner = ?)", person.uid)]
    return [person.uid, person.name, f"SECRET de {person.name}", *films, *(x for row in rows for x in row if x)]


def told_nothing(bank, text, *others):
    found = [mark for person in others for mark in secret(bank, person) if mark in text]
    assert not found, (found, text[:3000])


# --- activation

def test_activation_compte_par_compte(bank):
    """Comptes d'avant AF-38 : installer n'ouvre rien ; régler les crédits une première fois, même à 0, ouvre ce compte et lui seul, en direct."""
    ana, bob = bank.old("activee"), bank.old("pasencore")
    calls = [("POST", "/api/creations", {"prompt": "x"}), ("POST", "/api/films", {"idea": "x"}), ("GET", "/api/films", None), ("POST", "/api/media/0123456789ab/retry", {}),
             ("POST", "/api/media/0123456789ab/cancel", {}), ("POST", "/api/media/0123456789ab/redo", {"same_seed": True}), ("GET", "/api/takes/1/file", None)]
    for person in (ana, bob):
        assert person.ok("GET", "/api/studio")["can_render"] is False
        for method, path, body in calls:
            assert person.call(method, path, body) == (403, SOON), path
        assert person.call("GET", "/api/queue")[0] == 403
    with stream(bank.site, ana.cookie) as (ended, _), stream(bank.site, bob.cookie) as (still, _):
        bank.fix(ana, 0)
        assert ended.wait(4), "le flux de la page n'est pas coupé : elle ne saurait pas qu'elle peut créer"
        assert not still.is_set()
    assert ana.ok("GET", "/api/studio")["can_render"] is True and ana.ok("GET", "/api/films") == []
    assert ana.call("POST", "/api/creations", {"prompt": "x"})[0] == 402 and ana.call("POST", "/api/media/0123456789ab/cancel", {})[0] == 404
    assert bob.call("POST", "/api/creations", {"prompt": "x"}) == (403, SOON)
    bank.limit(bob, True)  # première action possible : illimité
    assert bob.call("POST", "/api/creations", {"prompt": "x"})[0] == 201
    for method, path, body in (("PATCH", "/api/queue", {"paused": True}), ("PUT", "/api/queue/order", {"ids": []}), ("GET", "/api/accounts", None)):
        assert ana.call(method, path, body)[0] == 403, path


def test_pas_encore_active_vise_chaque_route_de_calcul(opened, tmp_path):
    """Chaque route réservée à un compte activé, tirée de l'application, sur les propres objets de bob : 403 et sa phrase ; rien ne bouge."""
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    every = {(m, model(r.path)) for r in create_app(settings(tmp_path), FakeImage(), device=tmp_path / "device").routes if r.path.startswith("/api") for m in r.methods}
    assert FOR_ACTIVATED <= every and not FOR_ACTIVATED & FOR_USERS
    assert {r for r in every if r[1].startswith(("/api/films", "/api/takes"))} <= FOR_ACTIVATED, "une route de films hors du contrat"
    bob = opened.persons["bob"]
    before, seen = (belongings(opened, *opened.persons.values()), ledger(opened.folder), len(opened.computed())), set()
    tries = [(route, *found[0]) for route, found in ATTEMPTS.items() if route in FOR_ACTIVATED]
    tries += [(("POST", "/api/films"), "/api/films", {"idea": "x"}), (("GET", "/api/films"), "/api/films", None), (("GET", "/api/queue"), "/api/queue", None)]
    for (method, route), path, body in tries:
        code, data = bob.call(method, put(path, bob.ids, bob.ids), put(body, bob.ids, bob.ids))
        assert code == 403 and (data == SOON or route == "/api/queue"), (method, path, code, data)
        seen.add((method, route))
    assert seen == FOR_ACTIVATED, FOR_ACTIVATED - seen
    time.sleep(1)
    assert (belongings(opened, *opened.persons.values()), ledger(opened.folder), len(opened.computed())) == before


@pytest.mark.parametrize("amount", [1000, 0], ids=["avec crédits", "sans crédit"])
@pytest.mark.parametrize("who, victim", [("ana", "bob"), ("ana", "essayeur"), ("essayeur", "ana")])
def test_compte_active_ne_voit_rien_d_un_autre(opened, who, victim, amount):
    """Films, prises, images : l'objet d'un autre répond octet pour octet comme un objet inexistant, même sans de quoi payer."""
    admin, person, other = (opened.persons[n] for n in ("essayeur", who, victim))
    admin.ok("PUT", f"/api/accounts/{opened.persons['ana'].uid}/credits", {"action": "set", "amount": amount})
    before, bad = (belongings(opened, *opened.persons.values()), ledger(opened.folder)), []
    allowed = FOR_USERS | FOR_ACTIVATED
    for (method, route), tries in ATTEMPTS.items():
        for path, body in tries:
            (code, _, data), gap = alike(person, method, path, body, other.ids)
            gap and bad.append(gap)
            wanted = (200, 404, 422) if who == "essayeur" or (method, route) in allowed else (403,)
            if code not in wanted or any(mark in data for mark in marks(opened, other)):
                bad.append(("réponse", method, path, code, data[:200]))
    last = opened.rows("SELECT MAX(id) FROM takes")[0][0]
    for kind in ("file", "thumb"):
        nothing = whole(person.raw("GET", f"/api/takes/{UNKNOWN['take']}/{kind}"))
        for number in range(1, last + 1):
            found = whole(person.raw("GET", f"/api/takes/{number}/{kind}"))
            if (found[0] != 200) if number in person.takes else (found != nothing):
                bad.append(("prise", number, kind, found[0]))
    assert not bad, "\n".join(map(str, bad))
    assert (belongings(opened, *opened.persons.values()), ledger(opened.folder)) == before
    assert person.call("GET", f"/api/films/{person.ids['film']}")[0] == 200, "témoin : le sien s'ouvre"


# --- la file vue par un utilisateur

def test_file_vue_par_chacun(bank):
    """Ordre d'arrivée, nombre devant soi, rien sur les autres ; l'administrateur voit tout, sans nom ni texte des autres."""
    bank.pause()
    ana, bob = bank.join("filea", 50), bank.join("fileb", 50)
    order = [bob, ana, bob, bob, ana]
    for person in order:
        image(person, prompt=f"SECRET de {person.name}")
    Studio(bob).make(idea=f"SECRET de {bob.name}", length="short")
    for person, other, ahead in ((ana, bob, [1, 4]), (bob, ana, [0, 2, 3, 5])):
        _, _, raw = person.raw("GET", "/api/queue")
        view = json.loads(raw)
        assert view.keys() == {"paused", "waiting", "error", "holding", "entries"} and view["holding"] is None and view["paused"] is True
        assert [e["ahead"] for e in view["entries"]] == ahead, view
        assert all(e.get("mine", True) for e in view["entries"])
        told_nothing(bank, raw.decode(), other, bank.admin)
    entries = bank.admin.ok("GET", "/api/queue")["entries"]
    assert len(entries) == 6 and not any(e["mine"] or e["name"] or e["film"] or e["batch"] for e in entries)
    bank.pause(False)
    bank.until(ana, "done", 2), bank.until(bob, "done", 3)
    prompts = [line["prompt"] for line in bank.site.computed() if line["event"] == "start" and line["prompt"] in (f"SECRET de {p.name}" for p in (ana, bob))]
    assert prompts[:5] == [f"SECRET de {p.name}" for p in order], "l'ordre d'arrivée n'est pas respecté"


def test_attente_estimee(bank):
    """`starts_in` compte les demandes des autres, sans rien en dire ; il baisse quand elles partent."""
    bank.pause()
    ana, bob = bank.join("attentea", 5), bank.join("attenteb", 5)
    theirs = image(bob, 4)
    image(ana)
    bank.site.mode("hold")
    bank.pause(False)
    wait(lambda: bank.media(bob, "running"))
    [mine] = ana.ok("GET", "/api/queue")["entries"]
    assert mine["starts_in"] > 0 and mine["ahead"] == 1
    for ident in theirs:
        bob.call("POST", f"/api/media/{ident}/cancel")
    bank.dropped += 1
    wait(lambda: ana.ok("GET", "/api/queue")["entries"][0]["ahead"] == 0)
    assert ana.ok("GET", "/api/queue")["entries"][0]["starts_in"] == 0


# --- événements

def test_evenements_a_leur_seul_proprietaire(bank):
    """Bob crée des images et un film entier ; ana, qui n'a rien demandé, ne reçoit pas un seul événement."""
    ana, bob = bank.join("evena", 50), bank.join("evenb", 50)
    with stream(bank.site, ana.cookie) as (_, a), stream(bank.site, bob.cookie) as (_, b), stream(bank.site, bank.admin.cookie) as (_, boss):
        time.sleep(2.5)
        start = len(a)
        image(bob, 2, prompt=f"SECRET de {bob.name}")
        f = Studio(bob)
        ident = f.make(idea=f"SECRET de {bob.name}", length="short", auto=True)
        f.until(ident, "done")
        f.ok("DELETE", f"/api/projects/{ident}")
        wait(lambda: heard(b, "film_removed"), 10)
        time.sleep(1)
        assert not heard(a[start:]), heard(a[start:])
        names = {n for n, _ in heard(b)}
        assert {"media", "film", "film_live", "shot", "storyboard", "film_removed", "queue", "credits"} <= names, names
        assert not {"gpu", "certificate", "cleanup"} & (names | {n for n, _ in heard(a)}), names
        assert not {"film", "film_live", "shot", "storyboard", "film_removed", "media"} & {n for n, _ in heard(boss)}
        owned = f'"owner": "{bob.name}"'  # AF-39 : la file de l'administrateur nomme le compte, là et nulle part ailleurs
        assert owned in "".join(boss) and '"owner"' not in "".join(a) + "".join(b)
        told_nothing(bank, "".join(boss).replace(owned, "") + "".join(a), bob)
        for _, view in heard(b, "queue"):
            assert view["holding"] is None and all(e.get("mine", True) for e in view["entries"])


# --- panne et carte prise

@pytest.mark.parametrize("mode, field, said", [("vram", "waiting", WAITS), ("comfy", "error", STOPPED)])
def test_panne_sans_jargon(bank, mode, field, said):
    """L'utilisateur lit de prévenir l'administrateur, partout ; lui seul relance. « Reprendre » un film ne relance pas la file."""
    user = bank.join(f"panne{mode}", 50)
    bank.pause()
    wait(lambda: not bank.admin.ok("GET", "/api/studio")["gpu"]["loaded"])
    f = Studio(user)
    with stream(bank.site, user.cookie) as (_, lines):
        time.sleep(1)
        image(user, prompt=f"panne {mode}", resolution="1080p")
        film = f.make(length="short")
        bank.site.mode(mode)
        bank.pause(False)
        wait(lambda: bank.admin.ok("GET", "/api/queue")[field], 20)
        view = f.ok("GET", "/api/queue")
        assert view[field] == said, view
        wait(lambda: any(d.get(field) == said for _, d in heard(lines, "queue")), 5)
        f.ok("POST", f"/api/films/{film}/cancel")
        f.ok("POST", f"/api/films/{film}/resume")
        time.sleep(1.5)
        assert f.ok("GET", "/api/queue")[field] == said and not started(bank.site, f"panne {mode}")
        text = "".join(lines) + "".join(user.raw("GET", path)[2].decode() for path in ("/api/queue", "/api/media", "/api/films", f"/api/films/{film}"))
    found = [word for word in TECHNICAL if word in text]
    assert not found, found
    bank.site.mode("flash")
    bank.pause(False)
    bank.until(user, "done", 1)


@pytest.mark.parametrize("mode", ["comfy", "lost"])
def test_seul_l_administrateur_relance_apres_une_panne(bank, mode):
    """La cause est réparée, la file reste arrêtée : ni « reprendre », ni créer, ni réessayer, ni annuler chez un utilisateur ne la relance.

    Panne notée en base. Celle gardée en mémoire (disque plein, le temps que la place revienne) : `test_credits_nouveaux.py`."""
    user = bank.join(f"relance{mode}", 100)
    f = Studio(user)
    bank.site.mode("error:image:")
    [lost] = image(user, prompt=f"ratée {mode}")
    bank.until(user, "failed", 1)
    bank.pause()
    wait(lambda: not bank.admin.ok("GET", "/api/studio")["gpu"]["loaded"])
    ident = f.make(length="short")
    bank.site.mode(mode)
    bank.pause(False)
    cause = wait(lambda: bank.admin.ok("GET", "/api/queue")["error"], 20)
    bank.site.mode("flash")
    calls, balance = len(bank.site.computed()), bank.balance(user)
    for _ in range(3):
        f.ok("POST", f"/api/films/{ident}/resume")
    f.ok("POST", f"/api/films/{ident}/cancel")
    f.ok("POST", f"/api/films/{ident}/resume")
    assert bank.balance(user) == balance, "« reprendre » est gratuit"
    user.ok("POST", f"/api/media/{lost}/retry")
    first, second = image(user, 2, prompt=f"après {mode}")
    user.ok("POST", f"/api/media/{second}/cancel")
    assert user.call("PATCH", "/api/queue", {"paused": False})[0] == 403
    time.sleep(2)
    assert len(bank.site.computed()) == calls, "un utilisateur a relancé la file"
    assert bank.admin.ok("GET", "/api/queue")["error"] == cause and f.ok("GET", "/api/queue")["error"] == STOPPED
    bank.pause(False)
    f.until(ident, "waiting", "storyboard")
    bank.until(user, "done", 2)
    assert set(bank.media(user)) == {lost, first} and bank.balance(user) == balance - 1


@pytest.mark.parametrize("mode", ["oom:image:", "error:image:"])
def test_erreur_d_une_image_sans_jargon(bank, mode):
    user = bank.join("erreur" + mode[:3], 5)
    bank.site.mode(mode)
    [ident] = image(user)
    bank.until(user, "failed", 1)
    error = user.ok("GET", f"/api/media/{ident}")["error"]
    assert error and not [word for word in TECHNICAL if word in error], error


def test_erreur_d_un_plan_sans_jargon(bank):
    user = bank.join("erreurplan", 20)
    f = Studio(user)
    bank.site.mode("error:image:p1")
    ident = f.make(length="short", auto=True)
    film = f.until(ident, "blocked")
    texts = [film["error"], *(p["error"] for p in film["plans"] if p["error"])]
    assert len(texts) == 2 and not [word for word in TECHNICAL if any(word in t for t in texts)], texts


# --- quota

def test_quota_plein(bank):
    """Espace plein : images refusées en 413 sans débit, films acceptés."""
    user = bank.join("quota", 30)
    [ident] = image(user)
    bank.until(user, "done", 1)
    bank.quiet()
    with open(bank.site.folder / f"projets/media/{ident}.png", "r+b") as file:  # fichier creux : 1 Go annoncé, presque rien sur le disque
        file.truncate(1_000_000_000)
    before = ledger(bank.site.folder)
    for path, body in (("/api/creations", {"prompt": "x"}), (f"/api/media/{ident}/redo", {"same_seed": False})):
        code, found = user.call("POST", path, body)
        assert code == 413 and found["quota"] is True and found["detail"], (path, code, found)
    assert ledger(bank.site.folder) == before
    bank.pause()
    Studio(user).make(length="short")
    assert bank.balance(user) == 9


# --- comptes désactivés ou supprimés

def disable(bank, user, how):
    if how == "désactiver":
        return bank.admin.ok("POST", f"/api/accounts/{user.uid}/disable")
    return bank.admin.ok("DELETE", f"/api/accounts/{user.uid}", {"password": PASSWORD, "confirm": user.name})


def kept(bank, user) -> int:
    """Le solde, lu dans la base : un compte désactivé n'a plus de session."""
    return bank.site.rows("SELECT balance FROM credit_accounts WHERE uid = ?", user.uid)[0][0]


@pytest.mark.parametrize("how", ["désactiver", "supprimer"])
def test_compte_retire(bank, how):
    """En attente : retiré et remboursé. En cours : finit. Film : annulé, pas remboursé. Bob n'est pas touché."""
    ana, bob = bank.join("retire" + how[:3].replace("é", "e"), 25), bank.join("reste" + how[:3].replace("é", "e"), 2)
    bank.site.mode("hold")
    image(ana, 3, prompt=f"retirée {how}")
    wait(lambda: started(bank.site, f"retirée {how}"))
    Studio(ana).make(length="short")
    image(bob, 2)
    assert bank.balance(ana) == 2
    disable(bank, ana, how)
    wait(lambda: not bank.media(ana, "queued"), 10)
    assert len(bank.refunds(ana)) == 2 and kept(bank, ana) == 4 and len(bank.media(ana, "running")) == 1
    assert bank.site.rows("SELECT cancelled FROM films WHERE project IN (SELECT id FROM projects WHERE owner = ?)", ana.uid) == [(1,)]
    bank.site.mode("flash")
    bank.until(ana, "done", 1), bank.until(bob, "done", 2)
    assert kept(bank, ana) == 4 and kept(bank, bob) == 0
    if how == "désactiver":
        bank.admin.ok("POST", f"/api/accounts/{ana.uid}/enable")
        from comptes import SECRET
        ana.cookie = bank.site.token(username=ana.name, password=SECRET, source=ana.source)
        f = Studio(ana)
        [film] = f.ok("GET", "/api/films")
        time.sleep(1)
        assert film["state"] == "cancelled" and bank.balance(ana) == 4, "le film ne doit pas repartir seul"
        f.ok("POST", f"/api/films/{film['id']}/resume")
        f.until(film["id"], "waiting", "storyboard")
        assert bank.balance(ana) == 4


@pytest.mark.parametrize("how", ["désactiver", "supprimer"])
@pytest.mark.parametrize("processes", [1, 2], ids=["un processus", "deux processus"])
def test_desactive_pendant_ses_lancements(bank, processes, how):
    """Images et films lancés de toutes parts à l'instant où le compte ferme : rien ne reste en file, rien d'impayé, chaque image rendue une fois,
    chaque film accepté annulé et payé. La fermeture part avant, avec et après les lancements."""
    bank.pause()
    seen, turns = Counter(), []
    with second(bank.site, PORT + 1) if processes == 2 else nullcontext(bank.site) as other:
        sites = [bank.site, other]
        for turn, (launch, close) in enumerate([(0, 1.5), (0, .15), (0, .05), (0, 0), (.02, 0), (.3, 0)]):
            user = bank.join(f"ferme{processes}{how[:2]}{turn}".replace("é", "e"), 200)
            image(user, 2)  # témoin : ce compte peut créer, et deux images attendent à coup sûr
            calls = [(sites[n % 2], user, "POST", *(("/api/films", {"idea": f"film {n}", "length": "short"}) if n % 5 == 4 else ("/api/creations", {"prompt": f"fermé {how} {processes}"})))
                     for n in range(20)]
            shut = ("POST", f"/api/accounts/{user.uid}/disable", {}) if how == "désactiver" else ("DELETE", f"/api/accounts/{user.uid}", {"password": PASSWORD, "confirm": user.name})
            answers = salvo([*calls, (sites[turn % 2], bank.admin, *shut)], [launch] * 20 + [close])
            assert answers[-1][0] == 200 and {c for c, _ in answers[:-1]} <= {201, 401, 403}, answers
            made = [call[3] for call, (code, _) in zip(calls, answers) if code == 201]
            seen.update(code for code, _ in answers[:-1])
            turns.append(dict(Counter(code for code, _ in answers[:-1])))
            wait(lambda: not bank.media(user), 10, "une image d'un compte fermé attend encore")
            films = made.count("/api/films")
            projects = "SELECT id FROM projects WHERE owner = ?"
            assert bank.site.rows(f"SELECT COUNT(*), COALESCE(SUM(cancelled), 0) FROM films WHERE project IN ({projects})", user.uid) == [(films, films)]
            assert not bank.site.rows(f"SELECT 1 FROM queue WHERE ref IN ({projects})", user.uid)
            assert kept(bank, user) == 200 - 20 * films and len(bank.refunds(user)) == 2 + made.count("/api/creations")
            assert len({r for *_, r in bank.refunds(user)}) == len(bank.refunds(user))
            bank.check()
    print("réponses à chaque départ :", turns)
    assert seen[201] and seen[401] + seen[403], f"les deux côtés de la course n'ont pas été vus : {seen}"
    bank.pause(False)
    bank.quiet()
    assert not started(bank.site, f"fermé {how} {processes}")


@pytest.mark.parametrize("how", ["désactiver", "supprimer"])
def test_coupure_entre_les_deux_bases(bare, how):
    """Le compte est retiré dans access.db et le serveur meurt aussitôt : le ménage se fait au démarrage suivant."""
    bank = Bank(bare)
    user = bank.join("coupee", 22)
    bank.pause()
    image(user, 2)
    Studio(user).make(length="short")
    bare.stop(kill=True)
    with closing(sqlite3.connect(bare.folder / "acces/access.db")) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        changed = db.execute("UPDATE accounts SET disabled = 1 WHERE uid = ?" if how == "désactiver" else "DELETE FROM accounts WHERE uid = ?", (user.uid,)).rowcount
    assert changed == 1
    bare.start()
    wait(lambda: not bank.media(user), 10)
    assert kept(bank, user) == 2 and len(bank.refunds(user)) == 2
    assert bank.site.rows("SELECT cancelled FROM films") == [(1,)] and access(bare, "SELECT COUNT(*) FROM accounts")[0][0] == (2 if how == "désactiver" else 1)
    bank.check()


# --- prises et fichiers d'un autre

def test_prises_d_un_autre(bank):
    """Une vraie prise de bob : même réponse qu'une prise qui n'existe pas, octet pour octet."""
    ana, bob = bank.join("prisea", 5), bank.join("priseb", 20)
    f = Studio(bob)
    ident = f.make(length="short", auto=True)
    film = f.until(ident, "done")
    bank.quiet()
    before = ledger(bank.site.folder)
    for take in (film["film"], film["plans"][0]["images"][0]["id"], film["plans"][0]["videos"][0]["id"]):
        assert bob.raw("GET", f"/api/takes/{take}/file")[0] == 200
        for method, path in (("GET", "file"), ("GET", "thumb"), ("POST", "choose")):
            aimed, none = (ana.raw(method, f"/api/takes/{i}/{path}") for i in (take, 987654321))
            assert (aimed[0], aimed[2]) == (none[0], none[2]) and aimed[0] == 404, (path, aimed, none)
    assert ana.ok("GET", "/api/films") == [] and ledger(bank.site.folder) == before


def test_aucun_numero_commun_dans_la_file(bank):
    """Décision du 30/12/2026 : le numéro d'une demande dans la file trahirait l'activité des autres comptes."""
    ana, bob = bank.join("numeros-ana", 10), bank.join("numeros-bob", 10)
    bank.pause()
    for user in (ana, bob, ana):
        image(user)
    common = {str(r[0]) for r in bank.site.rows("SELECT id FROM queue")}
    shown = [str(e[k]) for e in ana.ok("GET", "/api/queue")["entries"] for k in e if k in ("id", "number", "seq")]
    assert len(shown) >= 2 and not common & set(shown), shown
