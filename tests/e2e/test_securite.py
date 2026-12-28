"""Accès : routes, cookie, sessions, attentes, origine, texte affiché. Requêtes brutes sur le vrai port HTTPS."""

import contextlib
import json
import re
import threading
import time

import pytest
from comptes import SECRET, Admin, access
from instance import COOKIE, HOST, PASSWORD, USER

IDS = {"projects": "toits", "media": "b00000000001", "characters": "a00000000001", "sessions": "inconnue"}
WRONG = "Identifiant ou mot de passe incorrect"


def routes(folder):
    """Toutes les routes de l'application, avec un vrai identifiant à la place des paramètres."""
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    found = []
    for route in create_app(settings(folder), FakeImage(), device=folder / "device").routes:
        for method in sorted(getattr(route, "methods", None) or ()):
            path = re.sub(r"/([a-z-]+)/\{[^}]+\}", lambda m: f"/{m[1]}/{IDS.get(m[1], 'inconnue')}", route.path)
            found.append((method, path))
    return found


def cookies(headers):
    return headers.get_all("Set-Cookie") or []


def fail_until_wait(site, username=USER, **options):
    """Se trompe jusqu'à l'attente. Rend (nombre d'échecs permis, secondes à attendre)."""
    for count in range(30):
        code, headers, body = site.session("faux mot de passe", username, **options)
        if code == 429:
            wait = json.loads(body)["retry_after"]
            assert int(headers["Retry-After"]) == wait > 0
            return count, wait
        assert code == 401, (code, body)
    raise AssertionError("30 mots de passe faux de suite, aucune attente")


# --- sans session

def test_toutes_les_routes_demandent_une_session(site, tmp_path):
    found = routes(tmp_path)
    api = [(m, p) for m, p in found if p.startswith("/api")]
    assert len(api) >= 30, found
    extra = [("GET", "/api"), ("GET", "/api/"), ("GET", "/api/inconnue"), ("GET", "/api/media/archive"), ("GET", "/api/media/archive?ids=b00000000001"),
             ("GET", f"/api/media/archive/{'0' * 32}"), ("HEAD", f"/api/media/archive/{'0' * 32}"),
             ("GET", "/api//media"), ("GET", "//api/media"), ("GET", "/API/media"), ("GET", "/%61pi/media"), ("GET", "/x/../api/media"),
             ("HEAD", "/api/media/b00000000001/file"), ("OPTIONS", "/api/media"), ("TRACE", "/api/media")]
    bad = []
    for method, path in api + extra:
        for cookie in (None, f"{COOKIE}=faux", "animeforge=faux"):
            code, headers, body = site.ask(method, path, Cookie=cookie)
            allowed = (401,) if (method, path) in api else (401, 404, 405)
            if (method, path) == ("POST", "/api/session"):
                allowed = (401, 422)
            if code not in allowed or cookies(headers) or b"b00000000001" in body:
                bad.append((method, path, cookie, code, body[:80]))
    assert not bad, bad


def test_hors_api_rien_de_prive(site, tmp_path):
    """Pages et fichiers publics : le même document vide pour toutes les pages, aucune donnée."""
    for method, path in routes(tmp_path):
        if not path.startswith("/api") and "{" not in path and method == "GET":
            body = site.ask("GET", path)[2]
            assert b"Mika" not in body and USER.encode() not in body, path
    for path in ("/acces/access.db", "/../acces/access.db", "/..%2f..%2facces%2faccess.db", "/tls/", "/assets/../../auth.py", "/openapi.json", "/docs"):
        assert site.ask("GET", path)[0] in (400, 404), path


# --- cookie

