"""Storyboard avec Qwen4-35B-A3B, par llama-server. Le contrôle des images et des vidéos viendra avec AF-12."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from animeforge import vram
from animeforge.comfy import Comfy, ComfyDown
from animeforge.config import Settings
from animeforge.engines.base import TRUNCATED, Engine, Job, Result
from animeforge.llama import LlamaServer

MODEL = Path("/srv/models/llm/qwen4-35b-a3b/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
CONTEXT = 16384
ANSWER = 5000  # tokens du JSON ; 1300 à 2800 mesurés
THINKING = 3000  # tokens de réflexion avant le JSON ; 0 : aucune. Choix mesuré : docs/mesures.md
# À 0.6, le français contient des mots inventés (« cloonne », « survivu ») ; aucun vu à 0.3 sur les 5 idées d'essai.
SAMPLING = {"temperature": 0.3, "top_p": 0.9, "top_k": 20, "min_p": 0.05}
LEFTOVER = 1_000_000_000
RETRY = """Ce storyboard est refusé. Corrige tous ces points, puis réponds par le JSON complet, plans inchangés compris :
{error}"""
AGAIN = """{idea}

Ta réponse précédente est refusée :
{error}"""


# Lettres latines et ponctuation, sans guillemet droit ni barre oblique inverse (pattern est repris tel quel dans le JSON).
LATIN = r"^[ !#-\[\]-~¡-ÿŒœ–—‘’“”…]+$"


def enforced(schema):
    """Schéma imposé pendant l'écriture. llama.cpp ferme un texte de force à maxLength, en plein mot, et la réponse
    paraît valide : la longueur n'est donc vérifiée qu'après. Le modèle glisse aussi parfois du chinois : exclu."""
    if isinstance(schema, list):
        return [enforced(value) for value in schema]
    if not isinstance(schema, dict):
        return schema
    made = {key: enforced(value) for key, value in schema.items()}
    if made.get("type") == "string" and not {"enum", "const", "pattern"} & made.keys():
        made.pop("maxLength", None)
        made.pop("minLength", None)
        made["pattern"] = LATIN
    return made


class Qwen4Engine(Engine):
    model = "qwen4-35b-a3b-iq4_xs"
    needed = 20_800_000_000  # 20,2 Go mesurés avec 16384 tokens de contexte : docs/mesures.md

    def __init__(self, settings: Settings, model: Path = MODEL, thinking: int = THINKING):
        self.thinking, self.comfy = thinking, Comfy(settings.comfy_url)
        self.folder = settings.projects_dir / "journaux"
        self.server = LlamaServer(settings.llama_server, model, self.needed, self.folder / "llama-server.log",
                                  settings.llama_port, ["--ctx-size", CONTEXT, "--parallel", 1])

    def load(self):
        try:
            if self.comfy.held() > LEFTOVER:
                self.comfy.free()  # reste d'un AnimeForge arrêté net : le verrou est à nous
        except ComfyDown:
            pass  # arrêté, il n'occupe pas la carte
        self.server.start()

    def unload(self):
        """Ne rend la main qu'une fois la VRAM rendue : le pilote peut finir un peu après le processus."""
        if self.server.process is None:
            return
        self.server.stop()
        end, before, used = time.monotonic() + 30, None, vram.read_vram().used
        while (before is None or used < before) and time.monotonic() < end:
            time.sleep(0.6)
            before, used = used, vram.read_vram().used

    @staticmethod
    def messages(job: Job) -> list[dict]:
        """Au nouvel essai, le modèle relit l'idée, sa réponse refusée et ce qu'il faut corriger."""
        # Imposé au modèle par llama-server, le schéma ne lui est pas montré : sans ce texte, il ne lit ni les
        # descriptions des champs ni les valeurs permises.
        schema = json.dumps(job.params["schema"], ensure_ascii=False, separators=(",", ":"))
        system = f"{job.params['instructions']}\n\nSchéma JSON de la réponse :\n{schema}"
        error, previous = job.params.get("error"), job.params.get("previous")
        # Une réponse coupée n'est pas renvoyée : elle déborderait le contexte.
        asked = AGAIN.format(idea=job.prompt, error=error) if error and not previous else job.prompt
        found = [{"role": "system", "content": system}, {"role": "user", "content": asked}]
        if error and previous:
            found += [{"role": "assistant", "content": previous},
                      {"role": "user", "content": RETRY.format(error=error)}]
        return found

    def run(self, job: Job) -> Result:
        if job.step != "storyboard":
            raise NotImplementedError(f"étape {job.step} : Qwen4 n'écrit que le storyboard, le contrôle des images et "
                                      "des vidéos viendra avec AF-12")
        seed = job.seed + job.take - 1  # une autre graine à chaque essai, la même si l'on recommence tout
        body = {"messages": self.messages(job), "seed": seed, "max_tokens": self.thinking + ANSWER, **SAMPLING,
                "chat_template_kwargs": {"enable_thinking": self.thinking > 0},
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "storyboard", "strict": True, "schema": enforced(job.params["schema"])}}}
        if self.thinking:
            body["reasoning_budget_tokens"] = self.thinking
        started = time.monotonic()
        reply = self.server.request("/v1/chat/completions", body, cancelled=job.cancelled, paused=job.paused)
        choice = reply["choices"][0]
        text = choice["message"].get("content") or ""
        self._note(job, seed, reply, text, time.monotonic() - started)
        if choice["finish_reason"] == "length":
            return Result(text=text, cause=TRUNCATED)  # essai refusé : la chaîne redemande, sans recharger le modèle
        return Result(text=text)

    def _note(self, job: Job, seed: int, reply: dict, text: str, seconds: float):
        """Garde chaque réponse, refusée ou non, avec sa graine : le storyboard enregistré n'en dit rien."""
        self.folder.mkdir(parents=True, exist_ok=True)
        line = {"heure": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "idee": job.prompt,
                "essai": job.take, "graine": seed, "secondes": round(seconds, 1), "reflexion": self.thinking,
                "fin": reply["choices"][0]["finish_reason"], "tokens": reply.get("usage", {}), "reponse": text}
        with open(self.folder / "qwen4.jsonl", "a") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")
