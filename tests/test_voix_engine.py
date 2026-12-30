"""Moteur voix (moteur-voix/) : support ROCm ajouté sans changer CUDA (AF-42). Sans GPU ni réseau."""

import dataclasses
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import threading
import types
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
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
    monkeypatch.setitem(backend.BACKENDS, "rocm_linux", dataclasses.replace(ROCM, tested=False))
    ran = []
    monkeypatch.setattr(setup.Setup, "execute", lambda self: ran.append(self.backend.name))
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "rocm_linux"])
    assert setup.main() == 2 and not ran
    assert "--essai" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "rocm_linux", "--essai"])
    assert setup.main() == 0 and ran == ["rocm_linux"]
    monkeypatch.setattr(sys, "argv", ["02", "--backend", "cpu", "--essai"])
    assert setup.main() == 2 and ran == ["rocm_linux"]
    assert ROCM.tested and ROCM.installable and CUDA.installable


def test_rocm_is_installable_without_essai_which_stays_accepted(monkeypatch):
    ran = []
    monkeypatch.setattr(setup.Setup, "execute", lambda self: ran.append(self.backend.name))
    for more in ([], ["--essai"]):
        monkeypatch.setattr(sys, "argv", ["02", "--backend", "rocm_linux", *more])
        assert setup.main() == 0
    assert ran == ["rocm_linux", "rocm_linux"]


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
    monkeypatch.delenv("MPLCONFIGDIR", raising=False)
    assert runtime.rocm_env()["MPLCONFIGDIR"] == str(runtime.ROOT / "external" / "caches" / "matplotlib")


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


def test_only_the_exact_warning_line_is_tolerated():
    warning = "CUDAExecutionProvider not available in ONNXruntime, so acceleration will NOT be enabled"
    logged = f"2026-12-30 10:11:12,345 - WARNING - separator - {warning}"
    data = {"expected_warnings": [warning]}
    assert smoke.judge(0, [warning, logged], data) == (True, [])
    for line in (f"{warning}; Retrying conversion on CPU", f"{logged} (running in CPU mode)",
                 f"Falling back to CPU : {warning}"):
        assert smoke.judge(0, [line], data) == (False, [line])