@pytest.mark.parametrize("remember, seconds", [(False, 12 * 3600), (True, 30 * 86400)])
def test_attributs_et_duree(alone, remember, seconds):
    code, headers, body = alone.session(remember=remember)
    assert code == 200 and json.loads(body) == {"ok": True, "username": USER}
    [line] = cookies(headers)
    parts = {p.strip().split("=")[0].lower(): p.strip().partition("=")[2] for p in line.split(";")[1:]}
    assert line.startswith(COOKIE + "=") and {"secure", "httponly"} <= parts.keys()
    assert parts["samesite"].lower() == "strict" and parts["path"] == "/" and "domain" not in parts
    assert parts.get("max-age") == (str(seconds) if remember else None) and (remember or "expires" not in parts)
    cookie = line.split(";")[0]
    seen = json.loads(alone.ask("GET", "/api/session", Cookie=cookie)[2])
    assert seen["remember"] is remember and seen["username"] == USER and abs(seen["expires"] - time.time() - seconds) < 60
    alone.later(seconds - 60)
    assert alone.ask("GET", "/api/session", Cookie=cookie)[0] == 200
    alone.later(seconds + 5)
    assert alone.ask("GET", "/api/session", Cookie=cookie)[0] == 401


def test_cookie_abime(site):
    good = site.token()
    name, value = good.split("=", 1)
    flipped = value[:-2] + ("A" if value[-2] != "A" else "B") + value[-1]
    for bad in ("", value[:-1], flipped, value + "x", value.swapcase(), "x" * 4000, "x" * 60_000, '"', "é", "%00", "' OR 1=1 --"):
        code, headers, body = site.ask("GET", "/api/session", Cookie=f"{name}={bad}".encode())
        assert code in (400, 401, 431), (bad[:20], code)
        assert b"Traceback" not in body
    for renamed in (f"animeforge={value}", f"{name.lower()}={value}", f"__Secure-animeforge={value}"):
        assert site.ask("GET", "/api/session", Cookie=renamed)[0] == 401, renamed
    # En double : quel que soit l'ordre, jamais d'erreur du serveur, et un faux seul n'entre jamais.
    for pair in (f"{good}; {name}=faux", f"{name}=faux; {good}"):
        assert site.ask("GET", "/api/session", Cookie=pair)[0] in (200, 401)
    assert site.ask("GET", "/api/session", Cookie=f"{name}=faux; {name}=faux2")[0] == 401
    assert site.ask("GET", "/api/session", Cookie=good)[0] == 200


# --- sessions

@contextlib.contextmanager
def stream(site, cookie):
    """Flux d'événements lu en continu ; `ended` se déclenche quand le serveur le coupe."""
    link = site.link(timeout=60)
    link.request("GET", "/api/events", headers={"Host": f"{HOST}:{site.port}", "Cookie": cookie})
    reply = link.getresponse()
    assert reply.status == 200
    ended, lines = threading.Event(), []

    def read():
        with contextlib.suppress(OSError, ValueError):
            while line := reply.readline():
                lines.append(line.decode())
        ended.set()
    threading.Thread(target=read, daemon=True).start()
    try:
        yield ended, lines
    finally:
        link.sock and link.sock.close()


def listed(site, cookie):
    return json.loads(site.ask("GET", "/api/account", Cookie=cookie)[2])["sessions"]


def test_session_volee_puis_fermee(site):
    """Le cookie copié marche ailleurs tant que la session vit ; fermée depuis Compte, elle est refusée, flux compris."""
    stolen, owner = site.token(), site.token()
    with stream(site, stolen) as (ended, lines), stream(site, owner) as (own_ended, _):
        assert site.ask("GET", "/api/media", source="127.0.0.2", Cookie=stolen)[0] == 200
        before = {s["id"] for s in listed(site, owner)}
        [mine] = [s["id"] for s in listed(site, stolen) if s["current"]]
        assert mine in before and mine not in stolen and len(before) >= 2
        start = time.monotonic()
        assert site.ask("DELETE", f"/api/account/sessions/{mine}", Cookie=owner)[0] == 200
        assert site.ask("GET", "/api/media", Cookie=stolen)[0] == 401
        assert ended.wait(8), "flux encore ouvert après 8 s"
        print(f"flux coupé en {time.monotonic() - start:.1f} s")
        assert any("certificate" in line for line in lines)
        assert not own_ended.is_set() and site.ask("GET", "/api/media", Cookie=owner)[0] == 200
    assert site.ask("DELETE", f"/api/account/sessions/{mine}", Cookie=owner)[0] == 404


