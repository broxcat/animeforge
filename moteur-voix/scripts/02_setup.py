#!/usr/bin/env python3
"""Installe les deux environnements, Applio et les modèles nécessaires aux tests.

Relançable : chaque étape vérifie l'état présent et ne refait que ce qui manque.
Rien n'est installé au niveau du système (ni Python, ni pilote, ni CUDA).

Usage :
  python scripts/02_setup.py --dry-run     affiche les actions sans rien modifier
  python scripts/02_setup.py               installe ou complète
  python scripts/02_setup.py --relock      recalcule les versions verrouillées

Options :
  --essai              installe un backend décrit mais pas encore testé (rocm_linux)
  --torch-from VENV    reprend PyTorch d'un environnement existant, par liens physiques,
                       sans le retélécharger (option répétable)
  --telecharger-torch  ROCm sans --torch-from : accepte de télécharger PyTorch (plus de 1 Go)
  --models-from DOSSIER  lie les modèles déjà présents (DOSSIER/applio, DOSSIER/separation,
                       DOSSIER/ecapa)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import email.parser
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.backend import BACKENDS, Backend, detect
from common.runtime import APPLIO, ROOT, SEPARATION_MODELS, VENVS, child_env, python_of

PYTHON = "3.12"
TORCH_BY_ENV = {"prep": ("torch", "torchaudio", "torchvision"), "applio": ("torch", "torchaudio")}
PREP_PACKAGES = ("audio-separator==0.49.2", "silero-vad==6.3", "speechbrain==1.1.2",
                 "soundfile", "pyyaml")
# Paquets lourds que --torch-from peut reprendre d'un autre environnement.
SEEDABLE = ("torch", "torchvision", "torchaudio", "triton", "triton-rocm")

APPLIO_URL = "https://github.com/IAHispano/Applio.git"
APPLIO_TAG = "3.7.2"
APPLIO_COMMIT = "445b0f628ad2481415871325b7012d01cc9b52bc"

# Dépôt officiel d'Applio sur Hugging Face, figé sur une révision.
HF_REVISION = "fa013c74c160d5d9964da9b128b0485f3312a105"
HF_BASE = f"https://huggingface.co/IAHispano/Applio/resolve/{HF_REVISION}/Resources"
APPLIO_MODELS = (
    # (source, destination dans rvc/models, algorithme, empreinte publiée)
    ("predictors/rmvpe.pt", "predictors/rmvpe.pt", "sha256",
     "6d62215f4306e3ca278246188607209f09af3dc77ed4232efdd069798c4ec193"),
    ("embedders/contentvec/pytorch_model.bin", "embedders/contentvec/pytorch_model.bin", "sha256",
     "d8dd400e054ddf4e6be75dab5a2549db748cc99e756a097c496c099f65a4854e"),
    ("embedders/contentvec/config.json", "embedders/contentvec/config.json", "git-sha1",
     "5186a71b15933aca2d9942db95e1aff02642d1f0"),
)
SEPARATION_MODEL = "model_bs_roformer_ep_317_sdr_12.9755"
SEPARATION_SHA256 = {  # empreintes publiées dans audio-separator (model-checksums.json)
    ".ckpt": "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa",
    ".yaml": "2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f",
}
# Empreinte vocale ECAPA (étape 06), révision 0f99f2d0 de speechbrain/spkrec-ecapa-voxceleb.
ECAPA = "speaker/spkrec-ecapa-voxceleb"  # sous models/
ECAPA_SHA256 = {
    "config.json": "15ff7afad09adec0936c31493a7397c13f855914f4579a8393fe82649778a664",
    "hyperparams.yaml": "6f78854fa04ba59e761437b76a2575d3aba5e5016de3e9b69f0c9a5077fb1a41",
    "label_encoder.txt": "e13c3a167bb4112685670ee896d20e2b565af16b3a4ceeaa8689fa4d22adb8b9",
    "mean_var_norm_emb.ckpt": "cd70225b05b37be64fc5a95e24395d804231d43f74b2e1e5a513db7b69b34c33",
    "classifier.ckpt": "fd9e3634fe68bd0a427c95e354c0c677374f62b3f434e45b78599950d860d535",
    "embedding_model.ckpt": "0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2",
}
# La roue torch ROCm, que uv télécharge même pour un simple calcul de versions.
TORCH_SIZE = "plus de 1 Go (1 059 Mo reçus le 30/12/2026 pour la seule roue torch)"
MIN_FREE_GIB = 25


class SetupError(RuntimeError):
    pass


def info(state, text):
    print(f"[{state:^9}] {text}", flush=True)


class Setup:
    def __init__(self, backend: Backend, dry: bool, relock: bool,
                 torch_from=(), models_from: Path | None = None, download_torch: bool = False):
        self.backend, self.dry, self.relock = backend, dry, relock
        self.download_torch = download_torch
        self.torch_from = [Path(p).expanduser().resolve() for p in torch_from]
        self.models_from = Path(models_from).expanduser().resolve() if models_from else None
        self.locks = ROOT / "config" / "locks" / backend.name
        self.index = ["--extra-index-url", backend.torch_index,
                      # Même stratégie que l'installateur d'Applio : versions épinglées
                      # et empreintes vérifiées empêchent toute substitution.
                      "--index-strategy", "unsafe-best-match"]

    # --- outils ---------------------------------------------------------------

    def run(self, cmd, text, cwd=ROOT):
        cmd = [str(c) for c in cmd]
        info("à faire" if self.dry else "action", text)
        if self.dry:
            print("            " + subprocess.list2cmdline(cmd))
            return
        env = child_env()
        env.pop("HF_HUB_OFFLINE")
        env["UV_PYTHON_DOWNLOADS"] = "never"  # n'installe jamais un Python
        code = subprocess.run(cmd, cwd=cwd, env=env).returncode
        if code != 0:
            raise SetupError(f"échec (code {code}) : {text}")

    @staticmethod
    def capture(cmd, cwd=ROOT):
        p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=child_env(),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.returncode, p.stdout.strip(), p.stderr.strip()

    # --- PyTorch ROCm : jamais téléchargé sans accord -------------------------

    def refuse_download(self):
        """Sous ROCm, rien qui puisse télécharger PyTorch sans --torch-from ou --telecharger-torch."""
        if not self.backend.hip_version or self.torch_from or self.download_torch:
            return
        reasons = []
        for env in VENVS:
            if self.relock or not (self.locks / f"{env}.txt").exists():
                reasons.append(f"calculer les versions de {env}")
            stem = f"torch-{self.backend.torch['torch']}{self.backend.torch_tag}.dist-info"
            if not (site_packages(VENVS[env]) / stem / "RECORD").exists():
                reasons.append(f"installer PyTorch dans {env}")
        if not reasons:
            return
        message = (f"{', '.join(reasons)} téléchargerait PyTorch ROCm, {TORCH_SIZE}. Reprenez celui d'un "
                   "environnement existant avec --torch-from VENV (rien n'est téléchargé), ou acceptez le "
                   "téléchargement avec --telecharger-torch.")
        if self.dry:
            info("à faire", f"ARRÊT prévu : {message}")
        else:
            raise SetupError(message)

    def local_metadata(self):
        """(configuration d'uv, contraintes) tirées des paquets de --torch-from : uv n'a alors aucune
        raison de télécharger leurs roues pour en lire les dépendances."""
        wanted = {name: f"{version}{self.backend.torch_tag}" for name, version in self.backend.torch.items()}
        found = {}  # nom -> METADATA
        for venv in self.torch_from:
            for path in sorted(site_packages(venv).glob("*.dist-info/METADATA")):
                data = email.parser.HeaderParser().parsestr(path.read_text(encoding="utf-8"))
                name = re.sub(r"[-_.]+", "-", data["Name"]).lower()
                if name in SEEDABLE and name not in found and data["Version"] == wanted.get(name, data["Version"]):
                    found[name] = data
        needed = list(wanted) + (["triton-rocm"] if self.backend.hip_version else [])
        if missing := [f"{n} {wanted.get(n, '')}".strip() for n in needed if n not in found]:
            raise SetupError(f"introuvable dans --torch-from : {', '.join(missing)}. Indiquez un environnement "
                             "qui les contient ; sinon uv devrait les télécharger.")
        blocks = []
        for name, data in found.items():
            values = {"name": name, "version": data["Version"],
                      "requires-dist": data.get_all("Requires-Dist", []),
                      "provides-extra": data.get_all("Provides-Extra", [])}
            if data["Requires-Python"]:
                values["requires-python"] = data["Requires-Python"]
            # Une chaîne et une liste de chaînes s'écrivent en TOML comme en JSON.
            blocks.append("[[dependency-metadata]]\n" + "".join(
                f"{key} = {json.dumps(value)}\n" for key, value in values.items()))
        pins = "".join(f"{name}=={data['Version']}\n" for name, data in found.items())
        config, constraints = ROOT / "logs" / "torch-from.uv.toml", ROOT / "logs" / "torch-from.constraints"
        if not self.dry:
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text("\n".join(blocks), encoding="utf-8", newline="\n")
            constraints.write_text(pins, encoding="utf-8", newline="\n")
        return config, constraints

    # --- étapes -----------------------------------------------------------------

    def preflight(self):
        for tool in ("uv", "git", "ffmpeg"):
            if not shutil.which(tool):
                raise SetupError(f"{tool} est absent du PATH")
        code, out, _ = self.capture(["uv", "python", "find", "--no-python-downloads", PYTHON])
        if code != 0:
            raise SetupError(f"Python {PYTHON} est introuvable (uv python find {PYTHON})")
        if " " in str(APPLIO) or not str(APPLIO).isascii():
            raise SetupError("Applio exige un chemin sans espace ni accent")
        free = shutil.disk_usage(ROOT).free / 1024 ** 3
        if free < MIN_FREE_GIB:
            raise SetupError(f"{free:.0f} Gio libres, {MIN_FREE_GIB} requis")
        meta = self.read_lock()
        if meta and meta["platform"] != platform_id() and not self.relock:
            raise SetupError(f"lock créé pour {meta['platform']}, machine {platform_id()} : "
                             "relancez avec --relock")
        info("ok", f"outils présents, Python {PYTHON} trouvé, {free:.0f} Gio libres")

    def applio(self):
        if not APPLIO.exists():
            tmp = APPLIO.with_name("Applio.partial")
            if tmp.exists() and not self.dry:
                rmtree(tmp)
            self.run(["git", "clone", "-c", "advice.detachedHead=false", "--branch", APPLIO_TAG,
                      "--depth", "1", APPLIO_URL, tmp], f"cloner Applio {APPLIO_TAG}")
            if self.dry:
                return
            self.check_applio(tmp)
            tmp.rename(APPLIO)
        else:
            self.check_applio(APPLIO)
        info("ok", f"Applio {APPLIO_TAG}, commit {APPLIO_COMMIT[:10]}")

    def check_applio(self, path):
        head = self.capture(["git", "-C", path, "rev-parse", "HEAD"])[1]
        url = self.capture(["git", "-C", path, "remote", "get-url", "origin"])[1]
        changed = self.capture(["git", "-C", path, "status", "--porcelain"])[1]
        if url != APPLIO_URL or head != APPLIO_COMMIT:
            raise SetupError(f"{path} ne correspond pas à Applio {APPLIO_TAG} "
                             f"(origine {url}, commit {head})")
        if changed:
            raise SetupError(f"fichiers d'Applio modifiés, rien n'est écrasé :\n{changed}")

    def venv(self, env):
        path, py = VENVS[env], python_of(env)
        if py.exists():
            version = self.capture([py, "-c", "import platform;print(platform.python_version())"])[1]
            if not version.startswith(PYTHON + "."):
                raise SetupError(f"{path} utilise Python {version} ; supprimez-le pour le recréer")
            info("ok", f"{rel(path)} : Python {version}")
        else:
            self.run(["uv", "venv", "--python", PYTHON, path], f"créer {rel(path)}")

    def torch_pins(self, env):
        return [f"{p}=={self.backend.torch[p]}{self.backend.torch_tag}" for p in TORCH_BY_ENV[env]]

    def requirements(self, env):
        pins = self.torch_pins(env)
        if env == "prep":
            added = self.backend.prep_replaced[1:] if self.backend.prep_replaced else ()
            return [*pins, *PREP_PACKAGES, self.backend.prep_onnxruntime, *added], []
        return pins, [APPLIO / "requirements.txt"]

    def lock(self, env):
        target = self.locks / f"{env}.txt"
        if target.exists() and not self.relock:
            info("ok", f"versions verrouillées : {rel(target)}")
            return target
        lines, files = self.requirements(env)
        source = self.locks / f"{env}.in"
        if not self.dry:
            self.locks.mkdir(parents=True, exist_ok=True)
            source.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        extra = []
        constraints = self.locks / f"{env}.constraints"  # versions déjà éprouvées sur la carte
        if constraints.exists():
            extra += ["--constraints", constraints]
        if self.backend.prep_replaced and env == "prep":
            excludes = self.locks / f"{env}.excludes"
            if not self.dry:
                excludes.write_text(self.backend.prep_replaced[0] + "\n",
                                    encoding="utf-8", newline="\n")
            extra += ["--excludes", excludes]
        if self.backend.torch_override and env == "applio":
            # Applio épingle torch 2.11.0 : on remplace sa demande sans toucher à son code.
            overrides = self.locks / f"{env}.overrides"
            if not self.dry:
                overrides.write_text("\n".join(self.torch_pins(env)) + "\n",
                                     encoding="utf-8", newline="\n")
            extra += ["--overrides", overrides]
        if self.torch_from:
            config, pinned = self.local_metadata()
            extra += ["--config-file", config, "--constraints", pinned]
        self.run(["uv", "pip", "compile", source, *files, "--output-file", target, *extra,
                  "--python-version", PYTHON, "--only-binary", ":all:", "--generate-hashes",
                  "--no-header", "--no-annotate", "--quiet", *self.index],
                 f"verrouiller les versions de {env}")
        return target

    def seed(self, env):
        """Reprend PyTorch d'environnements existants. Les liens physiques ne prennent pas
        de place ; le dist-info est lié en dernier, pour qu'une coupure reste visible."""
        if not self.torch_from:
            return
        lock = self.locks / f"{env}.txt"
        if self.dry:
            info("à faire", f"{env} : reprendre PyTorch de "
                 + ", ".join(str(p) for p in self.torch_from))
            return
        pins = dict(re.findall(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)",
                               lock.read_text(encoding="utf-8"), re.M))
        destination = site_packages(VENVS[env])
        for name in SEEDABLE:
            if name not in pins:
                continue
            stem = f"{name.replace('-', '_')}-{pins[name]}.dist-info"
            if (destination / stem / "RECORD").exists():
                info("ok", f"{env} : {name} {pins[name]} déjà présent")
                continue
            source = next((s for p in self.torch_from
                           if (s := site_packages(p)) and (s / stem / "RECORD").exists()), None)
            if source is None:
                raise SetupError(f"{name} {pins[name]} introuvable dans --torch-from : "
                                 "indiquez un environnement qui le contient, ou retirez l'option")
            link_distribution(source, destination, stem, python_of(env))
            info("action", f"{env} : {name} {pins[name]} repris de {source}")

    def packages(self, env):
        py, lock = python_of(env), self.locks / f"{env}.txt"
        if not self.torch_ok(env):
            pins = self.torch_pins(env)
            self.run(["uv", "pip", "install", "--python", py, "--no-build", *self.index,
                      "--constraint", lock, *pins], f"{env} : installer PyTorch en premier")
            self.require_torch(env, "après PyTorch")
        self.run(["uv", "pip", "sync", "--python", py, "--no-build", "--require-hashes",
                  *self.index, lock], f"{env} : aligner les paquets sur le lock")
        self.require_torch(env, "après les autres paquets")
        if self.dry:
            return
        code, out, err = self.capture(["uv", "pip", "check", "--python", py])
        if code != 0 and not self.only_replaced(env, f"{out}\n{err}"):
            raise SetupError(f"{env} : dépendances incohérentes\n{out}\n{err}")
        names = {p["name"] for p in self.installed(env)}
        if {"onnxruntime", "onnxruntime-gpu"} <= names:
            raise SetupError(f"{env} : onnxruntime (CPU) masque onnxruntime-gpu")
        info("ok", f"{env} : dépendances cohérentes, {len(names)} paquets")

    def only_replaced(self, env, report):
        """Vrai si la seule incohérence signalée est la dépendance remplacée."""
        if not (self.backend.prep_replaced and env == "prep"):
            return False
        name = self.backend.prep_replaced[0]
        found = [x for x in report.splitlines() if x.startswith("The package ")]
        expected = f"The package `audio-separator` requires `{name}>="
        if not found or not all(x.startswith(expected) for x in found):
            return False
        info("ok", f"{env} : {name} absent comme prévu, remplacé par {self.backend.prep_replaced[1]}")
        return True

    def torch_state(self, env):
        py = python_of(env)
        if not py.exists():
            return None
        build = "hip" if self.backend.hip_version else "cuda"
        code, out, _ = self.capture([py, "-c", "import torch;print(torch.__version__,"
                                     f"torch.version.{build},torch.cuda.is_available())"])
        return out.split() if code == 0 else None

    def torch_ok(self, env):
        version = self.backend.torch["torch"] + self.backend.torch_tag
        if not self.backend.hip_version:
            return self.torch_state(env) == [version, self.backend.cuda_version, "True"]
        state = self.torch_state(env) or []
        return (len(state) == 3 and state[0] == version and state[2] == "True"
                and state[1].startswith(self.backend.hip_version + "."))

    def require_torch(self, env, when):
        if self.dry:
            return
        state = self.torch_state(env)
        if not self.torch_ok(env):
            raise SetupError(f"{env} : PyTorch incorrect {when} : {state}")
        build = "ROCm (HIP)" if self.backend.hip_version else "CUDA"
        info("ok", f"{env} : torch {state[0]}, {build} {state[1]}, GPU disponible ({when})")

    def installed(self, env):
        return json.loads(self.capture(["uv", "pip", "list", "--python", python_of(env),
                                        "--format", "json"])[1])

    def applio_config(self):
        """Réglages gardés dans le projet ; présence Discord désactivée."""
        path = APPLIO / "assets" / "config.json"
        precision = self.backend.applio_precision
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("discord_presence") is False and (not precision
                                                          or data.get("precision") == precision):
                info("ok", "Applio : présence Discord désactivée")
                return
        elif self.dry:
            info("à faire", "Applio : créer assets/config.json, présence Discord désactivée")
            return
        else:
            data = json.loads((APPLIO / "assets" / "config_template.json").read_text(encoding="utf-8"))
        info("à faire" if self.dry else "action", "Applio : désactiver la présence Discord")
        if not self.dry:
            data["discord_presence"] = False
            if precision:
                data["precision"] = precision
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def reuse(self, found: Path, path: Path, algo=None, digest=None):
        """Lie un modèle déjà présent, après contrôle de son empreinte."""
        if not self.models_from or not found.is_file():
            return False
        if digest and file_hash(found, algo) != digest:
            raise SetupError(f"empreinte incorrecte : {found}. Rien n'a été lié ; "
                             "retirez --models-from pour le télécharger")
        info("à faire" if self.dry else "action", f"lier {path.name} depuis {found}")
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            path.symlink_to(found)
        return True

    def models(self):
        source_dir = self.models_from or Path()
        for source, target, algo, digest in APPLIO_MODELS:
            path = APPLIO / "rvc" / "models" / target
            if path.exists() and file_hash(path, algo) == digest:
                info("ok", f"modèle vérifié : {rel(path)}")
                continue
            if self.reuse(source_dir / "applio" / target, path, algo, digest):
                continue
            url = f"{HF_BASE}/{source}"
            info("à faire" if self.dry else "action", f"télécharger {url}")
            if not self.dry:
                download(url, path, algo, digest)
        ckpt = SEPARATION_MODELS / f"{SEPARATION_MODEL}.ckpt"
        if self.separation_ok():
            info("ok", f"modèle vérifié : {rel(ckpt)}")
            return
        files = {e: source_dir / "separation" / (SEPARATION_MODEL + e) for e in SEPARATION_SHA256}
        if self.models_from and all(f.is_file() for f in files.values()):
            for ext, found in files.items():
                self.reuse(found, SEPARATION_MODELS / found.name, "sha256", SEPARATION_SHA256[ext])
            # audio-separator télécharge cette liste au chargement quand elle manque.
            self.reuse(source_dir / "separation" / "download_checks.json",
                       SEPARATION_MODELS / "download_checks.json")
            return
        code = ("import sys;from audio_separator.separator import Separator;"
                "Separator(model_file_dir=sys.argv[1],info_only=True)"
                ".download_model_files(sys.argv[2])")
        if not self.dry:
            SEPARATION_MODELS.mkdir(parents=True, exist_ok=True)
        self.run([python_of("prep"), "-c", code, SEPARATION_MODELS, ckpt.name],
                 "télécharger le modèle de séparation via audio-separator")
        if not self.dry and not self.separation_ok():
            raise SetupError("empreinte du modèle de séparation incorrecte")

    @staticmethod
    def separation_ok():
        return all((p := SEPARATION_MODELS / (SEPARATION_MODEL + ext)).exists()
                   and file_hash(p, "sha256") == digest
                   for ext, digest in SEPARATION_SHA256.items())

    def speaker_model(self):
        """Lie ECAPA depuis --models-from, empreintes contrôlées ; rien n'est téléchargé."""
        target = ROOT / "models" / ECAPA
        if all((p := target / name).is_file() and file_hash(p, "sha256") == digest
               for name, digest in ECAPA_SHA256.items()):
            info("ok", f"modèle vérifié : {rel(target)}")
            return
        source = self.models_from / "ecapa" if self.models_from else None
        if source is None or not source.is_dir():
            info("absent", f"empreinte vocale ECAPA : l'étape 06 ne marchera pas sans {rel(target)}. "
                 "Ajoutez --models-from DOSSIER, avec DOSSIER/ecapa")
            return
        if missing := [name for name in ECAPA_SHA256 if not (source / name).is_file()]:
            raise SetupError(f"ECAPA incomplet dans {source} : {', '.join(missing)}")
        for name, digest in ECAPA_SHA256.items():  # tout contrôler avant de lier quoi que ce soit
            if file_hash(source / name, "sha256") != digest:
                raise SetupError(f"empreinte incorrecte : {source / name}. Rien n'a été lié")
        for name, digest in ECAPA_SHA256.items():
            self.reuse(source / name, target / name, "sha256", digest)

    def read_lock(self):
        path = self.locks / "lock.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def write_lock(self):
        path = self.locks / "lock.json"
        if self.dry:
            info("à faire", f"écrire {rel(path)}")
            return
        data = {
            "backend": self.backend.name, "platform": platform_id(),
            "applio": {"repository": APPLIO_URL, "tag": APPLIO_TAG, "commit": APPLIO_COMMIT},
            "torch_index": self.backend.torch_index, "cuda": self.backend.cuda_version,
            **({"hip": self.backend.hip_version} if self.backend.hip_version else {}),
            "environments": {
                env: {"python": self.capture([python_of(env), "-c",
                      "import platform;print(platform.python_version())"])[1],
                      "requirements": f"{env}.txt",
                      "requirements_sha256": file_hash(self.locks / f"{env}.txt", "sha256"),
                      "packages": {p["name"]: p["version"] for p in self.installed(env)}}
                for env in VENVS},
            "models": {
                **{f"applio/{t}": {"source": f"{HF_BASE}/{s}", algo: d}
                   for s, t, algo, d in APPLIO_MODELS},
                **{f"separation/{SEPARATION_MODEL}{ext}": {
                    "source": "audio-separator", "sha256": d}
                   for ext, d in SEPARATION_SHA256.items()}},
        }
        old = self.read_lock() or {}
        stamp = old.pop("generated_at", None)
        if old == data:
            info("ok", f"lock inchangé ({stamp})")
            return
        data["generated_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8", newline="\n")
        info("ok", f"lock écrit : {rel(path)}")

    def execute(self):
        self.refuse_download()
        self.preflight()
        self.applio()
        for env in VENVS:
            self.venv(env)
            self.lock(env)
            self.seed(env)
            self.packages(env)
        self.applio_config()
        self.models()
        self.speaker_model()
        self.write_lock()


