from __future__ import annotations
import hashlib
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import httpx
import trafilatura
from ..config import Config, Source
from ..keywords import matching_keywords

_fetch_lock = threading.Lock()
_last_fetch_finished = None


@contextmanager
def file_fetch_interval():
    global _last_fetch_finished
    with _fetch_lock:
        if _last_fetch_finished is not None:
            remaining = 5 - (time.monotonic() - _last_fetch_finished)
            if remaining > 0:
                time.sleep(remaining)
        try:
            yield
        finally:
            _last_fetch_finished = time.monotonic()


@dataclass
class RawItem:
    url: str
    title: str = ""
    author: str | None = None
    published_at: datetime | None = None
    content_text: str = ""
    kind: str = "article"
    extra: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(re.sub(r"\s+", " ", self.content_text).strip().encode()).hexdigest()


class Collector:
    def __init__(self, source: Source, cfg: Config):
        self.source, self.cfg = source, cfg
        self.client = httpx.Client(
            headers={"User-Agent": cfg.defaults.user_agent, **source.headers},
            timeout=30,
            follow_redirects=True,
        )

    def fetch(self) -> list[RawItem]:
        return list(self.iter_fetch())

    def iter_fetch(self):
        raise NotImplementedError

    def fetch_page_text(self, url: str) -> str:
        with file_fetch_interval():
            r = self.client.get(url)
            r.raise_for_status()
        if "pdf" in r.headers.get("content-type", "") or url.lower().endswith(".pdf"):
            return pdf_text(r.content)
        return trafilatura.extract(r.text, include_comments=False) or ""

    def matches_filter(self, item: RawItem) -> bool:
        return bool(matching_keywords(f"{item.title} {item.content_text}", self.cfg.keywords))


def pdf_text(data: bytes) -> str:
    import io
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages)