def test_fermer_les_autres(alone):
    others, mine = [alone.token() for _ in range(3)], alone.token()
    with stream(alone, others[0]) as (ended, _):
        code, _, body = alone.ask("POST", "/api/account/sessions/close-others", Cookie=mine)
        assert code == 200 and json.loads(body)["closed"] == 3
        assert ended.wait(8)
    assert [alone.ask("GET", "/api/session", Cookie=c)[0] for c in (*others, mine)] == [401, 401, 401, 200]


def test_ancien_jeton_apres_reconnexion_et_deconnexion(site):
    first = site.token()
    second = site.token(Cookie=first)
    assert second != first
    assert site.ask("GET", "/api/session", Cookie=first)[0] == 401
    code, headers, _ = site.ask("DELETE", "/api/session", Cookie=second)
    assert code == 200 and COOKIE in cookies(headers)[0] and "secure" in cookies(headers)[0].lower()
    assert site.ask("GET", "/api/session", Cookie=second)[0] == 401


def test_changer_le_mot_de_passe(alone):
    other, mine, new = alone.token(), alone.token(), "une phrase bien plus longue"

    def change(current, wanted, cookie=mine):
        return alone.ask("POST", "/api/account/password", {"current": current, "new": wanted}, Cookie=cookie)
    code, headers, body = change("pas le bon du tout", new)
    assert code == 403 and "pas le bon" not in body.decode() and not cookies(headers)
    for refused in ("court", "a" * 11, "password1234", "PASSWORD1234", f"xx{USER}xx1", f"XX{USER.upper()}XX1", "x" * 100_000):
        code, _, body = change(PASSWORD, refused)
        assert code in (413, 422) and (len(refused) < 8 or refused not in body.decode()) and isinstance(json.loads(body)["detail"], str), (refused[:20], code, body[:200])
    assert alone.ask("GET", "/api/session", Cookie=other)[0] == 200
    with stream(alone, other) as (ended, _):
        code, headers, _ = change(PASSWORD, new)
        assert code == 200
        fresh = cookies(headers)[0].split(";")[0]
        assert ended.wait(8)
    assert [alone.ask("GET", "/api/session", Cookie=c)[0] for c in (other, mine, fresh)] == [401, 401, 200]
    assert alone.session(PASSWORD)[0] == 401 and alone.session(new)[0] == 200


def test_ancien_mot_de_passe_devine_sans_fin(alone):
    """Une session volée ne permet pas d'essayer des mots de passe sans limite."""
    mine = alone.token()
    codes = [alone.ask("POST", "/api/account/password", {"current": f"faux numéro {i}", "new": "une phrase bien plus longue"}, Cookie=mine)[0]
             for i in range(25)]
    assert set(codes) == {403, 429}, codes
    assert alone.ask("GET", "/api/session", Cookie=mine)[0] == 200


# --- essais répétés

def test_attente_croissante_conservee_jamais_definitive(alone):
    allowed, wait = fail_until_wait(alone)
    print("échecs permis :", allowed, "première attente :", wait)
    assert allowed <= 10
    assert alone.session()[0] == 429, "le bon mot de passe ne doit pas passer pendant l'attente"
    alone.stop(kill=True)
    alone.start()
    assert alone.session()[0] == 429, "l'attente est perdue au redémarrage"
    waits, shift = [wait], 0
    for _ in range(14):
        shift += waits[-1] + 1
        alone.later(shift)
        start = time.monotonic()
        code, _, body = alone.session("toujours faux")
        assert code == 401, (code, body, waits)
        code, _, body = alone.session("toujours faux")
        if code == 429:  # le temps passé entre les deux demandes est déjà déduit : on le rend, le disque se bloque parfois plusieurs secondes
            wait, spent = json.loads(body)["retry_after"], time.monotonic() - start
            waits.append(min(900, wait + int(spent + 1)) if wait < 900 else wait)
    print("attentes :", waits)
    assert all(b >= a for a, b in zip(waits, waits[1:])) and waits[-1] > waits[0] and max(waits) <= 900
    alone.later(shift + waits[-1] + 1)
    assert alone.session()[0] == 200, "jamais définitive"


