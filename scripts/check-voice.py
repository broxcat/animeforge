#!/usr/bin/env python3
"""Éprouve sur la carte les composants de la page Voix : séparation, locuteurs, entraînement, inférence (AF-28).

.venv/bin/python scripts/check-voice.py ESSAI [ESSAI...]

Essais, dans l'ordre : arbre preparer arret entrainer musique melange separer locuteurs convertir.

Ce fichier sert deux fois. Lancé avec le Python d'AnimeForge, il prend le verrou, contrôle la VRAM, lance chaque
programme sous la protection thermique et mesure. Lancé avec `--travail`, il est le programme lui-même, dans
l'environnement ~/voix/separation. Applio est lancé tel quel, par ses propres scripts, dans ~/voix/applio.
"""

import csv
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

VOIX = Path.home() / "voix"
MODELS = Path("/srv/models/voix")
OUT = Path("/srv/projects/af28-essai")
LIBRI = OUT / "sources/LibriSpeech/dev-clean"
CODE = VOIX / "applio-code"
JOURNAL = OUT / os.environ.get("VOIX_JOURNAUX", "journaux")
LOGS = OUT / "applio"  # dossiers d'entraînement d'Applio
NAME, TARGET, OTHER = "cible", "84", "1988"  # locuteur appris, locuteur à convertir : deux femmes
HELD = 10  # phrases de chaque locuteur jamais montrées à l'entraînement
RATE = 48000
SLICES = (2, 8, 14, 20)  # époques atteintes à la fin de chaque tranche
ROFORMERS = ("vocals_mel_band_roformer.ckpt", "model_bs_roformer_ep_317_sdr_12.9755.ckpt")
TRAIN = 24_000_000_000  # VRAM libre exigée : pic mesuré de 23,6 Go sur la carte, fond compris, et 0,4 de marge
MUSIC = ("instrumental anime soundtrack, warm strings, piano, light drums, electric bass, emotional, cinematic", 28)


def phrases(speaker: str) -> list[Path]:
    return sorted((LIBRI / speaker).rglob("*.flac"))


# ---------------------------------------------------------------- côté AnimeForge : lancer, protéger, mesurer

