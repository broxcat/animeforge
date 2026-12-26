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
    repo, fake, home = (tmp_path / name for name in ("depot", "faux", "maison"))
    (repo / "scripts").mkdir(parents=True)
    (repo / "web").mkdir()
    shutil.copy(SCRIPT, repo / "scripts")
    command(repo / ".venv/bin/python", "exit 0")
    command(repo / ".venv/bin/pip", "exit 0")
    command(repo / ".venv/bin/animeforge",
            f'echo "${{ANIMEFORGE_CONFIG_DIR:-defaut}} ${{ANIMEFORGE_ADDRESS:-defaut}}" >>{tmp_path}/reglages.txt\n'
            '[ "$1" = serve ] && exec sleep 20\nexit 0')
    home.mkdir()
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
        path = tmp_path

        def run(self, *args):
            env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(home),
                   "ANIMEFORGE_NODE": str(node)}
            return subprocess.run(["bash", str(repo / "scripts/install-web.sh"), *args], env=env,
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


def test_installing_needs_no_copy_of_the_previous_version(machine):
    done = machine.run()
    assert done.returncode == 0, done.stderr
    assert "restart animeforge-web" in machine.sudo()
    assert not list((machine.path / "maison").iterdir())  # aucun script écrit à côté


def test_a_broken_build_says_how_to_go_back_and_leaves_the_service(machine):
    command(machine.path / "node/bin/npm", '[ "$1" = run ] && exit 1\nexit 0')
    done = machine.run()
    assert done.returncode == 1 and "docs/depannage.md" in done.stderr and machine.sudo() == ""


@pytest.mark.parametrize("option", ["--sans-retour", "--preparer-retour", "--autre"])
def test_an_unknown_option_is_refused(machine, option):
    done = machine.run(option)
    assert done.returncode == 2 and "Option inconnue" in done.stderr and machine.sudo() == ""


def test_the_unit_runs_from_this_folder(machine):
    done = machine.run("--unite")
    assert done.returncode == 0 and f"WorkingDirectory={machine.path / 'depot'}" in done.stdout and machine.sudo() == ""


def test_installing_checks_the_settings_the_service_will_read(machine, monkeypatch):
    """Le service ne reçoit pas les variables du terminal : l'installation ne doit pas les suivre."""
    monkeypatch.setenv("ANIMEFORGE_CONFIG_DIR", "/ailleurs")
    monkeypatch.setenv("ANIMEFORGE_ADDRESS", "10.9.9.9")
    assert machine.run().returncode == 0
    assert set((machine.path / "reglages.txt").read_text().split("\n")) == {"defaut defaut", ""}
