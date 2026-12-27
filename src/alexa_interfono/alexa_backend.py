"""Wrapper asyncio su alexapy: login, dispositivi, annunci TTS, storico voci.

Amazon non espone API ufficiali per gli Echo: alexapy usa gli stessi endpoint
non documentati dell'app Alexa. Può smettere di funzionare senza preavviso.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import httpx
from alexapy import AlexaAPI, AlexaLogin, AlexaProxy
from alexapy.errors import (
    AlexapyPyotpInvalidKey,
)

from .config import Config

log = logging.getLogger(__name__)

# Famiglie di dispositivi che accettano annunci TTS.
_ECHO_FAMILIES = {
    "ECHO",
    "ECHO_SHOW",
    "ECHO_SPOT",
    "ECHO_DOT",
    "ECHO_POP",
    "ECHO_STUDIO",
    "KNIGHT",
    "ROOK",
    "ASTERISK",
    "ECHO_FRAMES",
}

_NOISE_UTTERANCES = {"DEVICE_ARBITRATION", "ASR_TIMEOUT", "WAKE_WORD_ONLY", "ROUTINES_3P"}

PROXY_TIMEOUT = 240.0


@dataclass
class Device:
    serial: str
    name: str
    device_type: str
    family: str
    online: bool
    raw: dict[str, Any]

    def label(self) -> str:
        state = "" if self.online else " (offline)"
        return f"{self.name}{state}"


@dataclass
class HistoryEvent:
    ts_ms: int
    serial: str | None
    summary: str
    response: str
    utter_type: str | None


class _DeviceShim:
    """Adatta il dict di get_devices all'interfaccia che AlexaAPI si aspetta."""

    def __init__(self, raw: dict[str, Any], locale: str = "it-IT") -> None:
        self.raw = raw
        self.device_serial_number = raw.get("serialNumber") or ""
        self._device_type = raw.get("deviceType") or ""
        self._device_family = raw.get("deviceFamily") or ""
        self._cluster_members = raw.get("clusterMembers") or []
        self._locale = raw.get("locale") or locale
        self.name = raw.get("accountName") or ""


class NotLoggedInError(Exception):
    """Sessione assente o scaduta: serve rifare il login."""