def launcher(names: list[str]):
    from mesure import TimedComfy, lock, power_cap
    from thermique import Record

    from animeforge import thermal, vram
    from animeforge.config import Settings
    from animeforge.engines.base import Engine, TemperatureUnknown

    guard, comfy = thermal.guard(), TimedComfy()

    class Group:
        """Un programme et tous ses enfants, retrouvés par la marque qu'ils héritent dans leur environnement."""

        def __init__(self, mark: str):
            self.mark, self.main, self.seen = mark, None, set()

        def pids(self) -> list[int]:
            found = vram.our_processes().get(self.mark, [])
            self.seen.update(found)
            return found

        def aim(self) -> int | None:
            """Prochain processus à tuer : ceux qui tiennent la carte d'abord. Le gardien en tue un par relevé."""
            dying = set(guard.dying.values())
            alive = [pid for pid in self.pids() if pid not in dying]
            return min(alive, key=lambda pid: (not vram.clients(pid), pid), default=None)

        def start(self, command, log, env, cwd):
            self.main = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", *map(str, command)], cwd=cwd,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                         env={**os.environ, **env, vram.MARK: self.mark})

        def kill(self):
            """Seulement ce que ce script a lancé : la marque est à nous et à cet essai."""
            end = time.monotonic() + 20
            while (left := self.pids()) and time.monotonic() < end:
                for pid in left:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                time.sleep(0.1)
            if left:
                raise SystemExit(f"processus encore vivants : {left}")

    class Program(Engine):
        """Le strict nécessaire pour passer par l'arbitre du GPU."""

        def __init__(self, name: str, needed: int):
            self.model, self.needed, self.group = f"voix-{name}", needed, Group(f"voix-{name}-{os.getpid()}")

        def load(self):
            comfy.reclaim()
            vram.require_vram(self.needed, self.model)

        def unload(self):
            self.group.kill()

        def run(self, job):
            raise NotImplementedError

    class Session:
        def __init__(self, arbiter, record):
            self.arbiter, self.record = arbiter, record

        def ready(self, name):
            queue = comfy.json("queue")
            if queue["queue_running"] or queue["queue_pending"]:
                raise SystemExit("REFUS : ComfyUI calcule déjà")
            self.write({"avant": name, "heure": thermal.now_text(), "power1_cap_watts": power_cap(),
                        "file_comfyui": 0, "vram_libre": vram.read_vram().free})

        def program(self, name, command, needed=0, env=None, cwd=None, during=None, before=None):
            """Lance un programme comme une seule unité protégée et rend ses mesures."""
            self.ready(name)
            engine = Program(name, needed)
            group, log = engine.group, JOURNAL / f"{name}.log"
            self.record.plan, self.record.phase = name, "calcul"
            peak = {"vram_carte": 0, "vram_programme": 0, "deborde": 0, "occupation": [], "processus": 0}
            tries, series = [], []  # écrits à la fin : le disque peut bloquer pendant une sauvegarde

            def work():
                if before:
                    before()
                started, spill, due, trouble = time.monotonic(), None, 0.0, None
                tries.append(started)
                with open(log, "ab") as out:
                    out.write(f"\n### {thermal.now_text()} {' '.join(map(str, command))}\n".encode())
                    out.flush()
                    guard.check()
                    group.start(command, out, env or {}, cwd)
                while True:
                    code, alive = group.main.poll(), group.pids()
                    if code is not None and not alive:
                        break  # jamais avant : le gardien doit pouvoir tuer jusqu'au dernier enfant
                    if code is not None and time.monotonic() > (due := due or time.monotonic() + 30):
                        group.kill()
                    if not trouble:
                        try:
                            guard.check()  # voit aussi un gardien bloqué
                        except (thermal.CutOff, TemperatureUnknown) as error:
                            trouble = error, time.monotonic()
                    elif time.monotonic() - trouble[1] > 2:  # le gardien tue ; s'il tarde, finir le travail
                        group.kill()
                    peak["vram_carte"] = max(peak["vram_carte"], vram.read_vram().used)
                    tables = [vram.clients(pid) for pid in alive]
                    held = sum(vram._bytes(info, "drm-resident-vram") for table in tables for info in table.values())
                    lost = sum(vram.spilled(pid) for pid in alive)
                    peak["vram_programme"], peak["deborde"] = max(peak["vram_programme"], held), max(peak["deborde"], lost)
                    peak["processus"] = max(peak["processus"], len(alive))
                    series.append(f"{name},{time.monotonic() - started:.1f},{vram.read_vram().used},{held},{lost}\n")
                    if held > 100_000_000:
                        peak["occupation"].append(int((vram.DEVICE / "gpu_busy_percent").read_text()))
                    if lost <= vram.SPILL_TOLERANCE:
                        spill = None
                    elif time.monotonic() - (spill := spill or time.monotonic()) > 5:
                        group.kill()
                        raise vram.spill_shortage(lost, name)
                    if during:
                        during(group, alive, held)
                    time.sleep(0.1)
                if trouble:
                    raise trouble[0]
                guard.check()
                if code:
                    raise RuntimeError(f"{name} a échoué ({code}) : voir {log}")
                return time.monotonic() - started

            def restart(cancelled):
                group.kill()

            stopped, cuts, since = guard.stopped, guard.cuts, time.time()
            self.arbiter.use(engine)
            try:
                seconds = guard.unit(work, lambda: group.aim, restart)
            finally:
                self.arbiter.release()
                self.record.phase = "repos"
                with open(JOURNAL / "vram.csv", "a") as file:
                    file.writelines(series)
            busy = peak.pop("occupation")
            rows = [row for row in self.rows() if row["t"] >= since - 1]
            result = {"essai": name, "heure": thermal.now_text(), "secondes": round(seconds, 1), **peak,
                      "occupation_moyenne": round(sum(busy) / len(busy)) if busy else 0,
                      "watts_max": max((row["watts"] for row in rows), default=0),
                      "point_chaud_max": max((row["junction_max"] for row in rows), default=0),
                      "pause_secondes": round(guard.stopped - stopped, 1), "coupures": guard.cuts - cuts,
                      "lancements": len(tries), "processus_vus": len(group.seen)}
            self.write(result)
            return result

        def rows(self):
            from thermique import load
            self.record.settle()
            return load(JOURNAL / "thermique.csv")

        @staticmethod
        def write(line: dict):
            with open(JOURNAL / "mesures.jsonl", "a") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
            print("  " + json.dumps(line, ensure_ascii=False), flush=True)

        def worker(self, name, *args, needed=0, **options):
            return self.program(name, [VOIX / "separation/bin/python", __file__, "--travail", *args], needed,
                                env=caches() | {"PYTHONPATH": ""}, **options)

        def applio(self, name, script, *args, needed=0, env=None, **options):
            return self.program(name, [VOIX / "applio/bin/python", script, *args], needed, cwd=CODE,
                                env=caches() | (env or {}), **options)

        # --- essais

        def arbre(self):
            """Sans la carte : un parent et ses enfants, dans d'autres sessions, meurent-ils tous ?"""
            script = ("import subprocess,sys,time\n"
                      "for _ in range(4): subprocess.Popen(['sleep','15'],start_new_session=True)\n"
                      "time.sleep(15)")
            self.cut("arbre", lambda during: self.program("arbre", [sys.executable, "-c", script], during=during),
                     lambda alive, held: len(alive) >= 5)

        def cut(self, name, launch, ripe):
            """Abaisse le seuil de coupure sous la température du moment, puis chronomètre la mort du groupe."""
            state, events = {}, []

            def during(group, alive, held):
                if "avant" not in state and ripe(alive, held):
                    state.update(avant=len(alive), vram=held)
                    guard.limits = thermal.Limits(stop=30, cool=thermal.Limits().cool)

            def hear(event):
                events.append((time.monotonic(), event["evenement"]))
                if "attente" in event["evenement"]:  # le programme est mort, ses enfants aussi
                    marks = [name for name in vram.our_processes() if name.startswith("voix-")]
                    state.update(reste=len(marks), carte=vram.read_vram().used)
                    guard.limits = thermal.Limits()
            guard.listeners.append(hear)
            try:
                result = launch(during)
            finally:
                guard.listeners.remove(hear)
                guard.limits = thermal.Limits()
            decided = next(at for at, text in events if text.startswith("coupure décidée"))
            dead = [at for at, text in events if text.endswith("terminé")]
            self.write({"essai": f"{name} : coupure", "processus_avant": state["avant"],
                        "vram_programme_avant": state["vram"], "tues": sum("SIGKILL" in text for _, text in events),
                        "processus_apres": state["reste"], "vram_carte_apres": state["carte"],
                        "secondes_jusqu_au_dernier_mort": round(max(dead) - decided, 2),
                        "lancements": result["lancements"]})

        def preparer(self):
            """Données d'un locuteur, découpage, hauteur de voix et ContentVec."""
            for folder in (OUT / "voix-cible", LOGS / NAME):
                if folder.exists():
                    raise SystemExit(f"REFUS : {folder} existe déjà")
            (OUT / "voix-cible").mkdir()
            for path in phrases(TARGET)[:-HELD]:
                shutil.copy2(path, OUT / "voix-cible")
            LOGS.mkdir(exist_ok=True)
            for name in ("mute", "reference"):
                if not (LOGS / name).exists():
                    (LOGS / name).symlink_to(CODE / "logs" / name)
            self.applio("applio-decoupe", "rvc/train/preprocess/preprocess.py", LOGS / NAME, OUT / "voix-cible", RATE,
                        8, "Automatic", "False", 3.0, 0.3, "none")
            self.applio("applio-extraction", "rvc/train/extract/extract.py", LOGS / NAME, "rmvpe", 8, "0", RATE,
                        "contentvec", "None", 2, needed=6_000_000_000)

        def slice(self, total, name=None, during=None, env=None, model=NAME):
            pre, keep = MODELS / "applio/pretraineds/hifi-gan", LOGS / model / "sauvegarde"
            files = ("G_2333333.pth", "D_2333333.pth", "config.json")

            def before():
                """Une coupure peut tomber pendant l'écriture d'une sauvegarde : repartir de la précédente, entière."""
                if keep.exists():
                    for file in files:
                        (LOGS / model / file).unlink(missing_ok=True)
                        if (keep / file).exists():
                            shutil.copy2(keep / file, LOGS / model / file)
            shutil.rmtree(keep, ignore_errors=True)
            keep.mkdir()
            for file in files:
                if (LOGS / model / file).exists():
                    shutil.copy2(LOGS / model / file, keep / file)
            return self.applio(name or f"entrainement-{total}", "rvc/train/train.py", model, 2, total,
                               pre / "f0G48k.pth", pre / "f0D48k.pth", "0", 8, RATE, "True", "False", "False",
                               "False", "HiFi-GAN", "False", needed=TRAIN, during=during, before=before,
                               env={"PYTHONPATH": str(VOIX / "temoin")} | (env or {}))

        def arret(self):
            """Première tranche : coupée une fois en plein calcul, puis refaite."""
            self.cut("entrainement", lambda during: self.slice(SLICES[0], during=during),
                     lambda alive, held: held > 4_000_000_000 and len(alive) >= 6)

        def entrainer(self):
            for total in SLICES[1:]:
                self.slice(total)
            self.applio("applio-index", "rvc/train/process/extract_index.py", LOGS / NAME, "Auto")
            self.pertes()

        def pertes(self):
            self.applio("pertes", __file__, "--travail", "pertes")

        @staticmethod
        def copy(model, *without):
            """Mêmes données sous un autre nom : l'entraînement déjà mesuré reste intact."""
            if not (LOGS / model).exists():
                shutil.copytree(LOGS / NAME, LOGS / model, ignore=shutil.ignore_patterns(
                    f"{NAME}_*.pth", "*.index", "eval", "sauvegarde", *without))
                listing = LOGS / model / "filelist.txt"
                listing.write_text(listing.read_text().replace(f"/{NAME}/", f"/{model}/"))
            return model

        def reprise(self):
            """Une tranche de plus, avec trois sauvegardes : le relevé de température a-t-il encore des trous ?"""
            total = SLICES[-1] + 6
            self.slice(total, "reprise", model=self.copy("cible-reprise"))
            times = [row["t"] for row in self.rows() if row["plan"] == "reprise"]
            self.write({"essai": "reprise : relevé", "lignes": len(times),
                        "plus_grand_trou_secondes": max(b - a for a, b in zip(times, times[1:]))})

        def dilatees(self):
            """Convolutions dilatées sur cette carte : mesure directe, puis deux époques avec le contournement forcé."""
            self.applio("convolutions", __file__, "--travail", "convolutions", needed=6_000_000_000,
                        env={"PYTHONPATH": str(CODE)})
            model = self.copy("cible-force", "G_*.pth", "D_*.pth")
            self.slice(2, "entrainement-force", env={"VOIX_FORCE": "1"}, model=model)

        def musique(self):
            """60 s de musique par ACE-Step 1.5 dans ComfyUI, réglages du modèle fourni avec ComfyUI."""
            tags, seed = MUSIC
            node = lambda kind, **inputs: {"class_type": kind, "inputs": inputs}
            workflow = {
                "model": node("CheckpointLoaderSimple", ckpt_name="ace_step_1.5_turbo_aio.safetensors"),
                "shift": node("ModelSamplingAuraFlow", model=["model", 0], shift=3.0),
                "text": node("TextEncodeAceStepAudio1.5", clip=["model", 1], tags=tags, lyrics="[instrumental]",
                             seed=seed, bpm=100, duration=60.0, timesignature="4", language="en",
                             keyscale="E minor", generate_audio_codes=True, cfg_scale=2.0, temperature=0.85,
                             top_p=0.9, top_k=0, min_p=0.0),
                "zero": node("ConditioningZeroOut", conditioning=["text", 0]),
                "latent": node("EmptyAceStep1.5LatentAudio", seconds=60.0, batch_size=1),
                "sampler": node("KSampler", model=["shift", 0], positive=["text", 0], negative=["zero", 0],
                                latent_image=["latent", 0], seed=seed, steps=8, cfg=1.0, sampler_name="euler",
                                scheduler="simple", denoise=1.0),
                "decode": node("VAEDecodeAudio", samples=["sampler", 0], vae=["model", 2]),
                "output": node("PreviewAudio", audio=["decode", 0])}
            self.ready("musique")
            self.record.plan, self.record.phase = "musique", "calcul"
            comfy.check(workflow)
            comfy.reclaim()
            vram.require_vram(14_000_000_000, "ACE-Step 1.5")
            started, since = time.monotonic(), time.time()
            try:
                entry = comfy.run(workflow)
                (OUT / "musique.flac").write_bytes(comfy.file(entry, "output", "audio"))
            finally:
                seconds = time.monotonic() - started
                comfy.free()
                self.record.phase = "repos"
            rows = [row for row in self.rows() if row["t"] >= since - 1]
            self.write({"essai": "musique", "secondes": round(seconds, 1),
                        "point_chaud_max": max(row["junction_max"] for row in rows)})

        def melange(self):
            self.worker("melange", "melange")

        def separer(self):
            for file in ROFORMERS:
                self.worker(f"separation-{file.split('_')[0]}", "separer", file, needed=8_000_000_000)

        def locuteurs(self):
            self.worker("locuteurs", "locuteurs", needed=3_000_000_000)

        def convertir(self):
            """Phrases d'un autre locuteur, jamais vues, une par lancement ; puis toutes jugées par ECAPA."""
            weights = max((LOGS / NAME).glob(f"{NAME}_{SLICES[-1]}e_*.pth"), key=lambda path: path.stat().st_mtime)
            (OUT / "conversion").mkdir(exist_ok=True)
            for number, path in enumerate(phrases(OTHER)[-3:], 1):
                self.applio(f"inference-{number}", "rvc/infer/infer.py", "--input-path", path, "--output-path",
                            OUT / f"conversion/{path.stem}-converti.wav", "--pth-path", weights, "--index-path",
                            LOGS / NAME / f"{NAME}.index", needed=6_000_000_000)
            self.worker("ressemblance", "ressemblance")

    def caches() -> dict:
        """Tout ce que ces programmes écrivent à côté reste sous ~/voix. Le mandataire mort interdit internet."""
        dead = {name: "http://127.0.0.1:9" for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}
        return dead | {"XDG_CACHE_HOME": str(VOIX / "caches"), "XDG_CONFIG_HOME": str(VOIX / "caches/config"),
                       "HF_HUB_OFFLINE": "1", "APPLIO_CONFIG_DIR": str(VOIX / "applio-config"),
                       "MIOPEN_USER_DB_PATH": str(VOIX / "caches/miopen"),
                       "MIOPEN_CUSTOM_CACHE_DIR": str(VOIX / "caches/miopen"), "APPLIO_LOGS_DIR": str(LOGS),
                       "PYTHONUNBUFFERED": "1", "NUMBA_CACHE_DIR": str(VOIX / "caches/numba")}

    JOURNAL.mkdir(parents=True, exist_ok=True)
    arbiter = lock(Settings().gpu_lock)
    try:
        with Record(JOURNAL / "thermique.csv", Session.write) as record:
            session = Session(arbiter, record)
            for name in names:
                print(f"{thermal.now_text()} {name}", flush=True)
                getattr(session, name)()
    finally:
        arbiter.__exit__(None, None, None)


