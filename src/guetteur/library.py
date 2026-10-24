"""Curated documents (PDF or web pages) listed in dedicated YAML files and imported on demand."""
from __future__ import annotations
import hashlib
import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit
import httpx
import trafilatura
import yaml
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from .collectors.base import pdf_text
from .config import Config
from .db import Document, SourceState, utcnow
from .keywords import matching_keywords

log = logging.getLogger("guetteur.library")
SOURCE_ID = "library"


class LibraryEntry(BaseModel):
    title: str
    url: str
    kind: str = Field(max_length=20)  # e.g. official, wikipedia, report, book
    author: str | None = None
    published_at: datetime | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def _http(cls, v: str) -> str:
        value = v.strip()
        parsed = urlsplit(value)
        if parsed.scheme in ("http", "https"):
            return value
        if parsed.scheme == "file" and parsed.netloc in ("", "localhost") and parsed.path:
            return value
        raise ValueError("url must start with http://, https://, or a local file:// URL")

    @field_validator("published_at", mode="before")
    @classmethod
    def _date(cls, v):
        if isinstance(v, date) and not isinstance(v, datetime):
            return datetime(v.year, v.month, v.day, tzinfo=timezone.utc)
        return v


def library_files(cfg: Config, paths: list[str | Path] | None = None) -> list[Path]:
    """Expand files and directories (*.yaml / *.yml). Paths are relative to the config directory."""
    explicit = paths is not None
    files: list[Path] = []
    for raw in paths if explicit else cfg.library:
        p = Path(raw)
        p = p if p.is_absolute() or p.exists() and explicit else cfg.base_dir / p
        if p.is_dir():
            files += sorted([*p.glob("*.yaml"), *p.glob("*.yml")])
        elif p.is_file():
            files.append(p)
        elif explicit or str(raw) != "documents.yaml":
            log.warning("library path not found: %s", p)
    return files


def load_entries(path: Path) -> list[LibraryEntry]:
    """Accepts a list of entries, a `documents:` mapping holding a list, or one single entry."""
    data = yaml.safe_load(path.read_text()) or []
    if isinstance(data, dict):
        data = data["documents"] if "documents" in data else [data]
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a list of documents")
    out = []
    for i, item in enumerate(data, 1):
        try:
            out.append(LibraryEntry.model_validate(item))
        except Exception as e:
            raise ValueError(f"{path}: entry #{i}: {e}") from e
    return out


def fetch_text(cfg: Config, url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme == "file":
        path = Path(unquote(parsed.path))
        content = path.read_bytes()
        if content[:5] != b"%PDF-":
            raise ValueError("local file is not a PDF")
        return pdf_text(content).replace("\x00", "").strip()
    with httpx.Client(headers={"User-Agent": cfg.defaults.user_agent}, timeout=120,
                      follow_redirects=True) as client:
        r = client.get(url)
        r.raise_for_status()
    if r.content[:5] == b"%PDF-" or "pdf" in r.headers.get("content-type", "").lower():
        text = pdf_text(r.content)
    else:
        text = trafilatura.extract(r.text, include_comments=False, include_tables=True) or ""
    return text.replace("\x00", "").strip()


def import_library(cfg: Config, Session, paths: list[str | Path] | None = None, refresh: bool = False) -> dict:
    """Import every entry. Known URLs only get their metadata updated unless `refresh` re-downloads them.

    Returns {"new": n, "updated": n, "unchanged": n, "failed": [(url, error)]}.
    """
    res = {"new": 0, "updated": 0, "unchanged": 0, "failed": []}
    entries: list[LibraryEntry] = []
    for f in library_files(cfg, paths):
        try:
            entries += load_entries(f)
        except Exception as e:
            log.error("cannot read %s: %s", f, e)
            res["failed"].append((str(f), str(e)))
    if not entries:
        return res
    with Session() as s:
        state = s.get(SourceState, SOURCE_ID) or SourceState(id=SOURCE_ID, items_total=0)
        s.add(state)
        state.last_run = utcnow()
        for e in entries:
            try:
                existing = s.scalars(select(Document).where(
                    Document.source_id == SOURCE_ID, Document.url == e.url)).all()
                if existing and not refresh:
                    changed = False
                    for d in existing:
                        for attr, new in (("title", e.title), ("author", e.author), ("kind", e.kind)):
                            if getattr(d, attr) != new:
                                setattr(d, attr, new)
                                changed = True
                        if e.published_at and d.published_at != e.published_at:
                            d.published_at, changed = e.published_at, True
                    res["updated" if changed else "unchanged"] += 1
                    continue
                text = fetch_text(cfg, e.url)
                if not text:
                    raise ValueError("no text could be extracted")
                h = hashlib.sha256(re.sub(r"\s+", " ", text).encode()).hexdigest()
                same = next((d for d in existing if d.content_hash == h), None)
                if same:
                    same.title, same.author, same.kind = e.title, e.author, e.kind
                    res["unchanged"] += 1
                    continue
                tags = sorted({*e.tags, *matching_keywords(f"{e.title} {text}", cfg.keywords)})
                s.add(Document(source_id=SOURCE_ID, url=e.url, title=e.title, author=e.author, kind=e.kind,
                               published_at=e.published_at, content_text=text, content_hash=h, tags=tags))
                s.flush()
                state.items_total = (state.items_total or 0) + 1
                res["new"] += 1
                log.info("library: imported %s (%d chars)", e.title, len(text))
            except Exception as err:
                log.warning("library: %s failed: %s", e.url, err)
                res["failed"].append((e.url, str(err)[:300]))
        state.last_status = "ok" if not res["failed"] else "error"
        state.last_error = "; ".join(f"{u}: {m}" for u, m in res["failed"])[:1000] or None
        s.commit()
    return res
