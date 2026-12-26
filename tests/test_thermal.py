"""Protection thermique, sans carte ni ComfyUI : faux capteurs, et de vrais petits processus à tuer."""

import os
import signal
import subprocess
import threading
import time

import pytest

from animeforge import comfy as comfy_module
from animeforge import thermal
from animeforge.comfy import Comfy, ComfyDown, ComfyError, is_service
from animeforge.engines.base import Cancelled, Overheated, TemperatureUnknown
from animeforge.gpu import GpuArbiter
from animeforge.pipeline import is_general
from animeforge.thermal import Guard, Limits, Sensors

ABSENT = 2**30  # aucun processus ne porte ce numéro


class Heat:
    """Capteurs simulés. `value` est le point chaud ; une exception y est levée."""

    value = 50.0

    def junction(self):
        if isinstance(self.value, Exception):
            raise self.value
        return self.value

    def read(self):
        return {"junction": self.junction(), "edge": 60.0, "mem": 75.0, "watts": 340.0, "sclk_mhz": 2400.0,
                "mclk_mhz": 1249.0, "ventilateur": 1500.0}


@pytest.fixture(autouse=True)
def heat(monkeypatch):
    """Remplace la carte et le service ComfyUI. Importé par les autres tests des moteurs."""
    fake = Heat()
    fake.guard = Guard(fake, Limits(cool_seconds=0.03), tick=0.01)
    monkeypatch.setattr(thermal, "_guard", fake.guard)
    monkeypatch.setattr(comfy_module, "service_pid", lambda: ABSENT)
    monkeypatch.setattr(comfy_module, "is_service", lambda pid, port: True)
    monkeypatch.setattr(comfy_module, "service_processes", lambda: [])
    yield fake
    fake.guard.close()


@pytest.fixture
def events(heat):
    seen = []
    heat.guard.listeners.append(seen.append)
    return lambda: [event["evenement"] for event in seen]


@pytest.fixture
def victim():
    made = []

    def start():
        made.append(subprocess.Popen(["sleep", "60"]))
        return made[-1]
    yield start
    for process in made:
        process.kill()
        process.wait()


def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "rien ne s'est passé"
        time.sleep(0.005)


def compute(process):
    """Un calcul : dure tant que son processus vit, puis échoue comme une connexion perdue."""
    process.wait(10)
    raise ConnectionError("connexion perdue")


def test_defaults_are_the_agreed_limits():
    assert Limits() == Limits(stop=109, readings=3, hot=106, hot_seconds=30, cool=70, cool_seconds=30, cuts=3, wait=3600)
    assert thermal.TICK == 0.1 and thermal.BLIND == 3


def test_three_readings_in_a_row_are_needed(heat, victim):
    guard, process = heat.guard, victim()
    guard.targets["calcul"] = lambda: process.pid  # sans le fil du relevé
    for degrees in (109, 110, 108, 109, 109, 108.9):
        guard._judge(degrees)
    assert not guard.cut
    for degrees in (109, 109, 109):
        guard._judge(degrees)
    assert "109 °C, 3 relevés de suite" in guard.cut
    assert process.wait(5) == -signal.SIGKILL


def test_pause_needs_thirty_seconds_in_a_row(heat):
    guard = heat.guard
    for second in range(30):
        guard._judge_second(106, second)
    guard._judge_second(105, 30)  # une seconde plus fraîche : le compte repart de zéro
    for second in range(31, 61):
        guard._judge_second(108, second)
    assert not guard.hot
    guard._judge_second(106, 61)
    assert guard.hot and not guard.cut


def test_cut_then_cooled_then_done_again(heat, victim, events):
    """Le processus est tué sans attendre le client, et le travail est refait en entier sous 70 °C."""
    guard, runs, restarts, told = heat.guard, [], [], []

    def work():
        runs.append(heat.value)
        if len(runs) == 1:
            heat.value = 112.0
            compute(process)
        return "image"

    def paused(cause, degrees):
        told.append((cause, degrees))
        if len(told) == 2:
            heat.value = 70.0  # ne suffit pas : il faut repasser dessous
        elif len(told) == 5:
            heat.value = 69.0

    process = victim()
    assert guard.unit(work, lambda: lambda: process.pid, restarts.append, paused=paused) == "image"
    assert process.returncode == -signal.SIGKILL
    assert runs == [50.0, 69.0] and len(restarts) == 1
    assert ("coupure", 70.0) in told and told[-1] == (None, 69.0)
    assert guard.cuts == 1 and not guard.cut and not guard.hot and guard.stopped > 0
    text = "\n".join(events())
    order = ["coupure décidée", "SIGKILL envoyé", f"processus {process.pid} terminé", "coupure : attente",
             "carte refroidie", "reprise après coupure"]
    assert all(part in text for part in order)
    assert text.index(order[0]) < text.index(order[1]) < text.index(order[4]) < text.index(order[5])


