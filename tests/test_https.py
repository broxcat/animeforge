"""Certificats, renouvellement, redirection et les deux ports, avec de vraies connexions TLS locales."""

import asyncio
import io
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import replace

import httpx
import pytest
from PIL import Image

from animeforge import certs, cli, server
from animeforge.api import create_app
from animeforge.certs import Certificates, CertError, expiry, openssl
from animeforge.engines.fake import FakeImage

USER, SECRET = "testeur", "un mot de passe d'essai"
HOST, NAME = "127.0.0.1", "animeforge.local"


@pytest.fixture
def certificates(tmp_path):
    made = Certificates(tmp_path / "config" / "tls", HOST, NAME)
    made.create_authority()
    made.issue()
    return made


def text(path):
    return openssl("x509", "-noout", "-text", "-in", str(path))


def test_authority_and_server_certificate_are_limited(certificates):
    ca, leaf = text(certificates.ca), text(certificates.server)
    assert "CA:TRUE, pathlen:0" in ca and "X509v3 Basic Constraints: critical" in ca
    assert "X509v3 Key Usage: critical" in ca and "Certificate Sign" in ca
    assert "X509v3 Name Constraints: critical" in ca
    assert "IP:127.0.0.1/255.255.255.255" in ca and f"DNS:{NAME}" in ca
    assert f"IP Address:{HOST}, DNS:{NAME}" in leaf or f"DNS:{NAME}, IP Address:{HOST}" in leaf
    assert "TLS Web Server Authentication" in leaf and "CA:FALSE" in leaf
    now = time.time()
    assert 3649 * 86400 < expiry(certificates.ca) - now <= 3650 * 86400
    assert 89 * 86400 < expiry(certificates.server) - now <= 90 * 86400


@pytest.mark.parametrize("san", ["DNS:banque.example", "IP:192.168.0.1", f"IP:{HOST},DNS:banque.example",
                                 "IP:::1", "DNS:local"])
def test_the_authority_cannot_sign_for_another_name(certificates, tmp_path, san):
    (tmp_path / "ext").write_text(f"subjectAltName = {san}\nextendedKeyUsage = serverAuth\n")
    openssl("req", "-new", *certs.EC, "-subj", "/CN=x", "-keyout", str(tmp_path / "k"), "-out", str(tmp_path / "r"))
    openssl("x509", "-req", "-in", str(tmp_path / "r"), "-CA", str(certificates.ca), "-CAkey",
            str(certificates.ca_key), "-days", "5", "-set_serial", "5", "-extfile", str(tmp_path / "ext"),
            "-out", str(tmp_path / "c"))
    with pytest.raises(CertError):
        openssl("verify", "-CAfile", str(certificates.ca), str(tmp_path / "c"))
    found = subprocess.run(["openssl", "verify", "-CAfile", str(certificates.ca), str(tmp_path / "c")],
                           capture_output=True, text=True)
    assert found.returncode and "permitted subtree violation" in found.stdout + found.stderr


def test_keys_are_private_and_nothing_is_left_behind(certificates):
    folder = certificates.folder
    assert folder.stat().st_mode & 0o777 == 0o700
    assert certificates.ca_key.stat().st_mode & 0o777 == 0o600
    assert certificates.server.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in folder.iterdir()) == ["animeforge-ca.crt", "ca.key", "server.pem"]
    assert "PRIVATE KEY" not in certificates.ca.read_text()


def test_the_authority_is_never_replaced(certificates):
    before = certificates.fingerprint()
    assert certificates.create_authority() is False and certificates.fingerprint() == before
    certificates.ca_key.unlink()
    with pytest.raises(CertError, match="clé de l'autorité manque"):
        certificates.create_authority()
    assert certificates.fingerprint() == before


def test_a_certificate_near_its_end_or_for_other_names_is_due(certificates):
    assert not certificates.due()
    certificates.days = 29
    certificates.issue()
    assert certificates.due()
    certificates.days = 90
    assert certificates.renew_if_due() and not certificates.due() and certificates.error is None
    assert Certificates(certificates.folder, HOST, "autre.local").due()


