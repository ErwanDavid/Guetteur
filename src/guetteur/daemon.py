from __future__ import annotations
import logging
import threading
from datetime import datetime, timezone
import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from .config import Config
from .db import make_session_factory
from .ingest import run_source
from .library import import_library, library_files
from .llm.extract import extract_pending
from .llm.summarise import summarise_pending
from .tts import tts_pending
from .web.app import create_app


def run_daemon(cfg: Config, with_web: bool = True, scan: bool = False) -> None:
    Session = make_session_factory(cfg.storage.url)
    sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    for src in cfg.sources if scan else []:
        if src.enabled:
            sched.add_job(run_source, "interval", minutes=cfg.interval(src), args=[cfg, Session, src],
                          id=f"src:{src.id}", next_run_time=datetime.now(timezone.utc))
    if scan and library_files(cfg):
        sched.add_job(import_library, "interval", minutes=60, args=[cfg, Session], id="library",
                      next_run_time=datetime.now(timezone.utc))
    sched.add_job(summarise_pending, "interval", minutes=10, args=[cfg, Session], id="summarise")
    sched.add_job(extract_pending, "interval", minutes=10, args=[cfg, Session], id="extract")
    if cfg.tts.enabled:
        sched.add_job(tts_pending, "interval", minutes=cfg.tts.interval_minutes, args=[cfg, Session],
                      kwargs={"limit": cfg.tts.batch_size}, id="tts")
    sched.start()
    logging.getLogger("guetteur").info("daemon started (source scan %s)", "on" if scan else "off")
    if with_web:
        uvicorn.run(create_app(cfg, Session), host=cfg.web.host, port=cfg.web.port,
                    log_level="info", log_config=None)
    else:
        threading.Event().wait()