# ---------------------------------------------------------------- côté ~/voix/separation : les calculs

def say(**line):
    """Résultat d'un calcul : dans le journal du programme et dans resultats.jsonl."""
    text = json.dumps(line, ensure_ascii=False)
    print(text, flush=True)
    with open(JOURNAL / "resultats.jsonl", "a") as file:
        file.write(text + "\n")


def ratio(found, true) -> tuple[float, float]:
    """SDR et SI-SDR, en dB, sur la moyenne des deux voies."""
    import numpy as np
    size = min(len(found), len(true))
    found, true = (np.asarray(x[:size], "float64").reshape(size, -1).mean(1) for x in (found, true))
    level = lambda good, bad: round(float(10 * np.log10((good ** 2).sum() / (bad ** 2).sum())), 2)
    scaled = true * (found @ true) / (true @ true)
    return level(true, found - true), level(scaled, found - scaled)


def convolutions():
    """Convolution dilatée, native et réécrite par Applio, selon la précision et le mode de recherche de MIOpen."""
    import torch
    import rvc.lib.zluda as patch  # pose MIOPEN_FIND_MODE=2 et choisit lui-même
    active = torch.nn.functional.conv1d is not patch._conv1d
    for kind in (torch.float32, torch.bfloat16):
        x = torch.randn(8, 512, 2048, device="cuda", dtype=kind)
        w = torch.randn(512, 512, 3, device="cuda", dtype=kind)
        spent = {}
        for label, call in (("dilatation 1", lambda: patch._conv1d(x, w, None, 1, 1, 1)),
                            ("dilatation 3", lambda: patch._conv1d(x, w, None, 1, 3, 3)),
                            ("dilatation 3 reecrite", lambda: patch._conv1d_phases(x, w, None, 3, 3, 1))):
            for _ in range(5):
                call()
            torch.cuda.synchronize()
            began = time.perf_counter()
            for _ in range(20):
                call()
            torch.cuda.synchronize()
            spent[label] = round((time.perf_counter() - began) * 50, 3)
        say(essai="convolutions", precision=str(kind), millisecondes=spent, contournement_choisi=active,
            mode_miopen=os.environ.get("MIOPEN_FIND_MODE"), appareil=torch.cuda.get_device_name())


