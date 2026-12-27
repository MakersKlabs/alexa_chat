"""Motore asincrono: gira asyncio in un thread dedicato e parla con la UI via eventi.

Tutte le chiamate a alexapy avvengono nel loop del thread; i risultati tornano
alla UI tramite `emit`, che la UI inoltra al main loop GLib con GLib.idle_add.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from alexapy.errors import (
    AlexapyConnectionError,
    AlexapyLoginError,
    AlexapyTooManyRequestsError,
)

from .alexa_backend import AlexaBackend, Device, NotLoggedInError
from .config import Config
from .intercom import Incoming, classify

log = logging.getLogger(__name__)

EventFn = Callable[[str, dict[str, Any]], None]

LOOKBACK_MS = 20_000       # riaccetta record con timestamp vicino al watermark (dedup)
CATCHUP_LIMIT_MS = 300_000  # dopo un lungo stop riparti da adesso, non dal passato
MAX_SEEN = 200


class Runtime:
    def __init__(self, config: Config, emit: EventFn) -> None:
        self.config = config
        self._emit_raw = emit
        self.backend = AlexaBackend(config)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._poller: asyncio.Task | None = None
        self._proxy_task: asyncio.Task | None = None
        self._stopping = False
        self._state = "starting"
        self._foreground = True
        self._seen: list[str] = []

    # -- eventi ------------------------------------------------------------
    def emit(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        try:
            self._emit_raw(kind, payload or {})
        except Exception:  # noqa: BLE001
            log.exception("Listener UI fallito per evento %s", kind)

    def _set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        log.info("Stato: %s %s", state, detail)
        self.emit("state", {"state": state, "detail": detail})

    @property
    def state(self) -> str:
        return self._state

    def set_foreground(self, foreground: bool) -> None:
        """Finestra visibile: polling più frequente; in background più rado."""
        self._foreground = bool(foreground)

    # -- ciclo di vita -----------------------------------------------------
    def start(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._thread_main, daemon=True, name="alexa-loop")
        self._thread.start()

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._bootstrap())
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:  # noqa: BLE001
                log.debug("Chiusura loop con errori", exc_info=True)
            finally:
                loop.close()

    def stop(self) -> None:
        if self._stopping or not self._loop:
            return
        self._stopping = True
        try:
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            fut.result(timeout=3)
        except Exception:  # noqa: BLE001
            log.debug("Shutdown asincrono non completato", exc_info=True)
        with contextlib.suppress(Exception):
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread:
            self._thread.join(timeout=3)

    async def _shutdown(self) -> None:
        for task in (self._proxy_task, self._poller):
            if task and not task.done():
                task.cancel()
        await self.backend.stop_proxy()
        await self.backend.close()

    def _submit(self, coro) -> concurrent.futures.Future:
        if not self._loop:
            raise RuntimeError("Runtime non avviato")
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    # -- avvio -------------------------------------------------------------
    async def _bootstrap(self) -> None:
        self._set_state("connecting")
        try:
            ok = await self.backend.connect()
        except Exception as ex:  # noqa: BLE001
            log.exception("Errore in connessione")
            self._set_state("error", str(ex))
            return
        if ok:
            self._after_login()
        else:
            self._set_state("login_required")

    def _after_login(self) -> None:
        devices = self.backend.devices
        self.emit("devices", {"devices": self._devices_payload(devices)})
        self._ensure_device_selected()
        self._set_state("online")
        self._start_poller()

    def _devices_payload(self, devices: list[Device]) -> list[dict[str, Any]]:
        return [
            {
                "serial": d.serial,
                "name": d.name,
                "label": d.label(),
                "family": d.family,
                "online": d.online,
                "selected": d.serial == self.config.get("device_serial", ""),
            }
            for d in devices
        ]

    def _ensure_device_selected(self) -> None:
        devices = self.backend.devices
        if not devices:
            return
        current = self.config.get("device_serial", "")
        match = next((d for d in devices if d.serial == current), None)
        if match is None:
            match = devices[0]
            log.info("Dispositivo selezionato automaticamente: %s", match.name)
        if match.serial != current or match.name != self.config.get("device_name", ""):
            self.config.update(device_serial=match.serial, device_name=match.name)

    # -- login interattivo -------------------------------------------------
    async def _do_login_direct(
        self, email: str, password: str, url: str, otp_secret: str, remember: bool
    ) -> None:
        self._set_state("connecting")
        try:
            ok, error = await self.backend.login_with_credentials(
                email, password, url, otp_secret
            )
        except Exception as ex:  # noqa: BLE001
            log.exception("Login diretto")
            ok, error = False, f"Errore imprevisto: {ex}"
        if ok:
            self._save_login_fields(email, password, url, otp_secret, remember)
            self.emit("login_result", {"ok": True, "error": ""})
            self._after_login()
            return
        log.info("Login diretto non riuscito: %s", error)
        self.emit("login_result", {"ok": False, "error": error, "need_browser": True})

    def _save_login_fields(
        self, email: str, password: str, url: str, otp_secret: str, remember: bool
    ) -> None:
        """Salva i dati di accesso: password/TOTP nel portachiavi se possibile."""
        self.config.update(email=email, url=url, remember_password=bool(remember))
        self.config.save_secrets(email, password, otp_secret, bool(remember))

    def login_with_credentials(
        self, email: str, password: str, url: str, otp_secret: str, remember: bool
    ) -> None:
        self._submit(
            self._do_login_direct(email, password, url, otp_secret, remember)
        )

    async def _do_proxy_login(
        self, email: str, password: str, url: str, otp_secret: str, remember: bool
    ) -> None:
        self._set_state("connecting")
        try:
            proxy_url = await self.backend.start_proxy_login(
                email, password, url, otp_secret
            )
        except Exception as ex:  # noqa: BLE001
            log.exception("Avvio proxy login")
            self.emit("login_result", {"ok": False, "error": f"Proxy non avviato: {ex}"})
            return
        self._save_login_fields(email, password, url, otp_secret, remember)
        self._set_state("proxy_waiting")
        self.emit("proxy_url", {"url": proxy_url})

        async def _waiter() -> None:
            ok, error = await self.backend.wait_for_proxy_login()
            if ok:
                self.emit("login_result", {"ok": True, "error": ""})
                self._after_login()
            else:
                self._set_state("login_required", error)
                self.emit("login_result", {"ok": False, "error": error})

        self._proxy_task = asyncio.create_task(_waiter())

    def start_proxy_login(
        self, email: str, password: str, url: str, otp_secret: str, remember: bool
    ) -> None:
        if self._proxy_task and not self._proxy_task.done():
            self._proxy_task.cancel()
        self._submit(self._do_proxy_login(email, password, url, otp_secret, remember))

    def cancel_proxy_login(self) -> None:
        self._submit(self._cancel_proxy())

    async def _cancel_proxy(self) -> None:
        if self._proxy_task and not self._proxy_task.done():
            self._proxy_task.cancel()
        await self.backend.stop_proxy()
        self._set_state("login_required", "Login annullato")

    def logout(self) -> None:
        self._submit(self._do_logout())

    async def _do_logout(self) -> None:
        if self._poller and not self._poller.done():
            self._poller.cancel()
        await self.backend.logout()
        self.config.update(device_serial="", device_name="", last_history_ts=0)
        self.emit("devices", {"devices": []})
        self._set_state("login_required")

    def reconnect(self) -> None:
        self._submit(self._do_reconnect())

    async def _do_reconnect(self) -> None:
        if self._poller and not self._poller.done():
            self._poller.cancel()
        self._set_state("connecting")
        try:
            ok = await self.backend.connect()
        except Exception as ex:  # noqa: BLE001
            log.exception("Riconnessione")
            self._set_state("error", str(ex))
            return
        if ok:
            self._after_login()
        else:
            self._set_state("login_required", "Sessione scaduta, rifai il login.")

    # -- azioni ------------------------------------------------------------
    def send_message(self, text: str) -> None:
        self._submit(self._do_send(text))

    async def _do_send(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if not self.backend.ready:
            self.emit("sent", {"ok": False, "text": text, "error": "Non connesso"})
            return
        try:
            await self.backend.announce(text)
            self.emit("sent", {"ok": True, "text": text, "error": ""})
        except NotLoggedInError:
            self.emit("sent", {"ok": False, "text": text, "error": "Sessione scaduta"})
            self._set_state("expired", "Sessione scaduta, rifai il login.")
        except Exception as ex:  # noqa: BLE001
            log.warning("Invio annuncio fallito: %s", ex)
            self.emit("sent", {"ok": False, "text": text, "error": str(ex)})

    def set_volume(self, level: float) -> None:
        self._submit(self._do_set_volume(level))

    async def _do_set_volume(self, level: float) -> None:
        self.config["volume"] = max(0.0, min(1.0, level))
        if not self.backend.ready:
            return
        try:
            await self.backend.set_volume(level)
            self.emit("volume_set", {"ok": True, "level": level})
        except Exception as ex:  # noqa: BLE001
            log.warning("Impostazione volume fallita: %s", ex)
            self.emit("volume_set", {"ok": False, "level": level, "error": str(ex)})

    def select_device(self, serial: str) -> None:
        self._submit(self._do_select_device(serial))

    async def _do_select_device(self, serial: str) -> None:
        dev = next((d for d in self.backend.devices if d.serial == serial), None)
        if not dev:
            return
        self.config.update(device_serial=dev.serial, device_name=dev.name, last_history_ts=0)
        self._seen.clear()
        self.emit("devices", {"devices": self._devices_payload(self.backend.devices)})
        self.emit("toast", {"text": f"Echo selezionato: {dev.name}"})

    def refresh_devices(self) -> None:
        self._submit(self._do_refresh_devices())

    async def _do_refresh_devices(self) -> None:
        if not self.backend.ready:
            return
        try:
            devices = await self.backend.refresh_devices()
            self._ensure_device_selected()
            self.emit("devices", {"devices": self._devices_payload(devices)})
        except Exception as ex:  # noqa: BLE001
            log.warning("Aggiornamento dispositivi fallito: %s", ex)

    # -- poller ------------------------------------------------------------
    def _start_poller(self) -> None:
        if self._poller and not self._poller.done():
            self._poller.cancel()

        async def _runner() -> None:
            # Evita di riprodurre arretrati enormi dopo un lungo periodo di stop.
            now_ms = int(time.time() * 1000)
            wm = int(self.config.get("last_history_ts") or 0)
            if wm and now_ms - wm > CATCHUP_LIMIT_MS:
                self.config["last_history_ts"] = now_ms - 5_000
                self.config.save()
                self._seen.clear()
            await self._poll_loop()

        self._poller = asyncio.create_task(_runner())

    async def _poll_loop(self) -> None:
        while not self._stopping:
            base_interval = float(self.config.get("poll_interval") or 3.0)
            interval = base_interval if self._foreground else base_interval * 3.0
            if not self.backend.ready:
                await asyncio.sleep(2)
                continue
            if not self.config.get("device_serial"):
                await asyncio.sleep(2)
                continue
            try:
                await self._poll_once()
                if self._state == "offline":
                    self._set_state("online")
                wait = interval
            except AlexapyTooManyRequestsError:
                log.warning("Rate limit Amazon: pausa 60s")
                wait = 60.0
            except AlexapyLoginError as ex:
                log.warning("Sessione scaduta: %s", ex)
                self._set_state("expired", "Sessione scaduta, rifai il login.")
                wait = 30.0
            except AlexapyConnectionError as ex:
                log.warning("Problema di rete: %s", ex)
                self._set_state("offline", "Nessuna connessione")
                wait = 10.0
            except asyncio.CancelledError:
                raise
            except Exception as ex:  # noqa: BLE001
                log.warning("Polling storico fallito: %s", ex)
                wait = 15.0
            await asyncio.sleep(wait)

    async def _poll_once(self) -> None:
        events = await self.backend.poll_history()
        now_ms = int(time.time() * 1000)
        wm = int(self.config.get("last_history_ts") or 0)
        if wm == 0:
            # Primo avvio: parti da adesso, senza riprodurre lo storico.
            self.config.update(last_history_ts=now_ms - 2_000)
            self.config.save()
            return

        selected = self.config.get("device_serial", "")
        new_events = [
            ev
            for ev in events
            if ev.ts_ms >= wm - LOOKBACK_MS and f"{ev.ts_ms}|{ev.summary}" not in self._seen
        ]
        if not new_events:
            return
        # Segna tutto come visto, anche quello che non ci riguarda.
        newest = max(ev.ts_ms for ev in new_events)
        for ev in new_events:
            key = f"{ev.ts_ms}|{ev.summary}"
            self._seen.append(key)
            if selected and ev.serial and ev.serial != selected:
                continue
            incoming = classify(ev.summary, self.config.snapshot(), ev.response)
            if incoming is None:
                continue
            incoming = Incoming(
                kind=incoming.kind,
                text=incoming.text,
                raw_summary=incoming.raw_summary,
                ts_ms=ev.ts_ms,
                serial=ev.serial,
            )
            log.info(
                "In arrivo (%s) · %d caratteri",
                incoming.kind,
                len(incoming.text or incoming.raw_summary),
            )
            self.emit("incoming", incoming.to_dict())

        del self._seen[: max(0, len(self._seen) - MAX_SEEN)]
        if newest > wm:
            self.config["last_history_ts"] = newest
            self.config.save()
