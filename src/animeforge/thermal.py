"""Protection thermique commune à tous les calculs : relevé du point chaud, pause, coupure et reprise.

Seuils fixés par Lucas pour le point chaud (junction ; limite critique du pilote : 110 °C) :
- 109 °C ou plus sur 3 relevés de suite, à 10 relevés par seconde : le processus qui calcule est tué tout de suite ;
- 106 °C ou plus pendant 30 s de suite : pause avant l'unité de calcul suivante (image, vidéo, requête au LLM).
Dans les deux cas, reprise après 30 s de suite sous 70 °C : un seul relevé à 70 °C ou plus, ou un capteur muet, remet
le compte à zéro. L'unité coupée est refaite entière. Capteurs illisibles pendant 3 s : coupure et panne générale,
jamais de calcul à l'aveugle.

`Comfy.run` et `LlamaServer.request` passent par `Guard.unit` : aucun calcul ne peut éviter la protection, et ceux qui
les appellent n'ont rien à faire. Seul le processus désigné par ces deux clients est tué. Tant qu'une coupure n'a pas
été suivie du refroidissement, tout processus qu'ils désignent est tué, même apparu après la décision.
"""

import logging
import os
import select
import signal
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from animeforge.engines.base import Cancelled, Overheated, PowerUnsafe, TemperatureUnknown
from animeforge.vram import DEVICE

log = logging.getLogger("animeforge.thermal")
WATTS = 272  # limite de puissance exigée par Lucas le 27/12/2026
TICK = 0.1
BLIND = 3  # secondes sans mesure tolérées
GAP = 1  # secondes : au-delà entre deux relevés, on ne sait plus si la carte est restée froide
LINGER = 60  # le relevé continue entre deux calculs rapprochés, puis s'arrête
FILES = {"edge": ("temp1", 1000), "junction": ("temp2", 1000), "mem": ("temp3", 1000),
         "sclk_mhz": ("freq1", 1_000_000), "mclk_mhz": ("freq2", 1_000_000), "ventilateur": ("fan1", 1)}
LABELS = {"temp1": "edge", "temp2": "junction", "temp3": "mem", "freq1": "sclk", "freq2": "mclk"}


class CutOff(RuntimeError):
    """Le calcul en cours a été coupé. `Guard.unit` la rattrape et refait l'unité."""


@dataclass(frozen=True)
class Limits:
    """Les valeurs par défaut sont celles de Lucas. D'autres valeurs ne servent qu'aux essais."""

    stop: float = 109
    readings: int = 3  # relevés de suite
    hot: float = 106
    hot_seconds: float = 30
    cool: float = 70
    cool_seconds: float = 30
    cuts: int = 3  # coupures de suite d'une même unité avant la panne générale
    wait: float = 3600  # refroidissement le plus long accepté, en secondes, sans compter `cool_seconds`


class Sensors:
    """Capteurs hwmon d'amdgpu. Toute valeur absente ou absurde lève OSError ou ValueError."""

    def __init__(self, device: Path | None = None):
        device = device or DEVICE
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


def power_cap(folder: Path | None = None) -> float:
    """Limite de puissance de la carte, en watts. Au-dessus de 272 W, ou illisible : rien ne doit partir."""
    try:
        watts = int(((folder or Sensors().folder) / "power1_cap").read_text()) / 1_000_000
    except (OSError, ValueError) as failure:
        raise PowerUnsafe(f"Limite de puissance illisible ({failure}) : aucun calcul n'est lancé.") from failure
    if not 0 < watts <= WATTS:
        raise PowerUnsafe(f"Carte limitée à {watts:.0f} W, {WATTS} W au plus : aucun calcul n'est lancé.")
    return watts


