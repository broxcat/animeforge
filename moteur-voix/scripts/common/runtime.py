"""Chemins, exécution surveillée et mesure de VRAM (bibliothèque standard)."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPLIO = ROOT / "external" / "Applio"
VENVS = {"prep": ROOT / ".venv-prep", "applio": APPLIO / ".venv"}
SEPARATION_MODELS = ROOT / "models" / "separation"
# Dossier des entraînements d'Applio (APPLIO_LOGS_DIR). Il est distinct de
# external/Applio/logs, qui contient une référence de 35 s qu'Applio synthétise
# à chaque sauvegarde : trop lourd pour 6 Go. Sans elle, il valide sur une
# tranche du dataset.
TRAINED_MODELS = ROOT / "models" / "applio"

# Messages par lesquels Applio, audio-separator ou ONNX Runtime signalent un
# repli sur CPU sans renvoyer d'erreur.
CPU_FALLBACK = re.compile(
    r"fall(?:ing|s)? ?back to cpu|continuing on cpu|retrying conversion on cpu"
    r"|training with cpu|running in cpu mode|acceleration will not be enabled"
    r"|failed to create cudaexecutionprovider|error loading .*onnxruntime_providers", re.I)
OUT_OF_MEMORY = re.compile(r"out of memory|OutOfMemoryError|CUDNN_STATUS_ALLOC_FAILED", re.I)


def python_of(env: str) -> Path:
    sub = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return VENVS[env] / sub


def load_config() -> dict:
    import yaml  # présent dans les deux environnements, pas dans le Python système
    return yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))


def child_env() -> dict:
    """Environnement des sous-processus : réglages d'Applio gardés dans le projet,
    pas de télémétrie, pas de téléchargement implicite depuis Hugging Face."""
    env = dict(os.environ)
    env.update({
        "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1",
        "APPLIO_CONFIG_FILE": str(APPLIO / "assets" / "config.json"),
        "APPLIO_LOGS_DIR": str(TRAINED_MODELS),
        "GRADIO_ANALYTICS_ENABLED": "False", "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
    })
    return env


DRM = Path("/sys/class/drm")


def amd_card(drm: Path | None = None) -> Path | None:
    """La carte AMD qui a le plus de mémoire (amdgpu, Linux)."""
    cards = []
    for total in (drm or DRM).glob("card*/device/mem_info_vram_total"):
        try:
            cards.append((int(total.read_text()), total.parent))
        except (OSError, ValueError):
            continue
    return max(cards)[1] if cards else None


def amd_vram(card: Path) -> dict | None:
    try:
        used, total = (int((card / f"mem_info_vram_{k}").read_text()) // 2 ** 20
                       for k in ("used", "total"))
    except (OSError, ValueError):
        return None
    return {"used": used, "free": total - used, "total": total}


def vram() -> dict | None:
    """Mémoire de la carte, tous programmes confondus, en Mio."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        card = amd_card()
        return amd_vram(card) if card else None
    p = subprocess.run([smi, "--query-gpu=memory.used,memory.free,memory.total",
                        "--format=csv,noheader,nounits"], capture_output=True, text=True)
    try:
        used, free, total = (int(x) for x in p.stdout.splitlines()[0].split(","))
    except (IndexError, ValueError):
        return None
    return {"used": used, "free": free, "total": total}


