"""La réserve disque de l'hôte (AF-44) : lecture stricte, seuils, refus sans débit, attente au départ, arrêt propre."""

import fcntl
import json
import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from animeforge import cli, reserve, upscales
from animeforge.films import Refused
from test_upscales import clips, free, sized_engine, world  # noqa: F401 (essais)

GB = 10**9


def pool(settings, data=50.0, meta=1.0, size=400 * GB, age=0, **other):
    found = {"version": 1, "time": time.time() - age, "size_bytes": size, "data_percent": data, "meta_percent": meta}
    settings.pool_file.write_text(json.dumps({**found, **other}))


def test_only_a_recent_complete_figure_is_trusted(settings):
    assert reserve.read(settings) == (None, None)  # absent
    pool(settings, data=76.7, age=600)
    found, age = reserve.read(settings)
    assert found.data == 76.7 and found.size == 400 * GB and 599 <= age <= 602
    for bad in ({"version": 2}, {"data_percent": 101}, {"data_percent": -1}, {"meta_percent": "3"},
                {"size_bytes": 0}, {"data_percent": True}, {"time": None}, {"data_percent": float("nan")}):
        pool(settings, **bad)
        assert reserve.read(settings)[0] is None, bad
    for text in ("", "{", "[1]", "null", '{"version": 1}', "[" * 5000):
        settings.pool_file.write_text(text)
        assert reserve.read(settings) == (None, None), text[:10]
    pool(settings, age=-240)
    assert reserve.read(settings)[0]
    for age in (-400, 2 * 3600 + 60):
        pool(settings, age=age)
        assert reserve.read(settings)[0] is None, age
    settings.pool_file.unlink()
    settings.pool_file.mkdir()
    assert reserve.read(settings) == (None, None)


def test_levels_and_refusals(settings):
    for data, meta, level in ((79.9, 1, "ok"), (80, 1, "warn"), (88, 1, "full"), (10, 88, "full"), (10, 81, "warn")):
        pool(settings, data=data, meta=meta)
        assert reserve.state(settings)["level"] == level
    pool(settings, data=80, size=100 * GB)
    assert reserve.refusal(settings, 7 * GB) is None
    assert reserve.refusal(settings, 8 * GB) == reserve.FULL
    assert reserve.refusal(settings, 4 * GB, pending=4 * GB) == reserve.FULL  # ce qui est déjà promis compte
    pool(settings, data=10, meta=88)
    assert reserve.refusal(settings, 1) == reserve.FULL
    settings.pool_file.unlink()  # au doute
    assert reserve.refusal(settings, GB) is None and reserve.refusal(settings, GB + 1) == reserve.UNKNOWN
    found = reserve.state(settings)
    assert found["level"] == "warn" and not found["reliable"] and found["percent"] is None and found["message"]


def test_terminal_says_the_level(settings, monkeypatch, capsys):
    monkeypatch.setenv("ANIMEFORGE_POOL_FILE", str(settings.pool_file))
    for data, code in ((50, 0), (85, 1), (95, 2)):
        pool(settings, data=data)
        assert cli.main(["disk"]) == code
    assert "95 %" in capsys.readouterr().out and not settings.db_path.exists()


