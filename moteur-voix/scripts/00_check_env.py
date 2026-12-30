#!/usr/bin/env python3
"""Diagnostic de l'environnement (bibliothèque standard uniquement).

Lecture seule : n'installe rien et n'écrit que le rapport JSON.
Usage : python scripts/00_check_env.py [--output reports/env_report.json]
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
GIB = 1024 ** 3

# Exécuté dans chaque interpréteur trouvé : un torch cassé ne peut donc pas
# faire tomber ce script.
TORCH_PROBE = r"""
import importlib.util, json
r = {"installed": importlib.util.find_spec("torch") is not None}
if r["installed"]:
    try:
        import time, torch
        r["version"] = torch.__version__
        r["cuda_build"] = torch.version.cuda
        r["cuda_available"] = torch.cuda.is_available()
        mps = getattr(torch.backends, "mps", None)
        r["mps_available"] = bool(mps and mps.is_available())
        dev = "cuda" if r["cuda_available"] else "mps" if r["mps_available"] else None
        if dev:
            if dev == "cuda":
                r["device_name"] = torch.cuda.get_device_name(0)
            a = torch.randn(1024, 1024)
            t = time.perf_counter()
            g = (a.to(dev) @ a.to(dev)).cpu()
            r["compute_ms"] = round((time.perf_counter() - t) * 1000, 1)
            r["compute_ok"] = bool(torch.allclose(g, a @ a, atol=1e-1, rtol=1e-2))
    except Exception as e:
        r["error"] = "%s: %s" % (type(e).__name__, e)