def test_failed_renewal_keeps_the_old_one_and_says_so(certificates, monkeypatch):
    certificates.days = 29
    certificates.issue()
    before = certificates.server.read_bytes()
    real = certs.openssl

    def broken(*args):
        if args[0] == "req":
            raise CertError("openssl req a échoué : disque plein")
        return real(*args)

    monkeypatch.setattr(certs, "openssl", broken)
    assert certificates.renew_if_due() is False
    assert certificates.server.read_bytes() == before and certificates.usable()
    state = certificates.state()
    assert "L'ancien reste servi jusqu'au" in state["error"] and "journalctl" in state["error"]
    assert state["expires"] == expiry(certificates.server)
    monkeypatch.setattr(certs, "openssl", real)
    assert certificates.renew_if_due() and certificates.state()["error"] is None
    assert sorted(p.name for p in certificates.folder.iterdir()) == ["animeforge-ca.crt", "ca.key", "server.pem"]


def test_a_bad_new_certificate_never_replaces_the_old_one(certificates, monkeypatch):
    before = certificates.server.read_bytes()
    real = certs.openssl

    def refused(*args):
        if args[0] == "verify":
            raise CertError("refusé")
        return real(*args)

    monkeypatch.setattr(certs, "openssl", refused)
    with pytest.raises(CertError):
        certificates.issue()
    assert certificates.server.read_bytes() == before


def test_command_shows_the_file_to_copy_and_the_fingerprint(settings, monkeypatch, capsys):
    assert cli.manage_certificates(settings, "show") == 1
    assert cli.manage_certificates(settings, "create") == 0
    assert cli.manage_certificates(settings, "create") == 0
    out = capsys.readouterr().out
    assert str(settings.tls_dir / "animeforge-ca.crt") in out and "SHA-256" in out
    assert "elle est gardée" in out and "ca.key" not in out


def test_an_unexpected_error_does_not_stop_the_watch(certificates, monkeypatch):
    calls, seen = [], []

    def renew():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("imprévu")

    monkeypatch.setattr(certificates, "renew_if_due", renew)

    async def watch():
        task = asyncio.create_task(server.watch_certificate(
            certificates, certificates.context(), lambda kind, data: seen.append(data), interval=0.01, retry=0.01))
        while len(calls) < 3:
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(asyncio.wait_for(watch(), 20))
    assert "n'a pas pu être vérifié" in seen[0]["error"]


# --- redirection

def answer(method="GET", target="/generer?a=1", host=f"{HOST}:8080", address="192.168.0.20", extra=()):
    redirect = server.Redirect({HOST, NAME}, 8443)
    redirect.port = 8080
    lines = [f"{method} {target} HTTP/1.1", *([f"Host: {host}"] if host is not None else []), *extra, "", ""]
    return redirect.answer("\r\n".join(lines).encode("latin-1"), address).decode("ascii")


def test_redirect_goes_to_https_with_the_path():
    for method in ("GET", "HEAD"):
        reply = answer(method)
        assert reply.startswith("HTTP/1.1 308 ") and f"Location: https://{HOST}:8443/generer?a=1\r\n" in reply
        assert "Set-Cookie" not in reply and "Cache-Control: no-store" in reply
    assert f"Location: https://{NAME}:8443/" in answer(target="/", host=f"{NAME.upper()}:8080")


@pytest.mark.parametrize("values, status", [
    ({"method": "POST"}, "405"), ({"method": "PUT"}, "405"), ({"method": "OPTIONS"}, "405"),
    ({"host": "evil.example:8080"}, "421"), ({"host": "evil.example"}, "421"), ({"host": None}, "421"),
    ({"host": f"{HOST}:8080@evil.example"}, "421"), ({"host": f"evil.example@{HOST}:8080"}, "421"),
    ({"host": f"{HOST}:9999"}, "421"), ({"extra": ["Host: evil.example"]}, "421"),
    ({"target": "http://evil.example/"}, "400"), ({"target": "@evil.example"}, "400"),
    ({"target": "*"}, "400"), ({"target": "/é"}, "400"), ({"address": "8.8.8.8"}, "403")])
def test_redirect_refuses_everything_else(values, status):
    reply = answer(**values)
    assert reply.startswith(f"HTTP/1.1 {status} ") and "Location" not in reply and "evil" not in reply


def test_a_path_cannot_change_the_destination():
    for target in ("//evil.example/x", "/\\evil.example", "/%0d%0aSet-Cookie:%20a=1"):
        location = [line for line in answer(target=target).split("\r\n") if line.startswith("Location:")]
        assert location == [f"Location: https://{HOST}:8443{target}"]


