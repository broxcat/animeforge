"""scripts/install-web.sh sur une copie jetable, avec de fausses commandes : aucun service, aucun sudo réel."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/install-web.sh"


def command(path: Path, body: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def machine(tmp_path):
    repo, fake, home, old = (tmp_path / name for name in ("depot", "faux", "maison", "ancien"))
    (repo / "scripts").mkdir(parents=True)
    (repo / "web").mkdir()
    shutil.copy(SCRIPT, repo / "scripts")
    command(repo / ".venv/bin/python", "exit 0")
    command(repo / ".venv/bin/pip", "exit 0")
    command(repo / ".venv/bin/animeforge",
            f'echo "${{ANIMEFORGE_CONFIG_DIR:-defaut}} ${{ANIMEFORGE_ADDRESS:-defaut}}" >>{tmp_path}/reglages.txt\n'
            '[ "$1" = serve ] && exec sleep 20\nexit 0')
    command(old / ".venv/bin/animeforge", "exit 0")
    (home / ".config/animeforge").mkdir(parents=True)
    (home / ".config/animeforge/password").write_text("x")
    calls = tmp_path / "sudo.txt"
    command(fake / "sudo", f'echo "$*" >>{calls}\ncat >/dev/null 2>&1 || true')
    command(fake / "systemctl", '[ "$1" = show ] && echo 4242')
    # ss : les écouteurs sont lus dans un fichier par port.
    command(fake / "ss", f'port=${{2##*:}}\ncat {tmp_path}/port-$port 2>/dev/null || true')
    command(fake / "curl", 'for last; do :; done\ncase "$last" in https://*) printf 401 ;; http://*) printf 308 ;; esac')
    node = tmp_path / "node"
    command(node / "bin/node", "echo v26.15.1")
    command(node / "bin/npm", f'[ -e {tmp_path}/pendant-la-compilation ] && '
                              f'cp {tmp_path}/pendant-la-compilation {tmp_path}/port-8443\nexit 0')

    class Machine:
        path, rollback, password = tmp_path, tmp_path / "retour.sh", home / ".config/animeforge/password"

        def run(self, *args, script=None):
            env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(home),
                   "ANIMEFORGE_OLD": str(old), "ANIMEFORGE_NODE": str(node), "ANIMEFORGE_ROLLBACK": str(self.rollback)}
            return subprocess.run(["bash", str(script or repo / "scripts/install-web.sh"), *args], env=env,
                                  capture_output=True, text=True, timeout=60)

        def listener(self, port, pid, name="port"):
            (tmp_path / f"{name}-{port}" if name == "port" else tmp_path / name).write_text(
                f'LISTEN 0 5 0.0.0.0:{port} 0.0.0.0:* users:(("x",pid={pid},fd=3))\n')

        def sudo(self):
            return calls.read_text() if calls.exists() else ""

    return Machine()


@pytest.mark.parametrize("port", [8443, 8080])
@pytest.mark.parametrize("args", [["--verifier"], []])
def test_a_port_held_by_another_program_refuses_before_the_service(machine, port, args):
    machine.listener(port, 999)
    done = machine.run(*args)
    assert done.returncode == 1 and f"le port {port}" in done.stderr and "Ctrl+C" in done.stderr
    assert machine.sudo() == ""


def test_a_listener_of_unknown_owner_is_refused(machine):
    (machine.path / "port-8443").write_text("LISTEN 0 5 0.0.0.0:8443 0.0.0.0:*\n")
    assert machine.run("--verifier").returncode == 1


def test_ports_held_by_the_service_itself_allow_a_second_run(machine):
    machine.listener(8443, 4242)
    machine.listener(8080, 4242)
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert "systemctl restart animeforge-web" in machine.sudo()


def test_a_port_taken_during_the_build_stops_before_the_restart(machine):
    machine.listener(8443, 999, name="pendant-la-compilation")
    done = machine.run()
    assert done.returncode == 1 and "le port 8443" in done.stderr and "recompilée" in done.stderr
    assert machine.sudo() == ""


@pytest.mark.parametrize("content", [None, ""])
def test_without_the_old_password_nothing_is_installed_or_rolled_back(machine, content):
    machine.password.unlink()
    if content is not None:
        machine.password.write_text(content)
    for args in ([], ["--preparer-retour"]):
        done = machine.run(*args)
        assert done.returncode == 1 and "animeforge password" in done.stderr
    back = machine.run(script=machine.rollback)
    assert back.returncode == 1 and "Rien n'a été changé" in back.stderr
    assert machine.sudo() == ""


def test_the_rollback_checks_the_password_when_it_runs(machine):
    assert machine.run("--preparer-retour").returncode == 0
    machine.password.unlink()
    assert machine.run(script=machine.rollback).returncode == 1 and machine.sudo() == ""


def test_without_the_frozen_copy_installing_needs_the_explicit_option(machine):
    shutil.rmtree(machine.path / "ancien")
    done = machine.run()
    assert done.returncode == 1 and "--sans-retour" in done.stderr and machine.sudo() == ""
    done = machine.run("--sans-retour")
    assert done.returncode == 0, done.stderr
    assert "restart animeforge-web" in machine.sudo()


@pytest.mark.parametrize("args", [[], ["--sans-retour"]])
def test_installing_checks_the_settings_the_service_will_read(machine, monkeypatch, args):
    """Le service ne reçoit pas les variables du terminal : l'installation ne doit pas les suivre."""
    monkeypatch.setenv("ANIMEFORGE_CONFIG_DIR", "/ailleurs")
    monkeypatch.setenv("ANIMEFORGE_ADDRESS", "10.9.9.9")
    assert machine.run(*args).returncode == 0
    assert set((machine.path / "reglages.txt").read_text().split("\n")) == {"defaut defaut", ""}