@pytest.mark.parametrize("other", ["inconnu", USER])
def test_attente_par_compte(alone, other):
    """Changer d'adresse ne donne pas d'essais en plus, que le compte existe ou non."""
    codes = [alone.session("faux mot de passe", other, source=f"127.0.0.{i + 2}")[0] for i in range(40)]
    assert 429 in codes, codes
    print(other, "échecs avant l'attente du compte :", codes.index(429))


def test_attente_par_adresse(alone):
    """Changer d'identifiant non plus."""
    codes = [alone.session("faux mot de passe", f"nom{i}", source="127.0.0.9")[0] for i in range(40)]
    assert 429 in codes, codes
    assert alone.session(source="127.0.0.10")[0] == 200


def test_essais_simultanes(alone):
    """Soixante essais lancés ensemble ne passent pas entre les mailles."""
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(alone.session("faux", source="127.0.0.3")[0])) for _ in range(60)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert codes.count(401) <= 10 and set(codes) <= {401, 429, 503}, codes


def test_attaque_sans_fin(alone):
    """Un tiers qui insiste ne ferme pas la porte à une adresse déjà connue ; il n'y gagne aucun essai, et l'adresse connue non plus."""
    known, thief, new = "127.0.0.60", "127.0.0.61", "127.0.0.62"
    assert alone.session(source=known)[0] == 200
    shift = 0
    for i in range(12):
        alone.session("faux", source=f"127.0.0.{i + 2}")
    for _ in range(8):
        code, _, body = alone.session("faux", source=thief)
        if code == 429:
            assert alone.session(source=new)[0] == 429
            opened = alone.token(source=known)  # la réussite efface l'attente du compte : le tiers doit tout recommencer
            assert alone.ask("GET", "/api/session", Cookie=opened)[0] == 200
            for i in range(12):
                alone.session("faux", source=f"127.0.1.{shift % 200 + i + 2}")
            shift += json.loads(body)["retry_after"] + 1
            alone.later(shift)
    codes = [alone.session("faux", source=known)[0] for _ in range(8)]
    assert codes == [401] * 5 + [429] * 3, codes
    assert alone.session(source=known)[0] == 429
    alone.later(shift + 1000)
    assert alone.session(source=known)[0] == 200


def test_ce_que_dit_une_adresse_connue(alone):
    """Limite connue, conséquence des adresses connues par compte (AF-36) et écrite dans docs/securite.md :
    après dix échecs venus d'ailleurs, une adresse connue d'un compte utilisable y répond 401 là où un nom inventé
    répond 429. La fuite s'arrête là : un compte réel jamais connecté d'ici, désactivé, ou au provisoire expiré répond
    exactement comme un nom inventé, et avant les dix échecs tous sont pareils."""
    here, admin = "127.0.0.70", Admin(alone)
    names = {USER: PASSWORD, "ailleurs": SECRET, "desactive": SECRET, "expire": None, "personne": SECRET}
    assert alone.session(source=here)[0] == 200
    admin.user("ailleurs", "127.0.0.72")
    off, _ = admin.user("desactive", here)
    admin.act("désactiver", off, "desactive")
    _, temporary = admin.create("expire")
    alone.token(username="expire", password=temporary, source=here)
    late = 8 * 86400
    calm, locked = {}, {}
    for i, name in enumerate(names):
        alone.later(late + 200_000 * i)
        calm[name] = [alone.session("faux", name, source=here)[0::2] for _ in range(7)]
        alone.later(late + 200_000 * i + 100_000)
        for j in range(12):
            alone.session("faux", name, source=f"127.0.{i + 2}.{j + 2}")
        locked[name] = [alone.session("faux", name, source=here)[0::2] for _ in range(7)]
    assert [code for code, _ in calm[USER]] == [401] * 5 + [429] * 2
    assert all(seen == calm[USER] for seen in calm.values()), calm
    assert [code for code, _ in locked.pop(USER)] == [401] * 5 + [429] * 2
    waits = {name: [(code, json.loads(body)["retry_after"]) for code, body in seen] for name, seen in locked.items()}
    assert all(code == 429 and abs(wait - waits["personne"][0][1]) <= 2 for seen in waits.values() for code, wait in seen), waits


