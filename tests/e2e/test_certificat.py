"""HTTPS, autorité, port HTTP. Jugés avec openssl, pas avec le code du produit."""

import http.client
import re
import socket
import ssl
import subprocess
import time

import pytest
from comptes import MANAGE
from instance import AUTHORITY, HOST, USER
from playwright.sync_api import expect


def openssl(*args, stdin=""):
    done = subprocess.run(["openssl", *map(str, args)], input=stdin, capture_output=True, text=True, timeout=20)
    return done.returncode, done.stdout + done.stderr


def served(site):
    out = openssl("s_client", "-connect", f"{HOST}:{site.port}", "-CAfile", site.authority, "-verify_return_error")
    assert out[0] == 0 and "Verify return code: 0 (ok)" in out[1], out[1][-800:]
    return openssl("x509", "-noout", "-text", stdin=out[1][out[1].index("-----BEGIN"):])[1]


def test_autorite(site):
    text = openssl("x509", "-in", site.authority, "-noout", "-text")[1]
    assert re.search(r"Basic Constraints: critical\s+CA:TRUE, pathlen:0", text)
    assert re.search(r"Key Usage: critical\s+Certificate Sign(, CRL Sign)?\n", text)
    names = re.search(r"Name Constraints: critical\n(.*?)(?=\n {12}\S|\n {4}Signature)", text, re.S)[1]
    assert sorted(re.findall(r"(?:IP|DNS):\S+", names)) == [f"DNS:animeforge.local", f"IP:{HOST}/255.255.255.255"] and "Excluded" not in names


def test_certificat_du_serveur(site):
    text = served(site)
    assert sorted(set(re.findall(r"(?:DNS|IP Address):[^,\s]+", text))) == ["DNS:animeforge.local", f"IP Address:{HOST}"]
    assert "TLS Web Server Authentication" in text and "TLS Web Client" not in text and "CA:TRUE" not in text


@pytest.mark.parametrize("name, good", [("DNS:animeforge.local", True), (f"IP:{HOST}", True), ("DNS:exemple.com", False), ("DNS:local", False),
                                        ("IP:192.168.0.129", False), ("IP:127.0.0.1", False), ("DNS:localhost", False), ("IP:::1", False),
                                        ("email:a@exemple.com", None), ("DNS:x.animeforge.local", None)])
def test_autorite_volee_limitee(site, tmp_path, name, good):
    """Avec la clé de l'autorité, on ne peut signer que pour AnimeForge."""
    key = next(p for p in (site.inside / "acces/tls").iterdir() if p.name.endswith(".key") and matches(p, site.authority))
    (tmp_path / "e").write_text(f"subjectAltName={name}\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n")
    openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", tmp_path / "k", "-out", tmp_path / "r", "-subj", "/CN=x")
    assert openssl("x509", "-req", "-in", tmp_path / "r", "-CA", site.authority, "-CAkey", key, "-days", "5", "-extfile", tmp_path / "e",
                   "-out", tmp_path / "c")[0] == 0
    code, text = openssl("verify", "-CAfile", site.authority, "-purpose", "sslserver", tmp_path / "c")
    print(name, code, text.strip()[-90:])
    if good is not None:
        assert (code == 0) is good


def matches(key, cert):
    return openssl("pkey", "-in", key, "-pubout")[1] == openssl("x509", "-in", cert, "-noout", "-pubkey")[1]


def test_droits_des_fichiers(site):
    base = site.inside / "acces"
    modes = {str(p.relative_to(base)): oct(p.stat().st_mode & 0o777) for p in [base, *base.rglob("*")]}
    print(modes)
    for name, mode in modes.items():
        path = base / name
        if path.is_dir():
            assert mode == "0o700", name
        elif not (path.suffix == ".crt" and b"PRIVATE" not in path.read_bytes()):
            assert mode == "0o600", name


@pytest.mark.parametrize("version, good", [("tls1", False), ("tls1_1", False), ("tls1_2", True), ("tls1_3", True)])
def test_versions_tls(site, version, good):
    # Sans SECLEVEL=0, openssl refuserait de proposer les anciennes versions : l'essai ne prouverait rien.
    code, text = openssl("s_client", "-connect", f"{HOST}:{site.port}", f"-{version}", "-cipher", "ALL:@SECLEVEL=0", "-CAfile", site.authority)
    assert (code == 0 and "Verify return code: 0 (ok)" in text) is good, text[-400:]
    if not good:
        assert "no peer certificate available" in text and "Cipher    : 0000" in text, text[-400:]