# --- les deux ports ensemble

def free_port():
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


@pytest.fixture
def running(settings, account, certificates, tmp_path, monkeypatch):
    """Le vrai lancement (server.run), sur la boucle locale."""
    local = replace(settings, address=HOST)
    certificates.days = 29  # à renouveler dès la première vérification
    certificates.issue()
    first = certificates.server.read_bytes()
    certificates.days = 90
    hold = threading.Event()
    real = certificates.renew_if_due
    monkeypatch.setattr(certificates, "renew_if_due", lambda: hold.is_set() and real())
    app = create_app(local, FakeImage([]), account, device=tmp_path, certificates=certificates)
    https, http, found = free_port(), free_port(), {}
    thread = threading.Thread(target=asyncio.run, args=(server.run(
        app, certificates, HOST, https, http, local.names, interval=0.2,
        started=lambda s, r: found.update(server=s)),))
    thread.start()
    for _ in range(500):
        if "server" in found and found["server"].started:
            break
        time.sleep(0.01)
    try:
        yield https, http, hold, first
    finally:
        found["server"].should_exit = True
        thread.join(20)


def served(port, ca, name=NAME) -> bytes:
    context = ssl.create_default_context(cafile=ca)
    with socket.create_connection((HOST, port), 5) as raw, context.wrap_socket(raw, server_hostname=name) as tls:
        assert tls.version() in ("TLSv1.2", "TLSv1.3")
        return tls.getpeercert(binary_form=True)


def test_renewed_certificate_is_served_without_restart(running, certificates):
    https, _, hold, _ = running
    old = served(https, certificates.ca)
    hold.set()
    for _ in range(500):
        if served(https, certificates.ca) != old:
            break
        time.sleep(0.02)
    new = served(https, certificates.ca)
    assert new != old and new == ssl.PEM_cert_to_DER_cert(certificates.server.read_text().split("-----BEGIN PRIVATE")[0])
    assert served(https, certificates.ca, HOST) == new  # l'adresse IP marche aussi


def test_browser_without_the_authority_or_with_old_tls_is_refused(running, certificates):
    https = running[0]
    with pytest.raises(ssl.SSLCertVerificationError):
        with socket.create_connection((HOST, https), 5) as raw:
            ssl.create_default_context().wrap_socket(raw, server_hostname=NAME)
    old = ssl.create_default_context(cafile=certificates.ca)
    old.minimum_version = old.maximum_version = ssl.TLSVersion.TLSv1_1
    old.set_ciphers("DEFAULT:@SECLEVEL=0")
    with pytest.raises((ssl.SSLError, ConnectionError)):
        with socket.create_connection((HOST, https), 5) as raw:
            old.wrap_socket(raw, server_hostname=NAME)


def test_both_ports(running, certificates):
    https, http, _, _ = running
    trust = ssl.create_default_context(cafile=certificates.ca)
    base = f"https://{HOST}:{https}"
    with httpx.Client(base_url=base, verify=trust, headers={"Origin": base}) as client:
        assert client.get("/api/session").status_code == 401
        assert client.post("/api/session", json={"username": USER, "password": SECRET}).status_code == 200
        assert client.get("/api/account").json()["certificate"]["expires"] == expiry(certificates.server)
    plain = f"http://{HOST}:{http}"
    reply = httpx.get(f"{plain}/api/session")
    assert reply.status_code == 308 and reply.headers["location"] == f"{base}/api/session"
    assert "set-cookie" not in reply.headers and reply.content == b""
    refused = httpx.post(f"{plain}/api/session", json={"username": USER, "password": SECRET})
    assert refused.status_code == 405 and "set-cookie" not in refused.headers
    with socket.create_connection((HOST, http), 5) as raw:  # corps annoncé, jamais envoyé
        raw.sendall(f"POST / HTTP/1.1\r\nHost: {HOST}:{http}\r\nContent-Length: 1000000\r\n\r\n".encode())
        assert raw.recv(100).startswith(b"HTTP/1.1 405")
    with socket.create_connection((HOST, http), 5) as raw:  # en-têtes sans fin
        raw.sendall(b"GET / HTTP/1.1\r\nX: " + b"a" * 20000)
        try:
            assert raw.recv(100) == b""
        except ConnectionError:
            pass


