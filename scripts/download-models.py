#!/usr/bin/env python3
"""Télécharge les modèles de models.json dans /srv/models, et rien d'autre.

    scripts/download-models.py start     lance ou reprend, en tâche de fond (service systemd)
    scripts/download-models.py status    avancement et dernières lignes du journal
    scripts/download-models.py stop      arrête ; `start` reprendra au même octet
    scripts/download-models.py verify    recalcule tous les SHA-256
    scripts/download-models.py run       télécharge au premier plan

Un fichier s'appelle .part jusqu'à ce que son SHA-256 soit vérifié : aucun moteur ne peut le charger avant.
"""

import fcntl
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path("/srv/models")
MANIFEST = Path(__file__).with_name("models.json")
UNIT = "animeforge-models"
MIN_FREE = 30_000_000_000
BLOCK = 4 << 20
URL = "https://huggingface.co/{repo}/resolve/{revision}/{file}"
DISK_LOW, BAD_FILE = 3, 4  # codes de sortie


class DiskLow(Exception):
    pass


class BadFile(Exception):
    pass


class Downloader:
    def __init__(self, root=ROOT, files=None, url=URL, min_free=MIN_FREE, retries=20, wait=5, every=30):
        self.root, self.url, self.min_free = root, url, min_free
        self.files = files if files is not None else json.loads(MANIFEST.read_text())
        self.retries, self.wait, self.every = retries, wait, every
        self.record = root / ".verified.json"
        self.log_path = root / "download.log"

    def log(self, text):
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}"
        print(line, flush=True)
        with open(self.log_path, "a") as file:
            file.write(line + "\n")

    def free(self) -> int:
        return shutil.disk_usage(self.root).free

    # Fichiers déjà vérifiés : reconnus à leur taille et leur date, sans tout relire.

    def verified(self) -> dict:
        return json.loads(self.record.read_text()) if self.record.exists() else {}

    @staticmethod
    def _mark(path, item):
        stat = path.stat()
        return [item["sha256"], stat.st_size, stat.st_mtime_ns]

    def is_done(self, item, verified=None) -> bool:
        path = self.root / item["dest"]
        known = (self.verified() if verified is None else verified).get(item["dest"])
        return path.is_file() and known == self._mark(path, item)

    def _accept(self, item):
        known = self.verified()
        known[item["dest"]] = self._mark(self.root / item["dest"], item)
        temporary = self.record.with_suffix(".tmp")
        temporary.write_text(json.dumps(known, indent=1))
        temporary.rename(self.record)

    def run(self) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".download.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("un téléchargement est déjà en cours")
                return 1
            return self._run()

    def _run(self) -> int:
        failed = []
        for number, item in enumerate(self.files, 1):
            if self.is_done(item):
                continue
            name = f"[{number}/{len(self.files)}] {item['dest']}"
            try:
                self._file(item, name)
            except DiskLow as error:
                self.log(f"ARRÊT, disque : {error}. Libérer de la place, puis relancer avec start.")
                return DISK_LOW
            except (BadFile, OSError, http.client.HTTPException) as error:
                failed.append(item["dest"])
                self.log(f"ÉCHEC {name} : {error}")
        if failed:
            self.log(f"terminé avec {len(failed)} fichier(s) en échec : {', '.join(failed)}")
            return BAD_FILE
        self.log(f"TERMINÉ : {len(self.files)} fichiers vérifiés, {self.free() / 1e9:.1f} Go libres")
        return 0

    def _file(self, item, name):
        path = self.root / item["dest"]
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        if path.exists() and not part.exists():  # présent mais jamais vérifié : contrôlé comme un .part
            path.rename(part)
        for attempt in (1, 2):
            digest = self._fetch(item, part, name)
            if digest == item["sha256"]:
                part.replace(path)
                self._accept(item)
                self.log(f"vérifié {name}, {item['size'] / 1e9:.2f} Go, sha256 {digest}")
                return
            part.unlink()
            self.log(f"SHA-256 faux {name} : {digest}. Fichier supprimé.")
        raise BadFile("SHA-256 faux deux fois de suite")

    def _check_disk(self, remaining):
        if self.free() - remaining < self.min_free:
            raise DiskLow(f"{self.free() / 1e9:.1f} Go libres, {remaining / 1e9:.1f} Go encore à écrire, "
                          f"{self.min_free / 1e9:.0f} Go à garder")

    def _fetch(self, item, part, name) -> str:
        """Complète le .part et rend le SHA-256 du tout."""
        size, digest, done = item["size"], hashlib.sha256(), 0
        with open(part, "ab+") as out:
            out.seek(0)
            if os.fstat(out.fileno()).st_size > size:
                out.truncate(0)
            while data := out.read(BLOCK):
                digest.update(data)
                done += len(data)
            self.log(f"{'reprend' if done else 'commence'} {name}, {done / 1e9:.2f} sur {size / 1e9:.2f} Go")
            errors = 0
            shown, last = time.monotonic(), done
            while done < size:
                self._check_disk(size - done)
                before = done
                try:
                    request = urllib.request.Request(self.url.format(**item), headers={"Range": f"bytes={done}-"})
                    with urllib.request.urlopen(request, timeout=60) as response:
                        if response.status != 206 and done:
                            out.truncate(0)  # le serveur a ignoré la reprise
                            digest, done, before = hashlib.sha256(), 0, 0
                        while data := response.read(min(BLOCK, size - done)):
                            out.write(data)
                            digest.update(data)
                            done += len(data)
                            now = time.monotonic()
                            if now - shown >= self.every:
                                rate = (done - last) / (now - shown)
                                self.log(f"  {done / size:4.0%}  {done / 1e9:.2f} sur {size / 1e9:.2f} Go, "
                                         f"{rate / 1e6:.0f} Mo/s")
                                shown, last = now, done
                                self._check_disk(size - done)
                    if done < size:
                        raise OSError("connexion coupée")
                except urllib.error.HTTPError as error:
                    if error.code in (401, 403, 404):
                        raise
                    reason = error
                except (OSError, http.client.HTTPException) as error:
                    if out.closed or getattr(error, "errno", None) in (5, 28, 30):  # disque, pas réseau
                        raise
                    reason = error
                else:
                    break
                errors = 1 if done > before else errors + 1
                if errors > self.retries:
                    raise OSError(f"abandon après {self.retries} essais sans progrès : {reason}")
                self.log(f"  coupure à {done / 1e9:.2f} Go ({reason}), nouvel essai")
                time.sleep(self.wait)
            out.flush()
            os.fsync(out.fileno())
        return digest.hexdigest()

    def verify(self) -> int:
        bad = 0
        for item in self.files:
            path = self.root / item["dest"]
            if not path.is_file():
                state = "absent"
            else:
                with open(path, "rb") as file:
                    state = "ok" if hashlib.file_digest(file, "sha256").hexdigest() == item["sha256"] else "FAUX"
            bad += state != "ok"
            print(f"{state:7} {item['dest']}", flush=True)
        return BAD_FILE if bad else 0

    def status(self):
        known, total, have = self.verified(), 0, 0
        for item in self.files:
            part = self.root / (item["dest"] + ".part")
            size = item["size"] if self.is_done(item, known) else part.stat().st_size if part.exists() else 0
            total, have = total + item["size"], have + size
            if item["size"] > 1e7:
                state = "vérifié" if self.is_done(item, known) else f"{size / item['size']:.0%}" if size else "attend"
                print(f"{state:>8}  {item['size'] / 1e9:6.2f} Go  {item['dest']}")
        print(f"\n{have / 1e9:.1f} sur {total / 1e9:.1f} Go, {self.free() / 1e9:.1f} Go libres")
        if self.log_path.exists():
            print("\n".join(["", *self.log_path.read_text().splitlines()[-4:]]))


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    downloader = Downloader()
    if command == "run":
        sys.exit(downloader.run())
    if command == "verify":
        sys.exit(downloader.verify())
    if command == "status":
        state = subprocess.run(["systemctl", "is-active", UNIT], capture_output=True, text=True).stdout.strip()
        print(f"service : {state}\n")
        downloader.status()
    elif command == "start":
        # Service système sous forge : il survit à la fermeture de la session. Nice et IO bas pour le rendu.
        subprocess.run(["sudo", "systemctl", "reset-failed", UNIT], capture_output=True)
        sys.exit(subprocess.run(
            ["sudo", "systemd-run", f"--unit={UNIT}", "--uid=forge", "--gid=forge", "--collect", "--nice=10",
             "--property=IOSchedulingClass=idle", sys.executable, str(Path(__file__).resolve()), "run"]).returncode)
    elif command == "stop":
        sys.exit(subprocess.run(["sudo", "systemctl", "stop", UNIT]).returncode)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