def test_adresses_connues_oubliees_avec_le_mot_de_passe(alone):
    """Un voleur qui connaissait l'ancien mot de passe ne garde pas son exemption."""
    alone.token(source="127.0.0.80")
    mine = alone.token(source="127.0.0.81")
    assert alone.ask("POST", "/api/account/password", {"current": PASSWORD, "new": "une phrase bien plus longue"}, Cookie=mine, source="127.0.0.81")[0] == 200
    assert known(alone) == ["127.0.0.81"]


def known(site, name=USER):
    """Adresses connues d'un compte. L'ancienne table `known`, commune à tous, n'est plus lue ni écrite."""
    assert access(site, "SELECT COUNT(*) FROM known") == [(0,)]
    return sorted(a for (a,) in access(site, "SELECT address FROM known_accounts k JOIN accounts a ON a.uid = k.uid WHERE a.username = ?", name))


def test_adresse_connue_seulement_apres_une_reussite(alone):
    """Ni un échec, ni un cookie volé, ni un en-tête ne rend une adresse connue ; l'exemption s'éteint après 90 jours."""
    cookie = alone.token(source="127.0.0.90")
    thief = "127.0.0.91"
    alone.session("faux", source=thief)
    alone.session("faux", source=thief, **{"X-Forwarded-For": "127.0.0.90"})
    alone.session("faux", source=thief, Cookie=cookie)
    alone.ask("GET", "/api/account", source=thief, Cookie=cookie)
    alone.ask("POST", "/api/account/password", {"current": "faux", "new": "une phrase bien plus longue"}, Cookie=cookie, source=thief)
    assert known(alone) == ["127.0.0.90"]

    def lock(first):
        for i in range(14):
            alone.session("faux", source=f"127.0.{first}.{i + 2}")
    lock(4)
    assert alone.session("faux", source="127.0.0.92")[0] == 429 and alone.session(source="127.0.0.90")[0] == 200
    alone.later(89 * 86400)
    lock(5)
    assert alone.session("faux", source="127.0.0.90")[0] == 401
    alone.later(91 * 86400)
    lock(6)
    assert alone.session("faux", source="127.0.0.90")[0] == 429


def test_reinitialiser_oublie_les_adresses(alone):
    from animeforge.accounts import Accounts
    alone.token(source="127.0.0.95")
    Accounts(alone.folder / "acces").set_password("une phrase bien plus longue")
    assert known(alone) == []


def test_panne_de_la_base_sans_echo(alone):
    """Base d'accès abîmée pendant la marche : erreur générale, rien de la saisie dans la réponse ni le journal, personne n'entre."""
    cookie = alone.token()
    path = alone.folder / "acces/access.db"
    path.write_bytes(b"x" * 5000)
    for code, headers, body in (alone.session("SECRET-panne", "SECRET-nom"), alone.session(), alone.ask("GET", "/api/media", Cookie=cookie),
                                alone.ask("POST", "/api/account/password", {"current": "SECRET-a", "new": "SECRET-b"}, Cookie=cookie)):
        print(code, body.decode())
        assert code in (401, 500, 503, 507) and b"SECRET" not in body and b"Traceback" not in body and not cookies(headers)
        assert "detail" in json.loads(body)
    assert "SECRET" not in (alone.folder / "serveur.txt").read_text()