def read_until(lines, wanted):
    for line in lines:
        if line.startswith(wanted):
            return True
    return False


def test_certificate_alert_reaches_open_pages(running, certificates, monkeypatch):
    https, _, hold, _ = running
    trust = ssl.create_default_context(cafile=certificates.ca)
    base = f"https://{HOST}:{https}"
    with httpx.Client(base_url=base, verify=trust, headers={"Origin": base}, timeout=15) as client:
        client.post("/api/session", json={"username": USER, "password": SECRET})
        with client.stream("GET", "/api/events") as stream:
            lines = stream.iter_lines()
            assert read_until(lines, "event: certificate")
            assert '"error": null' in next(lines)

            def broken():
                raise CertError("panne d'essai")

            monkeypatch.setattr(certificates, "issue", broken)
            hold.set()
            assert read_until(lines, "event: certificate")
            assert "n'a pas pu être renouvelé" in next(lines)


@pytest.mark.parametrize("how", ["logout", "close", "expire", "password"])
def test_a_closed_session_cuts_its_event_stream(running, account, certificates, how):
    https = running[0]
    trust = ssl.create_default_context(cafile=certificates.ca)
    base = f"https://{HOST}:{https}"
    with httpx.Client(base_url=base, verify=trust, headers={"Origin": base}, timeout=15) as client:
        client.post("/api/session", json={"username": USER, "password": SECRET})
        token = client.cookies["__Host-animeforge"]
        with client.stream("GET", "/api/events") as stream:
            lines = stream.iter_lines()
            assert read_until(lines, "event: hello")
            if how == "logout":
                account.logout(token)
            elif how == "close":
                current = account.session(token)
                assert account.close(current, current["id"])
            elif how == "expire":
                with account.database(write=True) as db:
                    db.execute("UPDATE sessions SET expires = ?", (time.time() + 0.5,))
            else:
                account.set_password("une autre phrase secrète")
            start = time.monotonic()
            list(lines)  # se termine seulement si le serveur ferme
            assert time.monotonic() - start < 5
        assert client.get("/api/events").status_code == 401


@pytest.mark.parametrize("change", ["role = 'user'", "disabled = 1", "temporary_until = 9e12"])
def test_an_event_stream_is_cut_when_the_admin_right_goes(running, account, certificates, change):
    https = running[0]
    trust = ssl.create_default_context(cafile=certificates.ca)
    base = f"https://{HOST}:{https}"
    with httpx.Client(base_url=base, verify=trust, headers={"Origin": base}, timeout=15) as client:
        client.post("/api/session", json={"username": USER, "password": SECRET})
        with client.stream("GET", "/api/events") as stream:
            lines = stream.iter_lines()
            assert read_until(lines, "event: hello")
            with account.database(write=True) as db:
                db.execute(f"UPDATE accounts SET {change}")
            start = time.monotonic()
            list(lines)
            assert time.monotonic() - start < 3.5


def test_a_user_s_stream_carries_only_their_own_events(running, account, certificates):
    """Par le vrai serveur : ni certificat, ni carte, ni file, ni créations de l'administrateur (AF-37)."""
    from test_accounts import FRIEND, FRIEND_SECRET, make_user

    make_user(account)
    https = running[0]
    trust = ssl.create_default_context(cafile=certificates.ca)
    base = f"https://{HOST}:{https}"
    image = io.BytesIO()
    Image.new("RGB", (8, 8)).save(image, "PNG")
    with httpx.Client(base_url=base, verify=trust, headers={"Origin": base}, timeout=15) as friend, \
            httpx.Client(base_url=base, verify=trust, headers={"Origin": base}, timeout=15) as admin:
        friend.post("/api/session", json={"username": FRIEND, "password": FRIEND_SECRET})
        admin.post("/api/session", json={"username": USER, "password": SECRET})
        with friend.stream("GET", "/api/events") as stream:
            lines = stream.iter_lines()
            assert read_until(lines, "event: hello")
            theirs = admin.post("/api/imports", content=image.getvalue()).json()["id"]
            mine = friend.post("/api/imports", content=image.getvalue()).json()["id"]
            seen = []
            for line in lines:
                seen.append(line)
                if mine in line:
                    break
    assert [line for line in seen if line.startswith("event: ")] == ["event: media"]
    assert theirs not in "".join(seen)
