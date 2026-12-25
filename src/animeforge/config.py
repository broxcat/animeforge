"""Chemins et réglages."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_path(name: str, default: str):
    return field(default_factory=lambda: Path(os.environ.get(name, default)))


@dataclass(frozen=True)
class Settings:
    projects_dir: Path = _env_path("ANIMEFORGE_PROJECTS", "/srv/projects")
    # Un seul verrou pour toute la machine, quel que soit le dossier des projets.
    gpu_lock: Path = _env_path("ANIMEFORGE_GPU_LOCK", "/var/lock/animeforge-gpu.lock")
    llama_server: Path = _env_path("ANIMEFORGE_LLAMA_SERVER", "/home/forge/llama.cpp/build/bin/llama-server")
    llama_port: int = 8190
    width: int = 832
    height: int = 480
    # Images clés plus fines que la vidéo, même format : Anima est à l'aise vers un mégapixel.
    image_width: int = 1248
    image_height: int = 720
    final_width: int = 1920
    final_height: int = 1080
    qc_threshold: float = 0.7
    max_takes: int = 3
    storyboard_attempts: int = 3

    @property
    def db_path(self) -> Path:
        return self.projects_dir / "animeforge.db"
