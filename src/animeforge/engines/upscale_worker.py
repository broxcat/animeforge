"""Programme de calcul de l'agrandissement (AF-35). Il tourne dans son propre environnement, sans AnimeForge.

PYTHON upscale_worker.py DOSSIER : attend les demandes que `upscale.py` pose dans ce dossier (demande-1.json, puis
demande-2.json...) et y répond par reponse-1.json. Un morceau par demande ; le modèle et la lecture restent ouverts entre
deux. Toujours lancé sous la protection d'AnimeForge, jamais seul sur la carte. Il affiche « IMAGES faites ».
"""

import hashlib
import importlib.util
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

_spec = importlib.util.spec_from_file_location("upscale_media", Path(__file__).with_name("upscale_media.py"))
media = sys.modules["upscale_media"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(media)

WEIGHTS = {"bt709": (0.2126, 0.0722), "smpte170m": (0.299, 0.114), "bt470bg": (0.299, 0.114), "bt2020nc": (0.2627, 0.0593)}


def say(*words):
    print(*words, flush=True)


def spans(length: int, count: int, margin: int) -> tuple[int, list[tuple[int, int, int]]]:
    """Coupe une longueur en fenêtres toutes de la même taille : (taille, [(départ, début gardé, fin gardée)]).

    Une seule taille, même au bord : la carte cherche un réglage long pour chaque nouvelle taille d'image.
    """
    if count == 1:
        return length, [(0, 0, length)]
    size = min(length, 4 * math.ceil((length + 2 * margin * (count - 1)) / count / 4) + 4)
    starts = [4 * round(i * (length - size) / (count - 1) / 4) for i in range(count)]
    starts[-1] = length - size
    cuts = [0] + [(a + size + b) // 2 for a, b in zip(starts, starts[1:])] + [length]
    return size, list(zip(starts, cuts, cuts[1:]))


def luma_chroma(rgb, matrix: str, limited: bool):
    """RVB entre 0 et 1, en pleine résolution, vers les trois plans d'un yuv420p, chrominance calée à gauche."""
    import torch
    import torch.nn.functional as F
    red, blue = WEIGHTS[matrix]
    r, g, b = rgb.float().unbind(1)
    y = red * r + (1 - red - blue) * g + blue * b
    color = torch.stack(((b - y) / (2 - 2 * blue), (r - y) / (2 - 2 * red)), 1)
    color = F.avg_pool2d(color, (2, 1))
    color = F.pad(color, (1, 1, 0, 0), mode="replicate")
    color = (color[..., :-2] + 2 * color[..., 1:-1] + color[..., 2:])[..., ::2] / 4
    low, high, wide = (16, 219, 224) if limited else (0, 255, 255)
    return (y * high + low).round().clamp(0, 255).byte(), (color * wide + 128).round().clamp(0, 255).byte()


class Upscaler:
    def __init__(self, job: dict, source, device: str):
        import torch
        from spandrel import ModelLoader
        torch.set_grad_enabled(False)
        self.torch, self.job, self.source, self.device = torch, job, source, device
        states = []
        for name, digest in job["weights"]:
            data = Path(name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError(f"Modèle abîmé : {Path(name).name} n'a pas l'empreinte attendue.")
            found = torch.load(name, map_location="cpu", weights_only=True)
            states.append(found.get("params_ema") or found.get("params") or found)
        state = states[0]
        if len(states) == 2:  # débruitage : mélange du modèle et de sa version « wdn », comme l'outil officiel
            part = job["denoise"]
            state = {key: part * value + (1 - part) * states[1][key] for key, value in state.items()}
        self.model = ModelLoader(device="cpu").load_from_state_dict(state)
        if self.model.scale != job["scale"]:
            raise RuntimeError(f"Échelle {self.model.scale} au lieu de {job['scale']}.")
        self.half = device == "cuda"
        self.model.to(device).eval()
        self.model.half() if self.half else self.model.float()
        self.grid = tuple(job["grid"])
        self.full_precision = 0  # images refaites en précision complète

    def pass_model(self, image):
        columns, rows = self.grid
        if columns == rows == 1:
            return self.model(image)
        scale, (high, wide) = self.job["scale"], image.shape[-2:]
        width, across = spans(wide, columns, self.job["margin"])
        height, down = spans(high, rows, self.job["margin"])
        whole = self.torch.empty((1, 3, high * scale, wide * scale), dtype=image.dtype, device=image.device)
        for top, y1, y2 in down:
            for left, x1, x2 in across:
                part = self.model(image[:, :, top:top + height, left:left + width])
                whole[:, :, y1 * scale:y2 * scale, x1 * scale:x2 * scale] = \
                    part[:, :, (y1 - top) * scale:(y2 - top) * scale, (x1 - left) * scale:(x2 - left) * scale]
        return whole

    def resize(self, image):
        high, wide = self.job["height"], self.job["width"]
        if tuple(image.shape[-2:]) == (high, wide):
            return image
        return self.torch.nn.functional.interpolate(image, (high, wide), mode="bicubic", align_corners=False,
                                                    antialias=high < image.shape[-2] or wide < image.shape[-1])

    def sane(self, image, before) -> bool:
        """Ni image noire, ni valeur impossible, ni couleur partie ailleurs."""
        a, b = before.float().mean().item(), image.float().mean().item()
        return abs(a - b) < 0.15 and not (b < 0.01 and a > 0.03)  # faux aussi pour NaN

    def __call__(self, raw: bytes):
        torch = self.torch
        pixels = torch.frombuffer(bytearray(raw), dtype=torch.uint8).view(1, self.source.height, self.source.width, 3)
        image = pixels.to(self.device).permute(0, 3, 1, 2)
        image = (image.half() if self.half else image.float()) / 255
        large = self.resize(self.pass_model(image)).clamp(0, 1)
        if not self.sane(large, image):
            if not self.half:
                raise RuntimeError("Le modèle rend une image noire ou abîmée.")
            self.model.float()
            large = self.resize(self.pass_model(image.float())).clamp(0, 1)
            self.model.half()
            self.full_precision += 1
            if not self.sane(large, image):
                raise RuntimeError("Le modèle rend une image noire ou abîmée, même en précision complète.")
        if self.job["keep_colors"]:  # luminance du modèle, couleurs de la source agrandies sans lui
            red, blue = WEIGHTS[self.source.color["matrix"]]
            share = torch.tensor([red, 1 - red - blue, blue], device=self.device).view(1, 3, 1, 1)
            plain = self.resize(image.float())
            large = plain + ((large.float() - plain) * share).sum(1, keepdim=True)
            large = large.clamp(0, 1)
        y, color = luma_chroma(large, self.source.color["matrix"], self.source.color["range"] != "pc")
        return memoryview(torch.cat((y.flatten(), color.flatten())).cpu().numpy())


def note_prepared(job: dict, seconds: float, version: str):
    """Retient que la carte connaît cette taille d'image. Le réglage lui-même est gardé par ROCm, au même endroit."""
    path = Path(job["registry"])
    try:
        known = json.loads(path.read_text())
    except (OSError, ValueError):
        known = {}
    if known.get("torch") != version:
        known = {"torch": version, "sizes": {}}
    known["sizes"].setdefault(job["key"], round(seconds, 1))
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(known, indent=1))
    for file in path.parent.iterdir():  # les réglages de ROCm d'abord : la liste ne doit jamais les devancer
        if file.is_file():
            media.flush(file)
    media.settle(part, path)


class Worker:
    def __init__(self, device: str):
        self.device, self.key, self.model = device, None, None
        self.reader, self.reading, self.times = None, None, None

    def answer(self, job: dict) -> dict:
        began, start = time.monotonic(), None
        import torch
        if self.device == "cuda":
            if not torch.cuda.is_available():
                raise RuntimeError("PyTorch ne voit pas la carte graphique.")
            torch.cuda.reset_peak_memory_stats()
            # Au-delà, le pilote déborderait en RAM sans erreur : mieux vaut un manque de mémoire franc.
            free, total = torch.cuda.mem_get_info()
            torch.cuda.set_per_process_memory_fraction(
                min(1.0, max(0.01, (free + torch.cuda.memory_reserved() - 300_000_000) / total)))
        prepare = "prepare" in job
        source = media.Source(Path(), *job["prepare"], 1, 1, 0, "", "", 0, 0, False, False,
                              {"matrix": "bt709", "range": "tv"}) if prepare else media.probe(Path(job["source"]))
        key = [job[name] for name in ("weights", "denoise", "grid", "width", "height", "keep_colors")] + \
            [source.width, source.height, source.color]
        report = {"load_seconds": 0.0, "first_seconds": 0.0, "torch": torch.__version__}
        if key != self.key:
            self.key = self.model = None
            if self.device == "cuda":
                torch.cuda.empty_cache()
            self.model = Upscaler(job, source, self.device)
            start = time.monotonic()
            self.model(bytes(source.width * source.height * 3))  # une image noire : la première est toujours lente
            self.key = key
            report |= {"load_seconds": round(start - began, 2), "first_seconds": round(time.monotonic() - start, 2)}
            if self.device == "cuda":
                note_prepared(job, report["first_seconds"], torch.__version__)
        if not prepare:
            report |= self.chunk(job, source)
        if self.device == "cuda":
            report["vram_reserved"] = torch.cuda.max_memory_reserved()
        return report

    def chunk(self, job: dict, source) -> dict:
        begin, count, before = job["first"], job["frames"], self.model.full_precision
        reading = [job["source"], media.fingerprint(source.path)]
        if reading != self.reading or not self.reader or self.reader.at != begin:
            self.close()
            if reading != self.reading:
                self.times = media.Timeline.load(Path(job["times"]), source.path)
                if self.times is None:
                    raise RuntimeError("Le relevé des images manque.")
                self.reading = reading
            self.reader = media.Reader(source, self.times, begin, media.rgb_filter(source), source.width * source.height * 3)
        began, last = time.monotonic(), 0.0

        def progress(done):
            nonlocal last
            if time.monotonic() - last > 0.3 or done == count:
                last = time.monotonic()
                say("IMAGES", done)
        try:
            media.render(self.reader, self.times, begin, begin + count, (job["width"], job["height"]), job["encoder"],
                         Path(job["out"]), self.model, progress, job.get("room", 0))
        except BaseException:
            self.close()
            raise
        return {"seconds": round(time.monotonic() - began, 2), "full_precision_frames": self.model.full_precision - before}

    def close(self):
        if self.reader:
            self.reader.close()
        self.reader = None


def main(folder: Path, device: str = "cuda"):
    worker, number = Worker(device), 1
    while True:
        request = folder / f"demande-{number}.json"
        while not request.exists():
            time.sleep(0.02)
        try:
            report = {"status": "done"} | worker.answer(json.loads(request.read_text()))
        except Exception as error:
            name = type(error).__name__
            report = {"status": "memory" if name == "OutOfMemoryError" else "disk" if name == "DiskFull" else "error",
                      "error": str(error)}
            if report["status"] == "memory":
                worker.key = worker.model = None
            traceback.print_exc()
        part = folder / "reponse.part"
        part.write_text(json.dumps(report, ensure_ascii=False))
        os.replace(part, folder / f"reponse-{number}.json")
        number += 1


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