def test_ancien_tls_vraiment_essaye(site, tmp_path):
    """Témoin : le même client aboutit en TLS 1.0 sur un serveur qui l'accepte. Le refus vient donc du nôtre."""
    pem = site.inside / "acces/tls/server.pem"
    server = subprocess.Popen(["openssl", "s_server", "-accept", f"{HOST}:{site.port + 40}", "-cert", str(pem), "-key", str(pem), "-tls1",
                               "-cipher", "ALL:@SECLEVEL=0", "-quiet"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(.5)
        text = openssl("s_client", "-connect", f"{HOST}:{site.port + 40}", "-tls1", "-cipher", "ALL:@SECLEVEL=0", "-CAfile", site.authority)[1]
        assert "Protocol  : TLSv1\n" in text and "Cipher    : 0000" not in text
    finally:
        server.kill()


# --- renouvellement

def near_end(site, days=20):
    """Remplace le certificat du serveur par un autre, valable, mais à moins de 30 jours de sa fin."""
    from animeforge.certs import Certificates
    Certificates(site.folder / "acces/tls", HOST, "animeforge.local", days=days).issue()


def serial(site):
    return re.search(r"Serial Number:\s+(\S+)", served(site))[1]


@pytest.fixture
def renewing(alone, monkeypatch):
    """Instance qui vérifie son certificat toutes les 2 secondes au lieu de chaque jour."""
    alone.stop()
    monkeypatch.setenv("ANIMEFORGE_E2E_RENEW", "2")
    return alone.start()


def test_renouvele_sans_redemarrage(renewing, open_page):
    c = open_page(renewing)
    process, before = renewing.process.pid, serial(renewing)
    near_end(renewing)
    short = openssl("x509", "-in", renewing.folder / "acces/tls/server.pem", "-noout", "-serial")[1]
    time.sleep(5)
    after = served(renewing)
    assert serial(renewing) != before and short.split("=")[1].strip().lower() not in after.replace(":", "").lower()
    end = ssl.cert_time_to_seconds(re.search(r"Not After : (.*)", after)[1])
    assert 89 < (end - time.time()) / 86400 < 91
    assert renewing.process.pid == process and renewing.process.poll() is None
    c.page.reload()
    c.page.locator("nav.sidebar").wait_for()
    assert not c.page.get_by_text("certificat", exact=False).count()
    assert [p.name for p in (renewing.folder / "acces/tls").iterdir() if p.name not in ("ca.key", "server.pem", AUTHORITY)] == []


def test_renouvellement_rate(renewing, open_page):
    """L'ancien certificat reste servi, l'alerte se voit dans l'app et le journal, puis disparaît une fois réparé."""
    c = open_page(renewing)
    tls = renewing.folder / "acces/tls"
    near_end(renewing)
    (tls / "ca.key").rename(tls / "ca.bak")
    alert = c.page.get_by_text(re.compile("certificat n'a pas pu être renouvelé", re.I)).first
    expect(alert).to_be_visible(timeout=15_000)
    served(renewing)
    c.go(MANAGE)
    expect(c.page.get_by_role("region", name="Certificat HTTPS")).to_contain_text("n'a pas pu être renouvelé")
    assert "certificat non renouvelé" in (renewing.folder / "serveur.txt").read_text()
    (tls / "ca.bak").rename(tls / "ca.key")
    renewing.stop()
    renewing.start()
    c.page.reload()
    c.page.locator("nav.sidebar").wait_for()
    expect(c.page.get_by_role("region", name="Certificat HTTPS")).to_contain_text("Valable")
    expect(c.page.get_by_text("n'a pas pu être renouvelé")).to_have_count(0)


# --- port HTTP

def plain(site, method, path, body=None, **headers):
    link = http.client.HTTPConnection(HOST, site.http_port, timeout=5)
    try:
        link.request(method, path, body, {"Host": f"{HOST}:{site.http_port}", **headers})
        reply = link.getresponse()
        return reply.status, reply.headers, reply.read()
    finally:
        link.close()


def raw(site, data: bytes, port=None):
    with socket.create_connection((HOST, port or site.http_port), timeout=5) as link:
        link.sendall(data)
        parts = []
        try:
            while part := link.recv(65536):
                parts.append(part)
        except OSError:
            pass
        return b"".join(parts)


def test_redirection(site):
    cookie = site.token()
    for path in ("/", "/generer?a=1&b=2", "/api/media", "/api/session"):
        for method in ("GET", "HEAD"):
            code, headers, body = plain(site, method, path, Cookie=cookie)
            assert code == 308 and headers["Location"] == site.url + path and not headers.get("Set-Cookie") and b"items" not in body
    code, headers, _ = plain(site, "GET", "/x", Host=f"animeforge.local:{site.http_port}")
    assert code == 308 and headers["Location"] == f"https://animeforge.local:{site.port}/x"
    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "PROPFIND"):
        code, headers, body = plain(site, method, "/api/session", '{"username": "SECRET"}' if method == "POST" else None, Cookie=cookie)
        assert 400 <= code < 502 and not headers.get("Location") and not headers.get("Set-Cookie") and b"SECRET" not in body, (method, code)
    assert site.ask("GET", "/api/session", Cookie=cookie)[0] == 200


def test_pas_de_redirection_ouverte(site):
    for host in ("exemple.com", f"exemple.com:{site.http_port}", f"{HOST}.exemple.com", f"{HOST}:{site.http_port}@exemple.com", "", "[::1]",
                 f"localhost:{site.http_port}", f"{HOST}:{site.http_port}/@exemple.com", "exemple.com#192.168.0.128"):
        code, headers, _ = plain(site, "GET", "/", Host=host)
        assert code >= 400 and not headers.get("Location"), (host, code, headers.get("Location"))
    good = f"{HOST}:{site.http_port}".encode()
    for target in (b"//exemple.com/", b"///exemple.com", b"/\\exemple.com", b"http://exemple.com/", b"@exemple.com/", b".exemple.com/", b"/%0d%0aSet-Cookie:x=1",
                   b"/x\rSet-Cookie:x=1", b"/\t/exemple.com", b"*", b"exemple.com:443"):
        reply = raw(site, b"GET " + target + b" HTTP/1.1\r\nHost: " + good + b"\r\nConnection: close\r\n\r\n")
        head = reply.partition(b"\r\n\r\n")[0]
        assert b"\nset-cookie" not in head.lower().replace(b"\r", b"\n"), (target, head)
        for place in re.findall(rb"(?im)^location: *(.*?)\r?$", head):
            assert place.startswith(f"{site.url}/".encode()), (target, place)
    double = raw(site, b"GET / HTTP/1.1\r\nHost: " + good + b"\r\nHost: exemple.com\r\nConnection: close\r\n\r\n")
    assert b"//exemple.com" not in double


def test_post_refuse_sans_lire_le_corps(site):
    """Un mot de passe envoyé par erreur en clair n'est ni attendu, ni traité."""
    head = f"POST /api/session HTTP/1.1\r\nHost: {HOST}:{site.http_port}\r\nContent-Length: 50000000\r\n\r\n".encode()
    reply = raw(site, head)
    assert reply.startswith(b"HTTP/1.") and 400 <= int(reply[9:12]) < 500


def test_http_sur_le_port_https(site):
    reply = raw(site, f"GET /api/session HTTP/1.1\r\nHost: {HOST}:{site.port}\r\n\r\n".encode(), site.port)
    assert b"200" not in reply[:20] and USER.encode() not in reply


def test_port_http_ne_bloque_pas(site):
    """Des connexions muettes ne ferment pas la porte aux autres."""
    idle = [socket.create_connection((HOST, port), timeout=5) for port in (site.http_port, site.port) for _ in range(60)]
    try:
        assert plain(site, "GET", "/")[0] == 308 and site.ask("GET", "/logo.svg")[0] == 200
    finally:
        [s.close() for s in idle]


def test_pas_de_hsts(site):
    assert not site.ask("GET", "/")[1].get("Strict-Transport-Security")
