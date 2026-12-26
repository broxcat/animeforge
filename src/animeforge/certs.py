"""Autorité propre à AnimeForge et certificat du serveur, faits avec openssl.

L'autorité ne peut signer que pour l'adresse et le nom du container (contraintes de noms critiques).
Le certificat du serveur et sa clé sont dans un seul fichier, remplacé d'un coup : ils sont toujours assortis.
"""

import ipaddress
import logging
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path

from animeforge.accounts import COMMAND, private_directory

CA_DAYS, SERVER_DAYS, RENEW_DAYS = 3650, 90, 30
EC = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"]
CA_FILE, CA_KEY, SERVER_FILE = "animeforge-ca.crt", "ca.key", "server.pem"

log = logging.getLogger("animeforge")


class CertError(Exception):
    """Phrase qui dit ce qui s'est passé et quoi faire."""


def openssl(*args: str) -> str:
    try:
        # umask : les clés sont lisibles par forge seul dès leur création.
        done = subprocess.run(["openssl", *args], capture_output=True, text=True, timeout=60, umask=0o077)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CertError(f"openssl n'a pas pu être lancé : {error}") from None
    if done.returncode:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise CertError(f"openssl {args[0]} a échoué : {lines[-1] if lines else 'sans message'}")
    return done.stdout


def expiry(path: Path) -> float:
    """Fin de validité du premier certificat du fichier, en secondes Unix."""
    out = openssl("x509", "-noout", "-enddate", "-in", str(path))
    return ssl.cert_time_to_seconds(out.strip().split("=", 1)[1])