def rel(path):
    return Path(path).relative_to(ROOT).as_posix()


def platform_id():
    return f"{platform.system()}-{platform.machine()}".lower()


def site_packages(venv: Path) -> Path | None:
    found = [*Path(venv).glob("lib/python*/site-packages"), Path(venv) / "Lib" / "site-packages"]
    return next((p for p in found if p.is_dir()), None) or (
        Path(venv) / "lib" / f"python{PYTHON}" / "site-packages")


def link_distribution(source: Path, destination: Path, dist_info: str, python: Path):
    """Lie les fichiers listés par RECORD. Les scripts de bin sont copiés, avec le
    Python de la destination : un lien modifierait l'environnement d'origine."""
    with open(source / dist_info / "RECORD", encoding="utf-8", newline="") as f:
        names = [row[0] for row in csv.reader(f) if row]
    for name in sorted(names, key=lambda n: (n.startswith(dist_info + "/"), n.endswith("/RECORD"))):
        origin, target = source / name, destination / name
        if not origin.is_file():
            continue  # .pyc jamais produit
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.startswith("../"):
            data = origin.read_bytes()
            if data.startswith(b"#!"):
                data = b"#!" + os.fsencode(python) + b"\n" + data.split(b"\n", 1)[1]
            target.unlink(missing_ok=True)
            target.write_bytes(data)
            target.chmod(0o755)
            continue
        target.unlink(missing_ok=True)
        try:
            os.link(origin, target)
        except OSError as e:
            raise SetupError(f"lien physique impossible ({e}) : --torch-from doit être sur "
                             "le même disque que le projet") from e