def test_corps_sans_taille_ou_trop_grand(site):
    for headers in ({"Transfer-Encoding": "chunked"}, {"Content-Length": "abc"}, {"Content-Length": "-1"}):
        link = site.link()
        link.putrequest("POST", "/api/session", skip_host=True, skip_accept_encoding=True)
        for k, v in {"Host": f"{HOST}:{site.port}", "Origin": site.url, **headers}.items():
            link.putheader(k, v)
        link.endheaders()
        assert link.getresponse().status in (400, 411), headers
        link.close()
    code, headers, _ = site.session("x" * 70_000)
    assert code == 413 and not cookies(headers)


# --- réponses qui ne disent rien

FIELDS = {"connu": USER, "inconnu": "personne", "majuscules": USER.upper(), "vide": "", "espaces": "   ", "très long": "n" * 5000, "nul": "a\0b",
          "accents": "éèà" * 20, "retour": "a\r\nSet-Cookie: x=1", "html": "<script>alert(1)</script>", "chemin": "../../etc/passwd",
          "nombre": 12, "liste": ["a"], "objet": {"a": 1}, "rien": None, "demi-caractère": "\ud800"}


def test_refus_identiques(alone):
    """Identifiant connu, inconnu ou malformé : même code, même corps, mêmes en-têtes, sans écho."""
    seen = {}
    for i, (name, username) in enumerate(FIELDS.items()):
        for password in ("SECRET-tape-ici", "", "s" * 5000, 7, None):
            alone.later(100_000 * (i * 5 + 1))  # chaque essai repart sans attente
            body = json.dumps({"username": username, "password": password, "remember": False})
            code, headers, reply = alone.ask("POST", "/api/session", body, source=f"127.0.0.{i + 2}")
            kept = tuple((k.lower(), v) for k, v in headers.items() if k.lower() != "date")
            seen.setdefault((code, reply, kept), []).append((name, str(password)[:8]))
            assert b"SECRET" not in reply and code != 500
    for (code, reply, _), who in seen.items():
        if code != 200:
            print(code, reply.decode(), len(who))
    assert len(seen) == 1, {k[:2]: v for k, v in seen.items()}
    [(code, reply, _)] = seen
    assert code == 401 and WRONG in reply.decode()


@pytest.mark.parametrize("body", ["", "{", "[]", "null", '"texte"', "{}", '{"username": "SECRET-1"}', '{"password": "SECRET-1"}', "SECRET-1", b"\xff\xfeSECRET-1"])
def test_corps_abime(site, body):
    code, _, reply = site.ask("POST", "/api/session", body, source="127.0.0.77")
    assert code in (401, 429) and b"SECRET" not in reply


def test_429_identique_connu_ou_non(alone):
    a = fail_until_wait(alone, USER, source="127.0.0.20")
    alone.later(100_000)
    b = fail_until_wait(alone, "personne", source="127.0.0.21")
    assert a == b


def test_compte_d_un_autre(alone):
    """Un vrai deuxième compte : ses sessions ne se voient pas, ne se ferment pas, et son mot de passe ne bouge pas."""
    mine = alone.token()
    _, theirs = Admin(alone, remember=False).user("autre")
    alone.ask("POST", "/api/account/sessions/close-others", Cookie=mine)
    assert json.loads(alone.ask("GET", "/api/session", Cookie=theirs)[2])["username"] == "autre"
    [other] = listed(alone, theirs)
    assert [s["current"] for s in listed(alone, mine)] == [True] and other["id"] not in str(listed(alone, mine))
    assert alone.ask("DELETE", f"/api/account/sessions/{other['id']}", Cookie=mine)[0] == 404
    assert json.loads(alone.ask("POST", "/api/account/sessions/close-others", Cookie=mine)[2])["closed"] == 0
    assert alone.ask("POST", "/api/account/password", {"current": PASSWORD, "new": "une phrase bien plus longue"}, Cookie=mine)[0] == 200
    assert alone.ask("GET", "/api/session", Cookie=theirs)[0] == 200 and alone.session(SECRET, "autre", source="127.0.0.73")[0] == 200