def melange():
    """60 s de voix et de musique, à puissance égale ; les deux pistes d'origine sont gardées."""
    import librosa
    import numpy as np
    import soundfile as sf
    rate, size = 44100, 60 * 44100
    parts = []
    for path in phrases("1272"):
        parts += [sf.read(path)[0], np.zeros(8000)]
        if sum(map(len, parts)) > 60 * 16000:
            break
    voice = librosa.resample(np.concatenate(parts), orig_sr=16000, target_sr=rate)[:size]
    voice = np.stack([voice, voice], 1)
    music, own = sf.read(OUT / "musique.flac", always_2d=True)
    music = librosa.resample(music.T, orig_sr=own, target_sr=rate).T[:size]
    music = np.pad(music, ((0, size - len(music)), (0, 0)))
    music *= np.sqrt((voice ** 2).mean() / (music ** 2).mean())
    gain = 0.9 / np.abs(voice + music).max()
    for name, track in (("voix", voice), ("musique", music), ("melange", voice + music)):
        sf.write(OUT / f"{name}.wav", track * gain, rate, "FLOAT")
    say(essai="melange", secondes_voix=60, frequence_musique=own, avant_voix=ratio(voice + music, voice),
        avant_musique=ratio(voice + music, music))


def separer(file: str):
    import soundfile as sf
    import torch
    from audio_separator.separator import Separator
    true = {name: sf.read(OUT / f"{name}.wav", always_2d=True)[0] for name in ("voix", "musique", "melange")}
    folder = OUT / f"separation-{file.split('_')[0]}"
    began = time.monotonic()
    machine = Separator(model_file_dir=str(MODELS / "separation"), output_dir=str(folder), output_format="WAV",
                        normalization_threshold=1.0)
    machine.load_model(file)
    loading = time.monotonic() - began
    weights = next(machine.model_instance.model_run.parameters())
    for turn in (1, 2):
        torch.cuda.reset_peak_memory_stats()
        began = time.monotonic()
        found = machine.separate(str(OUT / "melange.wav"), {"Vocals": f"voix-{turn}", "Instrumental": f"musique-{turn}",
                                                            "Other": f"musique-{turn}"})
        torch.cuda.synchronize()
        seconds, scores = time.monotonic() - began, {}
        for name in ("voix", "musique"):
            track = next((folder / each for each in found if each.startswith(name)), None)
            if track:
                sound, rate = sf.read(track, always_2d=True)
                assert rate == 44100
                scores[name] = {"avant": ratio(true["melange"], true[name]), "apres": ratio(sound, true[name])}
        say(essai="separation", modele=file, passage=turn, chargement=round(loading, 1), secondes=round(seconds, 1),
            appareil=str(weights.device), poids=str(weights.dtype), precision=str(machine.effective_precision),
            vram_torch=torch.cuda.max_memory_allocated(), sdr_et_si_sdr=scores, fichiers=found)


