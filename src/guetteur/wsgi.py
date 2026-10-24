"""WSGI entry point (e.g. PythonAnywhere). Set GUETTEUR_CONFIG and GUETTEUR_DB_URL (a SQLite path or URL)."""
import logging
import os
import threading
from sqlalchemy.engine import make_url
from .config import load_config
from .logging_config import configure_logging

_cfg = load_config()
_log_path = configure_logging(_cfg.base_dir / "log")
log = logging.getLogger("guetteur.wsgi")
log.info("loading WSGI module (pid %s), config dir=%s, logs=%s", os.getpid(), _cfg.base_dir, _log_path)
log.info("database: %s", make_url(_cfg.storage.url).render_as_string(hide_password=True))

_asgi = None
_lock = threading.Lock()


def _get_asgi():
    # Built on first request: uWSGI forks workers after import, and a2wsgi's event-loop thread would not survive the fork.
    global _asgi
    with _lock:
        if _asgi is None:
            from a2wsgi import ASGIMiddleware
            from .db import make_session_factory
            from .web.app import create_app
            try:
                _asgi = ASGIMiddleware(create_app(_cfg, make_session_factory(_cfg.storage.url)))
            except Exception:
                log.exception("WSGI app failed to start")
                raise
            log.info("ASGI app ready in worker pid %s", os.getpid())
    return _asgi


def application(environ, start_response):
    # a2wsgi returns a lazy iterable: start_response and any app error only happen while it is consumed
    status = []
    what = f"{environ.get('REQUEST_METHOD')} {environ.get('PATH_INFO')}"

    def _start(s, headers, exc_info=None):
        status.append(s)
        return start_response(s, headers, exc_info)

    try:
        for chunk in _get_asgi()(environ, _start):
            yield chunk
    except Exception:
        log.exception("unhandled error on %s", what)
        raise
    finally:
        log.info("%s -> %s", what, status[0] if status else "no response")
