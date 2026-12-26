"""Sécurité thermique du banc : relevé des capteurs, seuils d'arrêt et de pause, puis analyse du relevé.

Seuils demandés par Lucas pour le point chaud (junction ; le pilote donne 110 °C comme limite critique) :
- 109 °C ou plus, une seule mesure : arrêt du banc ;
- 106 °C ou plus pendant 30 s de suite : pause après le plan en cours, jusqu'à repasser sous 70 °C.
Capteurs illisibles ou relevé bloqué : arrêt aussi, jamais de calcul à l'aveugle.
ComfyUI ne s'interrompt qu'entre deux étapes : l'arrêt réel peut suivre la décision d'une étape (31 s mesurées).
"""

import csv
import statistics
import threading
import time
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from animeforge.vram import DEVICE

STOP, HOT, HOT_SECONDS, COOL = 109, 106, 30, 70
TICK = 0.1  # le point chaud est lu 10 fois par seconde ; le relevé complet est écrit chaque seconde
BLIND = 3  # secondes sans mesure tolérées
GAP = 30
FIELDS = ("heure", "plan", "phase", "junction", "junction_max", "edge", "mem", "watts", "sclk_mhz", "mclk_mhz",
          "ventilateur")
FILES = {"edge": ("temp1", 1000), "junction": ("temp2", 1000), "mem": ("temp3", 1000),
         "sclk_mhz": ("freq1", 1_000_000), "mclk_mhz": ("freq2", 1_000_000), "ventilateur": ("fan1", 1)}
LABELS = {"temp1": "edge", "temp2": "junction", "temp3": "mem", "freq1": "sclk", "freq2": "mclk"}


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Sensors:
    """Capteurs hwmon d'amdgpu. Toute valeur absente ou absurde lève OSError ou ValueError."""

    def __init__(self, device: Path = DEVICE):
        folders = list(device.glob("hwmon/hwmon*"))
        if len(folders) != 1:
            raise OSError(f"capteurs introuvables dans {device}")
        self.folder = folders[0]
        for name, label in LABELS.items():
            if (found := (self.folder / f"{name}_label").read_text().strip()) != label:
                raise ValueError(f"{name} mesure {found}, pas {label}")

    def junction(self) -> float:
        value = int((self.folder / "temp2_input").read_text()) / 1000
        if not 0 < value < 150:
            raise ValueError(f"point chaud absurde : {value} °C")
        return value

    def read(self) -> dict[str, float]:
        values = {key: int((self.folder / f"{name}_input").read_text()) / unit
                  for key, (name, unit) in FILES.items()}
        values["watts"] = int((self.folder / "power1_average").read_text()) / 1_000_000
        return values


class Guard(threading.Thread):
    """Relève les capteurs jusqu'à `close()`. `reason` dit pourquoi le banc doit s'arrêter, `hot` demande une pause."""

    def __init__(self, path: Path, sensors: Sensors, tick: float = TICK):
        super().__init__(daemon=True)
        self.path, self.sensors, self.tick = path, sensors, tick
        self.plan = self.phase = ""
        self.fault: str | None = None
        self.hot = False
        self.last = sensors.junction()
        self.seen = self.valid = time.monotonic()
        self.hot_since: float | None = None
        self.over = threading.Event()

    def reason(self) -> str | None:
        """Appelé par le banc : voit aussi un relevé bloqué ou mort."""
        if not self.fault and time.monotonic() - self.seen > BLIND + 2:
            self.fault = "le relevé de température ne répond plus"
        return self.fault

    def judge(self, junction: float):
        """Chaque mesure du point chaud : une seule suffit pour arrêter."""
        self.last = junction
        if junction >= STOP and not self.fault:
            self.fault = f"point chaud à {junction:.0f} °C pendant {self.plan or 'la préparation'} ({self.phase})"

    def judge_second(self, highest: float, now: float):
        """Maximum de la seconde écoulée : 30 secondes de suite au-dessus du seuil demandent une pause."""
        if highest < HOT:
            self.hot_since = None
            return
        if self.hot_since is None:
            self.hot_since = now
        if now - self.hot_since >= HOT_SECONDS:
            self.hot = True

    def run(self):
        try:
            cut = self.path.exists() and self.path.stat().st_size and not self.path.read_bytes().endswith(b"\n")
            new = not self.path.exists() or not self.path.stat().st_size
            with open(self.path, "a", newline="") as file:
                if cut:
                    file.write("\n")
                writer = csv.DictWriter(file, FIELDS)
                if new:
                    writer.writeheader()
                self.follow(writer, file)
        except Exception as error:  # écriture impossible, par exemple
            self.fault = self.fault or f"relevé de température interrompu : {error}"

    def follow(self, writer, file):
        due, highest = time.monotonic(), 0.0
        while not self.over.wait(self.tick):
            now = time.monotonic()
            try:
                junction = self.sensors.junction()
                self.judge(junction)
                highest = max(highest, junction)
                if now >= due:
                    values = self.sensors.read()
                    self.judge_second(max(highest, values["junction"]), now)
                    writer.writerow({key: round(value, 1) for key, value in values.items()}
                                    | {"heure": stamp(), "plan": self.plan, "phase": self.phase,
                                       "junction_max": max(highest, values["junction"])})
                    file.flush()
                    due, highest = max(due + 1, now + 0.5), 0.0
                self.valid = now
            except (OSError, ValueError) as error:
                if now - self.valid >= BLIND and not self.fault:
                    self.fault = f"capteurs illisibles : {error}"
            self.seen = time.monotonic()

    def close(self):
        self.over.set()
        self.join()