class AlexaBackend:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.login: AlexaLogin | None = None
        self.proxy: AlexaProxy | None = None
        self.devices: list[Device] = []
        self.ready = False

    # -- login ------------------------------------------------------------
    def _outputpath(self, name: str) -> str:
        base = Path(name).name
        return str(self.config.cookie_dir() / base)

    def _cookie_files_exist(self) -> bool:
        return any(self.config.cookie_dir().glob("*.cookies")) or any(
            self.config.cookie_dir().glob("*.txt")
        )

    def _make_login(
        self, email: str, password: str, url: str, otp_secret: str
    ) -> AlexaLogin:
        # Prima l'uuid (può migrare e scartare una sessione in attesa non valida)
        device_uuid = self.config.device_uuid()
        oauth = dict(self.config.get("oauth") or {})
        return AlexaLogin(
            url=url,
            email=email,
            password=password,
            outputpath=self._outputpath,
            debug=False,
            otp_secret=otp_secret or "",
            oauth=oauth,
            uuid=device_uuid,
            oauth_login=True,
        )

    def _oauth_snapshot(self) -> dict[str, Any]:
        if not self.login:
            return {}
        oauth: dict[str, Any] = {}
        for attr in (
            "refresh_token",
            "access_token",
            "mac_dms",
            "expires_in",
            "authorization_code",
            "code_verifier",
        ):
            value = getattr(self.login, attr, None)
            if value:
                oauth[attr] = value
        return oauth

    def _persist_session(self) -> None:
        if not self.login:
            return
        self.config.update(
            oauth=self._oauth_snapshot(),
            pending_cookies=[],
            email=self.login.email,
            url=self.login.url,
        )

    # -- sessione catturata dal browser (in attesa di verifica) ------------
    def _session_cookies(self) -> list[list[str]]:
        if not self.login or self.login.session is None:
            return []
        cookies: list[list[str]] = []
        try:
            for morsel in self.login.session.cookie_jar:
                key = getattr(morsel, "key", None)
                value = getattr(morsel, "value", None)
                if key and value:
                    cookies.append([str(key), str(value)])
        except Exception:  # noqa: BLE001
            log.debug("Lettura cookie di sessione fallita", exc_info=True)
        return cookies

    def _save_pending_auth(self) -> None:
        """Salva cookie e codici OAuth catturati, prima ancora della verifica."""
        if not self.login:
            return
        try:
            self.config.update(
                oauth=self._oauth_snapshot(),
                pending_cookies=self._session_cookies(),
                email=self.login.email,
                url=self.login.url,
            )
            log.info(
                "Sessione catturata salvata (cookie: %d, codici: %s)",
                len(self.config.get("pending_cookies") or []),
                sorted(self._oauth_snapshot().keys()),
            )
        except Exception as ex:  # noqa: BLE001
            log.warning("Salvataggio sessione catturata fallito: %s", ex)

    def _restore_pending_cookies(self, login: AlexaLogin) -> None:
        cookies = self.config.get("pending_cookies") or []
        if not cookies or login.session is None:
            return
        try:
            mapping = {str(k): str(v) for k, v in cookies}
            login.session.cookie_jar.update_cookies(mapping)
            log.info("Ripristinati %d cookie dalla sessione in attesa", len(mapping))
        except Exception as ex:  # noqa: BLE001
            log.warning("Ripristino cookie fallito: %s", ex)

    # -- log dettagliato di alexapy durante la verifica -------------------
    @staticmethod
    def _verify_log_path(config: Config) -> Path:
        return Path(config.dir) / "login-debug.log"

    def _attach_verify_log(self) -> tuple[logging.Handler, int] | None:
        try:
            path = self._verify_log_path(self.config)
            handler = logging.FileHandler(path, mode="w", encoding="utf-8")
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)
            handler.setLevel(logging.DEBUG)
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
            )
            alexa_logger = logging.getLogger("alexapy")
            previous = alexa_logger.level
            alexa_logger.setLevel(logging.DEBUG)
            alexa_logger.addHandler(handler)
            return handler, previous
        except Exception:  # noqa: BLE001
            log.debug("Log di verifica non attivato", exc_info=True)
            return None

    @staticmethod
    def _detach_verify_log(info: tuple[logging.Handler, int] | None) -> None:
        if not info:
            return
        handler, previous = info
        alexa_logger = logging.getLogger("alexapy")
        alexa_logger.removeHandler(handler)
        alexa_logger.setLevel(previous)
        with contextlib.suppress(Exception):
            handler.close()

    # -- registrazione del device virtuale su Amazon ----------------------
    _REGISTER_VARIANTS: tuple[tuple[str, str, str, str], ...] = (
        # etichetta, app_version, os_version, user-agent
        (
            "alexapy",
            "2.2.556530.0",
            "16.6",
            "AmazonWebView/Amazon Alexa/2.2.556530.0/iOS/16.6/iPhone",
        ),
        (
            "moderna",
            "2.2.651540.0",
            "18.3.1",
            "AmazonWebView/Amazon Alexa/2.2.651540.0/iOS/18.3.1/iPhone",
        ),
    )

    @staticmethod
    def _register_payload(
        *,
        page: str,
        serial: str,
        client_id: str,
        auth_code: str,
        code_verifier: str,
        app_version: str,
        os_version: str,
    ) -> dict[str, Any]:
        frc = base64.b64encode(secrets.token_bytes(313)).decode("ascii").rstrip("=")
        return {
            "requested_extensions": ["device_info", "customer_info"],
            "cookies": {"website_cookies": [], "domain": f".{page}"},
            "registration_data": {
                "domain": "Device",
                "app_version": app_version,
                "device_type": "A2IVLV5VM2W81",
                "device_name": "%FIRST_NAME%'s%DUPE_STRATEGY_1ST%Alexa",
                "os_version": os_version,
                "device_serial": serial,
                "device_model": "iPhone",
                "app_name": "Alexa",
                "software_version": "1",
            },
            "auth_data": {
                "client_id": client_id,
                "authorization_code": auth_code,
                "code_verifier": code_verifier,
                "code_algorithm": "SHA-256",
                "client_domain": "DeviceLegacy",
            },
            "user_context_map": {"frc": frc},
            "requested_token_type": ["bearer", "mac_dms", "website_cookies"],
        }

    @staticmethod
    def _parse_register_success(body: dict[str, Any]) -> dict[str, Any] | None:
        try:
            tokens = body["response"]["success"]["tokens"]
            bearer = tokens["bearer"]
            if not (bearer.get("refresh_token") and bearer.get("access_token")):
                return None
            return {
                "refresh_token": bearer["refresh_token"],
                "access_token": bearer["access_token"],
                "expires_in": int(bearer.get("expires_in") or 3600),
                "mac_dms": tokens.get("mac_dms"),
            }
        except (KeyError, TypeError, ValueError):
            return None

    async def _register_device(self) -> bool:
        """Registra il device virtuale scambiando l'authorization_code con i token.

        Prova alcune varianti (formato del serial, versione app, endpoint) perché
        Amazon risponde con un generico `InvalidValue` sia per seriali in formato
        sbagliato sia per payload datati. Ogni tentativo è loggato con l'errore.
        """
        login = self.login
        if login is None:
            return False
        if login.refresh_token and login.access_token:
            return True
        code = login.authorization_code
        if not code or not login.code_verifier:
            log.warning("Registrazione impossibile: manca authorization_code o code_verifier")
            return False

        page = login.url
        endpoints = [f"https://api.{page}/auth/register"]
        if page.lower() != "amazon.com":
            endpoints.append("https://api.amazon.com/auth/register")
        serials: list[tuple[str, str]] = [("uuid", login.uuid)]
        random_serial = secrets.token_hex(16)
        if random_serial != login.uuid.lower():
            serials.append(("random", random_serial))

        timeout = aiohttp.ClientTimeout(total=30, connect=15)
        # Session senza cookie del browser: la registrazione è indipendente dai cookie.
        jar = aiohttp.CookieJar(unsafe=True)
        async with aiohttp.ClientSession(cookie_jar=jar, timeout=timeout) as session:
            for serial_label, serial in serials:
                for variant_label, app_version, os_version, user_agent in self._REGISTER_VARIANTS:
                    payload = self._register_payload(
                        page=page,
                        serial=serial,
                        client_id=login.deviceid,
                        auth_code=code,
                        code_verifier=login.code_verifier,
                        app_version=app_version,
                        os_version=os_version,
                    )
                    for endpoint in endpoints:
                        headers = {
                            "User-Agent": user_agent,
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                            "Accept-Language": "en-US",
                            "x-amzn-identity-auth-domain": endpoint.split("/")[2],
                        }
                        label = f"serial={serial_label} versione={variant_label} {endpoint}"
                        try:
                            async with session.post(
                                endpoint, json=payload, headers=headers, allow_redirects=False
                            ) as resp:
                                text = await resp.text()
                                status = resp.status
                        except Exception as ex:  # noqa: BLE001
                            log.warning("Registrazione [%s]: errore rete %s: %s", label, type(ex).__name__, ex)
                            continue
                        if status == 200:
                            try:
                                data = json.loads(text)
                            except ValueError:
                                log.warning("Registrazione [%s]: risposta non JSON", label)
                                continue
                            tokens = self._parse_register_success(data)
                            if not tokens:
                                log.warning("Registrazione [%s]: successo senza token", label)
                                continue
                            login.refresh_token = tokens["refresh_token"]
                            login.access_token = tokens["access_token"]
                            login.mac_dms = tokens["mac_dms"]
                            login.expires_in = time.time() + tokens["expires_in"]
                            login.authorization_code = None
                            log.info("Registrazione riuscita [%s]", label)
                            self._persist_session()
                            return True
                        # Errore: estrai codice e messaggio senza stampare valori sensibili
                        code_err = ""
                        msg_err = ""
                        try:
                            err = json.loads(text).get("response", {}).get("error", {})
                            code_err = str(err.get("code") or "")
                            msg_err = str(err.get("message") or "")
                        except Exception:  # noqa: BLE001
                            msg_err = text[:120].replace("\n", " ")
                        log.warning(
                            "Registrazione [%s]: HTTP %s %s %s", label, status, code_err, msg_err
                        )
        return False

    async def _complete_verification(self, verbose: bool = True) -> bool:
        """Trasforma i dati catturati dal browser in una sessione Alexa valida.

        Passi: registrazione del device virtuale (token + capability + cookie),
        verifica identità, finalizzazione. Ogni passo è loggato per poter capire
        dove si blocca se Amazon cambia qualcosa.
        """
        login = self.login
        if login is None:
            return False
        debug_info = self._attach_verify_log() if verbose else None
        verified = False
        try:
            if not login.refresh_token and (login.authorization_code or login.access_token):
                log.info("Registrazione del dispositivo virtuale su Amazon…")
                ok = False
                if login.authorization_code:
                    try:
                        ok = await self._register_device()
                    except Exception as ex:  # noqa: BLE001
                        log.warning("Registrazione (varianti) fallita: %s: %s", type(ex).__name__, ex)
                if not ok:
                    try:
                        ok = await login.get_tokens()
                    except Exception as ex:  # noqa: BLE001
                        log.warning("Registrazione token fallita: %s", ex)
                log.info("Token ottenuti: %s", ok)
                if ok:
                    login.authorization_code = None
                    try:
                        caps = await login.register_capabilities()
                        log.info("Registrazione capability: %s", caps)
                    except Exception as ex:  # noqa: BLE001
                        log.warning("Registrazione capability fallita: %s", ex)
                    try:
                        exchanged = await login.exchange_token_for_cookies()
                        log.info("Scambio token/cookie: %s", exchanged)
                    except Exception as ex:  # noqa: BLE001
                        log.warning("Scambio token/cookie fallito: %s", ex)

            log.info("Verifica identità della sessione…")
            ok = False
            try:
                ok = await login.test_loggedin()
            except Exception as ex:  # noqa: BLE001
                log.warning("test_loggedin ha sollevato: %s: %s", type(ex).__name__, ex)
            if not ok:
                try:
                    await login.login()
                    ok = bool(login.status and login.status.get("login_successful"))
                except Exception as ex:  # noqa: BLE001
                    log.warning("login() di recupero fallito: %s: %s", type(ex).__name__, ex)
            if not ok:
                log.warning("Verifica sessione non riuscita (status=%s)", login.status)
                return False
            await login.finalize_login()
            self._persist_session()
            verified = True
            log.info("Sessione verificata e salvata")
            return True
        finally:
            self._detach_verify_log(debug_info)
            if verified:
                # Il log di verifica serve solo in caso di problemi.
                with contextlib.suppress(OSError):
                    self._verify_log_path(self.config).unlink()

    # -- connessione -------------------------------------------------------
    async def connect(self) -> bool:
        """Riprende la sessione salvata (cookie, token o verifica in sospeso)."""
        if not self.config.get("email"):
            log.info("Nessun account configurato")
            return False
        self.config.device_uuid()  # migra/valida l'uuid prima di tutto
        if not self.config.has_credentials():
            log.info("Nessuna credenziale salvata")
            return False
        if self.login and not self.login.session.closed:
            await self.close()
        password, otp_secret = self.config.effective_secrets()
        self.login = self._make_login(
            self.config.get("email", ""),
            password,
            self.config.get("url", "amazon.it"),
            otp_secret,
        )
        self._restore_pending_cookies(self.login)
        oauth = self.config.get("oauth") or {}
        has_pending = bool(
            oauth.get("refresh_token")
            or oauth.get("authorization_code")
            or oauth.get("access_token")
        )
        try:
            if has_pending:
                log.info("Ripresa sessione da token/codici salvati")
                ok = await self._complete_verification(verbose=False)
            else:
                if self._cookie_files_exist():
                    staged = await self.login.load_cookie()
                    log.debug("Cookie caricati da disco: %s", bool(staged))
                await self.login.login()
                ok = bool(
                    self.login.status and self.login.status.get("login_successful")
                )
                if ok:
                    self._persist_session()
        except AlexapyPyotpInvalidKey as ex:
            log.warning("Chiave TOTP non valida: %s", ex)
            return False
        except Exception as ex:  # noqa: BLE001
            log.warning("Ripresa sessione fallita: %s: %s", type(ex).__name__, ex)
            return False

        if ok:
            try:
                await self.refresh_devices()
                self.ready = True
            except Exception as ex:  # noqa: BLE001
                log.warning("Lettura dispositivi fallita: %s", ex)
                ok = False
        else:
            log.info("Sessione non valida: %s", self.login.status if self.login else None)
        return ok

    async def login_with_credentials(
        self,
        email: str,
        password: str,
        url: str,
        otp_secret: str = "",
    ) -> tuple[bool, str]:
        """Tenta il login diretto con email/password (senza browser).

        Se c'è una sessione catturata dal browser in attesa di verifica per lo
        stesso account, tenta prima di completarla senza rifare il login.
        """
        pending_oauth = self.config.get("oauth") or {}
        if (
            self.config.get("email", "").lower() == email.lower()
            and (
                pending_oauth.get("authorization_code")
                or pending_oauth.get("access_token")
            )
        ):
            log.info("Trovata sessione in attesa: nuovo tentativo di verifica")
            if await self.connect():
                return True, ""
        if self.login:
            await self.close()
        self.config.clear_session()
        self.login = self._make_login(email, password, url, otp_secret)
        try:
            await self.login.login()
        except AlexapyPyotpInvalidKey:
            return False, "Chiave 2FA non valida."
        except Exception as ex:  # noqa: BLE001
            log.warning("Login diretto fallito: %s", ex)
            return False, f"Errore di connessione: {ex}"

        status = self.login.status or {}
        if status.get("login_successful"):
            self._persist_session()
            await self.refresh_devices()
            self.ready = True
            return True, ""
        if status.get("captcha_required"):
            return False, "Amazon chiede un CAPTCHA: usa il login dal browser."
        if status.get("securitycode_required") or status.get("verificationcode_required"):
            return False, "Serve il codice 2FA: configura la chiave TOTP o usa il login dal browser."
        if status.get("authselect_required") or status.get("claimspicker_required"):
            return False, "Amazon chiede una verifica aggiuntiva: usa il login dal browser."
        if status.get("error_message"):
            return False, str(status["error_message"])
        return False, "Credenziali non accettate: usa il login dal browser."

    async def start_proxy_login(
        self, email: str, password: str, url: str, otp_secret: str = ""
    ) -> str:
        """Avvia il proxy locale di login e restituisce l'URL da aprire nel browser."""
        await self.stop_proxy()
        self.config.clear_session()
        if self.login:
            await self.close()
        self.login = self._make_login(email, password, url, otp_secret)
        self.proxy = AlexaProxy(self.login, "http://127.0.0.1")
        try:
            self.proxy.session.timeout = httpx.Timeout(
                connect=30.0, read=120.0, write=30.0, pool=30.0
            )
        except Exception:  # noqa: BLE001
            log.debug("Timeout proxy non impostato", exc_info=True)
        if self.login.session is not None:
            self.login.session.cookie_jar.clear()
        await self.proxy.start_proxy(host="127.0.0.1")
        base = str(self.proxy.access_url())
        self.login.proxy_url = base
        return base

    async def wait_for_proxy_login(self, timeout: float = PROXY_TIMEOUT) -> tuple[bool, str]:
        """Attende il login nel browser e completa la verifica della sessione."""
        if not self.login:
            return False, "Login non avviato."
        deadline = time.monotonic() + timeout
        delay = 0.5
        attempts = 0
        captured_once = False
        while time.monotonic() < deadline:
            await asyncio.sleep(delay)
            delay = min(2.0, delay * 1.5)
            proxy = self.proxy
            if proxy is None:
                return False, "Login annullato."
            login = self.login
            if login is None:
                return False, "Sessione chiusa."
            captured = bool(
                login.authorization_code
                or login.access_token
                or (login.status or {}).get("login_successful")
                or not proxy.active
            )
            if not captured:
                continue
            if not captured_once:
                captured_once = True
                self._save_pending_auth()
                log.info("Login nel browser completato: avvio verifica sessione")
            attempts += 1
            log.info("Verifica sessione, tentativo %d", attempts)
            try:
                ok = await self._complete_verification(verbose=True)
            except Exception as ex:  # noqa: BLE001
                log.warning("Verifica sessione fallita: %s: %s", type(ex).__name__, ex)
                ok = False
            if ok:
                await self.stop_proxy()
                try:
                    await self.refresh_devices()
                except Exception as ex:  # noqa: BLE001
                    log.warning("Lettura dispositivi fallita: %s", ex)
                    return False, f"Login riuscito ma lettura dispositivi fallita: {ex}"
                self.ready = True
                return True, ""
            if attempts >= 3:
                break
            await asyncio.sleep(2.0)
        await self.stop_proxy()
        self._save_pending_auth()
        if not captured_once:
            return False, "Tempo scaduto: login non completato."
        return False, (
            "Login nel browser completato ma la verifica della sessione Amazon non è "
            "riuscita. Dettagli in login-debug.log. Premi «Accedi» per riprovare."
        )

    async def stop_proxy(self) -> None:
        proxy, self.proxy = self.proxy, None
        if proxy is not None:
            try:
                await proxy.stop_proxy()
            except Exception:  # noqa: BLE001
                log.debug("Arresto proxy fallito", exc_info=True)

    async def logout(self) -> None:
        await self.stop_proxy()
        await self.close()
        self.config.clear_session()
        self.devices = []
        self.ready = False

    async def close(self) -> None:
        self.ready = False
        login, self.login = self.login, None
        if login is not None:
            try:
                await login.close()
            except Exception:  # noqa: BLE001
                log.debug("Chiusura sessione fallita", exc_info=True)

    # -- dispositivi -------------------------------------------------------
    async def refresh_devices(self) -> list[Device]:
        if not self.login:
            raise NotLoggedInError()
        raw_devices = await AlexaAPI.get_devices(self.login) or []
        devices: list[Device] = []
        for raw in raw_devices:
            serial = raw.get("serialNumber") or raw.get("deviceSerialNumber")
            name = raw.get("accountName") or raw.get("friendlyName") or ""
            family = raw.get("deviceFamily") or ""
            dtype = raw.get("deviceType") or ""
            if not serial or not name:
                continue
            # Esclude i gruppi multi-room (WHA) e i device virtuali senza speaker.
            is_echo = bool(raw.get("capabilities")) or family in _ECHO_FAMILIES or (
                not family and dtype
            )
            if family == "WHA" or not is_echo:
                continue
            devices.append(
                Device(
                    serial=serial,
                    name=name,
                    device_type=dtype,
                    family=family,
                    online=bool(raw.get("online", True)),
                    raw=raw,
                )
            )
        devices.sort(key=lambda d: (not d.online, d.name.lower()))
        self.devices = devices
        log.info("Trovati %d dispositivi Echo", len(devices))
        return devices

    def selected_device(self) -> Device | None:
        serial = self.config.get("device_serial", "")
        if serial:
            for dev in self.devices:
                if dev.serial == serial:
                    return dev
        return None

    def _api_for(self, device: Device) -> AlexaAPI:
        if not self.login:
            raise NotLoggedInError()
        locale = "it-IT" if "it" in str(self.config.get("url", "")) else "en-US"
        return AlexaAPI(_DeviceShim(device.raw, locale=locale), self.login)

    # -- comandi -----------------------------------------------------------
    async def announce(self, text: str, serial: str | None = None) -> None:
        """Fa pronunciare il testo all'Echo scelto (con bip iniziale)."""
        if not self.login or not self.ready:
            raise NotLoggedInError()
        device = self._find_device(serial)
        api = self._api_for(device)
        log.info("Invio annuncio a %s (%d caratteri)", device.name, len(text))
        await api.send_announcement(
            text,
            method="all",
            title="Interfono",
            targets=[device.serial],
            queue_delay=0.2,
        )

    async def set_volume(self, level: float, serial: str | None = None) -> None:
        if not self.login or not self.ready:
            raise NotLoggedInError()
        device = self._find_device(serial)
        api = self._api_for(device)
        await api.set_volume(max(0.0, min(1.0, float(level))), queue_delay=0.2)

    def _find_device(self, serial: str | None) -> Device:
        wanted = serial or self.config.get("device_serial", "")
        for dev in self.devices:
            if dev.serial == wanted:
                return dev
        if self.devices:
            return self.devices[0]
        raise NotLoggedInError()

    # -- storico voci (canale in arrivo) -----------------------------------
    async def poll_history(self) -> list[HistoryEvent]:
        """Legge gli ultimi comandi vocali dallo storico Amazon."""
        if not self.login or not self.ready:
            raise NotLoggedInError()
        records = await AlexaAPI.get_customer_history_records(
            self.login, max_record_size=25, max_pages=1
        )
        events: list[HistoryEvent] = []
        for rec in records or []:
            serial = rec.get("deviceSerialNumber")
            summary = ((rec.get("description") or {}).get("summary") or "").strip()
            ts = rec.get("creationTimestamp")
            utter = rec.get("utteranceType")
            if not serial or not summary or not isinstance(ts, (int, float)):
                continue
            if utter in _NOISE_UTTERANCES:
                continue
            if not any(ch.isalnum() for ch in summary):
                continue
            events.append(
                HistoryEvent(
                    ts_ms=int(ts),
                    serial=str(serial),
                    summary=summary,
                    response=str(rec.get("alexaResponse") or ""),
                    utter_type=utter,
                )
            )
        events.sort(key=lambda e: e.ts_ms)
        return events

    def save_devices_cache(self) -> None:
        """Ricorda i nomi dei device per mostrarli prima del reconnect."""
