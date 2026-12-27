"""Logging su file + stderr."""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import sys
from pathlib import Path


def setup_logging(config_dir: Path, debug: bool = False) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    logfile = config_dir / "app.log"
    level = logging.DEBUG if debug else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    file_handler = logging.handlers.RotatingFileHandler(
        logfile, maxBytes=512_000, backupCount=2, encoding="utf-8"
    )
    for candidate in (logfile, Path(f"{logfile}.1"), Path(f"{logfile}.2")):
        with contextlib.suppress(OSError):
            if candidate.exists():
                os.chmod(candidate, 0o600)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(file_handler)

    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root.addHandler(stream)

    # alexapy logga molto: tieni solo WARNING sul file, DEBUG su richiesta.
    logging.getLogger("alexapy").setLevel(logging.DEBUG if debug else logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    # Il log accessi del proxy di login contiene URL/query Amazon: mai su file.
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.server").setLevel(logging.WARNING)
    for candidate in (logfile, Path(f"{logfile}.1"), Path(f"{logfile}.2")):
        with contextlib.suppress(OSError):
            if candidate.exists():
                os.chmod(candidate, 0o600)
