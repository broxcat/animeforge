"""Moteur voix (moteur-voix/) : support ROCm ajouté sans changer CUDA (AF-42). Sans GPU ni réseau."""

import importlib.util
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "moteur-voix" / "scripts"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.dont_write_bytecode, previous = True, sys.dont_write_bytecode
sys.path.insert(0, str(SCRIPTS))
setup = load("voix_setup", "02_setup.py")
smoke = load("voix_smoke", "03_smoke_test.py")
from common import backend, runtime  # noqa: E402
sys.path.remove(str(SCRIPTS))
sys.dont_write_bytecode = previous

CUDA, ROCM = backend.BACKENDS["cuda"], backend.BACKENDS["rocm_linux"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Un faux projet : rien n'est écrit dans moteur-voix/."""
    applio = tmp_path / "external" / "Applio"
    venvs = {"prep": tmp_path / ".venv-prep", "applio": applio / ".venv"}
    for module in (setup, runtime):
        monkeypatch.setattr(module, "ROOT", tmp_path)
        monkeypatch.setattr(module, "APPLIO", applio)
        monkeypatch.setattr(module, "VENVS", venvs)
    monkeypatch.setattr(setup, "SEPARATION_MODELS", tmp_path / "models" / "separation")
    return tmp_path


def commands(chosen, project, monkeypatch, dry=True):
    """Les commandes que 02_setup.py lancerait, chemins rendus relatifs."""
    seen = []
    s = setup.Setup(chosen, dry, True)
    monkeypatch.setattr(s, "run", lambda cmd, text, cwd=None: seen.append(
        " ".join(str(c).replace(str(project) + "/", "") for c in cmd)))
    for env in ("prep", "applio"):
        s.lock(env)
        if dry:
            s.packages(env)
    return seen


def test_cuda_commands_unchanged(project, monkeypatch):
    index = "--extra-index-url https://download.pytorch.org/whl/cu128 --index-strategy unsafe-best-match"
    compiled = "--python-version 3.12 --only-binary :all: --generate-hashes --no-header --no-annotate --quiet"
    lock = "config/locks/cuda"
    python = {"prep": ".venv-prep/bin/python", "applio": "external/Applio/.venv/bin/python"}
    pins = {"prep": "torch==2.11.0+cu128 torchaudio==2.11.0+cu128 torchvision==0.26.0+cu128",
            "applio": "torch==2.11.0+cu128 torchaudio==2.11.0+cu128"}
    files = {"prep": "", "applio": " external/Applio/requirements.txt"}
    expected = []
    for env in ("prep", "applio"):
        expected += [
            f"uv pip compile {lock}/{env}.in{files[env]} --output-file {lock}/{env}.txt {compiled} {index}",
            f"uv pip install --python {python[env]} --no-build {index} --constraint {lock}/{env}.txt {pins[env]}",
            f"uv pip sync --python {python[env]} --no-build --require-hashes {index} {lock}/{env}.txt"]
    assert commands(CUDA, project, monkeypatch) == expected
    assert setup.Setup(CUDA, True, False).requirements("prep")[0][-1] == "onnxruntime-gpu==1.26.0"


def test_rocm_resolution(project, monkeypatch):
    locks = project / "config" / "locks" / "rocm_linux"
    locks.mkdir(parents=True)
    (locks / "prep.constraints").write_text("numpy==2.4.6\n")
    prep, applio = commands(ROCM, project, monkeypatch, dry=False)
    assert "--constraints config/locks/rocm_linux/prep.constraints" in prep
    assert "--excludes config/locks/rocm_linux/prep.excludes" in prep and "--overrides" not in prep
    assert "--overrides config/locks/rocm_linux/applio.overrides" in applio
    assert (locks / "applio.overrides").read_text().split() == ["torch==2.14.1+rocm7.2",
                                                               "torchaudio==2.11.0+rocm7.2"]
    assert (locks / "prep.excludes").read_text() == "diffq\n"
    wanted = (locks / "prep.in").read_text().split()
    assert {"torchvision==0.29.1+rocm7.2", "onnxruntime==1.32.0", "diffq-fixed==0.2.4"} <= set(wanted)
    assert not any("onnxruntime-gpu" in line for line in wanted)


def test_untested_backend_needs_essai(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(setup.Setup, "execute", lambda self: ran.append(self.backend.name))
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "rocm_linux"])
    assert setup.main() == 2 and not ran
    assert "--essai" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "rocm_linux", "--essai"])
    assert setup.main() == 0 and ran == ["rocm_linux"]
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "cpu", "--essai"])
    assert setup.main() == 2 and ran == ["rocm_linux"]
    assert not ROCM.tested and CUDA.installable