def test_three_cuts_in_a_row_are_a_general_failure(heat, victim):
    def work():
        process = heat.process = victim()
        heat.value = 111.0
        compute(process)

    def paused(cause, degrees):
        heat.value = 60.0

    with pytest.raises(Overheated, match="coupé 3 fois de suite") as error:
        heat.guard.unit(work, lambda: lambda: heat.process.pid, lambda cancelled: None, paused=paused)
    assert is_general(error.value) and heat.guard.cuts == 3


def test_pause_comes_before_the_next_unit_only(heat):
    guard, order = heat.guard, []

    def hot():
        guard.hot = True  # comme après 30 s
        heat.value = 107.0
        until(lambda: guard.last == 107)
        order.append("premier fini")

    def paused(cause, degrees):
        order.append(cause)
        heat.value = 60.0

    guard.unit(hot, lambda: None, None, paused=paused)
    guard.unit(lambda: order.append("second"), lambda: None, None, paused=paused)
    assert order[:2] == ["premier fini", "pause"] and order[-2:] == [None, "second"]
    assert not guard.hot and guard.cuts == 0


def test_cancel_works_during_a_pause_which_stays_due(heat):
    guard = heat.guard
    heat.value, guard.hot = 100.0, True
    began = time.monotonic()
    with pytest.raises(Cancelled):
        guard.unit(lambda: pytest.fail("calcul lancé"), lambda: None, None,
                   cancelled=lambda: time.monotonic() - began > 0.1)
    assert time.monotonic() - began < 2 and guard.hot


def test_card_that_never_cools_is_a_general_failure(heat):
    heat.guard.limits = Limits(wait=0.05, cool_seconds=0.03)
    heat.value, heat.guard.hot = 100.0, True
    with pytest.raises(Overheated, match="reste à 100 °C"):
        heat.guard.unit(lambda: pytest.fail("calcul lancé"), lambda: None, None)


def test_unreadable_sensors_cut_and_are_never_retried(heat, victim, monkeypatch):
    monkeypatch.setattr(thermal, "BLIND", 0.1)
    process, runs = victim(), []

    def work():
        runs.append(1)
        heat.value = OSError("capteur muet")
        compute(process)

    with pytest.raises(TemperatureUnknown, match="température .* illisible(.|\n)*capteur muet"):
        heat.guard.unit(work, lambda: lambda: process.pid, None)
    assert process.returncode == -signal.SIGKILL and len(runs) == 1
    with pytest.raises(TemperatureUnknown, match="est illisible"):
        heat.guard.unit(work, lambda: None, None)
    assert len(runs) == 1
    heat.value = 40.0  # les capteurs répondent de nouveau
    assert heat.guard.unit(lambda: "ok", lambda: None, lambda cancelled: None) == "ok"


def test_stuck_reading_is_seen_by_the_client(heat, victim):
    guard, process, gate, stuck = heat.guard, victim(), threading.Event(), threading.Event()

    def reading():
        stuck.set()
        gate.wait(20)
        return 50.0

    with guard.watching(lambda: process.pid):
        heat.junction = reading
        assert stuck.wait(10)  # le relevé est arrêté dans la lecture : il ne peut plus rajeunir `seen`
        guard.seen -= 60
        with pytest.raises(TemperatureUnknown, match="ne répond plus"):
            guard.check()
        assert process.wait(5) == -signal.SIGKILL
        gate.set()


def test_ordinary_error_is_not_retried(heat):
    runs = []

    def work():
        runs.append(1)
        raise ComfyError("mémoire")

    with pytest.raises(ComfyError, match="mémoire"):
        heat.guard.unit(work, lambda: None, None)
    assert len(runs) == 1