def rmtree(path):
    """Les objets Git sont en lecture seule sous Windows."""
    def retry(func, p, _):
        os.chmod(p, 0o700)
        func(p)
    shutil.rmtree(path, onerror=retry)


def file_hash(path, algo):
    if algo == "git-sha1":  # empreinte Git d'un petit fichier hors LFS
        data = Path(path).read_bytes()
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def download(url, path, algo, digest):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    if file_hash(part, algo) != digest:
        part.unlink()
        raise SetupError(f"empreinte incorrecte, fichier supprimé : {url}")
    part.replace(path)


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Installation des environnements")
    ap.add_argument("--backend", choices=sorted(BACKENDS), help="par défaut : détection")
    ap.add_argument("--dry-run", action="store_true", help="afficher sans rien modifier")
    ap.add_argument("--relock", action="store_true", help="recalculer les versions")
    ap.add_argument("--essai", action="store_true", help="installer un backend pas encore testé")
    ap.add_argument("--torch-from", action="append", default=[], metavar="VENV",
                    help="reprendre PyTorch d'un environnement existant (répétable)")
    ap.add_argument("--telecharger-torch", action="store_true",
                    help="ROCm sans --torch-from : accepter de télécharger PyTorch (plus de 1 Go)")
    ap.add_argument("--models-from", metavar="DOSSIER", help="lier des modèles déjà présents")
    args = ap.parse_args()
    backend = BACKENDS[args.backend] if args.backend else detect()
    print(f"Backend : {backend.name} ({backend.label})")
    if not backend.installable and not (args.essai and backend.trial):
        print(f"Installation refusée : backend non testé. {backend.note}")
        if backend.trial:
            print("Pour l'essayer quand même : ajoutez --essai.")
        return 2
    if not backend.installable:
        print("ESSAI : ce backend n'est pas encore testé.")
    try:
        Setup(backend, args.dry_run, args.relock, args.torch_from, args.models_from,
              args.telecharger_torch).execute()
    except (SetupError, OSError) as e:
        print(f"\nARRÊT : {e}", file=sys.stderr)
        return 1
    print("\nSimulation terminée, rien n'a été modifié." if args.dry_run else "\nInstallation terminée.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
