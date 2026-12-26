"""Moteur du storyboard, sans modèle ni carte : llama-server est remplacé."""

import json
import re
from dataclasses import replace

import pytest
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

from animeforge import vram
from animeforge.comfy import ComfyDown
from animeforge.engines.base import TRUNCATED, Cancelled, Job
from animeforge.engines.qwen4 import LATIN, Qwen4Engine, enforced


class FakeComfy:
    kept, freed = 0, 0

    def held(self):
        if self.kept is None:
            raise ComfyDown("arrêté")
        return self.kept

    def reclaim(self):
        self.freed += self.held() > 10**9


@pytest.fixture
def engine(settings, monkeypatch):
    made = Qwen4Engine(replace(settings, comfy_url="http://127.0.0.1:9"))
    made.comfy, made.sent, made.finish = FakeComfy(), [], "stop"

    def request(path, body, **options):
        made.sent.append((path, body, options))
        return {"choices": [{"finish_reason": made.finish, "message": {"content": '{"title": "x"}'}}],
                "usage": {"completion_tokens": 12}}

    made.server.request, made.kept = request, []
    monkeypatch.setattr(vram, "drop_file_cache", lambda keep=None: made.kept.append(keep))
    return made


def job(take=1, **more):
    return Job("storyboard", "Une idée", 0, take=take, params={"schema": {"type": "object"},
                                                               "instructions": "Consignes", **more})


def test_first_try_sends_the_idea_and_the_schema(engine):
    asked = job()
    asked.cancelled, asked.paused = lambda: False, lambda *state: None
    assert engine.run(asked).text == '{"title": "x"}'
    path, body, options = engine.sent[0]
    assert path == "/v1/chat/completions"
    system, user = body["messages"]
    assert system["role"] == "system" and system["content"].startswith("Consignes")
    assert system["content"].endswith('{"type":"object"}')  # montré au modèle, et pas seulement imposé
    assert user == {"role": "user", "content": "Une idée"}
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert options == {"cancelled": asked.cancelled, "paused": asked.paused}


def test_next_try_holds_the_idea_the_refused_answer_and_the_error(engine):
    engine.run(job())
    engine.run(job(2, previous='{"refusé": 1}', error="plan p2 : trop long."))
    first, second = (body for _, body, _ in engine.sent)
    roles = [m["role"] for m in second["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert second["messages"][1]["content"] == "Une idée"
    assert second["messages"][2]["content"] == '{"refusé": 1}'
    assert "plan p2 : trop long." in second["messages"][3]["content"]
    assert (first["seed"], second["seed"]) == (0, 1)


def test_every_answer_is_noted_with_its_seed(engine):
    engine.run(job(3))
    line = json.loads((engine.folder / "qwen4.jsonl").read_text())
    assert (line["graine"], line["essai"], line["idee"], line["reponse"]) == (2, 3, "Une idée", '{"title": "x"}')
    assert line["tokens"] == {"completion_tokens": 12}


def test_answer_cut_by_the_token_limit_is_a_refused_try(engine):
    engine.finish = "length"
    result = engine.run(job())
    assert (result.text, result.cause) == ('{"title": "x"}', TRUNCATED)
    assert json.loads((engine.folder / "qwen4.jsonl").read_text())["fin"] == "length"
    engine.finish = "stop"
    assert engine.run(job(2, error="Réponse coupée.")).cause is None
    body = engine.sent[-1][1]
    assert body["seed"] == 1 and [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][1]["content"].startswith("Une idée") and "Réponse coupée." in body["messages"][1]["content"]


def test_quality_check_is_not_there_yet(engine):
    with pytest.raises(NotImplementedError, match="AF-12"):
        engine.run(Job("qc-image", "x"))
    assert not engine.sent


def test_cancel_goes_through(engine):
    def request(*args, **options):
        raise Cancelled("demande annulée")
    engine.server.request = request
    with pytest.raises(Cancelled):
        engine.run(job())


@pytest.mark.parametrize("kept, freed", [(0, 0), (5 * 10**9, 1), (None, 0)])
def test_load_frees_what_a_killed_run_left_in_comfyui(engine, kept, freed):
    started = []
    engine.comfy.kept, engine.server.start = kept, lambda: started.append(True)
    engine.load()
    assert started and engine.comfy.freed == freed and engine.kept == [engine.server.model.parent]


def test_unload_waits_for_the_driver(engine, monkeypatch):
    readings = iter([20, 9, 1, 1])
    monkeypatch.setattr(vram, "read_vram", lambda: vram.Vram(24, next(readings)))
    monkeypatch.setattr("animeforge.engines.qwen4.time.sleep", lambda seconds: None)
    engine.unload()  # rien n'est chargé : rien à lire
    engine.server.process, engine.server.stop = object(), lambda: None
    engine.unload()
    assert next(readings, None) is None


def test_length_is_shown_but_not_enforced_while_writing(engine):
    """llama.cpp couperait la phrase en plein mot, et la réponse paraîtrait valide."""
    schema = {"properties": {"a": {"type": "string", "maxLength": 120, "minLength": 1},
                             "b": {"type": "string", "enum": ["x"]}, "c": {"type": "array", "maxItems": 3},
                             "d": {"type": "string", "pattern": "^[a-z]$"}}}
    props = enforced(schema)["properties"]
    assert props["a"] == {"type": "string", "pattern": LATIN}
    assert {k: props[k] for k in "bcd"} == {k: schema["properties"][k] for k in "bcd"}
    asked = job()
    asked.params["schema"] = schema
    engine.run(asked)
    assert '"maxLength":120' in engine.sent[0][1]["messages"][0]["content"]


def test_only_latin_text_can_be_written():
    assert re.match(LATIN, "« Ça y est… » dit l'œil de Zoé – 3 h, [ok] !")
    for bad in ("on the right,眼睛", 'dit "oui"', "a\\b", "a\nb", ""):
        assert not re.match(LATIN, bad)


def test_one_shot_is_written_again_with_its_own_words(engine):
    asked = job(2, previous='{"id": "p2"}', error="durée absente")
    asked.step = "shot"
    engine.run(asked)
    body = engine.sent[0][1]
    assert body["response_format"]["json_schema"]["name"] == "shot"
    last = body["messages"][-1]["content"]
    assert last.startswith("Ce plan est refusé") and "durée absente" in last and "storyboard" not in last.lower()
    assert json.loads((engine.folder / "qwen4.jsonl").read_text())["etape"] == "shot"