@pytest.mark.parametrize("chosen, state, ok", [
    (ROCM, ["2.14.1+rocm7.2", "7.2.53211", "True"], True),
    (ROCM, ["2.14.1+rocm7.2", "None", "True"], False),
    (ROCM, ["2.14.1+rocm7.2", "7.2.53211", "False"], False),
    (ROCM, ["2.11.0+cu128", "7.2.53211", "True"], False),
    (ROCM, None, False),
    (CUDA, ["2.11.0+cu128", "12.8", "True"], True),
    (CUDA, ["2.11.0+cu128", "None", "True"], False),
])
def test_torch_check(chosen, state, ok, monkeypatch):
    s = setup.Setup(chosen, False, False)
    monkeypatch.setattr(s, "torch_state", lambda env: state)
    assert s.torch_ok("prep") is ok


@pytest.mark.parametrize("chosen, field", [(CUDA, "cuda"), (ROCM, "hip")])
def test_torch_question(chosen, field, project, monkeypatch):
    asked = []
    (project / ".venv-prep" / "bin").mkdir(parents=True)
    (project / ".venv-prep" / "bin" / "python").touch()
    monkeypatch.setattr(setup.Setup, "capture",
                        staticmethod(lambda cmd, cwd=None: asked.append(cmd[-1]) or (1, "", "")))
    setup.Setup(chosen, False, False).torch_state("prep")
    assert asked == [f"import torch;print(torch.__version__,torch.version.{field},torch.cuda.is_available())"]


def test_only_the_replaced_dependency_is_accepted():
    line = "The package `audio-separator` requires `diffq>=0.2 ; sys_platform != 'win32'`, but it's not installed"
    s = setup.Setup(ROCM, False, False)
    assert s.only_replaced("prep", f"Found 1 incompatibility\n{line}")
    assert not s.only_replaced("prep", f"{line}\nThe package `x` requires `numpy`, but it's not installed")
    assert not s.only_replaced("prep", "erreur inconnue")
    assert not s.only_replaced("applio", line)
    assert not setup.Setup(CUDA, False, False).only_replaced("prep", line)


def fake_venv(root, name="torch", version="2.14.1+rocm7.2"):
    packages = root / "lib" / "python3.12" / "site-packages"
    info = f"{name}-{version}.dist-info"
    (packages / info).mkdir(parents=True)
    (packages / name).mkdir()
    (packages / name / "lib.so").write_bytes(b"poids")
    (root / "bin").mkdir()
    (root / "bin" / "torchrun").write_bytes(b"#!/origine/python\nprint()\n")
    (packages / info / "RECORD").write_text(
        f"{name}/lib.so,,\n{name}/absent.pyc,,\n../../../bin/torchrun,,\n{info}/RECORD,,\n")
    return root


def test_torch_is_linked_not_downloaded(project, tmp_path):
    source = fake_venv(tmp_path / "source")
    locks = project / "config" / "locks" / "rocm_linux"
    locks.mkdir(parents=True)
    (locks / "prep.txt").write_text("torch==2.14.1+rocm7.2 \\\n    --hash=sha256:0\nnumpy==2.4.6\n")
    s = setup.Setup(ROCM, False, False, [source])
    s.seed("prep")
    s.seed("prep")  # relançable
    linked = project / ".venv-prep" / "lib" / "python3.12" / "site-packages" / "torch" / "lib.so"
    assert linked.stat().st_ino == (source / "lib/python3.12/site-packages/torch/lib.so").stat().st_ino
    script = project / ".venv-prep" / "bin" / "torchrun"
    assert script.read_bytes().startswith(b"#!" + os.fsencode(project / ".venv-prep" / "bin" / "python"))
    assert (source / "bin" / "torchrun").read_bytes() == b"#!/origine/python\nprint()\n"


def test_missing_torch_source_stops(project, tmp_path):
    locks = project / "config" / "locks" / "rocm_linux"
    locks.mkdir(parents=True)
    (locks / "prep.txt").write_text("torch==2.14.1+rocm7.2\n")
    old = fake_venv(tmp_path / "vieux", version="2.11.0+cu128")
    with pytest.raises(setup.SetupError, match="introuvable"):
        setup.Setup(ROCM, False, False, [old]).seed("prep")
    setup.Setup(ROCM, False, False).seed("prep")  # sans l'option : rien à faire


def test_model_reuse_checks_the_digest(project, tmp_path):
    found = tmp_path / "modele.pt"
    found.write_bytes(b"abc")
    target = project / "external" / "modele.pt"
    s = setup.Setup(ROCM, False, False, models_from=tmp_path)
    with pytest.raises(setup.SetupError, match="empreinte"):
        s.reuse(found, target, "sha256", "0" * 64)
    assert not target.exists()
    assert s.reuse(found, target, "sha256", setup.file_hash(found, "sha256"))
    assert target.is_symlink() and target.read_bytes() == b"abc"
    assert not s.reuse(tmp_path / "absent", target)
    assert not setup.Setup(ROCM, False, False).reuse(found, target)


