"""Les vrais moteurs : Qwen4, Anima et AniSora pour un parcours muet, l'agrandissement, et les étapes du moteur voix."""

from animeforge.comfy import Comfy
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.anisora import AniSoraEngine
from animeforge.engines.base import Engines
from animeforge.engines.qwen4 import Qwen4Engine
from animeforge.engines.upscale import UpscaleEngine
from animeforge.engines.voice import AnalysisEngine, DropEngine, ReviewEngine, SeparationEngine, SpeakersEngine


def real_engines(settings: Settings) -> Engines:
    """Un seul client ComfyUI pour tous : à utiliser depuis un seul fil de calcul. Rien n'est chargé ici."""
    comfy = Comfy(settings.comfy_url)
    return Engines(llm=Qwen4Engine(settings, comfy=comfy), voice=None, image=AnimaEngine(comfy),
                   video=AniSoraEngine(comfy), upscale=UpscaleEngine(settings, comfy), music=None, analysis=AnalysisEngine(settings, comfy),
                   separation=SeparationEngine(settings, comfy), speakers=SpeakersEngine(settings, comfy),
                   review=ReviewEngine(settings, comfy), drop=DropEngine(settings, comfy), reclaim=comfy.reclaim)