def ecapa(device: str):
    from speechbrain.inference.speaker import EncoderClassifier
    folder = str(MODELS / "ecapa")
    return EncoderClassifier.from_hparams(source=folder, savedir=str(VOIX / "caches/ecapa"),
                                          overrides={"pretrained_path": folder}, run_opts={"device": device})


def prints(model, sounds) -> list:
    import numpy as np
    import torch
    found = []
    for sound in sounds:
        with torch.no_grad():
            vector = model.encode_batch(torch.tensor(sound, dtype=torch.float32)[None])[0, 0].cpu().numpy()
        found.append(vector / np.linalg.norm(vector))
    return found


def locuteurs():
    """Trois locuteurs à la suite, ordre mêlé : silero-vad découpe, ECAPA et un regroupement disent qui parle."""
    from itertools import permutations

    import numpy as np
    import soundfile as sf
    import torch
    from silero_vad import get_speech_timestamps, load_silero_vad
    from sklearn.cluster import AgglomerativeClustering
    voice = load_silero_vad()
    for label, people in (("deux femmes, un homme", ("1462", "3853", "251")),
                          ("trois hommes", ("422", "652", "2902"))):
        order = [(person, path) for person in people for path in phrases(person)[:10]]
        random.Random(28).shuffle(order)
        parts, truth, at = [], [], 0
        for person, path in order:
            sound = sf.read(path)[0]
            truth.append((at, at + len(sound), people.index(person)))
            parts += [sound, np.zeros(6400)]
            at += len(sound) + 6400
        sound = np.concatenate(parts).astype("float32")
        who = np.full(len(sound), -1)
        for start, end, person in truth:
            who[start:end] = person
        began = time.monotonic()
        spans = [(span["start"], span["end"]) for span in
                 get_speech_timestamps(torch.from_numpy(sound), voice, sampling_rate=16000)]
        cutting = time.monotonic() - began
        pieces, vectors, spent = [sound[a:b] for a, b in spans], {}, {}
        for device in ("cpu", "cuda"):
            model = ecapa(device)
            prints(model, pieces[:1])
            began = time.monotonic()
            vectors[device] = np.stack(prints(model, pieces))
            spent[device] = round(time.monotonic() - began, 2)
        groups = AgglomerativeClustering(n_clusters=3, metric="cosine", linkage="average").fit_predict(vectors["cuda"])
        guess = np.full(len(sound), -1)
        for (start, end), group in zip(spans, groups):
            guess[start:end] = group
        both = (who >= 0) & (guess >= 0)
        wrong = min(float((np.array(names)[guess[both]] != who[both]).mean()) for names in permutations(range(3)))
        say(essai="locuteurs", cas=label, duree=round(len(sound) / 16000, 1), phrases=len(truth), morceaux=len(spans),
            parole_attribuee_au_mauvais=round(wrong, 4), phrases_non_detectees=sum(
                not (guess[a:b] >= 0).any() for a, b, _ in truth),
            part_des_phrases_hors_decoupe=round(float(((who >= 0) & (guess < 0)).sum() / (who >= 0).sum()), 4),
            part_des_silences_prise_pour_parole=round(float((guess[who < 0] >= 0).mean()), 4),
            morceaux_a_cheval=sum(len(set(who[a:b]) - {-1}) > 1 for a, b in spans), vad_secondes=round(cutting, 2),
            ecapa_secondes=spent, ecart_processeur_carte=float(np.abs(vectors["cpu"] - vectors["cuda"]).max()))