def test_a_launch_is_refused_without_any_debit(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    pool(settings, data=87.9, size=100 * GB)
    sized_engine(world, work=GB)
    refused = world.render(ident, world.friend)
    assert refused.status_code == 507 and refused.json() == {"detail": reserve.FULL, "pool": True}
    pool(settings, data=89)
    for found in (world.friend.post("/api/creations", json={"prompt": "un chat"}),
                  world.friend.post("/api/upscales", json={"name": "a.mp4", "size": 10, "head": "0" * 64})):
        assert found.status_code == 507 and found.json()["pool"], found.text
    assert world.balance() == 100 and not world.rows("SELECT id FROM media")


def test_unknown_figure_lets_images_through_and_blocks_big_work(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    sized_engine(world, work=2 * GB)
    assert world.render(ident, world.friend).json()["detail"] == reserve.UNKNOWN
    assert world.friend.post("/api/creations", json={"prompt": "un chat"}).status_code == 201


def test_accepted_work_counts_against_the_next_one(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    pool(settings, data=80, size=100 * GB)
    sized_engine(world, work=5 * GB)
    assert world.render(ident, world.friend).status_code == 201
    assert world.render(ident, world.friend, model="general").status_code == 507


def test_at_departure_it_waits_says_why_and_then_runs_once(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    pool(settings, data=50)
    assert world.render(ident, world.friend).status_code == 201
    pool(settings, data=95)
    world.run()
    job = world.job(ident, world.friend)
    assert job["state"] == "queued" and job["phase"] == "disk" and job["waiting"] == reserve.WAITING and world.balance() == 99
    assert world.friend.get("/api/queue").json()["waiting"] == reserve.WAITING
    pool(settings, data=50)
    world.studio.retry_at = 0
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and world.balance() == 99
    assert world.friend.get("/api/queue").json()["waiting"] is None


def test_a_running_upscale_stops_cleanly_under_ten_gigabytes(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    pool(settings)
    job = world.render(ident, world.friend).json()["id"]
    engine = world.studio.engines.upscale
    play, computed = engine.compute, []

    def filling(*args, **kwargs):
        computed.append(args[5])
        found = play(*args, **kwargs)
        pool(settings, data=98, size=100 * GB)  # il reste 2 Go
        return found
    engine.compute = filling
    world.run()
    work = upscales.folder(settings, ident) / "jobs" / job / "work"
    found = world.job(ident, world.friend)
    assert found["state"] == "queued" and found["waiting"] == reserve.WAITING and len(computed) == 1
    assert len(list(work.glob("morceau-*.mp4"))) == 1 and world.balance() == 99
    pool(settings)
    world.studio.retry_at = 0
    engine.compute = lambda *a, **k: (computed.append(a[5]), play(*a, **k))[1]
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and len(computed) == len(set(computed)) == 2


def test_the_page_gets_the_state_and_only_the_admin_the_figures(world, settings):
    pool(settings, data=81, size=100 * GB)
    world.credit(100)
    mine = world.friend.get("/api/disk").json()
    assert set(mine) == {"level", "reliable", "percent", "age_s", "message"} and mine["level"] == "warn"
    assert mine["percent"] is None and mine["age_s"] is None
    full = world.client.get("/api/disk").json()
    assert full["data_percent"] == 81 and full["size_bytes"] == 100 * GB and full["pending_bytes"] == 0


SCRIPT = Path(__file__).parents[1] / "scripts/hote/reserve.sh"


@pytest.fixture
def host(tmp_path):
    """De faux `pct` et `lvs` : le container est un dossier. `run(**environnement)` lance le script de l'hôte."""
    (tmp_path / "bin").mkdir()
    fakes = {"lvs": '[ -z "$LVS_FAILS" ] || exit 5\necho "  $LVS_SAYS"\n',
             "pct": 'echo "$*" >> "$CALLS"\ncase "$1" in\n  fstrim) [ -z "$TRIM_FAILS" ] ;;\n'
                    '  push) [ -z "$PUSH_FAILS" ] && cp "$3" "$4" ;;\n  exec) [ -z "$EXEC_FAILS" ] || exit 2; shift 3; "$@" ;;\nesac\n'}
    for name, body in fakes.items():
        (tmp_path / "bin" / name).write_text("#!/bin/sh\n" + body)
        (tmp_path / "bin" / name).chmod(0o755)
    dest = tmp_path / "container/reserve.json"

    def run(*args, **extra):
        env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "DEST": str(dest), "LOCK": str(tmp_path / "lock"),
               "CALLS": str(tmp_path / "calls"), "LVS_SAYS": "389000000000,76.70,1.23", "LVS_FAILS": "",
               "TRIM_FAILS": "", "PUSH_FAILS": "", "EXEC_FAILS": "", "TMPDIR": str(tmp_path), **extra}
        return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)
    run.dest, run.calls, run.lock = dest, tmp_path / "calls", tmp_path / "lock"
    return run


def test_the_host_script_writes_what_the_site_reads(host, settings):
    done = host()
    assert done.returncode == 0, done.stderr
    found, age = reserve.read(replace(settings, pool_file=host.dest))
    assert (found.size, found.data, found.meta) == (389000000000, 76.7, 1.23) and age <= 5
    assert host.calls.read_text().splitlines()[0] == "fstrim 400" and not host.dest.with_name("reserve.json.new").exists()


@pytest.mark.parametrize("broken", [{"LVS_FAILS": "1"}, {"LVS_SAYS": "389000000000,,"}, {"LVS_SAYS": "n'importe quoi"},
                                    {"LVS_SAYS": "0,50,1"}, {"LVS_SAYS": "389000000000,101,1"},
                                    {"LVS_SAYS": "390057689088,76.7,1.2\n  12,3,4"},
                                    {"PUSH_FAILS": "1"}])
def test_the_host_script_never_refreshes_an_old_figure(host, broken):
    assert host().returncode == 0
    before = host.dest.read_text()
    done = host(**broken)
    assert done.returncode and "animeforge-reserve" in done.stderr and host.dest.read_text() == before


def test_the_host_script_runs_once_at_a_time_and_reports_a_failed_trim(host):
    with open(host.lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        done = host()
    assert done.returncode and "en cours" in done.stderr and not host.dest.exists()
    done = host(TRIM_FAILS="1")
    assert done.returncode and "fstrim" in done.stderr and host.dest.exists()


def test_the_admin_is_not_told_to_warn_the_admin(world, settings):
    world.credit(100)
    assert "Préviens l'administrateur" in world.friend.get("/api/disk").json()["message"]
    assert "Vérifie le relevé sur l'hôte" in world.client.get("/api/disk").json()["message"]
    pool(settings, data=95)
    assert "vérifie le relevé" in world.client.post("/api/creations", json={"prompt": "x"}).json()["detail"]
    assert "préviens l'administrateur" in world.friend.post("/api/creations", json={"prompt": "x"}).json()["detail"]


def test_the_trial_run_reads_and_writes_nothing(host):
    done = host("--essai")
    assert done.returncode == 0, done.stderr
    assert '"data_percent":76.70' in done.stdout and not host.dest.parent.exists()
    assert host.calls.read_text().splitlines() == ["exec 400 -- true"]  # ni fstrim ni push
    assert host("--autre").returncode and not host.dest.parent.exists()


def test_a_refused_pct_exec_stops_before_any_write(host):
    done = host(EXEC_FAILS="1")
    assert done.returncode and "pct exec" in done.stderr and "push" not in host.calls.read_text()
    assert not host.dest.parent.exists()