class VramMonitor:
    """Relève le pic d'occupation de la carte pendant un bloc `with`."""

    def __enter__(self):
        self.before = vram()
        self.peak = self.before["used"] if self.before else None
        self._proc = self._thread = None
        if self.before and not shutil.which("nvidia-smi"):
            self._done = threading.Event()
            self._thread = threading.Thread(target=self._poll, args=(amd_card(),), daemon=True)
            self._thread.start()
        elif self.before:
            self._proc = subprocess.Popen(
                [shutil.which("nvidia-smi"), "--query-gpu=memory.used",
                 "--format=csv,noheader,nounits", "-lms", "200"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            self._thread = threading.Thread(target=self._read, daemon=True)
            self._thread.start()
        return self

    def _read(self):
        for line in self._proc.stdout:
            if line.strip().isdigit():
                self.peak = max(self.peak, int(line))

    def _poll(self, card):
        while not self._done.wait(0.2):
            if now := amd_vram(card):
                self.peak = max(self.peak, now["used"])

    def __exit__(self, *_):
        if self._thread and not self._proc:
            self._done.set()
            self._thread.join(timeout=2)
        if self._proc:
            self._proc.terminate()
            self._proc.wait()
            self._thread.join(timeout=2)

    def summary(self) -> dict | None:
        if not self.before:
            return None
        total = self.before["total"]
        return {"free_before_mib": self.before["free"], "card_peak_mib": self.peak,
                "added_peak_mib": self.peak - self.before["used"], "total_mib": total,
                # Au-delà, Windows peut déborder en mémoire vive au lieu d'échouer :
                # le calcul continue, mais devient très lent.
                "saturated": self.peak >= 0.97 * total}


@dataclass
class Result:
    code: int
    output: str
    vram: dict | None

    @property
    def cpu_fallbacks(self) -> list[str]:
        return [line.strip() for line in self.output.splitlines() if CPU_FALLBACK.search(line)]

    @property
    def out_of_memory(self) -> bool:
        return self.code != 0 and bool(OUT_OF_MEMORY.search(self.output))


def vram_cap(margin_mib: int) -> dict:
    """Limite PyTorch à la VRAM libre. Sans cela, le pilote Windows déborde en
    mémoire vive au lieu d'échouer : très lent, et le repli de batch ne joue pas."""
    v = vram()
    if not v:
        return {}
    allowed = max(256, v["free"] - margin_mib)
    return {"PYTORCH_ALLOC_CONF": f"per_process_memory_fraction:{allowed / v['total']:.3f}"}


def kill_tree(process, mark: str | None = None):
    """Arrête un processus lancé ici et ses enfants (Applio en crée plusieurs)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        return
    # Chaque processus est figé avant de chercher ses enfants : aucun ne peut naître
    # entre la recherche et l'arrêt. Le groupe n'est pas changé : Ctrl-C reste transmis.
    # La marque, héritée par l'environnement, retrouve les enfants dont le parent est mort.
    found, waiting = set(), [process.pid] if process.poll() is None else []
    while waiting := [p for p in [*waiting, *marked(mark)] if p not in found]:
        pid = waiting.pop(0)
        found.add(pid)
        try:
            os.kill(pid, signal.SIGSTOP)
        except ProcessLookupError:
            continue
        waiting += children(pid)
    for pid in found:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def marked(mark: str | None) -> list[int]:
    """Nos processus qui portent la marque d'un lancement."""
    if not mark:
        return []
    wanted, found = f"{mark}=1".encode(), []
    for environ in Path("/proc").glob("[0-9]*/environ"):
        try:
            if wanted in environ.read_bytes().split(b"\0"):
                found.append(int(environ.parent.name))
        except OSError:  # processus d'un autre compte, ou déjà terminé
            continue
    return found


def countdown(seconds: float, done: threading.Event, expire):
    """Appelle expire() après `seconds` de marche. Le temps où nos processus sont figés
    (pause thermique par SIGSTOP) ne compte pas : un saut d'horloge vaut 2 s au plus."""
    last = time.monotonic()
    while seconds > 0:
        if done.wait(min(1.0, seconds)):
            return
        now = time.monotonic()
        seconds, last = seconds - min(now - last, 2.0), now
    expire()


def children(pid: int) -> list[int]:
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:  # "pid (nom) état ppid ..." ; le nom peut contenir des espaces
            if int(stat.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                found.append(int(stat.parent.name))
        except (OSError, IndexError, ValueError):
            continue
    return found


def rocm_env() -> dict:
    """Sous ROCm, les caches de compilation restent dans le projet (celui de comgr est
    sinon partagé avec ComfyUI). Sans effet avec une carte NVIDIA."""
    if not os.path.exists("/dev/kfd") or shutil.which("nvidia-smi"):
        return {}
    caches = ROOT / "external" / "caches"
    return {name: os.environ.get(name, str(caches / sub)) for name, sub in (
        ("XDG_CACHE_HOME", "xdg"), ("MIOPEN_USER_DB_PATH", "miopen"),
        ("MIOPEN_CUSTOM_CACHE_DIR", "miopen"), ("NUMBA_CACHE_DIR", "numba"),
        ("MPLCONFIGDIR", "matplotlib"))}


def run_logged(cmd, log: Path, cwd: Path = ROOT, echo: bool = True,
               extra_env: dict | None = None, timeout: float | None = None) -> Result:
    """Exécute une commande, journalise sa sortie et mesure le pic de VRAM."""
    log.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    mark = f"VOICE_TREE_{uuid.uuid4().hex}"  # un nom par lancement : les marques s'ajoutent
    with VramMonitor() as mon, log.open("w", encoding="utf-8") as f:
        p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env={**child_env(), **rocm_env(), **(extra_env or {}), mark: "1"},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        expired = threading.Event()

        def stop():
            expired.set()
            kill_tree(p, mark)

        done, timer = threading.Event(), None
        if timeout and os.name == "nt":
            timer = threading.Timer(timeout, stop)
            timer.start()
        elif timeout:
            threading.Thread(target=countdown, args=(timeout, done, stop), daemon=True).start()
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            lines.append(line)
            f.write(line)
            f.flush()  # journal lisible pendant l'exécution
            if echo:
                sys.stdout.write("    " + line.split("\r")[-1])
        code = p.wait()
        done.set()
        if timer:
            timer.cancel()
        if expired.is_set():
            lines.append(f"\nARRÊT : délai de {timeout:.0f} s dépassé\n")
            code = code or 1
    return Result(code, "".join(lines), mon.summary())


def mib(value) -> str:
    return "?" if value is None else f"{value} Mio"
