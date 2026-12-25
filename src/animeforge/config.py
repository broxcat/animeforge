"""Chemins et réglages."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_path(name: str, default: str):
    return field(default_factory=lambda: Path(os.environ.get(name, default)).expanduser())


@dataclass(frozen=True)
class Settings:
    projects_dir: Path = _env_path("ANIMEFORGE_PROJECTS", "/srv/projects")
    # Un seul verrou pour toute la machine, quel que soit le dossier des projets.
    gpu_lock: Path = _env_path("ANIMEFORGE_GPU_LOCK", "/var/lock/animeforge-gpu.lock")
    llama_server: Path = _env_path("ANIMEFORGE_LLAMA_SERVER", "/home/forge/llama.cpp/build/bin/llama-server")
    password_file: Path = _env_path("ANIMEFORGE_PASSWORD_FILE", "~/.config/animeforge/password")
    llama_port: int = 8190
    comfy_url: str = "http://127.0.0.1:8188"
    web_port: int = 8080
    idle_seconds: float = 300  # sans demande, Anima est déchargé
    import_bytes: int = 20_000_000
    import_pixels: int = 50_000_000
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

    @property
    def media_dir(self) -> Path:
        """Créations et imports de l'interface. Un seul dossier : changer de projet ne déplace aucun fichier."""
        return self.projects_dir / "media"