def now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Guard:
    """Un fil relève le point chaud pendant les calculs et tue lui-même le processus désigné.

    `listeners` reçoivent chaque événement, un dictionnaire avec `heure`, `evenement` et `degres` ; au début d'une
    attente s'y ajoute `debut`, à sa fin `secondes`, `cause`, `avant` et `reprise`.
    `recorder`, s'il est donné, reçoit chaque seconde toutes les mesures et le plus haut point chaud de la seconde.
    `stopped` compte les secondes passées en pause ou à refroidir, `cuts` les coupures.
    """

    def __init__(self, sensors: Sensors | None = None, limits: Limits = Limits(), tick: float = TICK,
                 clock=time.monotonic):
        self.sensors, self.limits, self.tick, self.clock = sensors, limits, tick, clock
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self.over = threading.Event()
        self.targets: dict[object, object] = {}
        self.listeners, self.recorder = [], None
        self.last = 0.0
        self.seen = self.valid = self.idle = self.clock()
        self.above = 0
        self.hot_since: float | None = None
        self.hot = False  # une pause est due avant la prochaine unité
        self.cool_since: float | None = None
        self.cool_for = -1.0  # secondes de suite sous le seuil de reprise ; négatif si le dernier relevé n'y est pas
        self.cut: str | None = None  # cause de la coupure, tant que la reprise n'est pas faite
        self.fault: str | None = None  # mesure impossible
        self.killer = threading.Lock()  # jamais gardé pendant une lecture de capteur ni un écouteur
        self.dying: dict[int, int] = {}  # pidfd et PID des processus dont la mort est attendue
        self.stopped, self.cuts = 0.0, 0

    # --- ce qu'utilisent les clients de ComfyUI et de llama-server

    def unit(self, work, aim, restart, cancelled=None, paused=None):
        """Exécute `work`, refait en entier après une coupure.

        `aim()` prépare la cible : une fonction qui rend le PID vérifié à tuer, ou None s'il n'existe plus.
        `restart(cancelled)` remet le moteur en service après une coupure. `paused(cause, degrés)` est appelé pendant
        l'attente, avec « pause » ou « coupure », puis avec None à la reprise.
        """
        cuts = 0
        while True:
            self._rest(restart, cancelled, paused)
            try:
                with self.watching(aim()):
                    return work()
            except Cancelled:
                raise
            except Exception as error:
                if self.fault:
                    raise self._unknown() from error
                if not self.cut:
                    raise
                cuts += 1
                if cuts >= self.limits.cuts:
                    raise Overheated(
                        f"La carte graphique surchauffe : calcul coupé {cuts} fois de suite ({self.cut}). "
                        "Vérifie son refroidissement avant de relancer.") from error

    def check(self):
        """À appeler avant et pendant un calcul : lève si la carte est coupée, ou le relevé bloqué ou mort."""
        self._check_readings()
        if self.cut:
            raise CutOff(f"calcul coupé : {self.cut}")

    def _check_readings(self):
        if not self.fault and self.clock() - self.seen > BLIND + 2:
            self._blind("le relevé ne répond plus")
        if self.fault:
            raise self._unknown()

    def _unknown(self) -> TemperatureUnknown:
        return TemperatureUnknown(
            "La température de la carte graphique est illisible : le calcul est arrêté par sécurité. Réessaie ; si "
            f"l'erreur revient, redémarre le container. Détail : {self.fault}.")

    @contextmanager
    def watching(self, target=None):
        """Relève la température pendant le bloc. Refuse de commencer si le point chaud n'est pas lisible."""
        token = object()
        with self.lock:
            running = self.thread is not None and self.thread.is_alive()
            if not running or self.fault:
                self._first_reading()
            self.targets[token] = target
            if not running:
                self.over.clear()
                self.thread = threading.Thread(target=self._follow, name="température", daemon=True)
                self.thread.start()
        try:
            yield self
        finally:
            with self.lock:
                del self.targets[token]
                self.idle = self.clock()

    def close(self):
        self.over.set()
        if self.thread:
            self.thread.join()

    # --- pause et refroidissement

    def _rest(self, restart, cancelled, paused):
        if not self.hot and not self.cut:
            return
        cause = "coupure" if self.cut else "pause"
        begin, debut, before, done = self.clock(), now_text(), None, False
        try:
            with self.watching():
                before = self.last
                self._tell(f"{cause} : attente de {self.limits.cool_seconds:g} s de suite sous {self.limits.cool:g} °C",
                           debut=debut)
                while self.cool_for < self.limits.cool_seconds:
                    self._check_readings()
                    if cancelled and cancelled():
                        raise Cancelled("demande annulée")
                    if self.clock() - begin > self.limits.wait + self.limits.cool_seconds:
                        raise Overheated(f"La carte graphique reste à {self.last:.0f} °C après "
                                         f"{self.limits.wait / 60:.0f} minutes de pause, sans tenir "
                                         f"{self.limits.cool_seconds:g} s de suite sous {self.limits.cool:g} °C. "
                                         "Vérifie son refroidissement.")
                    if paused:
                        paused(cause, self.last)
                    time.sleep(min(0.5, 5 * self.tick))
                if self.cut:
                    self._tell(f"carte refroidie, {self.cool_for:.0f} s de suite sous {self.limits.cool:g} °C : "
                               "remise en service du moteur")
                    restart(cancelled)
                self.hot, self.hot_since, self.cut, done = False, None, None, True
        finally:
            spent = self.clock() - begin
            self.stopped += spent
            self._tell(f"reprise après {cause}" if done else f"{cause} interrompue", secondes=round(spent, 1),
                       cause=cause, debut=debut, avant=before, reprise=done)
            if paused:
                paused(None, self.last)

    # --- relevé

    def _first_reading(self):
        try:
            self.sensors = self.sensors or Sensors()
            self.last = self.sensors.junction()
        except (OSError, ValueError) as error:
            self.fault = f"capteurs illisibles, {error}"
            raise self._unknown() from error
        self.seen = self.valid = self.clock()
        self.above, self.hot_since, self.fault = 0, None, None
        self._warm()

    def _follow(self):
        due, highest = self.clock(), 0.0
        while not self.over.wait(self.tick):
            now = self.clock()
            with self.lock:
                if not self.targets and now - self.idle > LINGER:
                    self.thread = None
                    return
            try:
                junction = self.sensors.junction()
                self._cooling(junction, now)
                self.valid = now
                self._judge(junction)
                highest = max(highest, junction)
                if now >= due:
                    values = self.sensors.read() if self.recorder else {"junction": junction}
                    highest = max(highest, values["junction"])
                    self._cooling(values["junction"], now)
                    self._judge_second(highest, now)
                    if self.recorder:
                        self.recorder(values, highest)
                    due, highest = max(due + 1, now + 0.5), 0.0
            except (OSError, ValueError) as error:
                if self.valid != now:  # point chaud non lu : rien ne dit que la carte est froide
                    self._warm()
                if now - self.valid >= BLIND and not self.fault:
                    self._blind(f"capteurs illisibles, {error}")
            except Exception as error:  # sans relevé, plus aucune protection : couper
                log.exception("relevé de température")
                self._blind(f"relevé interrompu, {error}")
            self._kill()
            self.seen = self.clock()

    def _warm(self):
        self.cool_since, self.cool_for = None, -1.0

    def _cooling(self, junction: float, now: float):
        """Compte les secondes de suite sous le seuil de reprise, relevé par relevé."""
        if junction >= self.limits.cool:
            self._warm()
            return
        if self.cool_since is None or now - self.valid > GAP:
            self.cool_since = now
        self.cool_for = now - self.cool_since

    def _judge(self, junction: float):
        """Chaque relevé du point chaud."""
        self.last = junction
        self.above = self.above + 1 if junction >= self.limits.stop else 0
        if self.above < self.limits.readings or self.cut:
            return
        if not self._stop(f"point chaud à {junction:.0f} °C, {self.above} relevés de suite"):
            self.hot = True  # rien ne calcule pour nous : la prochaine unité attendra

    def _judge_second(self, highest: float, now: float):
        """Maximum de la seconde écoulée : 30 secondes de suite au-dessus du seuil demandent une pause."""
        if highest < self.limits.hot:
            self.hot_since = None
            return
        if self.hot_since is None:
            self.hot_since = now
        if now - self.hot_since >= self.limits.hot_seconds and not self.hot:
            self.hot = True
            self._tell(f"{self.limits.hot:g} °C ou plus depuis {self.limits.hot_seconds:g} s : pause après ce calcul")

    def _blind(self, reason: str):
        self.fault = reason
        self._stop(reason)

    # --- coupure

    def _stop(self, reason: str) -> bool:
        """Coupe s'il y a quelque chose à couper : tue d'abord, raconte ensuite."""
        with self.lock:
            if self.cut or not any(self.targets.values()):
                return bool(self.cut)
            self.cut = reason  # avant de tuer : le client saura pourquoi sa connexion tombe
            self.cuts += 1
        self._kill(self._event(f"coupure décidée : {reason}"))
        return True

    def _kill(self, *events: dict):
        """Tant que la coupure est posée, tue toute cible vivante, puis note les morts. Appelable de deux fils."""
        events = list(events)
        with self.killer:
            with self.lock:
                targets = [target for target in self.targets.values() if target] if self.cut else []
            for target in targets:
                try:
                    pid = target()
                    if pid is None or pid in self.dying.values():
                        continue
                    handle = os.pidfd_open(pid)
                    try:
                        if target() != pid:  # le numéro a pu être repris par un autre processus
                            continue
                        signal.pidfd_send_signal(handle, signal.SIGKILL)
                        self.dying[handle], handle = pid, None
                        events.append(self._event(f"SIGKILL envoyé au processus {pid}"))
                    finally:
                        if handle is not None:
                            os.close(handle)
                except ProcessLookupError:
                    pass
                except Exception as error:  # nouvel essai au relevé suivant
                    events.append(self._event(f"coupure impossible, nouvel essai : {error}"))
            for handle, pid in list(self.dying.items()):
                if select.select([handle], [], [], 0)[0]:  # lisible dès que le processus est mort
                    del self.dying[handle]
                    os.close(handle)
                    events.append(self._event(f"processus {pid} terminé"))
        for event in events:
            self._publish(event)

    def _event(self, text: str, **more) -> dict:
        return {"heure": now_text(), "evenement": text, "degres": self.last, **more}

    def _tell(self, text: str, **more):
        self._publish(self._event(text, **more))

    def _publish(self, event: dict):
        log.warning("carte graphique, %.0f °C : %s", event["degres"], event["evenement"])
        for listener in self.listeners:
            try:
                listener(event)
            except Exception:
                log.exception("événement thermique non transmis")


_guard = Guard()


def guard() -> Guard:
    """Le gardien du processus : un seul relevé pour tous les moteurs."""
    return _guard
