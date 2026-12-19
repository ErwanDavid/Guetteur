from __future__ import annotations
import logging
from sqlalchemy import select
from .collectors import build_collector
from .config import Config, Source
from .db import Document, SourceState, utcnow
from .keywords import matching_keywords

log = logging.getLogger("guetteur.ingest")


def _document_title(title: str, context_text: str) -> str:
    if title.strip().casefold() == "voir":
        return context_text[:20].strip()
    return title


def run_source(cfg: Config, Session, source: Source) -> int:
    """Fetch one source, store new/changed documents. Returns number of new documents."""
    new = 0
    with Session() as s:
        state = s.get(SourceState, source.id) or SourceState(id=source.id, items_total=0)
        s.add(state)
        state.last_run = utcnow()
        s.commit()
        try:
            items = build_collector(source, cfg).iter_fetch()
            for it in items:
                if not it.content_text.strip():
                    continue
                tags = matching_keywords(f"{it.title} {it.content_text}", cfg.keywords)
                if not tags:
                    continue
                title = _document_title(it.title, it.content_text)
                exists = s.scalar(select(Document.id).where(
                    Document.url == it.url, Document.content_hash == it.content_hash))
                if exists:
                    continue
                s.add(Document(source_id=source.id, url=it.url, title=title, author=it.author,
                               kind=it.kind, published_at=it.published_at,
                               content_text=it.content_text, content_hash=it.content_hash,
                               tags=tags))
                state.items_total = (state.items_total or 0) + 1
                s.commit()
                new += 1
            state.last_status, state.last_error = "ok", None
        except Exception as e:  # isolate per-source failures
            log.exception("source %s failed", source.id)
            s.rollback()
            state = s.get(SourceState, source.id) or SourceState(id=source.id, items_total=0)
            s.add(state)
            state.last_status, state.last_error = "error", str(e)[:1000]
        s.commit()
    log.info("source %s: %d new", source.id, new)
    return new
