"""Tests exécutés dans l'un des deux environnements par 03_smoke_test.py.

Usage : python smoke_worker.py <test> <dossier de travail>
Le résultat est écrit dans <dossier>/<test>.json ; une exception = test échoué.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.backend import BACKENDS
from common.runtime import APPLIO, SEPARATION_MODELS, TRAINED_MODELS, load_config

SR = 44100
# Écrit par audio-separator quand ONNX Runtime n'a pas CUDA, même si PyTorch calcule sur la carte.
ORT_WARNING = ("CUDAExecutionProvider not available in ONNXruntime, "
               "so acceleration will NOT be enabled")


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


# --- Signaux de test ------------------------------------------------------------

def synthetic_speech(seconds, seed=0):
    """Signal voisé à formants, utilisé quand aucune synthèse vocale n'existe."""
    from scipy.signal import lfilter
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    f0 = 170 + 35 * np.sin(2 * np.pi * 0.4 * t) + 12 * np.sin(2 * np.pi * 1.3 * t)
    phase = np.cumsum(f0) / SR
    x = np.diff(np.floor(phase), prepend=0) + 0.004 * rng.standard_normal(n)
    for freq, width in ((600, 90), (1300, 110), (2600, 160)):
        r = np.exp(-np.pi * width / SR)
        x = lfilter([1 - r], [1, -2 * r * np.cos(2 * np.pi * freq / SR), r * r], x)
    x *= 0.35 + 0.65 * np.clip(np.sin(2 * np.pi * 2.1 * t), 0, 1)
    return (0.5 * x / np.abs(x).max()).astype(np.float32)