print("@@" + json.dumps(r))
"""


def run(cmd, timeout=20):
    """Lance une commande ; renvoie (code, stdout, stderr), code None si impossible."""
    try:
        p = subprocess.run([str(c) for c in cmd], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return (p.returncode, p.stdout.decode("utf-8", "replace").strip(),
                p.stderr.decode("utf-8", "replace").strip())
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return None, "", str(e)


def safe(func, default=None):
    """Isole chaque sonde : une erreur est consignée, jamais propagée."""
    try:
        return func()
    except Exception as e:  # noqa: BLE001 - un diagnostic ne doit pas planter
        ERRORS.append(f"{func.__name__}: {type(e).__name__}: {e}")
        return default


ERRORS: list[str] = []


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# --- Système ---------------------------------------------------------------

def os_info():
    info = {"system": platform.system(), "release": platform.release(),
            "version": platform.version(), "arch": platform.machine()}
    if IS_WINDOWS:
        build = sys.getwindowsversion().build
        info["name"] = f"Windows {'11' if build >= 22000 else '10 ou antérieur'} (build {build})"
    elif IS_MAC:
        info["name"] = f"macOS {platform.mac_ver()[0]}"
    else:
        m = re.search(r'^PRETTY_NAME="?([^"\n]+)', read_text("/etc/os-release"), re.M)
        info["name"] = m.group(1) if m else platform.platform()
    return info


def wsl_info():
    """Dans WSL : via le noyau. Sous Windows : via le registre, sans lancer
    wsl.exe, qui peut proposer une installation quand WSL est absent."""
    if IS_LINUX:
        kernel = read_text("/proc/version").lower()
        inside = "microsoft" in kernel
        wsl2 = inside and ("wsl2" in kernel or os.path.isdir("/run/WSL"))
        return {"inside_wsl": inside, "wsl2": wsl2, "distributions": []}
    result = {"inside_wsl": False, "wsl2": False, "distributions": []}
    if not IS_WINDOWS:
        return result
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Lxss")
    except OSError:
        return result
    with key:
        for i in range(winreg.QueryInfoKey(key)[0]):
            try:
                with winreg.OpenKey(key, winreg.EnumKey(key, i)) as sub:
                    result["distributions"].append({
                        "name": winreg.QueryValueEx(sub, "DistributionName")[0],
                        "wsl_version": winreg.QueryValueEx(sub, "Version")[0]})
            except OSError:
                continue
    result["wsl2"] = any(d["wsl_version"] == 2 for d in result["distributions"])
    return result


def cpu_info():
    name = ""
    if IS_WINDOWS:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            name = winreg.QueryValueEx(k, "ProcessorNameString")[0]
    elif IS_MAC:
        name = run(["sysctl", "-n", "machdep.cpu.brand_string"])[1]
    else:
        m = re.search(r"^model name\s*:\s*(.+)$", read_text("/proc/cpuinfo"), re.M)
        name = m.group(1) if m else ""
    return {"name": name.strip() or platform.processor() or "inconnu",
            "logical_cores": os.cpu_count()}


def ram_info():
    total = free = None
    if IS_WINDOWS:
        class MemStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in
                ("total", "avail", "total_page", "avail_page", "total_virt", "avail_virt", "ext")]
        st = MemStatus()
        st.length = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            total, free = st.total, st.avail
    elif IS_MAC:
        out = run(["sysctl", "-n", "hw.memsize"])[1]
        total = int(out) if out.isdigit() else None
    else:
        mem = dict(re.findall(r"^(\w+):\s+(\d+) kB", read_text("/proc/meminfo"), re.M))
        total = int(mem["MemTotal"]) * 1024 if "MemTotal" in mem else None
        free = int(mem["MemAvailable"]) * 1024 if "MemAvailable" in mem else None
    return {"total_gib": to_gib(total), "available_gib": to_gib(free)}


def to_gib(n):
    return None if n is None else round(n / GIB, 1)


def disk_info():
    u = shutil.disk_usage(ROOT)
    return {"volume": ROOT.anchor, "total_gib": to_gib(u.total), "free_gib": to_gib(u.free)}


# --- GPU -------------------------------------------------------------------

def find_nvidia_smi():
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for p in (r"C:\Windows\System32\nvidia-smi.exe",
              r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
              "/usr/lib/wsl/lib/nvidia-smi"):
        if os.path.isfile(p):
            return p
    return None


def nvidia_gpus():
    smi = find_nvidia_smi()
    if not smi:
        return []
    code, out, _ = run([smi, "--query-gpu=name,memory.total,memory.free,driver_version",
                        "--format=csv,noheader,nounits"])
    if code != 0:
        return []
    m = re.search(r"CUDA[A-Za-z ]*Version\s*:\s*([\d.]+)", run([smi])[1])
    gpus = []
    for line in out.splitlines():
        f = [x.strip() for x in line.split(",")]
        if len(f) == 4:
            gpus.append({"vendor": "NVIDIA", "name": f[0],
                         "vram_total_mib": int(f[1]) if f[1].isdigit() else None,
                         "vram_free_mib": int(f[2]) if f[2].isdigit() else None,
                         "driver": f[3], "cuda_max": m.group(1) if m else None})
    return gpus


def vendor_of(name):
    low = name.lower()
    for vendor, words in (("NVIDIA", ("nvidia", "geforce", "quadro")),
                          ("AMD", ("amd", "radeon", "advanced micro")),
                          ("Intel", ("intel",)), ("Apple", ("apple",))):
        if any(w in low for w in words):
            return vendor
    return "Autre"


def other_gpus():
    """Adaptateurs vus par l'OS (AMD, Intel, Apple, ou NVIDIA sans nvidia-smi)."""
    gpus = []
    if IS_WINDOWS:
        import winreg
        base = (r"SYSTEM\CurrentControlSet\Control\Class"
                r"\{4d36e968-e325-11ce-bfc1-08002be10318}")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                sub = winreg.EnumKey(key, i)
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(key, sub) as k:
                        def val(n):
                            try:
                                return winreg.QueryValueEx(k, n)[0]
                            except OSError:
                                return None
                        name, mem = val("DriverDesc"), val("HardwareInformation.qwMemorySize")
                        if name:
                            gpus.append({"vendor": vendor_of(name), "name": name,
                                         "vram_total_mib": mem // 1024 ** 2
                                         if isinstance(mem, int) else None,
                                         "vram_free_mib": None, "driver": val("DriverVersion"),
                                         "cuda_max": None})
                except OSError:
                    continue
    elif IS_MAC:
        if platform.machine() == "arm64":
            chip = run(["sysctl", "-n", "machdep.cpu.brand_string"])[1] or "Apple Silicon"
            gpus.append({"vendor": "Apple", "name": f"{chip} (mémoire unifiée, MPS)",
                         "vram_total_mib": None, "vram_free_mib": None,
                         "driver": None, "cuda_max": None})
    elif shutil.which("lspci"):
        for line in run(["lspci"])[1].splitlines():
            m = re.search(r"(?:VGA|3D|Display)[^:]*:\s*(.+)$", line)
            if m:
                gpus.append({"vendor": vendor_of(m.group(1)), "name": m.group(1),
                             "vram_total_mib": None, "vram_free_mib": None,
                             "driver": None, "cuda_max": None})
    return gpus