def pertes():
    """Pertes écrites par Applio à chaque époque."""
    import math

    from tensorboard.backend.event_processing.event_accumulator import EventAccumulator
    table = {}
    for path in sorted((LOGS / NAME / "eval").glob("events*")):
        events = EventAccumulator(str(path), size_guidance={"scalars": 0}).Reload()
        for tag in events.Tags()["scalars"]:
            for event in events.Scalars(tag):
                table.setdefault(event.step, {})[tag] = event.value
    keys = sorted({key for row in table.values() for key in row})
    with open(JOURNAL / "pertes.csv", "w", newline="") as file:
        writer = csv.DictWriter(file, ["pas", *keys])
        writer.writeheader()
        writer.writerows({"pas": step, **row} for step, row in sorted(table.items()))
    for key in ("loss/g/total", "loss/g/mel", "loss/d/adv"):
        values = [round(row[key], 3) for _, row in sorted(table.items()) if key in row]
        say(essai="pertes", nom=key, valeurs=values, finies=all(map(math.isfinite, values)),
            differentes=len(set(values)))


def ressemblance():
    """Cosinus ECAPA avec la voix cible, avant et après conversion, et durée gardée. Sur processeur : plus rapide ici, et plus frais."""
    import librosa
    import numpy as np
    import soundfile as sf
    model = ecapa("cpu")
    read = lambda path: librosa.load(path, sr=16000)[0]
    held = prints(model, map(read, phrases(TARGET)[-HELD:]))
    source = prints(model, map(read, phrases(OTHER)[:HELD]))
    mean = lambda rows: np.mean(rows, 0) / np.linalg.norm(np.mean(rows, 0))
    target, other = mean(held), mean(source)
    same = [float(row @ mean([each for each in held if each is not row])) for row in held]
    say(essai="reperes", cible_avec_elle_meme=[round(min(same), 3), round(float(np.mean(same)), 3)],
        cible_avec_l_autre=round(float(target @ other), 3))
    for path in phrases(OTHER)[-3:]:
        out = OUT / f"conversion/{path.stem}-converti.wav"
        before, after = prints(model, [read(path), read(out)])
        shutil.copy2(path, OUT / "conversion")
        say(essai="conversion", phrase=path.stem, cible_avant=round(float(before @ target), 3),
            cible_apres=round(float(after @ target), 3), source_avant=round(float(before @ other), 3),
            source_apres=round(float(after @ other), 3), duree_avant=round(sf.info(path).duration, 3),
            duree_apres=round(sf.info(out).duration, 3), frequence=sf.info(out).samplerate,
            crete=round(float(np.abs(sf.read(out)[0]).max()), 3))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--travail"]:
        globals()[sys.argv[2]](*sys.argv[3:])
    elif len(sys.argv) > 1:
        launcher(sys.argv[1:])
    else:
        print(__doc__)