def test_heat_without_our_calculation_kills_nothing(heat):
    with heat.guard.watching():
        heat.value = 111.0
        until(lambda: heat.guard.hot)
    assert not heat.guard.cut and heat.guard.cuts == 0


def test_reading_goes_on_between_units_then_stops(heat, monkeypatch):
    monkeypatch.setattr(thermal, "LINGER", 0.1)
    heat.guard.unit(lambda: None, lambda: None, None)
    thread = heat.guard.thread
    assert thread.is_alive()
    until(lambda: not thread.is_alive())
    heat.guard.unit(lambda: None, lambda: None, None)
    assert heat.guard.thread is not thread


def test_missing_or_swapped_sensors_are_refused(tmp_path):
    folder = tmp_path / "hwmon" / "hwmon3"
    folder.mkdir(parents=True)
    for name, label in thermal.LABELS.items():
        (folder / f"{name}_label").write_text(label + "\n")
    (folder / "temp2_input").write_text("61000")
    assert Sensors(tmp_path).junction() == 61
    (folder / "temp2_input").write_text("0")
    with pytest.raises(ValueError, match="absurde"):
        Sensors(tmp_path).junction()
    (folder / "temp2_label").write_text("edge")
    with pytest.raises(ValueError, match="temp2"):
        Sensors(tmp_path)
    with pytest.raises(OSError):
        Sensors(tmp_path / "absent")


# Reprise : 30 s de suite sous 70 °C, avec les vraies valeurs et une horloge simulée

STEP = 0.125  # exact en binaire : 240 relevés font 30 s pile


class Script(Heat):
    """Chaque relevé du point chaud avance l'horloge et suit `plan(t)`, t en secondes depuis le début."""

    def __init__(self, plan):
        self.plan, self.now, self.read_at = plan, 0.0, []

    def clock(self):
        return self.now

    def junction(self):
        self.now += STEP
        value = self.plan(self.now)
        if isinstance(value, Exception):
            raise value
        self.read_at.append((self.now, value))
        return value


@pytest.fixture
def scripted():
    made = []

    def start(plan, **limits):
        sensors = Script(plan)
        guard = Guard(sensors, Limits(**limits), tick=0.0005, clock=sensors.clock)
        made.append(guard)
        return guard
    yield start
    for guard in made:
        guard.close()


def count(readings):
    """Donne au gardien des couples (seconde, degrés ou None si muet). Rend cool_for après chacun."""
    guard, found = Guard(Heat()), []
    for now, degrees in readings:
        if degrees is None:
            guard._warm()
        else:
            guard._cooling(degrees, now)
            guard.valid = now
        found.append(guard.cool_for)
    return found


def test_cool_time_is_counted_from_the_first_cold_reading():
    seconds = [n * STEP for n in range(241)]
    found = count([(t, 69.9) for t in seconds])
    assert found[-1] == 30 and max(found[:-1]) < 30  # 30 s pile, pas un relevé plus tôt


def test_a_reading_at_seventy_restarts_the_count():
    cold = [(n * STEP, 60) for n in range(233)]  # 29 s
    found = count([*cold, (29.125, 70), *((29.25 + n * STEP, 60) for n in range(241))])
    assert found[232] == 29 and found[233] < 0 and found[234] == 0
    assert found[-1] == 30 and max(found[:-1]) < 30


def test_silence_is_not_cold():
    cold = [(n * STEP, 60) for n in range(233)]
    assert count([*cold, (29.125, None), (29.25, 60)])[-1] == 0  # capteur muet
    assert count([*cold, (31.5, 60)])[-1] == 0  # relevé bloqué plus d'une seconde


def test_pause_lasts_thirty_cold_seconds(scripted):
    guard = scripted(lambda t: 90 if t < 5 else 65)
    guard.hot = True
    ended = []
    guard.unit(lambda: ended.append(guard.sensors.now), lambda: None, None)
    assert 35 <= ended[0] < 60 and guard.stopped >= 30 and not guard.hot


def test_rebound_after_29_seconds_starts_again(scripted):
    guard = scripted(lambda t: 90 if t < 5 or 34 <= t < 34.5 else 65)
    guard.hot = True
    ended = []
    guard.unit(lambda: ended.append(guard.sensors.now), lambda: None, None)
    assert ended[0] >= 64.5