def gpu_info():
    nv = safe(nvidia_gpus, [])
    others = safe(other_gpus, [])
    return nv + [g for g in others if not (nv and g["vendor"] == "NVIDIA")]


# --- Outils et Python --------------------------------------------------------

def tool_info(name, args):
    path = shutil.which(name)
    if not path:
        return {"present": False, "version": None, "path": None}
    code, out, err = run([path, *args])
    first = ((out or err).splitlines() or [""])[0]
    m = re.search(r"\d+(?:\.\d+)+", first)
    return {"present": code == 0, "version": m.group(0) if m else first or None, "path": path}


def python_candidates():
    paths = [sys.executable]
    names = ["python", "python3"] + [f"python3.{v}" for v in range(9, 16)]
    paths += [shutil.which(n) for n in names]
    if shutil.which("py"):
        paths += re.findall(r"([A-Za-z]:\\.*?python\.exe)\s*$", run(["py", "-0p"])[1], re.M)
    if shutil.which("uv"):
        out = run(["uv", "python", "list", "--only-installed", "--output-format", "json"])[1]
        try:
            paths += [e.get("path") for e in json.loads(out)]
        except (ValueError, AttributeError, TypeError):
            pass
    # Environnements virtuels du projet (jusqu'à trois niveaux).
    for pattern in ("*/pyvenv.cfg", "*/*/pyvenv.cfg", "*/*/*/pyvenv.cfg"):
        for cfg in ROOT.glob(pattern):
            exe = "Scripts/python.exe" if IS_WINDOWS else "bin/python"
            paths.append(str(cfg.parent / exe))
    return [p for p in paths if p]


def python_info():
    found, seen = [], set()
    probe = "import sys,platform;print(platform.python_version()+'|'+sys.prefix)"
    for path in python_candidates():
        code, out, _ = run([path, "-c", probe])
        if code != 0 or "|" not in out:  # par ex. alias du Microsoft Store
            continue
        version, prefix = out.splitlines()[-1].split("|", 1)
        key = os.path.normcase(os.path.realpath(prefix))
        if key in seen:
            continue
        seen.add(key)
        found.append({"version": version, "path": path, "torch": torch_info(path)})
    return found


def torch_info(python):
    _, out, err = run([python, "-c", TORCH_PROBE], timeout=180)
    for line in out.splitlines():
        if line.startswith("@@"):
            return json.loads(line[2:])
    return {"installed": None, "error": (err.splitlines() or ["sonde sans réponse"])[-1]}


# --- Rapport -----------------------------------------------------------------