def amd(root, name, used, total):
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "mem_info_vram_used").write_text(f"{used * 2 ** 20}\n")
    (device / "mem_info_vram_total").write_text(f"{total * 2 ** 20}\n")
    return device


def test_amd_vram(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DRM", tmp_path)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    assert runtime.vram() is None and runtime.vram_cap(400) == {}
    amd(tmp_path, "card0", 100, 512)
    card = amd(tmp_path, "card1", 1000, 24560)
    assert runtime.vram() == {"used": 1000, "free": 23560, "total": 24560}
    assert runtime.vram_cap(400) == {"PYTORCH_ALLOC_CONF": "per_process_memory_fraction:0.943"}
    with runtime.VramMonitor() as monitor:
        (card / "mem_info_vram_used").write_text(f"{9000 * 2 ** 20}\n")
        time.sleep(0.6)
    assert monitor.summary()["card_peak_mib"] == 9000
    assert monitor.summary()["added_peak_mib"] == 8000


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


@pytest.mark.skipif(os.name != "posix", reason="Linux")
def test_kill_tree_stops_grandchildren():
    code = ("import subprocess,sys,time;"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "print(p.pid,flush=True);time.sleep(60)")
    bystander = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"])
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        child = int(parent.stdout.readline())
        runtime.kill_tree(parent)
        parent.wait(timeout=5)
        deadline = time.monotonic() + 5
        while alive(child) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not alive(child)
        assert bystander.poll() is None  # rien d'autre que notre arbre
    finally:
        bystander.kill()
        bystander.wait()
        parent.stdout.close()


def test_untestable_is_neither_passed_nor_failed():
    warning = "CUDAExecutionProvider not available in ONNXruntime, so acceleration will NOT be enabled"
    other = "Retrying conversion on CPU"
    assert smoke.judge(0, [], {"not_testable": "raison"}) == (None, [])
    assert smoke.judge(1, [], {"not_testable": "raison"}) == (False, [])
    assert smoke.judge(0, [warning], {"expected_warnings": [warning]}) == (True, [])
    assert smoke.judge(0, [warning, other], {"expected_warnings": [warning]}) == (False, [other])
    assert smoke.judge(0, [warning], {}) == (False, [warning])  # CUDA : toujours un échec


def test_onnx_on_rocm_says_why(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))  # absent d'AnimeForge
    monkeypatch.setattr(sys, "path", [str(SCRIPTS), *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    worker = load("voix_worker", "common/smoke_worker.py")
    fake = types.SimpleNamespace(version=types.SimpleNamespace(hip="7.2.53211"))
    monkeypatch.setitem(sys.modules, "torch", fake)
    assert "ROCm installé sur le système" in worker.test_onnx(tmp_path)["not_testable"]


def test_compile_caches_stay_in_the_project(monkeypatch):
    monkeypatch.setattr(runtime.os.path, "exists", lambda path: True)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    assert runtime.rocm_env() == {}
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    assert runtime.rocm_env()["XDG_CACHE_HOME"] == str(runtime.ROOT / "external" / "caches" / "xdg")


@pytest.mark.skipif(os.name != "posix", reason="Linux")
def test_timeout_reaches_orphans(tmp_path):
    """Le parent meurt, son enfant garde la sortie : le délai doit quand même l'arrêter."""
    code = ("import subprocess,sys;"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "print(p.pid,flush=True)")
    started = time.monotonic()
    result = runtime.run_logged([sys.executable, "-c", code], tmp_path / "a.log", cwd=tmp_path,
                                echo=False, timeout=1)
    child = int(result.output.split()[0])
    assert result.code != 0 and "délai" in result.output
    assert time.monotonic() - started < 15 and not alive(child)


@pytest.mark.skipif(os.name != "posix", reason="Linux")
def test_frozen_time_does_not_count(tmp_path):
    """Comme la pause thermique : tout le groupe est figé plus longtemps que le délai."""
    code = (f"import sys;sys.path.insert(0,{str(SCRIPTS)!r});from pathlib import Path;"
            "from common import runtime;print('pret',flush=True);"
            "r=runtime.run_logged([sys.executable,'-c','import time;[time.sleep(0.1) for _ in range(40)]'],"
            f"Path({str(tmp_path / 'b.log')!r}),echo=False,timeout=7);print(r.code,flush=True)")
    script = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE,
                              text=True, start_new_session=True)
    try:
        assert script.stdout.readline() == "pret\n"
        time.sleep(1)
        os.killpg(script.pid, signal.SIGSTOP)
        time.sleep(9)
        os.killpg(script.pid, signal.SIGCONT)
        assert script.communicate(timeout=20)[0] == "0\n"
    finally:
        if script.poll() is None:
            os.killpg(script.pid, signal.SIGKILL)
            script.wait()