def test_card_swinging_around_seventy_never_resumes(scripted):
    guard = scripted(lambda t: 71 if t % 20 < 1 else 66, wait=300)
    guard.hot = True
    with pytest.raises(Overheated, match="30 s de suite sous 70 °C"):
        guard.unit(lambda: pytest.fail("calcul lancé"), lambda: None, None)
    assert guard.sensors.now > 330 and guard.hot  # la pause reste due


def test_card_cold_at_the_last_moment_still_gets_its_thirty_seconds(scripted):
    guard = scripted(lambda t: 90 if t < 299 else 60, wait=300)
    guard.hot, done = True, []
    guard.unit(lambda: done.append(1), lambda: None, None)
    assert done and guard.stopped > 300


def test_short_silence_during_the_wait_starts_again(scripted):
    """Un capteur muet une demi-seconde ne coupe rien, mais ne compte pas comme froid."""
    guard = scripted(lambda t: OSError("muet") if 25 <= t < 25.5 else 90 if t < 2 else 60)
    guard.hot, ended = True, []
    guard.unit(lambda: ended.append(guard.sensors.now), lambda: None, None)
    assert ended[0] >= 55.5 and not guard.fault


def test_cancel_is_obeyed_during_the_cold_seconds(scripted):
    guard = scripted(lambda t: 90 if t < 2 else 60)
    guard.hot = True
    with pytest.raises(Cancelled):
        guard.unit(lambda: pytest.fail("calcul lancé"), lambda: None, None, cancelled=lambda: guard.cool_for > 5)
    assert guard.sensors.now < 32 and guard.hot


def test_every_cut_waits_for_thirty_cold_seconds(scripted, victim):
    """Trois coupures de suite : deux refroidissements complets, puis la panne générale."""
    guard, made, restarted = scripted(lambda t: 60), [], []
    script, hot = guard.sensors, []

    def work():
        made.append(victim())
        since = script.now
        hot.append(since)
        script.plan = lambda t: 111 if t < since + 3 else 60
        compute(made[-1])

    with pytest.raises(Overheated, match="coupé 3 fois de suite"):
        guard.unit(work, lambda: lambda: made[-1].pid if made and made[-1].poll() is None else None,
                   lambda cancelled: restarted.append(guard.cool_for))
    assert guard.cuts == 3 and len(restarted) == 2 and min(restarted) >= 30
    assert all(later - before >= 33 for before, later in zip(hot, hot[1:]))


# Quel processus peut être tué

def test_only_the_comfyui_service_can_be_cut(tmp_path):
    folder = tmp_path / "42"
    folder.mkdir()
    (folder / "cgroup").write_text("0::/system.slice/comfyui.service\n")
    (folder / "cmdline").write_bytes(b"python\0main.py\0--port\08188\0")
    assert is_service(42, 8188, tmp_path)
    assert not is_service(42, 9000, tmp_path)
    assert not is_service(43, 8188, tmp_path)
    (folder / "cgroup").write_text("0::/system.slice/autre-comfyui.service\n")
    assert not is_service(42, 8188, tmp_path)


def test_no_calculation_without_a_process_to_cut(heat, monkeypatch):
    client = Comfy("http://127.0.0.1:9")
    monkeypatch.setattr(client, "_run", lambda *args: pytest.fail("calcul lancé"))
    monkeypatch.setattr(comfy_module, "is_service", lambda pid, port: False)
    with pytest.raises(ComfyError, match="calcul refusé"):
        client.run({})
    monkeypatch.setattr(comfy_module, "service_pid", lambda: 0)
    with pytest.raises(ComfyDown, match="arrêté"):
        client.run({})


def test_a_pid_taken_by_another_program_is_left_alone(heat, victim):
    other = victim()
    answers = iter([other.pid, None])  # vérifié, puis disparu avant le signal
    heat.guard.targets["calcul"], heat.guard.cut = lambda: next(answers), "essai"
    heat.guard._kill()
    time.sleep(0.05)
    assert other.poll() is None


