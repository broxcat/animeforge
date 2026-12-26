"""Session, origine, identifiants et texte affiché."""

import http.client
import json

import pytest
from instance import PASSWORD

ROUTES = [("GET", "session"), ("DELETE", "session"), ("GET", "studio"), ("GET", "events"), ("GET", "projects"), ("POST", "projects"),
          ("GET", "projects/toits"), ("PATCH", "projects/toits"), ("DELETE", "projects/toits"), ("GET", "media"), ("POST", "creations"),
          ("POST", "imports"), ("GET", "media/b00000000001"), ("PATCH", "media/b00000000001"), ("POST", "media/b00000000001/redo"),
          ("POST", "media/b00000000001/retry"), ("POST", "media/b00000000001/cancel"), ("POST", "media/move"), ("POST", "media/delete"),
          ("GET", "media/archive?ids=b00000000001"), ("GET", "media/b00000000001/file"), ("GET", "media/b00000000001/thumb"),
          ("GET", "characters"), ("POST", "characters"), ("PUT", "characters/a00000000001"), ("DELETE", "characters/a00000000001"),
          ("GET", "inconnue")]


def ask(site, method, path, body=None, **headers):
    link = http.client.HTTPConnection("127.0.0.1", site.port, timeout=10)
    headers = {"Host": f"127.0.0.1:{site.port}", "Origin": site.url, "Content-Type": "application/json", **headers}
    link.request(method, path, body if body is not None else (None if method == "GET" else "{}"), headers)
    reply = link.getresponse()
    return reply.status, reply.getheader("Set-Cookie"), reply


@pytest.fixture(scope="module")
def cookie(site):
    status, cookie, _ = ask(site, "POST", "/api/session", json.dumps({"password": PASSWORD}))
    assert status == 200 and "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    return cookie.split(";")[0]


@pytest.mark.parametrize("method, path", ROUTES)
def test_sans_session(site, method, path):
    assert ask(site, method, f"/api/{path}")[0] == 401
    assert ask(site, method, f"/api/{path}", Cookie="animeforge=faux")[0] == 401


def test_host_et_origin(site, cookie):
    assert ask(site, "GET", "/api/projects", Cookie=cookie)[0] == 200
    assert ask(site, "GET", "/api/projects", Cookie=cookie, Host="exemple.com")[0] == 421
    assert ask(site, "POST", "/api/projects", '{"name": "x"}', Cookie=cookie, Origin="http://exemple.com")[0] == 403


@pytest.mark.parametrize("path", ["../animeforge.db", "..%2f..%2fpassword", "%2fetc%2fpasswd", "b00000000001.png"])
def test_chemin_refuse(site, cookie, path):
    assert ask(site, "GET", f"/api/media/{path}/file", Cookie=cookie)[0] in (404, 422)
    assert ask(site, "GET", f"/{path}")[0] == 404


def test_html_affiche_tel_quel(alone, open_page):
    c = open_page(alone)
    text = "<img src=x onerror=\"document.title='pirate'\"> <script>document.title='pirate'</script>"
    c.go("/generer", project="vide", prompt=text, view="list")
    c.page.locator(".button.generate").click()
    c.page.locator(".block .details-text").first.wait_for()
    assert text in c.page.locator(".block .details-text").first.inner_text()
    assert c.page.title() != "pirate"
