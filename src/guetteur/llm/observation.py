from __future__ import annotations

import json
import logging

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from ..config import Config
from ..db import Document, ObservationExtraction, ObservationRecord, utcnow
from .client import LLMClient
from .extract import chunk

log = logging.getLogger("guetteur.observation")


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")
    country: str | None
    city: str | None
    details: str | None


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    observation: str = Field(min_length=1)
    location: Location
    date: str | None
    time: str | None
    duration: str | None
    witnesses: list[str]
    characteristics: list[str]
    evidence: str = Field(min_length=1)


class ObservationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observations: list[Observation]


def extract_observations(llm: LLMClient, doc: Document) -> list[dict]:
    if not doc.content_text.strip():
        raise ValueError("document has no text to analyze")
    results = []
    seen = set()
    for part in chunk(doc.content_text, llm.task.max_input_chars):
        raw = llm.chat_json(f"Title: {doc.title}\n\n{part}", doc.id)
        try:
            data = ObservationResponse.model_validate_json(raw)
            for item in data.observations:
                value = item.model_dump()
                key = json.dumps(value, sort_keys=True, ensure_ascii=False)
                if key not in seen:
                    seen.add(key)
                    results.append(value)
        except ValueError as exc:
            llm.note_error(doc.id, str(exc))
            raise
    return results


def _extract_one(session, llm: LLMClient, doc: Document) -> bool:
    row = session.scalar(select(ObservationExtraction).where(ObservationExtraction.document_id == doc.id))
    if row is None:
        row = ObservationExtraction(document_id=doc.id, status="pending", attempts=0, data=[])
        session.add(row)
    try:
        observations = extract_observations(llm, doc)
        row.data = observations
        row.observations = [ObservationRecord.from_data(item) for item in observations]
        row.status = "done"
        row.model = llm.profile.model
        row.prompt_version = llm.task.version()
        row.error = None
        succeeded = True
    except Exception as exc:
        log.exception("observation extraction failed for doc %s", doc.id)
        row.status = "failed"
        row.error = str(exc)
        succeeded = False
    row.attempts += 1
    row.updated_at = utcnow()
    session.commit()
    return succeeded


def extract_observations_by_id(cfg: Config, Session, doc_id: int, client=None) -> bool:
    """Extract one document on demand, ignoring its status."""
    llm = LLMClient(cfg, "extract_observation", client)
    with Session() as session:
        doc = session.get(Document, doc_id)
        if doc is None:
            raise KeyError(doc_id)
        return _extract_one(session, llm, doc)


def extract_pending_observations(cfg: Config, Session, limit: int | None = None,
                                 client=None, force: bool = False) -> tuple[int, int]:
    llm = LLMClient(cfg, "extract_observation", client)
    succeeded = failed = 0
    with Session() as session:
        query = (select(Document, ObservationExtraction.attempts)
                 .outerjoin(ObservationExtraction, ObservationExtraction.document_id == Document.id)
                 .order_by(func.coalesce(ObservationExtraction.attempts, 0),
                           Document.published_at.desc().nullslast(), Document.id.desc())
                 .limit(limit if limit is not None else llm.task.batch_size))
        if not force:
            query = query.where(or_(ObservationExtraction.id.is_(None),
                                    ObservationExtraction.status.in_(["pending", "failed"])))
        for doc, attempts in session.execute(query).all():
            if attempts is not None and attempts >= 3:
                log.warning("retrying observation extraction for doc %s after %s attempts", doc.id, attempts)
            if _extract_one(session, llm, doc):
                succeeded += 1
            else:
                failed += 1
    return succeeded, failed
