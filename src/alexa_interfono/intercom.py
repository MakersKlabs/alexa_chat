"""Interpretazione delle frasi rilevate dall'Echo (logica pura, testabile)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

_LEADING_FILLERS = {"a", "che", "di", "del", "della", "tutti"}

# Risposte con cui Alexa conferma di aver avviato un annuncio (IT/EN).
ANNOUNCE_RESPONSE_MARKERS = (
    "annuncio in corso",
    "annuncio inviato",
    "announcement",
    "annuncio effettuato",
)


def normalize(text: str) -> str:
    """Minuscolo, senza accenti, punteggiatura ridotta a spazi."""
    decomposed = unicodedata.normalize("NFD", text or "")
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    stripped = stripped.lower().replace("'", " ")
    stripped = re.sub(r"[^\w\s]", " ", stripped)
    return " ".join(stripped.split())


def _phrase_in_text(phrase: str, text: str) -> bool:
    """True se `phrase` compare in `text` come sequenza di parole intere."""
    if not phrase:
        return False
    return f" {phrase} " in f" {text} "


@dataclass(frozen=True)
class Incoming:
    """Messaggio o chiamata in arrivo dal piano di sopra."""

    kind: str  # "message" | "call"
    text: str
    raw_summary: str
    ts_ms: int
    serial: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "raw_summary": self.raw_summary,
            "ts_ms": self.ts_ms,
            "serial": self.serial,
        }


def _is_announce_response(response: str) -> bool:
    norm = normalize(response)
    if not norm:
        return False
    return any(normalize(marker) in norm for marker in ANNOUNCE_RESPONSE_MARKERS)


def _clean_message(text: str, prefix: str) -> str:
    """Ripulisce il testo dopo il prefisso, togliendo destinatario e congiunzioni.

    Esempi:
      "di' a Mattia che non capisco" -> "non capisco"
      "di' a Mattia se vuole venire a cena" -> "se vuole venire a cena"
      "di' a tutti che cena pronta" -> "cena pronta"
      "annuncia: cena pronta" -> "cena pronta"
    """
    words = (text or "").split()
    prefix_norm = normalize(prefix)
    if prefix_norm in ("di a", "dillo a") and words:
        if normalize(words[0]) == "tutti":
            words = words[1:]
        elif len(words) >= 2 and normalize(words[1]) in (
            "che",
            "di",
            "se",
            "del",
            "della",
            "de",
        ):
            words = words[1:]  # toglie il nome del destinatario
    while words and normalize(words[0]) in _LEADING_FILLERS:
        words = words[1:]
    return " ".join(words).strip(" ,.:;-–—")


def classify(
    summary: str, settings: Mapping[str, Any], response: str = ""
) -> Incoming | None:
    """Classifica la trascrizione di un comando rivolto all'Echo.

    - "annuncia <testo>", "dì a Mattia che <testo>", "dì a tutti che <testo>"
      -> messaggio (testo ripulito)
    - se Alexa ha risposto "annuncio in corso" la frase è comunque un annuncio
    - "interfono" / "chiama giù" -> chiamata
    - altro -> None (ignorato)
    """
    raw = (summary or "").strip()
    if not raw:
        return None
    norm = normalize(raw)

    if settings.get("detect_messages", True):
        prefixes = list(settings.get("announce_prefixes") or [])
        for prefix in prefixes:
            p_words = normalize(prefix).split()
            if not p_words:
                continue
            words = raw.split()
            norm_words = [normalize(w) for w in words]
            if len(norm_words) >= len(p_words) and norm_words[: len(p_words)] == p_words:
                rest = " ".join(words[len(p_words) :]).strip(" ,.:;-–—")
                text = _clean_message(rest, prefix)
                if text:
                    return Incoming(kind="message", text=text, raw_summary=raw, ts_ms=0)
    if settings.get("detect_calls", True):
        for trigger in settings.get("call_triggers") or []:
            if _phrase_in_text(normalize(trigger), norm):
                return Incoming(kind="call", text="", raw_summary=raw, ts_ms=0)

    # Fallback: Alexa conferma di aver fatto l'annuncio ma la frase non ha un
    # prefisso noto (spesso perché la trascrizione ASR è approssimativa).
    if settings.get("detect_messages", True) and _is_announce_response(response):
        text = _clean_message(raw, "")
        if text:
            return Incoming(kind="message", text=text, raw_summary=raw, ts_ms=0)

    return None
