"""Relevé thermique d'un banc dans un fichier CSV, puis son analyse.

La surveillance, la pause et la coupure sont dans animeforge/thermal.py et protègent tous les calculs ; ici, le
gardien est seulement écouté. Chaque ligne du relevé dit quel plan et quelle phase étaient en cours.

Le fil du gardien n'écrit jamais ici : il dépose, un autre fil écrit. Pendant une grosse sauvegarde, ajouter une
ligne sur le même disque peut prendre plus de 10 s (AF-28), et le gardien était aveugle d'autant.
"""

import csv
import queue
import statistics
import threading
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from animeforge.thermal import Guard, Limits, guard

HOT, COOL = Limits().hot, Limits().cool
GAP = 30
FIELDS = ("heure", "plan", "phase", "junction", "junction_max", "edge", "mem", "watts", "sclk_mhz", "mclk_mhz",
          "ventilateur")


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Record:
    """À utiliser avec `with` : écrit une ligne par seconde. `note` reçoit les pauses et les coupures, un peu après,
    dans le fil qui écrit et dans l'ordre du relevé.

    `failed` dit pourquoi le relevé ne s'écrit plus : un banc sans relevé doit s'arrêter.
    `columns` ajoute des colonnes, dont le banc met les dernières valeurs dans `extra` : le gardien ne les lit pas.
    """

    def __init__(self, path: Path, note=lambda line: None, watch: Guard | None = None, columns=()):
        self.path, self.note, self.guard = path, note, watch or guard()
        self.columns, self.extra = columns, {}
        self.plan = self.phase = self.interrupted = ""
        self.failed: str | None = None
        self.waiting: queue.SimpleQueue = queue.SimpleQueue()  # (fonction, valeur) à traiter hors du fil du gardien

    def __enter__(self):
        cut = self.path.exists() and self.path.stat().st_size and not self.path.read_bytes().endswith(b"\n")
        new = not self.path.exists() or not self.path.stat().st_size
        self.file = open(self.path, "a", newline="")
        if cut:
            self.file.write("\n")
        self.writer = csv.DictWriter(self.file, [*FIELDS, *self.columns])
        if new:
            self.writer.writeheader()
        self.thread = threading.Thread(target=self.empty, name="relevé", daemon=True)
        self.thread.start()
        self.guard.recorder = self.write
        self.guard.listeners.append(self.hear)
        self.holding = self.guard.watching()  # relevé continu, même entre deux calculs
        try:
            self.holding.__enter__()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *error):
        self.holding.__exit__(*error)
        self.close()

    def close(self):
        self.guard.recorder = None
        self.guard.listeners.remove(self.hear)
        self.waiting.put(None)
        self.thread.join()  # tout ce qui est relevé est écrit
        self.file.close()

    def write(self, values: dict, highest: float):
        """Appelé par le gardien : aucun disque ici, l'heure est celle de la mesure."""
        self.waiting.put((self.save, {key: round(value, 1) for key, value in values.items()}
                          | {"heure": stamp(), "plan": self.plan, "phase": self.phase, "junction_max": highest}
                          | self.extra))

    def empty(self):
        while (item := self.waiting.get()) is not None:
            act, value = item
            try:
                act(value)
            except Exception as error:  # disque plein, par exemple
                self.failed = f"relevé de température interrompu : {error}"

    def settle(self):
        """Attend que tout ce qui a été relevé jusqu'ici soit écrit. Jamais depuis le gardien."""
        done = threading.Event()
        self.waiting.put((lambda _: done.set(), None))
        done.wait()

    def save(self, row: dict):
        self.writer.writerow(row)
        self.file.flush()

    def hear(self, event: dict):
        if "secondes" in event:  # fin d'une attente
            self.phase = self.interrupted
            pause = {"debut": event["debut"], "fin": event["heure"], "secondes": event["secondes"],
                     "avant": event["avant"], "apres": event["degres"], "reprise": event["reprise"],
                     "cause": event["cause"]}
            self.waiting.put((self.note, {"pause": pause}))
        elif "debut" in event:
            self.interrupted, self.phase = self.phase, "pause"
        else:
            self.waiting.put((self.note, {"thermique": event | {"plan": self.plan, "phase": self.phase}}))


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
