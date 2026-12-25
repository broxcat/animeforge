"""Schéma du storyboard, prompts et durée des plans."""

import math
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

FPS = 16
MAX_SECONDS = 5.0
VOICE_MARGIN = 0.3

# Les identifiants servent aussi de noms de dossiers.
Ident = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ShotTooLong(ValueError):
    """Les répliques d'un plan dépassent la durée maximale."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Character(Strict):
    id: Ident
    name: Text
    description: Text
    voice: Text


class Line(Strict):
    character: Ident
    text: Text


class Shot(Strict):
    id: Ident
    framing: Text
    action: Text
    characters: list[Ident] = []
    lines: list[Line] = []
    duration: float = Field(gt=0, le=MAX_SECONDS)


class Storyboard(Strict):
    title: Text
    characters: list[Character]
    shots: list[Shot] = Field(min_length=1)

    @model_validator(mode="after")
    def check_ids(self):
        known = {c.id for c in self.characters}
        if len(known) != len(self.characters):
            raise ValueError("identifiant de personnage en double")
        if len({s.id for s in self.shots}) != len(self.shots):
            raise ValueError("identifiant de plan en double")
        for shot in self.shots:
            unknown = ({*shot.characters} | {l.character for l in shot.lines}) - known
            if unknown:
                raise ValueError(f"plan {shot.id} : personnage inconnu {sorted(unknown)}")
        return self

    def character(self, ident: str) -> Character:
        return next(c for c in self.characters if c.id == ident)


def build_prompt(board: Storyboard, shot: Shot) -> str:
    """Prompt d'un plan. La description des personnages est insérée mot pour mot."""
    descriptions = [board.character(c).description for c in shot.characters]
    return "\n".join([shot.framing, shot.action, *descriptions])


def shot_frames(shot: Shot, voice_seconds: float) -> int:
    """Nombre d'images du plan, de la forme 4n+1 (65 images pour 4 s)."""
    seconds = shot.duration
    if voice_seconds:
        seconds = max(seconds, voice_seconds + VOICE_MARGIN)
    if seconds > MAX_SECONDS:
        raise ShotTooLong(
            f"plan {shot.id} : {seconds:.1f} s nécessaires pour les répliques, "
            f"maximum {MAX_SECONDS:.0f} s"
        )
    return 4 * math.ceil((math.ceil(seconds * FPS) - 1) / 4) + 1
