from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


_MANAGED_HANDLER = "_guetteur_managed"
_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(directory: str | Path = "log", level: int = logging.INFO) -> Path:
    log_dir = Path(directory)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "guetteur.log"

    root = logging.getLogger()
    root.setLevel(level)
    for handler in root.handlers[:]:
        if getattr(handler, _MANAGED_HANDLER, False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(_LOG_FORMAT)
    handlers = [
        logging.StreamHandler(),
        RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"),
    ]
    for handler in handlers:
        setattr(handler, _MANAGED_HANDLER, True)
        handler.setFormatter(formatter)
        root.addHandler(handler)
    return log_path