def music(n, seed=1):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for i, start in enumerate(range(0, n, SR)):
        seg = t[start:start + SR] - t[start]
        for f in ((110, 220, 277, 330), (98, 196, 247, 294))[i % 2]:
            out[start:start + SR] += np.sin(2 * np.pi * f * seg) * np.exp(-1.5 * seg)
    for start in range(0, n, SR // 2):
        hit = min(SR // 10, n - start)
        out[start:start + hit] += 1.5 * rng.standard_normal(hit) * np.exp(-np.arange(hit) / 700)
    return (0.4 * out / np.abs(out).max()).astype(np.float32)


def test_audio(work):
    import librosa
    import soundfile as sf
    speech_dir = work / "speech"
    files = sorted(speech_dir.glob("*.wav"))
    kind = "synthèse vocale Windows"
    if not files:
        kind = "signal synthétique"
        speech_dir.mkdir(parents=True, exist_ok=True)
        for i in range(10):
            sf.write(speech_dir / f"{i:02d}.wav", synthetic_speech(8, i), SR)
        files = sorted(speech_dir.glob("*.wav"))
    speech = np.concatenate([librosa.load(f, sr=SR, mono=True)[0] for f in files])[:12 * SR]
    speech = 0.5 * speech / np.abs(speech).max()
    mix = speech + music(len(speech))
    mix = np.stack([mix, mix], 1) / max(1.0, np.abs(mix).max() / 0.95)
    sf.write(work / "speech_ref.wav", speech, SR)
    sf.write(work / "mix.wav", mix, SR)
    total = sum(sf.info(str(f)).duration for f in files)
    return {"detail": f"{kind}, {len(files)} fichiers, {total:.0f} s", "speech_kind": kind}


# --- GPU --------------------------------------------------------------------------

def test_gpu(work):
    import torch
    expect(torch.cuda.is_available(), "torch.cuda.is_available() est faux : calcul sur CPU")
    a = torch.randn(3000, 3000)
    ref = a @ a
    g = a.cuda()
    torch.cuda.synchronize()
    t = time.perf_counter()
    out = g @ g
    torch.cuda.synchronize()
    ms = (time.perf_counter() - t) * 1000
    expect(out.device.type == "cuda", "résultat hors du GPU")
    err = float((out.cpu() - ref).norm() / ref.norm())
    expect(err < 1e-2, f"écart GPU/CPU trop grand : {err:.1e}")
    return {"detail": f"torch {torch.__version__}, {ms:.0f} ms, écart GPU/CPU {err:.0e}"}


def test_onnx(work):
    """ONNX Runtime passe sur CPU sans erreur quand une DLL CUDA manque."""
    import torch  # charge aussi les DLL CUDA utilisées par ONNX Runtime
    if torch.version.hip:
        return {"not_testable": BACKENDS["rocm_linux"].onnx_gpu_reason}
    import onnx
    import onnxruntime as ort
    from onnx import TensorProto, helper, numpy_helper
    rng = np.random.default_rng(0)
    w = rng.standard_normal((8, 4, 5)).astype(np.float32)
    graph = helper.make_graph(
        [helper.make_node("Conv", ["x", "w"], ["y"], pads=[2, 2])], "conv",
        [helper.make_tensor_value_info("x", TensorProto.FLOAT, [1, 4, 4096])],
        [helper.make_tensor_value_info("y", TensorProto.FLOAT, [1, 8, 4096])],
        [numpy_helper.from_array(w, "w")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.checker.check_model(model)
    data = model.SerializeToString()
    x = {"x": rng.standard_normal((1, 4, 4096)).astype(np.float32)}
    cpu = ort.InferenceSession(data, providers=["CPUExecutionProvider"]).run(None, x)[0]
    options = ort.SessionOptions()
    options.enable_profiling = True
    options.profile_file_prefix = str(work / "onnx_profile")
    gpu_session = ort.InferenceSession(data, options, providers=["CUDAExecutionProvider"])
    err = float(np.abs(gpu_session.run(None, x)[0] - cpu).max())
    # La liste des providers ne prouve rien : le profil dit où le calcul a eu lieu.
    events = json.loads(Path(gpu_session.end_profiling()).read_text(encoding="utf-8"))
    used = {e["args"]["provider"] for e in events if "provider" in e.get("args", {})}
    expect(used == {"CUDAExecutionProvider"}, f"ONNX Runtime a calculé sur {used or 'rien'}")
    expect(err < 1e-2, f"écart GPU/CPU trop grand : {err:.1e}")
    return {"detail": f"onnxruntime {ort.__version__}, calcul fait par CUDA (profil), écart max {err:.0e}"}


def test_conv1d(work):
    """Rétropropagation d'un petit décodeur conv1d proche de celui de RVC."""
    import torch
    from torch import nn
    expect(torch.cuda.is_available(), "aucun GPU CUDA : calcul sur CPU")
    torch.backends.cudnn.benchmark = os.name == "nt"  # comme Applio

    class Block(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.convs = nn.ModuleList(
                nn.Conv1d(c, c, 3, dilation=d, padding=d) for d in (1, 3, 5))

        def forward(self, x):
            for c in self.convs:
                x = x + c(nn.functional.leaky_relu(x, 0.1))
            return x

    def build():
        torch.manual_seed(0)
        return nn.Sequential(
            nn.Conv1d(192, 256, 7, padding=3),
            nn.ConvTranspose1d(256, 128, 16, 10, 3), Block(128),
            nn.ConvTranspose1d(128, 64, 16, 10, 3), Block(64),
            nn.ConvTranspose1d(64, 32, 4, 2, 1), Block(32),
            nn.ConvTranspose1d(32, 16, 4, 2, 1), Block(16),
            nn.LeakyReLU(0.1), nn.Conv1d(16, 1, 7, padding=3), nn.Tanh())

    torch.manual_seed(1)
    x = torch.randn(4, 192, 32)
    y = 0.5 * torch.sin(torch.arange(12800) * 2 * torch.pi * 220 / 40000).expand(4, 1, -1)

    def grads(device):
        net = build().to(device)
        nn.functional.l1_loss(net(x.to(device)), y.to(device)).backward()
        return torch.cat([p.grad.flatten().cpu() for p in net.parameters()])

    ref = grads("cpu")
    err = float((grads("cuda") - ref).norm() / ref.norm())
    expect(err < 1e-2, f"gradients GPU et CPU différents : {err:.1e}")

    results = {"grad_error_vs_cpu": err}
    modes = {"fp32": None, "fp16": torch.float16}
    if torch.cuda.is_bf16_supported():
        modes["bf16"] = torch.bfloat16
    for name, dtype in modes.items():
        net = build().cuda()
        opt = torch.optim.AdamW(net.parameters(), 1e-3, betas=(0.8, 0.99))
        scaler = torch.amp.GradScaler("cuda", enabled=dtype == torch.float16)
        losses, skipped = [], 0
        gx, gy = x.cuda(), y.cuda()
        for _ in range(40):
            opt.zero_grad()
            with torch.amp.autocast("cuda", dtype=dtype, enabled=dtype is not None):
                out = net(gx)
            loss = nn.functional.l1_loss(out.float(), gy)
            expect(torch.isfinite(loss), f"{name} : perte NaN ou infinie à l'étape {len(losses)}")
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            finite = all(torch.isfinite(p.grad).all() for p in net.parameters())
            # En FP16, GradScaler saute normalement quelques étapes au début.
            expect(finite or dtype == torch.float16, f"{name} : gradient NaN ou infini")
            skipped += not finite
            scaler.step(opt)
            scaler.update()
            losses.append(loss.item())
        expect(all(torch.isfinite(p).all() for p in net.parameters()), f"{name} : poids NaN")
        expect(skipped <= 5, f"{name} : {skipped} étapes sur 40 avec gradient non fini")
        expect(losses[-1] < losses[0], f"{name} : la perte ne baisse pas")
        results[name] = {"loss_first": round(losses[0], 4), "loss_last": round(losses[-1], 4),
                         "skipped_steps": skipped}
    results["detail"] = "aucun NaN ; " + ", ".join(
        f"{k} {results[k]['loss_first']:.3f}->{results[k]['loss_last']:.3f}"
        f" ({results[k]['skipped_steps']} sautées)" for k in modes)
    return results


# --- Séparation -------------------------------------------------------------------

def si_sdr(est, ref):
    ref = ref - ref.mean()
    est = est - est.mean()
    target = ref * (est @ ref) / (ref @ ref)
    return float(10 * np.log10((target @ target) / ((est - target) @ (est - target))))


def expected_warnings(torch) -> dict:
    return {"expected_warnings": [ORT_WARNING]} if torch.version.hip else {}


def test_separation(work):
    import soundfile as sf
    import torch
    from audio_separator.separator import Separator
    cfg = load_config()["separation"]
    model = SEPARATION_MODELS / cfg["model"]
    expect(model.exists(), f"modèle absent : {model.name} (lancez 02_setup.py)")
    out = work / "separated"
    sep = Separator(log_level=logging.WARNING, model_file_dir=str(SEPARATION_MODELS),
                    output_dir=str(out), output_format=cfg["output_format"],
                    output_single_stem=cfg["stem"],
                    mdxc_params={"segment_size": 256, "override_model_segment_size": False,
                                 "batch_size": cfg["batch_size"], "overlap": None,
                                 "pitch_shift": 0})
    expect(sep.torch_device.type == "cuda", f"séparation prévue sur {sep.torch_device}")
    sep.load_model(cfg["model"])
    devices = {p.device.type for p in sep.model_instance.model_run.parameters()}
    expect(devices == {"cuda"}, f"modèle chargé sur {devices}")
    t = time.perf_counter()
    sep.separate(str(work / "mix.wav"), {cfg["stem"]: "voix"})
    elapsed = time.perf_counter() - t
    voice, sr = sf.read(out / "voix.wav")
    ref, _ = sf.read(work / "speech_ref.wav")
    mix, _ = sf.read(work / "mix.wav")
    expect(sr == SR and np.isfinite(voice).all(), "sortie invalide")
    expect(np.sqrt((voice ** 2).mean()) > 1e-3, "sortie silencieuse")
    n = min(len(voice), len(ref))
    before, after = si_sdr(mix[:n].mean(1), ref[:n]), si_sdr(voice[:n].mean(1), ref[:n])
    seconds = len(mix) / SR
    # Seule cette ligne est attendue sous ROCm : le modèle a été vérifié sur la carte ci-dessus.
    expected = expected_warnings(torch)
    return {**expected, "si_sdr_before": before, "si_sdr_after": after, "seconds": elapsed,
            "detail": f"{seconds:.0f} s traitées en {elapsed:.1f} s, "
                      f"SI-SDR {before:.1f} -> {after:.1f} dB, modèle sur GPU"}


# --- Applio -----------------------------------------------------------------------

def test_applio(work):
    """Charge les modules et modèles d'Applio, sans app.py (qui télécharge les préentraînés)."""
    sys.path.insert(0, str(APPLIO))
    import torch
    import core
    import gradio
    from rvc.configs.config import Config
    from rvc.lib.algorithm.synthesizers import Synthesizer
    from rvc.lib.predictors.f0 import RMVPE
    from rvc.lib.utils import load_embedding
    cfg = Config()
    expect(cfg.device.startswith("cuda"), f"Applio a choisi {cfg.device}")
    t = np.arange(3 * 16000) / 16000
    tone = sum(np.sin(2 * np.pi * 220 * k * t) / k for k in range(1, 9)).astype(np.float32) * 0.2
    rmvpe = RMVPE(device=cfg.device, sample_rate=16000, hop_size=160)
    f0 = rmvpe.get_f0(tone)
    expect(str(rmvpe.model.device).startswith("cuda"), f"RMVPE est passé sur {rmvpe.model.device}")
    median = float(np.median(f0[f0 > 0])) if (f0 > 0).any() else 0.0
    expect(abs(median - 220) < 5, f"RMVPE lit {median:.0f} Hz au lieu de 220")
    embedder = load_embedding("contentvec").float().to(cfg.device).eval()
    with torch.no_grad():
        feats = embedder(torch.from_numpy(tone)[None].to(cfg.device))["last_hidden_state"]
    expect(feats.device.type == "cuda" and torch.isfinite(feats).all(), "contentvec invalide")
    expect(feats.shape[-1] == 768, f"dimension contentvec inattendue : {feats.shape}")
    sr = load_config()["training"]["sample_rate"]
    c = cfg.json_config[f"{sr}.json"]
    net = Synthesizer(c["data"]["filter_length"] // 2 + 1,
                      c["train"]["segment_size"] // c["data"]["hop_length"],
                      **c["model"], use_f0=True, sr=sr, vocoder="HiFi-GAN").to(cfg.device)
    params = sum(p.numel() for p in net.parameters()) / 1e6
    return {"detail": f"core et gradio {gradio.__version__} importés, RMVPE {median:.1f} Hz, "
                      f"contentvec {tuple(feats.shape)}, réseau {sr} Hz ({params:.0f} M), sur GPU",
            "cli_version": core._get_version()}


def test_inference(work):
    """Convertit un extrait avec le modèle jetable du test d'entraînement."""
    sys.path.insert(0, str(APPLIO))
    import soundfile as sf
    import torch
    import core
    exp = TRAINED_MODELS / "_smoke_test"
    models = sorted(exp.glob("_smoke_test_*e_*s.pth"), key=lambda p: p.stat().st_mtime)
    expect(models, "aucun modèle produit par le test d'entraînement")
    weights = torch.load(models[-1], map_location="cpu", weights_only=True)["weight"]
    bad = [k for k, v in weights.items() if not torch.isfinite(v).all()]
    expect(not bad, f"poids NaN dans le modèle entraîné : {bad[:3]}")
    index = exp / "_smoke_test.index"
    expect(index.exists(), "index absent")
    source, target = work / "speech_ref.wav", work / "converted.wav"
    target.unlink(missing_ok=True)
    t = time.perf_counter()
    core.run_infer_script(pitch=0, index_rate=0.3, volume_envelope=1.0, protect=0.33,
                          f0_method="rmvpe", input_path=str(source), output_path=str(target),
                          pth_path=str(models[-1]), index_path=str(index), f0_autotune=False,
                          f0_autotune_strength=1.0, proposed_pitch=False,
                          proposed_pitch_threshold=155.0, export_format="WAV",
                          embedder_model="contentvec")
    elapsed = time.perf_counter() - t
    expect(torch.cuda.max_memory_allocated() > 100 * 2 ** 20, "l'inférence n'a pas utilisé le GPU")
    out, sr = sf.read(target)
    want, got = sf.info(str(source)).duration, len(out) / sr
    expect(np.isfinite(out).all() and np.sqrt((out ** 2).mean()) > 1e-5, "sortie vide ou NaN")
    expect(abs(got - want) < 0.05 * want, f"durée {got:.1f} s au lieu de {want:.1f} s")
    return {"detail": f"{got:.1f} s converties en {elapsed:.1f} s à {sr} Hz (qualité non évaluable)"}


def main():
    name, work = sys.argv[1], Path(sys.argv[2])
    if name in ("applio", "inference"):
        os.chdir(APPLIO)  # Applio utilise des chemins relatifs à son dossier
    result = globals()[f"test_{name}"](work)
    torch = sys.modules.get("torch")
    if torch and torch.cuda.is_available():
        result["torch_peak_mib"] = torch.cuda.max_memory_reserved() // 2 ** 20
    (work / f"{name}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
