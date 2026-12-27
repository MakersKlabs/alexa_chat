"""Configurazione persistente dell'app (JSON in ~/.config/alexa-interfono)."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import threading
import uuid as uuidlib
from pathlib import Path
from typing import Any

from . import secretstore

CONFIG_DIR = Path(
    os.environ.get("ALEXA_INTERFONO_CONFIG_DIR")
    or (Path.home() / ".config" / "alexa-interfono")
)

MARKETPLACES: list[tuple[str, str]] = [
    ("amazon.it", "Amazon.it"),
    ("amazon.com", "Amazon.com"),
    ("amazon.de", "Amazon.de"),
    ("amazon.fr", "Amazon.fr"),
    ("amazon.es", "Amazon.es"),
    ("amazon.co.uk", "Amazon.co.uk"),
]

DEFAULTS: dict[str, Any] = {
    "email": "",
    "url": "amazon.it",
    "password": "",
    "otp_secret": "",
    "oauth": {},
    "pending_cookies": [],
    "uuid": "",
    "device_serial": "",
    "device_name": "",
    "volume": 0.6,
    "poll_interval": 3.0,
    "detect_messages": True,
    "detect_calls": True,
    "announce_prefixes": [
        "annuncia",
        "annuncio",
        "announce",
        "comunica",
        "di a",       # «Alexa, dì a Mattia che …» / «dì a tutti che …»
        "dillo a",    # «Alexa, dillo a tutti che …»
    ],
    "call_triggers": [
        "interfono",
        "chiama giu",
        "chiama piano di sotto",
        "campanello",
    ],
    "local_tts": True,
    "tts_model": "",
    "stay_in_background": True,
    "autostart": False,
    "last_history_ts": 0,
    "remember_password": False,
    "secrets_in_keyring": False,
    "config_version": 3,
}


class Config:
    """Wrapper thread-safe su un file JSON."""

    def __init__(self, directory: Path | None = None) -> None:
        self.dir = Path(directory) if directory else CONFIG_DIR
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.dir / "cookies").mkdir(exist_ok=True, mode=0o700)
        (self.dir / "cache").mkdir(exist_ok=True, mode=0o700)
        for folder in (self.dir, self.dir / "cookies", self.dir / "cache"):
            with contextlib.suppress(OSError):
                os.chmod(folder, 0o700)
        self.path = self.dir / "config.json"
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # -- accesso -----------------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value

    def update(self, **values: Any) -> None:
        with self._lock:
            self._data.update(values)
            self.save()

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    # -- persistenza -------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if isinstance(data, dict):
                merged = copy.deepcopy(DEFAULTS)
                merged.update(data)
                migrated = self._migrate(data, merged)
                self._data = merged
                if migrated:
                    self.save()

    @staticmethod
    def _migrate(data: dict[str, Any], merged: dict[str, Any]) -> bool:
        """Adegua configurazioni create da versioni precedenti.

        Ritorna True se qualcosa è cambiato (per risalvare subito il file).
        """
        version = int(data.get("config_version") or 1)
        if version >= 3:
            return False
        changed = False
        if version < 2:
            # Aggiunge i prefissi italiani per gli annunci ("dì a …", "dillo a …").
            old_default = ["annuncia", "annuncio", "announce", "comunica"]
            prefixes = list(merged.get("announce_prefixes") or [])
            if prefixes == old_default:
                prefixes = list(DEFAULTS["announce_prefixes"])
            else:
                for extra in ("di a", "dillo a"):
                    if extra not in prefixes:
                        prefixes.append(extra)
            merged["announce_prefixes"] = prefixes
            changed = True
        # v3: la chiusura della finestra non deve far sparire l'icona in barra.
        if merged.get("stay_in_background") is False:
            merged["stay_in_background"] = True
            changed = True
        merged["config_version"] = 3
        return changed or True

    def save(self) -> None:
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            payload = json.dumps(self._data, indent=2, ensure_ascii=False)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)

    # -- helper ------------------------------------------------------------
    def device_uuid(self) -> str:
        """UUID stabile per la registrazione del device fittizio su Amazon.

        Deve essere di 32 caratteri esadecimali (come `uuid4().hex.upper()`):
        Amazon rifiuta con InvalidValue seriali in altri formati (es. con trattini).
        Se il valore salvato non è valido viene rigenerato; una sessione in attesa
        legata al vecchio id viene scartata perché non più utilizzabile.
        """
        with self._lock:
            uid = str(self._data.get("uuid") or "")
            valid = len(uid) == 32 and all(c in "0123456789abcdefABCDEF" for c in uid)
            if valid:
                return uid
            self._data["uuid"] = uuidlib.uuid4().hex.upper()
            if self._data.get("oauth") or self._data.get("pending_cookies"):
                self._data["oauth"] = {}
                self._data["pending_cookies"] = []
            self.save()
            return str(self._data["uuid"])

    def cookie_dir(self) -> Path:
        path = self.dir / "cookies"
        path.mkdir(exist_ok=True, mode=0o700)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o700)
        return path

    # -- segreti nel portachiavi ------------------------------------------
    def effective_secrets(self) -> tuple[str, str]:
        """(password, chiave TOTP): dal portachiavi se attivo, altrimenti dal file."""
        password = str(self.get("password") or "")
        otp = str(self.get("otp_secret") or "")
        email = str(self.get("email") or "")
        if self.get("secrets_in_keyring") and email:
            kb_password, kb_otp = secretstore.load(email)
            password = kb_password or password
            otp = kb_otp or otp
        return password, otp

    def migrate_secrets_to_keyring(self) -> bool:
        """Sposta password/TOTP eventualmente salvati in chiaro nel portachiavi."""
        with self._lock:
            email = str(self._data.get("email") or "")
            password = str(self._data.get("password") or "")
            otp = str(self._data.get("otp_secret") or "")
            if not email or not (password or otp):
                return False
            if not secretstore.available():
                return False
            if not secretstore.store(email, password=password, otp=otp):
                return False
            self._data["password"] = ""
            self._data["otp_secret"] = ""
            self._data["secrets_in_keyring"] = True
            self.save()
            return True

    def save_secrets(self, email: str, password: str, otp: str, remember: bool) -> bool:
        """Salva (o dimentica) password/TOTP: portachiavi se possibile, altrimenti file."""
        in_keyring = False
        if remember and email and secretstore.available():
            in_keyring = secretstore.store(email, password=password, otp=otp)
        if remember and not in_keyring:
            self._data["password"] = password
            self._data["otp_secret"] = otp
        elif not remember:
            self._data["password"] = ""
            self._data["otp_secret"] = ""
            if email and secretstore.available():
                secretstore.clear(email)
        elif in_keyring:
            self._data["password"] = ""
            self._data["otp_secret"] = ""
        self._data["secrets_in_keyring"] = in_keyring
        self.save()
        return in_keyring

    def has_credentials(self) -> bool:
        with self._lock:
            if not self._data.get("email"):
                return False
            oauth = self._data.get("oauth") or {}
            if oauth.get("refresh_token") or oauth.get("authorization_code"):
                return True
            if oauth.get("access_token") and self._data.get("pending_cookies"):
                return True
            return any(self.cookie_dir().glob("*.cookies")) or any(
                self.cookie_dir().glob("*.txt")
            )

    def clear_session(self) -> None:
        """Dimentica cookie, token e dispositivi (tiene le preferenze)."""
        with self._lock:
            email = str(self._data.get("email") or "")
            if self._data.get("secrets_in_keyring") and email:
                secretstore.clear(email)
            self._data["secrets_in_keyring"] = False
            self._data["oauth"] = {}
            self._data["pending_cookies"] = []
            self._data["last_history_ts"] = 0
            for f in self.cookie_dir().iterdir():
                if f.is_file():
                    with contextlib.suppress(OSError):
                        f.unlink()
            self.save()