def anonymize(obj):
    """Remplace le dossier personnel par ~ : le rapport ne contient pas l'identifiant."""
    if isinstance(obj, dict):
        return {k: anonymize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [anonymize(v) for v in obj]
    if isinstance(obj, str):
        return re.sub(re.escape(str(Path.home())), "~", obj, flags=re.I if IS_WINDOWS else 0)
    return obj


def rows_for(r):
    """Lignes (élément, état, détail) du tableau console."""
    def fmt(value, unit="Gio"):
        return "?" if value is None else f"{value} {unit}"

    o, w, c, m, d = (r[k] or {} for k in ("os", "wsl", "cpu", "ram", "disk"))
    if w.get("inside_wsl"):
        wsl = "exécution dans WSL2" if w["wsl2"] else "exécution dans WSL1"
    else:
        wsl = ", ".join(f"{x['name']} (v{x['wsl_version']})"
                        for x in w.get("distributions", [])) or "aucune distribution"
    rows = [
        ("Système", "OK", f"{o.get('name', '?')}, {o.get('arch', '?')}"),
        ("WSL", "INFO", wsl),
        ("CPU", "OK", f"{c.get('name', '?')} ({c.get('logical_cores', '?')} threads)"),
        ("RAM", "OK", f"{fmt(m.get('total_gib'))}, dont {fmt(m.get('available_gib'))} disponibles"),
        ("Disque " + str(d.get("volume", "")), "OK",
         f"{fmt(d.get('free_gib'))} libres sur {fmt(d.get('total_gib'))}"),
    ]
    for g in r["gpus"]:
        detail = g["name"]
        if g["vram_total_mib"]:
            detail += f", VRAM {g['vram_total_mib']} Mio"
        if g["vram_free_mib"] is not None:
            detail += f" ({g['vram_free_mib']} libres)"
        if g["driver"]:
            detail += f", pilote {g['driver']}"
        if g["cuda_max"]:
            detail += f", CUDA max {g['cuda_max']}"
        rows.append((f"GPU {g['vendor']}", "OK" if g["vendor"] != "Intel" else "INFO", detail))
    if not r["gpus"]:
        rows.append(("GPU", "ABSENT", "aucun adaptateur détecté"))
    for name, t in r["tools"].items():
        state = "OK" if t["present"] else "ERREUR" if t["path"] else "ABSENT"
        rows.append((name, state, t["version"] or "-"))
    for p in r["pythons"]:
        rows.append((f"Python {p['version']}", "OK", p["path"]))
        t = p["torch"]
        if t.get("error"):
            rows.append(("  PyTorch", "ERREUR", t["error"]))
        elif t["installed"]:
            test = {True: "calcul GPU correct", False: "calcul GPU FAUX"}.get(
                t.get("compute_ok"), "aucun GPU utilisable")
            state = "OK" if t.get("compute_ok") else "ATTENTION"
            rows.append(("  PyTorch", state,
                         f"{t['version']}, CUDA {t['cuda_build'] or 'non compilé'}, {test}"))
    if not any(p["version"].startswith("3.12.") for p in r["pythons"]):
        rows.append(("Python 3.12", "ABSENT", "-"))
    if not any(p["torch"].get("installed") for p in r["pythons"]):
        rows.append(("PyTorch", "ABSENT", "dans aucun des interpréteurs trouvés"))
    return rows


def print_table(header, rows):
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    line = "-+-".join("-" * w for w in widths)
    print(" | ".join(str(h).ljust(w) for h, w in zip(header, widths)))
    print(line)
    for row in rows:
        print(" | ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip())


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Diagnostic de l'environnement")
    ap.add_argument("--output", type=Path, default=ROOT / "reports" / "env_report.json")
    args = ap.parse_args()

    report = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "os": safe(os_info), "wsl": safe(wsl_info), "cpu": safe(cpu_info),
        "ram": safe(ram_info), "disk": safe(disk_info), "gpus": safe(gpu_info, []),
        "tools": {n: tool_info(n, a) for n, a in {
            "uv": ["--version"], "conda": ["--version"], "git": ["--version"],
            "git-lfs": ["--version"], "ffmpeg": ["-version"], "ffprobe": ["-version"]}.items()},
        "pythons": safe(python_info, []),
    }
    report["probe_errors"] = ERRORS
    report = anonymize(report)

    print_table(("Élément", "État", "Détail"), rows_for(report))
    for e in ERRORS:
        print(f"Sonde en échec : {e}")
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        print(f"\nRapport écrit : {args.output}")
    except OSError as e:
        print(f"\nImpossible d'écrire le rapport : {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