class Certificates:
    def __init__(self, folder: Path, address: str, name: str, days: int = SERVER_DAYS):
        self.folder, self.address, self.name, self.days = folder, str(ipaddress.ip_address(address)), name, days
        self.ca, self.ca_key, self.server = folder / CA_FILE, folder / CA_KEY, folder / SERVER_FILE
        self.error: str | None = None

    def state(self) -> dict:
        try:
            expires = expiry(self.server) if self.server.is_file() else None
        except CertError:
            expires = None
        return {"expires": expires, "error": self.error}

    def fingerprint(self, kind: str = "sha256") -> str:
        return openssl("x509", "-noout", "-fingerprint", f"-{kind}", "-in", str(self.ca)).strip().split("=", 1)[1]

    def create_authority(self) -> bool:
        """Une seule fois. Rend False si l'autorité existe déjà : la remplacer obligerait à la réinstaller."""
        if self.ca.is_file() and self.ca_key.is_file():
            return False
        if self.ca.is_file():
            raise CertError(f"La clé de l'autorité manque ({self.ca_key}). Restaure-la, ou supprime {self.ca} "
                            "puis réinstalle la nouvelle autorité sur chaque appareil.")
        private_directory(self.folder.parent)
        private_directory(self.folder)
        with tempfile.TemporaryDirectory(dir=self.folder) as work:
            config = Path(work) / "ca.cnf"
            config.write_text(
                "[req]\ndistinguished_name = name\nprompt = no\n[name]\n"
                f"CN = AnimeForge autorite locale {secrets.token_hex(3)}\n"
                "[ca]\nbasicConstraints = critical, CA:TRUE, pathlen:0\n"
                "keyUsage = critical, keyCertSign, cRLSign\n"
                "subjectKeyIdentifier = hash\n"
                f"nameConstraints = critical, permitted;IP:{self.address}/{self._netmask()}, "
                f"permitted;DNS:{self.name}\n")
            key, cert = Path(work) / "key", Path(work) / "cert"
            openssl("req", "-x509", *EC, "-sha256", "-days", str(CA_DAYS), "-config", str(config),
                    "-extensions", "ca", "-keyout", str(key), "-out", str(cert))
            cert.chmod(0o644)  # public : c'est lui qu'on copie sur les appareils
            key.replace(self.ca_key)  # la clé d'abord : sans le certificat, tout est refait
            cert.replace(self.ca)
        return True

    def _netmask(self) -> str:
        address = ipaddress.ip_address(self.address)
        return str(ipaddress.ip_network(f"{address}/{address.max_prefixlen}").netmask)

    def due(self) -> bool:
        """Vrai s'il faut un nouveau certificat : absent, cassé, pour d'autres noms, ou à moins de 30 jours."""
        try:
            self._check(self.server)
            return expiry(self.server) - time.time() < RENEW_DAYS * 86400
        except CertError:
            return True

    def usable(self) -> bool:
        """Le certificat en place peut-il encore être servi ? Même près de sa fin."""
        try:
            self._context_from(self.server)
        except CertError:
            return False
        return True

    def _check(self, path: Path):
        openssl("verify", "-CAfile", str(self.ca), "-purpose", "sslserver", "-verify_ip", self.address, str(path))
        openssl("verify", "-CAfile", str(self.ca), "-purpose", "sslserver", "-verify_hostname", self.name, str(path))
        self._context_from(path)

    def _context_from(self, path: Path, context: ssl.SSLContext | None = None) -> ssl.SSLContext:
        context = context or ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            context.load_cert_chain(path)
        except (OSError, ssl.SSLError) as error:
            raise CertError(f"Certificat du serveur illisible : {error}") from None
        return context

    def context(self) -> ssl.SSLContext:
        return self._context_from(self.server)

    def reload(self, context: ssl.SSLContext):
        """Les connexions suivantes reçoivent le certificat du fichier, sans redémarrage."""
        self._context_from(self.server, context)

    def issue(self):
        """Écrit un nouveau certificat du serveur, vérifié avant de remplacer l'ancien."""
        if not (self.ca.is_file() and self.ca_key.is_file()):
            raise CertError(f"Autorité absente. Lance : {COMMAND} cert create")
        left = int((expiry(self.ca) - time.time()) // 86400)
        if left < 1:
            raise CertError(f"L'autorité a expiré : supprime le dossier {self.folder}, lance « {COMMAND} cert create » "
                            "et réinstalle l'autorité sur chaque appareil.")
        private_directory(self.folder)
        with tempfile.TemporaryDirectory(dir=self.folder) as work:
            work = Path(work)
            (work / "ext").write_text(
                "basicConstraints = critical, CA:FALSE\n"
                "keyUsage = critical, digitalSignature\n"
                "extendedKeyUsage = serverAuth\n"
                f"subjectAltName = IP:{self.address}, DNS:{self.name}\n"
                "subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\n")
            openssl("req", "-new", *EC, "-subj", f"/CN={self.name}", "-keyout", str(work / "key"),
                    "-out", str(work / "csr"))
            openssl("x509", "-req", "-sha256", "-in", str(work / "csr"), "-CA", str(self.ca),
                    "-CAkey", str(self.ca_key), "-days", str(min(self.days, left)),
                    "-set_serial", f"0x{secrets.token_hex(16)}", "-extfile", str(work / "ext"),
                    "-out", str(work / "cert"))
            combined = work / SERVER_FILE
            with open(os.open(combined, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                for part in ("cert", "key"):
                    with open(work / part, "rb") as source:
                        shutil.copyfileobj(source, file)
                file.flush()
                os.fsync(file.fileno())
            self._check(combined)
            combined.replace(self.server)

    def renew_if_due(self) -> bool:
        """Vérification du démarrage et de chaque jour. Ne lève rien : l'échec est noté et montré."""
        try:
            renewed = self.due()
            if renewed:
                self.issue()
                log.info("certificat du serveur renouvelé")
            self.error = None
            return renewed
        except (CertError, OSError) as error:
            log.error("certificat non renouvelé : %s", error)
            self.error = self._explain()
            return False

    def _explain(self) -> str:
        advice = "Lance « journalctl -u animeforge-web » dans le container."
        try:
            end = expiry(self.server)
        except CertError:
            return f"Le certificat n'a pas pu être fait. {advice}"
        day = date.fromtimestamp(end).strftime("%d/%m/%Y")
        if end <= time.time():
            return f"Le certificat a expiré le {day} et n'a pas pu être renouvelé. {advice}"
        return f"Le certificat n'a pas pu être renouvelé. L'ancien reste servi jusqu'au {day}. {advice}"