def test_onnx_warning_is_expected_on_rocm_only(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))
    monkeypatch.setattr(sys, "path", [str(SCRIPTS), *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    worker = load("voix_worker_warning", "common/smoke_worker.py")
    torch = lambda hip: types.SimpleNamespace(version=types.SimpleNamespace(hip=hip))  # noqa: E731
    assert worker.expected_warnings(torch(None)) == {}  # CUDA : un repli reste un échec
    assert worker.expected_warnings(torch("7.2.53211")) == {"expected_warnings": [worker.ORT_WARNING]}


@pytest.mark.parametrize("device, parameters, message", [
    ("cpu", "cpu", "séparation prévue sur"), ("cuda", "cpu", "modèle chargé sur")])
def test_separation_model_must_be_on_the_card(device, parameters, message, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))
    monkeypatch.setattr(sys, "path", [str(SCRIPTS), *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    worker = load("voix_worker_card", "common/smoke_worker.py")
    (tmp_path / "modele.ckpt").write_bytes(b"x")
    monkeypatch.setattr(worker, "SEPARATION_MODELS", tmp_path)
    monkeypatch.setattr(worker, "load_config", lambda: {"separation": {
        "model": "modele.ckpt", "output_format": "WAV", "stem": "Vocals", "batch_size": 1}})
    on = lambda kind: types.SimpleNamespace(type=kind)  # noqa: E731

    class Separator:
        def __init__(self, **_):
            self.torch_device = on(device)

        def load_model(self, name):
            run = types.SimpleNamespace(parameters=lambda: [types.SimpleNamespace(device=on(parameters))])
            self.model_instance = types.SimpleNamespace(model_run=run)

        def separate(self, *_):
            raise AssertionError("rien ne doit être séparé hors de la carte")

    for name, module in (("soundfile", types.ModuleType("soundfile")), ("torch", types.ModuleType("torch")),
                         ("audio_separator", types.ModuleType("audio_separator")),
                         ("audio_separator.separator", types.SimpleNamespace(Separator=Separator))):
        monkeypatch.setitem(sys.modules, name, module)
    with pytest.raises(AssertionError, match=message):
        worker.test_separation(tmp_path)


@pytest.mark.parametrize("fallbacks, code", [([], 0), (["Retrying conversion on CPU"], 1)])
def test_exit_code_of_the_smoke_test(fallbacks, code, tmp_path, monkeypatch):
    """Un test « non testable » ne fait pas échouer ; un repli sur processeur, si."""
    monkeypatch.setattr(smoke, "ROOT", tmp_path)
    monkeypatch.setattr(smoke, "WORK", tmp_path / "smoke")
    monkeypatch.setattr(smoke, "python_of", lambda env: Path(sys.executable))
    (tmp_path / "reports").mkdir()

    def worker(key, env, test):
        data = {"detail": "ok", **({"not_testable": "raison"} if test == "onnx" else {})}
        said = fallbacks if test == "separation" else []
        return types.SimpleNamespace(code=0, cpu_fallbacks=said, output="", vram=None), data

    monkeypatch.setattr(smoke, "run_worker", worker)
    monkeypatch.setattr(sys, "argv", ["03", "--only", "onnx-prep", "separation"])
    assert smoke.main() == code


UV = shutil.which("uv") or next((str(p) for p in [Path.home() / "voix/outils/bin/uv"] if p.is_file()), None)


def wheel(folder, name, version, requires=(), real=False):
    """Une roue d'essai. `real=False` : illisible, comme une roue qu'il faudrait télécharger en entier pour la lire."""
    stem = f"{name}-{version}"
    path = folder / f"{stem}-py3-none-any.whl"
    if not real:
        path.write_bytes(f"pas une archive : {stem}".encode())  # contenus distincts : uv confond par empreinte
        return path
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{stem}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        z.writestr(f"{stem}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(f"{stem}.dist-info/RECORD", "")
    return path


@pytest.fixture
def local_index(tmp_path):
    """Un index de paquets sur 127.0.0.1, qui note chaque demande."""
    root, asked = tmp_path / "index", []
    (root / "w").mkdir(parents=True)
    triton = 'triton-rocm~=3.8.0; platform_system == "Linux"'
    for name, version, real in (("torch", "2.14.1+rocm7.2", False), ("torchaudio", "2.11.0+rocm7.2", False),
                                ("torchvision", "0.29.1+rocm7.2", False), ("triton_rocm", "3.8.0", False),
                                ("faux", "1.0", True)):
        path = wheel(root / "w", name, version, real=real)
        page = root / name.replace("_", "-")
        page.mkdir()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        page.joinpath("index.html").write_text(f'<a href="../w/{path.name}#sha256={digest}">{path.name}</a>')

    class Handler(SimpleHTTPRequestHandler):
        def send_head(self):
            asked.append(self.path)
            return super().send_head()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    venv = tmp_path / "source" / "lib" / "python3.12" / "site-packages"
    for name, version, requires in (("torch", "2.14.1+rocm7.2", triton), ("torchaudio", "2.11.0+rocm7.2", None),
                                    ("torchvision", "0.29.1+rocm7.2", None), ("triton_rocm", "3.8.0", None)):
        info = venv / f"{name}-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name.replace('_', '-')}\nVersion: {version}\n"
                                       + (f"Requires-Dist: {requires}\n" if requires else ""))
    yield f"http://127.0.0.1:{server.server_port}", tmp_path / "source", asked
    server.shutdown()


@pytest.mark.skipif(UV is None or os.name != "posix", reason="uv absent")
@pytest.mark.parametrize("seeded", [True, False])
def test_resolution_never_downloads_torch(seeded, project, local_index, monkeypatch, tmp_path):
    url, source, asked = local_index
    monkeypatch.setenv("PATH", f"{Path(UV).parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("UV_DEFAULT_INDEX", url)
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(setup, "PREP_PACKAGES", ())
    chosen = dataclasses.replace(ROCM, torch_index=url, prep_onnxruntime="faux==1.0", prep_replaced=None)
    s = setup.Setup(chosen, False, True, [source] if seeded else [])
    if seeded:
        written = s.lock("prep").read_text()
        assert "torch==2.14.1+rocm7.2" in written and "triton-rocm==3.8.0" in written
        assert not [path for path in asked if path.endswith(".whl") and "faux" not in path]
    else:  # témoin : sans les METADATA, uv va bien chercher la roue
        with pytest.raises(setup.SetupError):
            s.lock("prep")
        assert any("/w/torch-" in path for path in asked)


def test_missing_metadata_stops_before_uv(project, tmp_path, monkeypatch):
    s = setup.Setup(ROCM, False, True, [fake_venv(tmp_path / "source")])
    monkeypatch.setattr(s, "run", lambda *a, **k: pytest.fail("uv ne doit pas être lancé"))
    (project / "external").mkdir(exist_ok=True)
    with pytest.raises(setup.SetupError, match="introuvable dans --torch-from : .*torchaudio"):
        s.lock("prep")


def test_no_torch_download_without_consent(project, tmp_path):
    with pytest.raises(setup.SetupError, match="--telecharger-torch"):
        setup.Setup(ROCM, False, False).refuse_download()
    with pytest.raises(setup.SetupError, match="plus de 1 Go"):
        setup.Setup(ROCM, False, True).refuse_download()
    setup.Setup(ROCM, False, True, download_torch=True).refuse_download()
    setup.Setup(ROCM, False, True, [tmp_path]).refuse_download()
    setup.Setup(ROCM, True, True).refuse_download()  # simulation : l'arrêt est seulement annoncé
    setup.Setup(CUDA, False, True).refuse_download()  # CUDA : inchangé
    # Tout est déjà là : relancer ne télécharge rien, donc rien n'est demandé.
    locks = project / "config" / "locks" / "rocm_linux"
    locks.mkdir(parents=True)
    for env, venv in runtime.VENVS.items():
        (locks / f"{env}.txt").write_text("")
        info = venv / "lib" / "python3.12" / "site-packages" / "torch-2.14.1+rocm7.2.dist-info"
        info.mkdir(parents=True)
        (info / "RECORD").write_text("")
    setup.Setup(ROCM, False, False).refuse_download()


def test_ecapa_is_linked_after_checking_every_digest(project, tmp_path, monkeypatch, capsys):
    source = tmp_path / "modeles"
    (source / "ecapa").mkdir(parents=True)
    digests = {}
    for name in ("a.ckpt", "b.yaml"):
        (source / "ecapa" / name).write_text(name)
        digests[name] = setup.file_hash(source / "ecapa" / name, "sha256")
    monkeypatch.setattr(setup, "ECAPA_SHA256", digests)
    target = project / "models" / "speaker" / "spkrec-ecapa-voxceleb"
    setup.Setup(ROCM, False, False).speaker_model()
    assert "étape 06 ne marchera pas" in capsys.readouterr().out and not target.exists()
    (source / "ecapa" / "b.yaml").write_text("abîmé")
    with pytest.raises(setup.SetupError, match="empreinte"):
        setup.Setup(ROCM, False, False, models_from=source).speaker_model()
    assert not target.exists()  # rien de lié à moitié
    (source / "ecapa" / "b.yaml").write_text("b.yaml")
    setup.Setup(ROCM, False, False, models_from=source).speaker_model()
    assert all((target / name).is_symlink() for name in digests)


@pytest.fixture
def voice(tmp_path, monkeypatch):
    """Une voix jetable. PyYAML n'est pas dans AnimeForge : voice.yaml n'est pas relu."""
    from functools import partial as bind
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setitem(sys.modules, "yaml", types.ModuleType("yaml"))
    monkeypatch.setattr(sys, "path", [str(SCRIPTS), *sys.path])
    import common.voices as library
    monkeypatch.setattr(library, "voices_root", bind(Path, tmp_path))
    found = library.Voice("essai")
    (found.path / "test").mkdir(parents=True)
    (found.path / "dataset").mkdir()
    found.save_registry({"a" * 64: {"file": "nouveau.mkv", "track": {"offset_s": 2.0}}})
    return library, found


def replicas(found, *lines):
    text = "fichier;scène;début;fin;texte\n" + "".join(f"{line}\n" for line in lines)
    (found.path / "test" / "repliques.csv").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("line", [
    "r.wav;nouveau.mkv;nan;12;", "r.wav;nouveau.mkv;10;inf;", "r.wav;nouveau.mkv;dix;12;",
    "r.wav;nouveau.mkv;10;;", "r.wav;nouveau.mkv;12;10;", "r.wav;nouveau.mkv;-1;10;", "r.wav;;10;12;",
    "r.wav;autre.mkv;10;12;"])
def test_an_unreadable_test_replica_stops_everything(voice, line):
    library, found = voice
    replicas(found, line)
    with pytest.raises(library.VoiceError, match="ligne 2"):
        found.test_ranges()


def test_a_renamed_scene_stays_protected(voice):
    library, found = voice
    replicas(found, "r.wav;nouveau.mkv;10;12;", "ailleurs.wav;;;;")
    assert found.test_ranges() == [("nouveau.mkv", 10.0, 12.0), ("nouveau.mkv", 8.0, 10.0)]
    segment = {"scene": "ancien.mkv", "scene_id": "a" * 64, "start_s": 11.0, "end_s": 15.0}
    assert found.in_test(segment)
    assert not found.in_test({**segment, "scene_id": "b" * 64})
    assert not found.in_test({**segment, "start_s": 20.0, "end_s": 25.0})


# --- ce que 09_train.py accepte d'entraîner

SEGMENT = {"file": "voices/essai/dataset/a.wav", "scene": "nouveau.mkv", "scene_id": "a" * 64, "validated": True,
           "start_s": 100.0, "end_s": 105.0}


def manifest(found, *rows):
    (found.path / "dataset" / "manifest.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def library(voice, tmp_path, monkeypatch):
    """La voix, avec sa réplique de test en 10-12 s, et un dossier hors de la bibliothèque."""
    module, found = voice
    monkeypatch.setattr(module.Voice, "open", classmethod(lambda cls, ident: cls(ident)))  # sans PyYAML
    (found.path / "voice.yaml").write_text("usage: private\n")
    replicas(found, "r.wav;nouveau.mkv;10;12;")
    (found.path / "test" / "r.wav").write_bytes(b"replique")
    outside = tmp_path.parent / f"{tmp_path.name}-05_dataset"
    outside.mkdir()
    yield module, found, outside


def put(folder, name, content):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def refused(module, folder, words, **options):
    with pytest.raises(module.VoiceError, match=words):
        module.refuse_test_data(folder, **options)


def test_an_accepted_segment_is_recognised_by_content_anywhere(library):
    module, found, outside = library
    digest = put(outside / "3", "renomme.WAV", b"bon")
    manifest(found, {**SEGMENT, "sha256": digest})
    module.refuse_test_data(outside)


@pytest.mark.parametrize("folder", ["ailleurs", "dataset"])
def test_a_segment_overlapping_a_replica_is_refused_wherever_it_is(library, folder):
    """Les deux défauts prouvés : hors de voices/, et renommé dans le dataset de la voix."""
    module, found, outside = library
    where = outside if folder == "ailleurs" else found.path / "dataset"
    digest = put(where, "renomme.wav", b"recouvre")
    manifest(found, {**SEGMENT, "start_s": 11.0, "end_s": 15.0, "sha256": digest})
    for options in ({}, {"from_scratch": True}):
        refused(module, where, "renomme.wav recouvre une réplique de test de essai", **options)


def test_a_copy_of_a_test_file_is_refused_even_from_scratch(library):
    module, found, outside = library
    put(outside, "autre_nom.wav", b"replique")
    for options in ({}, {"from_scratch": True}):
        refused(module, outside, "autre_nom.wav est une réplique de test", **options)


@pytest.mark.parametrize("row", [None, {"validated": None}, {"validated": False}, {"sha256": "0" * 64}])
def test_unknown_files_are_refused_except_from_scratch(library, row):
    module, found, outside = library
    digest = put(outside, "inconnu.wav", b"inconnu")
    manifest(found, *([] if row is None else [{**SEGMENT, "sha256": digest, **row}]))
    refused(module, outside, "inconnu.wav n'est pas un segment accepté")
    module.refuse_test_data(outside, from_scratch=True)


def test_an_old_manifest_without_digest_gives_the_command(library):
    module, found, outside = library
    put(outside, "a.wav", b"ancien")
    manifest(found, SEGMENT)
    refused(module, outside, "06_segment.py --voice essai")
    module.refuse_test_data(outside, from_scratch=True)
    manifest(found, {**SEGMENT, "start_s": 11.0})  # sans empreinte, le nom suffit encore à refuser
    refused(module, outside, "recouvre", from_scratch=True)


def test_a_replica_of_another_voice_of_the_same_scene_counts(library):
    module, found, outside = library
    other = module.Voice("seconde")
    (other.path / "dataset").mkdir(parents=True)
    (other.path / "voice.yaml").write_text("usage: private\n")
    other.save_registry({"a" * 64: {"file": "nouveau.mkv"}})
    digest = put(outside, "b.wav", b"meme passage")
    manifest(other, {**SEGMENT, "start_s": 11.0, "sha256": digest})
    refused(module, outside, "recouvre une réplique de test de seconde")


@pytest.mark.parametrize("scratch", [False, True])
def test_training_checks_the_dataset_before_anything(scratch, tmp_path, monkeypatch):
    """L'appel de 09_train.py : retiré, ou sans --from-scratch, cet essai tombe."""
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setitem(sys.modules, "soundfile", types.ModuleType("soundfile"))  # absent d'AnimeForge
    monkeypatch.setattr(sys, "path", [str(SCRIPTS), *sys.path])
    train = load("voix_train", "09_train.py")
    import common.voices as module
    asked = []

    def refuse(dataset, from_scratch=False, prepared=None):
        asked.append((dataset, from_scratch))
        raise module.VoiceError("refusé")

    monkeypatch.setattr(module, "refuse_test_data", refuse)
    monkeypatch.setattr(train, "VENVS", {"applio": Path(sys.prefix)})
    monkeypatch.setattr(train, "load_config", lambda: {"training": {"sample_rate": 40000},
                                                       "paths": {"dataset": "d", "logs": "l"}})
    monkeypatch.setattr(train, "step", lambda *a, **k: pytest.fail("rien ne doit être préparé"))
    monkeypatch.setattr(sys, "argv", ["09", "--model", "x", "--dataset", str(tmp_path)]
                        + (["--from-scratch"] if scratch else []))
    assert train.main() == 1 and asked == [(tmp_path.resolve(), scratch)]


def test_in_a_voice_folder_only_its_own_manifest_counts(library):
    """Deux voix de la même scène ont les mêmes octets : l'une, sans empreinte, ne passe pas grâce à l'autre."""
    module, found, outside = library
    digest = put(found.path / "dataset", "a.wav", b"commun")
    other = module.Voice("seconde")
    (other.path / "dataset").mkdir(parents=True)
    (other.path / "voice.yaml").write_text("usage: private\n")
    manifest(other, {**SEGMENT, "sha256": digest})
    for row, words in ((SEGMENT, "06_segment.py --voice essai"),
                       ({**SEGMENT, "validated": False, "sha256": digest}, "pas un segment accepté")):
        manifest(found, row)
        refused(module, found.path / "dataset", words)
        refused(module, found.path, words)
    put(outside, "copie.wav", b"commun")
    module.refuse_test_data(outside)  # hors de la bibliothèque : accepté par le manifeste qui le reconnaît


def test_every_version_of_a_scene_name_is_protected(library):
    """Fichier de scène remplacé sous le même nom, ou renommé : toutes ses empreintes restent protégées."""
    module, found, outside = library
    old = {**SEGMENT, "scene_id": "b" * 64, "start_s": 11.0, "end_s": 15.0}
    found.save_registry({"a" * 64: {"file": "nouveau.mkv"}, "b" * 64: {"file": "nouveau.mkv", "track": {"offset_s": 2.0}},
                         "c" * 64: {"file": "nouveau.mkv"}})
    for digest in ("a" * 64, "b" * 64, "c" * 64):
        assert found.in_test({"scene": "autre", "scene_id": digest, "start_s": 11.0, "end_s": 15.0})
    assert found.in_test({**old, "start_s": 8.5, "end_s": 9.0})  # décalage d'une des versions
    found.save_registry({})
    renamed = {**old, "scene": "nouveau2.mkv", "scene_names": ["nouveau.mkv", "nouveau2.mkv"]}
    manifest(found, renamed)
    assert found.in_test(renamed) and module.versions(found, {}) == {
        "nouveau.mkv": {"b" * 64}, "nouveau2.mkv": {"b" * 64}}


@pytest.fixture
def training(library, tmp_path, monkeypatch):
    """09_train.py avec de fausses étapes d'Applio, le vrai contrôle des répliques et un vrai dossier de modèle."""
    module, found, outside = library
    for name in ("soundfile",):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    check = types.SimpleNamespace(check=lambda *a: {"alert": False}, message=lambda found: "")
    import common
    monkeypatch.setitem(sys.modules, "common.dataset_check", check)
    monkeypatch.setattr(common, "dataset_check", check, raising=False)
    train = load("voix_train_resume", "09_train.py")
    models, ran = tmp_path / "modeles", []
    monkeypatch.setattr(train, "TRAINED_MODELS", models)
    monkeypatch.setattr(train, "ROOT", tmp_path)
    monkeypatch.setattr(train, "VENVS", {"applio": Path(sys.prefix)})
    monkeypatch.setattr(train, "pretrained_paths", lambda rate: ["g", "d"])
    monkeypatch.setattr(train, "vram_cap", lambda margin: {})
    monkeypatch.setattr(train, "load_config", lambda: {
        "training": {**{k: 1 for k in ("cut_preprocess", "process_effects", "chunk_length_s", "chunk_overlap_s",
                                       "normalization", "f0_method", "embedder", "include_mutes", "max_speech_loss",
                                       "save_every_epoch", "total_epochs", "save_only_latest", "save_every_weights",
                                       "cache_dataset_in_gpu", "vocoder", "gradient_checkpointing",
                                       "vram_margin_mib", "batch_size", "batch_size_fallback")},
                     "sample_rate": 40000},
        "segments": {"vad_threshold": 1, "min_silence_ms": 1}, "paths": {"dataset": "d", "logs": "l"}})

    def step(name, cmd, log, extra_env=None):
        ran.append(name)
        (models / "x").mkdir(parents=True, exist_ok=True)
        (models / "x" / "filelist.txt").touch()
        return types.SimpleNamespace(code=0, vram=None, out_of_memory=False)

    monkeypatch.setattr(train, "step", step)
    dataset = found.path / "dataset"
    digest = put(dataset, "a.wav", b"segment")
    manifest(found, {**SEGMENT, "sha256": digest})

    def run(*options):
        ran.clear()
        monkeypatch.setattr(sys, "argv", ["09", "--model", "x", "--dataset", str(dataset), *options])
        return train.main()

    return types.SimpleNamespace(run=run, ran=ran, exp=models / "x", found=found, dataset=dataset, digest=digest)


@pytest.mark.parametrize("mode", [[], ["--from-scratch"]])
def test_a_normal_resume_still_works(training, mode):
    assert training.run(*mode) == 0 and "Prétraitement" in training.ran
    note = json.loads((training.exp / "preparation.json").read_text())
    assert note["from_scratch"] is bool(mode) and note["files"] == [["a.wav", training.digest]]
    put(training.dataset, "b.wav", b"autre segment")  # ajouté depuis : hors de la préparation
    manifest(training.found, {**SEGMENT, "sha256": training.digest},
             {**SEGMENT, "start_s": 200.0, "end_s": 205.0, "sha256": hashlib.sha256(b"autre segment").hexdigest()})
    assert training.run("--resume", *mode) == 0
    assert [name for name in training.ran if not name.startswith("Entraînement")] == ["Index"]


def refused_resume(training, capsys, words, *options):
    before = sorted(training.exp.rglob("*"))
    assert training.run("--resume", *options) == 1 and training.ran == []
    said = capsys.readouterr().out
    assert words in said and "à refaire" in said and sorted(training.exp.rglob("*")) == before


@pytest.mark.parametrize("content", [None, "{coupé", '{"from_scratch": false}'])
def test_resume_without_its_note_is_refused(training, capsys, content):
    assert training.run() == 0
    note = training.exp / "preparation.json"
    note.unlink() if content is None else note.write_text(content)
    refused_resume(training, capsys, "manque ou est illisible")


@pytest.mark.parametrize("prepared, resumed, words", [
    (["--from-scratch"], [], "faite avec --from-scratch"), ([], ["--from-scratch"], "faite sans --from-scratch")])
def test_resume_in_another_mode_is_refused(training, capsys, prepared, resumed, words):
    assert training.run(*prepared) == 0
    refused_resume(training, capsys, words, *resumed)


@pytest.mark.parametrize("change", ["heures", "fichier", "rejet"])
def test_resume_after_a_replica_became_reserved_is_refused(training, capsys, change):
    """La réplique est réservée après la préparation ; 06 l'a même déjà sortie du dataset."""
    assert training.run() == 0
    (training.dataset / "a.wav").unlink()
    if change == "heures":
        replicas(training.found, "r.wav;nouveau.mkv;101;102;")
        words = "a.wav recouvre une réplique de test"
    elif change == "fichier":
        (training.found.path / "test" / "r.wav").write_bytes(b"segment")
        words = "a.wav est une réplique de test"
    else:
        manifest(training.found, {**SEGMENT, "validated": False, "sha256": training.digest})
        words = "a.wav n'est pas un segment accepté"
    refused_resume(training, capsys, words)
