"""Portachiavi di sistema (libsecret / GNOME Keyring) per password e chiave 2FA.

Se libsecret non è disponibile (o il keyring non è sbloccato), i chiamanti
ricadono sul salvataggio in config.json (comunque con permessi 0600).
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

_SCHEMA_NAME = "org.klabs.AlexaInterfono"
_LABEL = "Interfono Alexa"
_FIELDS = ("password", "otp")


def _import_secret():
    import gi

    gi.require_version("Secret", "1")
    from gi.repository import Secret

    return Secret


def available() -> bool:
    """True se libsecret è utilizzabile in questo ambiente."""
    try:
        _import_secret()
        return True
    except Exception:  # noqa: BLE001
        return False


def _schema(Secret):
    return Secret.Schema.new(
        _SCHEMA_NAME,
        Secret.SchemaFlags.NONE,
        {
            "account": Secret.SchemaAttributeType.STRING,
            "field": Secret.SchemaAttributeType.STRING,
        },
    )


def _attrs(account: str, field: str) -> dict[str, str]:
    return {"account": account, "field": field}


def store(account: str, password: str | None = None, otp: str | None = None) -> bool:
    """Salva password e/o chiave TOTP nel portachiavi per l'account dato."""
    if not account:
        return False
    try:
        Secret = _import_secret()
        schema = _schema(Secret)
        stored_any = False
        for field, value in (("password", password), ("otp", otp)):
            if value:
                ok = Secret.password_store_sync(
                    schema,
                    _attrs(account, field),
                    Secret.COLLECTION_DEFAULT,
                    f"{_LABEL} — {field} ({account})",
                    value,
                    None,
                )
                if not ok:
                    log.warning("Salvataggio %s nel portachiavi non riuscito", field)
                    return stored_any
                stored_any = True
            elif value == "":
                Secret.password_clear_sync(schema, _attrs(account, field), None)
        return stored_any
    except Exception as ex:  # noqa: BLE001
        log.warning("Portachiavi non utilizzabile: %s", ex)
        return False


def load(account: str) -> tuple[str, str]:
    """Legge (password, chiave TOTP) dal portachiavi; stringa vuota se assenti."""
    if not account:
        return "", ""
    try:
        Secret = _import_secret()
        schema = _schema(Secret)
        password = Secret.password_lookup_sync(
            schema, _attrs(account, "password"), None
        ) or ""
        otp = Secret.password_lookup_sync(schema, _attrs(account, "otp"), None) or ""
        return password, otp
    except Exception as ex:  # noqa: BLE001
        log.debug("Lettura portachiavi fallita: %s", ex)
        return "", ""


def clear(account: str) -> None:
    """Rimuove i segreti dell'account dal portachiavi."""
    if not account:
        return
    try:
        Secret = _import_secret()
        schema = _schema(Secret)
        for field in _FIELDS:
            Secret.password_clear_sync(schema, _attrs(account, field), None)
    except Exception as ex:  # noqa: BLE001
        log.debug("Pulizia portachiavi fallita: %s", ex)
