"""Appels à FFmpeg et assemblage du film."""

import subprocess
from pathlib import Path

X264 = ("-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p")
MUSIC_VOLUME = 0.3


def ffmpeg(*args):
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"FFmpeg a échoué : {done.stderr.strip()}")


def assemble(clips: list[Path], voices: list[tuple[Path, float]], music: Path,
             seconds: float, out: Path):
    """Colle les plans, place chaque réplique à son instant (en secondes) et ajoute la musique."""
    inputs, filters = [], []
    for path in [*clips, music, *(path for path, _ in voices)]:
        inputs += ["-i", path]
    n = len(clips)
    filters.append("".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    filters.append(f"[{n}:a]aresample=48000,volume={MUSIC_VOLUME}[a0]")
    for i, (_, start) in enumerate(voices, 1):
        filters.append(f"[{n + i}:a]aresample=48000,adelay={round(start * 1000)}:all=1[a{i}]")
    tracks = "".join(f"[a{i}]" for i in range(len(voices) + 1))
    filters.append(f"{tracks}amix=inputs={len(voices) + 1}:normalize=0,"
                   f"apad=whole_dur={seconds},atrim=0:{seconds}[a]")
    ffmpeg(*inputs, "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
           *X264, "-c:a", "aac", "-movflags", "+faststart", out)


def join(clips: list[Path], out: Path, width: int, height: int, fps: int):
    """Plans bout à bout, sans son, à cadence constante."""
    inputs, filters = [], []
    for i, path in enumerate(clips):
        inputs += ["-i", path]
        filters.append(f"[{i}:v]scale={width}:{height},setsar=1,fps={fps},setpts=PTS-STARTPTS[v{i}]")
    filters.append("".join(f"[v{i}]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0[v]")
    ffmpeg(*inputs, "-filter_complex", ";".join(filters), "-map", "[v]", "-an", "-r", fps,
           *X264, "-crf", "16", "-movflags", "+faststart", out)
