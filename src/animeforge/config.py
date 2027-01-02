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
    # Compte, sessions et certificats.
    config_dir: Path = _env_path("ANIMEFORGE_CONFIG_DIR", "~/.config/animeforge")
    # Copie des deux bases avant une migration (owned.py).
    backup_dir: Path = _env_path("ANIMEFORGE_BACKUPS", "~/sauvegardes")
    # Les deux seuls noms sous lesquels l'interface répond, et pour lesquels l'autorité peut signer.
    address: str = field(default_factory=lambda: os.environ.get("ANIMEFORGE_ADDRESS", "192.168.0.128"))
    name: str = "animeforge.local"
    # Moteur voix isolé (AF-42) : ses scripts, ses voix et ses environnements.
    voice_dir: Path = _env_path("ANIMEFORGE_VOICE_DIR", str(Path(__file__).resolve().parents[2] / "moteur-voix"))
    # Remplissage de la réserve disque de l'hôte, écrit par lui (AF-44).
    pool_file: Path = _env_path("ANIMEFORGE_POOL_FILE", "/var/lib/animeforge/reserve.json")
    # Page Voix (AF-43). La réserve reste toujours libre sur le disque du moteur voix.
    voice_file_bytes: int = 8_000_000_000
    voice_clip_seconds: int = 45 * 60
    voice_chunk_bytes: int = 8_000_000
    voice_reserve_bytes: int = 10_000_000_000
    voice_second_bytes: int = 1_000_000  # audio extrait, séparé et découpé : 0,63 à 0,76 Mo mesurés (AF-42)
    # Page Agrandir (AF-35). Quota et délai : valeurs provisoires, à confirmer par Lucas.
    upscale_file_bytes: int = 16_000_000_000
    upscale_quota_bytes: int = 15_000_000_000  # par utilisateur ; l'administrateur n'en a pas
    upscale_reserve_bytes: int = 10_000_000_000  # toujours libres sur le disque des projets
    upscale_abandon_seconds: float = 86400  # un dépôt sans morceau depuis un jour est effacé
    upscale_play_seconds: float = 6 * 3600  # copie de lecture d'un .mkv, effacée ce temps après la dernière lecture
    llama_port: int = 8190
    comfy_url: str = "http://127.0.0.1:8188"
    https_port: int = 8443
    http_port: int = 8080  # ne fait que rediriger vers HTTPS
    reclaim_retry: float = 2  # au démarrage, ComfyUI muet : délai avant de réessayer
    idle_seconds: float = 300  # sans demande, Anima est déchargé
    busy_retry: float = 30  # carte prise par un autre programme : délai avant de réessayer
    import_bytes: int = 20_000_000
    import_pixels: int = 50_000_000
    quota_bytes: int = 1_000_000_000  # par utilisateur ; l'administrateur n'en a pas
    decode_wait: float = 30  # deux décodages d'image à la fois, un par compte : attente au plus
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
    def tls_dir(self) -> Path:
        return self.config_dir / "tls"

    @property
    def names(self) -> set[str]:
        return {self.address, self.name}

    @property
    def db_path(self) -> Path:
        return self.projects_dir / "animeforge.db"

    @property
    def queue_lock(self) -> Path:
        """Tenu par le seul processus qui calcule la file : le service, ou le terminal s'il est arrêté."""
        return self.projects_dir / "file.lock"

    @property
    def voice_lock(self) -> Path:
        """Tenu avec `queue_lock` par une version qui sait calculer les voix."""
        return self.projects_dir / "voix.lock"

    @property
    def voice_step_lock(self) -> Path:
        """Tenu pendant une étape de voix : rien de la voix n'est effacé tant qu'elle écrit."""
        return self.projects_dir / "voix-etape.lock"

    @property
    def media_dir(self) -> Path:
        """Créations et imports de l'interface. Un seul dossier : changer de projet ne déplace aucun fichier."""
        return self.projects_dir / "media"