def cool_down(guard: Guard, halted, note, limit: float = 3600, sleep=time.sleep) -> float:
    """Attend de repasser sous 70 °C et note la pause. Rend sa durée."""
    begin, started, first, phase = stamp(), time.monotonic(), guard.last, guard.phase
    guard.phase = "pause"
    print(f"pause : point chaud à {first:.0f} °C, reprise sous {COOL} °C", flush=True)
    finished = False
    try:
        while guard.last >= COOL and not halted() and time.monotonic() - started < limit:
            sleep(0.5)
        finished = guard.last < COOL
    finally:
        spent = time.monotonic() - started
        guard.phase, guard.hot, guard.hot_since = phase, False, None
        note({"pause": {"debut": begin, "fin": stamp(), "secondes": round(spent, 1), "avant": first,
                        "apres": guard.last, "reprise": finished}})
    return spent


def load(path: Path) -> list[dict]:
    """Relevé complet. Une ligne coupée par un arrêt brutal est ignorée."""
    rows = []
    try:
        with open(path, newline="") as file:
            for row in csv.DictReader(file):
                try:
                    rows.append({key: row[key] if key in ("plan", "phase") else float(row[key])
                                 for key in FIELDS[1:]}
                                | {"t": datetime.fromisoformat(row["heure"]).timestamp()})
                except (TypeError, ValueError):
                    continue
    except FileNotFoundError:
        pass
    return rows


def elapsed(rows: list[dict]) -> float:
    """Durée couverte par le relevé, sans les trous entre deux lancements."""
    return sum(step for a, b in zip(rows, rows[1:]) if 0 <= (step := b["t"] - a["t"]) <= 10)


def mean(rows, key):
    return statistics.fmean(row[key] for row in rows)


def analyse(rows: list[dict], order: list[str]) -> list[str]:
    """Fréquence selon la chaleur, à phase égale, et écart entre point chaud et moyenne."""
    if not rows:
        return ["Aucun relevé."]
    text = ["| Phase | Secondes | Point chaud moyen / max | Moyenne de la carte, max | Mémoire, max | Puissance "
            "moyenne | Fréquence moyenne | Ventilateur, max |", "|---|---|---|---|---|---|---|---|"]
    for phase in sorted({row["phase"] for row in rows if row["phase"]}):
        part = [row for row in rows if row["phase"] == phase]
        text.append(f"| {phase} | {len(part)} | {mean(part, 'junction'):.0f} / "
                    f"{max(r['junction_max'] for r in part):.0f} °C | {max(r['edge'] for r in part):.0f} °C | "
                    f"{max(r['mem'] for r in part):.0f} °C | {mean(part, 'watts'):.0f} W | "
                    f"{mean(part, 'sclk_mhz'):.0f} MHz | {max(r['ventilateur'] for r in part):.0f} tr/min |")
    text += ["", "Fréquence de calcul à phase égale, première étape de chaque modèle (chargement) écartée :", ""]
    for phase in ("HIGH", "LOW"):
        part = [row for row in rows if row["phase"] == phase and row["plan"] in order]
        plans = [name for name in order if any(row["plan"] == name for row in part)]
        if len(plans) < 2:
            text.append(f"- {phase} : pas assez de plans.")
            continue
        third = max(1, len(plans) // 3)
        begin, end = ([row for row in part if row["plan"] in names] for names in (plans[:third], plans[-third:]))
        before, later = mean(begin, "sclk_mhz"), mean(end, "sclk_mhz")
        change = f" ({(later / before - 1) * 100:+.1f} %)" if before else ""
        text.append(
            f"- {phase}, {third} premiers plans puis {third} derniers : {before:.0f} puis {later:.0f} MHz{change} ; "
            f"point chaud {mean(begin, 'junction'):.1f} puis {mean(end, 'junction'):.1f} °C ; puissance "
            f"{mean(begin, 'watts'):.0f} puis {mean(end, 'watts'):.0f} W.")
        ranges = []
        for low, high in ((0, 90), (90, 95), (95, 100), (100, 103), (103, 106), (106, 200)):
            inside = [row for row in part if low <= row["junction"] < high]
            if len(inside) >= 10:
                ranges.append(f"{low} à {high} °C : {mean(inside, 'sclk_mhz'):.0f} MHz, "
                              f"{mean(inside, 'watts'):.0f} W ({len(inside)} s)")
        text.append(f"  Par tranche de point chaud : {' ; '.join(ranges) or 'trop peu de mesures'}.")
        try:
            text.append(f"  Corrélation entre point chaud et fréquence : "
                        f"{statistics.correlation([r['junction'] for r in part], [r['sclk_mhz'] for r in part]):+.2f} "
                        "(-1 : la fréquence baisse quand la chaleur monte ; 0 : aucun lien).")
        except statistics.StatisticsError:
            pass
    gaps = [row["junction"] - row["edge"] for row in rows]
    top = max(range(len(gaps)), key=gaps.__getitem__)
    streak = max((sum(1 for _ in run) for over, run in groupby(gap > GAP for gap in gaps) if over), default=0)
    above = [gap for gap in gaps if gap > GAP]
    text += ["", f"Écart entre point chaud et moyenne au même instant : {gaps[top]:.0f} °C au plus "
             f"({rows[top]['junction']:.0f} contre {rows[top]['edge']:.0f} °C, {rows[top]['plan']}, "
             f"{rows[top]['phase']}). Au-dessus de {GAP} °C pendant {len(above)} s sur {len(gaps)} "
             f"({len(above) / len(gaps) * 100:.0f} %), {streak} s de suite au plus"
             + (f" ; alors {statistics.fmean(above):.0f} °C en moyenne." if above else "."),
             f"Point chaud à {HOT} °C ou plus : {sum(r['junction_max'] >= HOT for r in rows)} s."]
    return text