def test_rien_d_ecrit_en_clair(alone):
    """Ni journal du service, ni bases, ni fichiers ne contiennent la saisie, le mot de passe ou un jeton."""
    alone.session("SECRET-faux", "SECRET-identifiant")
    alone.session("SECRET-faux")
    alone.ask("POST", "/api/session", b'{"username": "SECRET-corps')
    cookie = alone.token()
    alone.ask("POST", "/api/account/password", {"current": "SECRET-ancien", "new": "SECRET-nouveau-long"}, Cookie=cookie)
    alone.ask("GET", "/SECRET-page?password=SECRET-adresse", Cookie=cookie)
    alone.stop()
    token = cookie.split("=", 1)[1].encode()
    files = [p for p in alone.folder.rglob("*") if p.is_file() and "exemples" not in p.parts and p.suffix not in (".png", ".webp")]
    assert {"serveur.txt", "access.db", "animeforge.db"} <= {p.name for p in files}
    for path in files:
        data = path.read_bytes()
        for word in (b"SECRET", PASSWORD.encode(), token):
            assert word not in data, (path.name, word)
    log = (alone.folder / "serveur.txt").read_text()
    print(log[-1500:])
    assert "refusée" in log and "réussie" in log and HOST in log


# --- origine

def test_host_et_origin(site):
    cookie, name = site.token(), f"{HOST}:{site.port}"
    assert site.ask("GET", "/api/projects", Cookie=cookie)[0] == 200
    local = f"animeforge.local:{site.port}"
    assert site.ask("GET", "/api/projects", Cookie=cookie, Host=local, Origin=f"https://{local}")[0] == 200
    for host in ("exemple.com", HOST, f"{HOST}:443", f"{HOST}:{site.http_port}", f"exemple.com:{site.port}", f"localhost:{site.port}",
                 f"127.0.0.1:{site.port}", f"animeforge.local.exemple.com:{site.port}", f"x@{name}", f"{name}@exemple.com", "", f"{name}/x"):
        code = site.ask("GET", "/api/projects", Cookie=cookie, Host=host)[0]
        assert code in (400, 403, 421), (host, code)
    for origin in (None, "null", "", "http://exemple.com", "https://exemple.com", f"http://{name}", f"https://{HOST}", f"https://{HOST}:443",
                   f"https://{HOST}:{site.http_port}", f"https://{local}", f"https://{name}.exemple.com", f"https://{name}/", f"https://{name},https://x.fr"):
        for method, path, body in (("POST", "/api/projects", {"name": "x"}), ("DELETE", "/api/projects/decors", {}),
                                   ("POST", "/api/session", {"username": USER, "password": PASSWORD, "remember": True})):
            code, headers, _ = site.ask(method, path, body, Cookie=cookie, Origin=origin)
            assert code == 403 and not cookies(headers), (method, path, origin, code)
    assert site.rows("SELECT COUNT(*) FROM projects")[0][0] == 7


def test_en_tetes_de_proxy_ignores(alone):
    """X-Forwarded-For ne donne pas une nouvelle adresse à chaque essai."""
    codes = [alone.session("faux", f"nom{i}", **{"X-Forwarded-For": f"10.1.1.{i}", "Forwarded": f"for=10.1.1.{i}"})[0] for i in range(40)]
    assert 429 in codes


@pytest.mark.parametrize("path", ["../animeforge.db", "..%2f..%2fpassword", "%2fetc%2fpasswd", "b00000000001.png"])
def test_chemin_refuse(site, path):
    assert site.ask("GET", f"/api/media/{path}/file", Cookie=site.token())[0] in (404, 422)
    assert site.ask("GET", f"/{path}")[0] == 404


def test_html_affiche_tel_quel(alone, open_page):
    c = open_page(alone)
    text = "<img src=x onerror=\"document.title='pirate'\"> <script>document.title='pirate'</script>"
    c.go("/generer", project="vide", prompt=text, view="list")
    c.page.locator(".button.generate").click()
    c.page.locator(".block .details-text").first.wait_for()
    assert text in c.page.locator(".block .details-text").first.inner_text()
    assert c.page.title() != "pirate"