def test_lock_is_kept_during_a_pause(heat, tmp_path):
    """Pendant l'attente, aucun autre rendu ne peut prendre la carte."""
    from animeforge.gpu import lock_taken
    heat.value, heat.guard.hot, seen = 90.0, True, []

    def paused(cause, degrees):
        seen.append(lock_taken(tmp_path / "lock"))
        heat.value = 60.0

    with GpuArbiter(tmp_path / "lock"):
        heat.guard.unit(lambda: None, lambda: None, None, paused=paused)
    assert seen and all(seen)
    assert os.path.exists(tmp_path / "lock")


# Défauts trouvés au contrôle : chacun de ces tests échoue sur la première version.

def test_two_threads_may_cut_at_once(heat, victim, monkeypatch):
    """Relevé bloqué, vu par le client, puis débloqué : les deux fils coupent en même temps."""
    guard, crashes, opened, closed = heat.guard, [], [], []
    monkeypatch.setattr(threading, "excepthook", lambda args: crashes.append(args.exc_value))
    opening, closing = os.pidfd_open, os.close

    def slow(pid):
        handle = opening(pid)
        opened.append(handle)
        gate.set()  # la coupure a commencé : le relevé repart et veut couper aussi
        time.sleep(0.03)
        return handle

    monkeypatch.setattr(thermal.os, "pidfd_open", slow)
    monkeypatch.setattr(thermal.os, "close", lambda handle: (handle in opened and closed.append(handle),
                                                             closing(handle)))
    read = heat.junction

    def reading():
        if not gate.is_set():
            stuck.set()
            gate.wait(20)
        return read()

    for _ in range(5):
        process, gate, stuck = victim(), threading.Event(), threading.Event()
        gate.set()
        heat.junction = reading

        def work():
            gate.clear()
            assert stuck.wait(10)  # le relevé est arrêté dans la lecture : il ne peut plus rajeunir `seen`
            guard.seen -= 60
            guard.check()

        began = time.monotonic()
        with pytest.raises(TemperatureUnknown, match="ne répond plus"):
            guard.unit(work, lambda: lambda: process.pid if process.poll() is None else None, lambda cancelled: None)
        assert process.wait(5) == -signal.SIGKILL
        until(lambda: crashes or (guard.seen > began and not guard.dying and closed))
        assert not crashes and guard.thread.is_alive()
        assert len(opened) == len(closed) == 1  # un descripteur par processus, jamais fermé deux fois
        opened.clear()
        closed.clear()


def test_process_started_after_the_decision_is_killed_too(heat, victim):
    guard, made = heat.guard, []

    def work():
        if made:
            return "refait"
        heat.value = 111.0
        until(lambda: guard.cut)  # décidé alors que rien n'existe encore
        made.append(victim())
        compute(made[0])

    def paused(cause, degrees):
        heat.value = 60.0

    assert guard.unit(work, lambda: lambda: made[0].pid if made else None, lambda cancelled: None,
                      paused=paused) == "refait"
    assert made[0].returncode == -signal.SIGKILL and guard.cuts == 1


def test_nothing_is_sent_to_comfyui_after_the_decision(heat, monkeypatch):
    client, sent = Comfy("http://127.0.0.1:9"), []
    monkeypatch.setattr(client, "json", lambda path, body=None: sent.append(path))
    with heat.guard.watching(lambda: None):
        heat.guard.cut = "essai"
        for action in (lambda: client._run({}, None, None, None), lambda: setattr(client, "_inside", True) or client.free()):
            with pytest.raises(thermal.CutOff):
                action()
    assert not sent


def test_restarted_comfyui_is_the_one_to_cut(monkeypatch):
    """Service tombé puis relancé par systemd au milieu d'une unité : la cible suit le nouveau processus."""
    alive = {41}
    monkeypatch.setattr(comfy_module, "service_pid", lambda: 41)
    monkeypatch.setattr(comfy_module, "service_processes", lambda: sorted(alive))
    monkeypatch.setattr(comfy_module, "is_service", lambda pid, port: pid in alive)
    target = Comfy("http://127.0.0.1:9")._aim()
    assert target() == 41
    alive.clear()
    assert target() is None
    alive.add(42)
    assert target() == 42


def test_the_kill_does_not_wait_for_the_journal(heat, victim):
    process, state = victim(), []
    heat.guard.listeners.append(lambda event: "décidée" in event["evenement"] and state.append(process.wait(2)))
    with heat.guard.watching(lambda: process.pid):
        heat.value = 111.0
        until(lambda: state)
    assert state == [-signal.SIGKILL]
