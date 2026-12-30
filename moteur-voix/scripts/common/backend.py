"""Backends de calcul : description et détection (bibliothèque standard).

`cuda` est testé, `rocm_linux` aussi depuis le 30/12/2026 (RX 7900 XTX). Les autres sont
décrits pour préparer la suite et ne sont pas installables. --essai installe un backend
décrit en entier mais pas encore testé.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


# Version de PyTorch imposée par Applio 3.7.2.
TORCH_APPLIO = {"torch": "2.11.0", "torchaudio": "2.11.0", "torchvision": "0.26.0"}


@dataclass(frozen=True)
class Backend:
    name: str
    label: str
    tested: bool
    note: str
    torch_index: str | None = None      # index officiel PyTorch
    torch_tag: str | None = None        # suffixe attendu de torch.__version__
    cuda_version: str | None = None     # valeur attendue de torch.version.cuda
    prep_onnxruntime: str | None = None  # paquet ONNX Runtime de .venv-prep

    torch: dict = field(default_factory=lambda: dict(TORCH_APPLIO))
    hip_version: str | None = None       # début attendu de torch.version.hip (ROCm)
    torch_override: bool = False         # remplacer la version de PyTorch demandée par Applio
    applio_precision: str | None = None  # précision écrite dans la configuration d'Applio
    onnx_gpu_reason: str | None = None   # pourquoi ONNX Runtime ne peut pas calculer sur la carte
    # Dépendance sans paquet installable, remplacée par un équivalent : (écartée, ajouté).
    prep_replaced: tuple[str, str] | None = None

    @property
    def installable(self) -> bool:
        return self.tested

    @property
    def trial(self) -> bool:
        """Décrit en entier, mais pas encore essayé : installable seulement sur demande."""
        return not self.tested and self.torch_index is not None


BACKENDS = {b.name: b for b in (
    Backend("cuda", "NVIDIA CUDA 12.8", True,
            "Version de PyTorch imposée par Applio 3.7.2.",
            torch_index="https://download.pytorch.org/whl/cu128",
            torch_tag="+cu128", cuda_version="12.8",
            # Dernière version PyPI compilée pour CUDA 12.x : dès 1.27, c'est CUDA 13.
            prep_onnxruntime="onnxruntime-gpu==1.26.0"),
    Backend("rocm_linux", "AMD ROCm sous Linux", True,
            "Testé le 30/12/2026. PyTorch publie des paquets ROCm pour Linux uniquement.",
            torch_index="https://download.pytorch.org/whl/rocm7.2",
            torch_tag="+rocm7.2", hip_version="7.2",
            torch={"torch": "2.14.1", "torchaudio": "2.11.0", "torchvision": "0.29.1"},
            torch_override=True, applio_precision="bf16",
            # onnxruntime-rocm et onnxruntime-migraphx exigent un ROCm installé sur le système.
            prep_onnxruntime="onnxruntime==1.32.0",
            # Sous Linux, audio-separator demande diffq, sans paquet pour Python 3.12.
            # diffq-fixed (CC BY-NC 4.0, usage privé) fournit le même module.
            prep_replaced=("diffq", "diffq-fixed==0.2.4"),
            onnx_gpu_reason="ONNX Runtime tourne sur processeur sous ROCm : les paquets AMD "
                            "exigent un ROCm installé sur le système. La séparation et RVC "
                            "calculent avec PyTorch."),
    Backend("rocm_windows", "AMD ROCm sous Windows", False,
            "Dépend du modèle de carte ; paquets à vérifier chez AMD."),
    Backend("directml", "DirectML (AMD ou Intel sous Windows)", False,
            "Expérimental dans audio-separator ; les modèles RoFormer y tournent sur CPU."),
    Backend("cpu", "Processeur seul", False,
            "Séparation très lente, entraînement irréaliste."),
)}


def _env_module():
    """Réutilise la détection de GPU de 00_check_env.py."""
    path = Path(__file__).resolve().parent.parent / "00_check_env.py"
    spec = importlib.util.spec_from_file_location("check_env", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def detect() -> Backend:
    vendors = {g["vendor"] for g in _env_module().gpu_info()}
    if "NVIDIA" in vendors:
        return BACKENDS["cuda"]
    if sys.platform.startswith("linux") and os.path.exists("/dev/kfd"):
        return BACKENDS["rocm_linux"]
    if os.name == "nt" and "AMD" in vendors:
        return BACKENDS["rocm_windows"]
    if os.name == "nt" and "Intel" in vendors:
        return BACKENDS["directml"]
    return BACKENDS["cpu"]


if __name__ == "__main__":
    found = detect()
    for b in BACKENDS.values():
        mark = "->" if b is found else "  "
        print(f"{mark} {b.name:<13} {'testé' if b.tested else 'non testé':<10} {b.label}. {b.note}")
