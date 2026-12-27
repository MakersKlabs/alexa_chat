"""Suoni e voce locale per i messaggi in arrivo."""

from __future__ import annotations

import contextlib
import importlib.util
import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger(__name__)

SAMPLE_RATE = 44100

# Cartelle in cui cercare i modelli vocali Piper (*.onnx).
VOICE_DIRS = [
    Path.home() / ".local" / "share" / "alexa-interfono" / "voices",
    Path.home() / ".config" / "alexa-interfono" / "voices",
    Path.home() / "models",
    Path.home() / "models" / "piper",
    Path.home() / "jarvis" / "models" / "piper",
]
_QUALITY_RANK = {"high": 0, "medium": 1, "low": 2, "x_low": 3}
_tts_lock = threading.Lock()
_tts_counter = 0


def _tone(freq: float, seconds: float, volume: float = 0.35) -> bytes:
    frames = int(SAMPLE_RATE * seconds)
    fade = max(1, int(SAMPLE_RATE * 0.012))
    out = bytearray()
    for i in range(frames):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > frames - fade:
            env = max(0.0, (frames - i) / fade)
        sample = math.sin(2 * math.pi * freq * i / SAMPLE_RATE) * volume * env
        out += struct.pack("<h", int(sample * 32767))
    return bytes(out)


def ensure_chime(cache_dir: Path) -> Path:
    """Genera (una volta sola) un breve motivo di campanello a due note."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / "campanello.wav"
    if path.exists() and path.stat().st_size > 1000:
        return path
    gap = b"\x00\x00" * int(SAMPLE_RATE * 0.06)
    data = _tone(830.6, 0.18) + gap + _tone(1244.5, 0.32, 0.4)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(data)
    tmp.replace(path)
    return path


def _player_candidates(path: Path) -> list[list[str]]:
    candidates: list[list[str]] = []
    if shutil.which("pw-play"):
        candidates.append(["pw-play", "--volume=0.9", str(path)])
    if shutil.which("paplay"):
        candidates.append(["paplay", str(path)])
    if shutil.which("canberra-gtk-play"):
        candidates.append(["canberra-gtk-play", "-f", str(path)])
    if shutil.which("aplay"):
        candidates.append(["aplay", "-q", str(path)])
    return candidates


def play_file(path: Path) -> bool:
    for cmd in _player_candidates(path):
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
            return True
        except OSError:
            continue
    return False


def find_piper_bin() -> list[str] | None:
    """Trova l'eseguibile di Piper (voce neurale locale), se installato."""
    candidates = [
        Path.home() / ".local" / "bin" / "piper",
        Path.home() / ".local" / "bin" / "piper-tts",
        Path("/usr/local/bin/piper"),
        Path("/usr/bin/piper"),
    ]
    exe_dir = Path(sys.executable).parent
    candidates.extend([exe_dir / "piper", exe_dir / "piper-tts"])
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]
    for name in ("piper", "piper-tts"):
        found = shutil.which(name)
        if found:
            return [found]
    for module in ("piper_tts", "piper"):
        if importlib.util.find_spec(module):
            return [sys.executable, "-m", module]
    return None


def _voice_sort_key(path: Path) -> tuple:
    name = path.name.lower()
    quality = 9
    for key, rank in _QUALITY_RANK.items():
        if f"-{key}." in name or f"-{key}-" in name:
            quality = min(quality, rank)
    return (quality, len(name), name)


def find_voice(
    language: str = "it",
    configured: str | None = None,
    search_dirs: list[Path] | None = None,
) -> Path | None:
    """Trova il modello voce Piper migliore per la lingua richiesta."""
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return path
    dirs = [Path(d).expanduser() for d in (search_dirs if search_dirs is not None else VOICE_DIRS)]
    prefix = (language or "it").lower()[:2]
    found: list[Path] = []
    for directory in dirs:
        try:
            for candidate in directory.glob("*.onnx"):
                if not candidate.is_file():
                    continue
                name = candidate.name.lower()
                if prefix and not name.startswith((f"{prefix}_", f"{prefix}-")):
                    continue
                found.append(candidate)
        except OSError:
            continue
    if not found:
        return None
    found.sort(key=_voice_sort_key)
    return found[0]


def _speak_piper(
    text: str, voice: Path, binary: list[str], cache_dir: Path
) -> bool:
    global _tts_counter
    cache_dir.mkdir(parents=True, exist_ok=True)
    # Pulizia dei wav temporanei vecchi
    try:
        cutoff = time.time() - 300
        for old in cache_dir.glob("tts-*.wav"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except OSError:
        pass
    with _tts_lock:
        _tts_counter += 1
        wav = cache_dir / f"tts-{os.getpid()}-{_tts_counter}.wav"
        cmd = [*binary, "-m", str(voice), "-f", str(wav)]
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as ex:
            log.warning("Piper non eseguibile: %s", ex)
            return False
        if proc.returncode != 0 or not wav.exists() or wav.stat().st_size < 200:
            log.warning(
                "Piper fallito (rc=%s): %s",
                proc.returncode,
                (proc.stderr or b"")[:300].decode(errors="replace"),
            )
            with contextlib.suppress(OSError):
                wav.unlink(missing_ok=True)
            return False
        ok = play_file(wav)
        log.debug("Voce Piper %s: %s", voice.name, "riprodotta" if ok else "non riprodotta")
        return ok


def speak(
    text: str,
    language: str = "it",
    model: str | None = None,
    cache_dir: Path | None = None,
) -> bool:
    """Legge il testo ad alta voce: Piper (voce neurale) se disponibile, altrimenti spd-say.

    Non blocca: sintesi e riproduzione avvengono in un thread separato.
    """
    text = (text or "").strip()
    if not text:
        return False

    def _worker() -> None:
        piper_bin = find_piper_bin()
        voice = find_voice(language, model) if piper_bin else None
        if piper_bin and voice and cache_dir is not None:
            if _speak_piper(text, voice, piper_bin, cache_dir):
                return
            log.info("Ripiego su speech-dispatcher")
        _speak_spd(text, language)

    threading.Thread(target=_worker, daemon=True, name="tts").start()
    return True


def _speak_spd(text: str, language: str = "it") -> bool:
    """Voce di sistema via speech-dispatcher (espeak-ng)."""
    binary = shutil.which("spd-say")
    if not binary:
        return False
    try:
        subprocess.Popen(
            [binary, "-w", "-l", language, "--", text],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def ring(cache_dir: Path, times: int = 3, gap: float = 1.1) -> None:
    """Suona il campanello in un thread separato (non blocca la UI)."""
    path = ensure_chime(cache_dir)

    def _worker() -> None:
        for index in range(times):
            play_file(path)
            if index < times - 1:
                threading.Event().wait(gap)

    threading.Thread(target=_worker, daemon=True, name="chime").start()
