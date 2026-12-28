from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from ..config import Config
from ..db import Document, Entity, EntitySummary, Mention, utcnow
from ..entity_synonyms import entity_group_ids
from .client import LLMClient


class EntityNotFoundError(LookupError):
    pass


def _article_input(name: str, docs: list[Document], limit: int) -> tuple[str, list[int], bool]:
    prefix = f"Entity: {name}\n\n"
    remaining = limit - len(prefix)
    minimum_text = min(200, max(1, remaining // max(1, 2 * len(docs))))
    sections = []
    for doc in docs:
        if not doc.content_text or not doc.content_text.strip():
            continue
        header = f"Article [{doc.id}]\nSource: {doc.source_id}\nTitle: {doc.title}\nURL: {doc.url}\nText:\n"
        reserved = min(len(doc.content_text), minimum_text)
        cost = len(header) + 2 + reserved
        if cost <= remaining:
            sections.append((doc, header, reserved))
            remaining -= cost
    if not sections:
        raise ValueError("No article text fits within the summary input limit.")

    parts = []
    truncated = len(sections) < len(docs)
    for index, (doc, header, reserved) in enumerate(sections):
        allowance = reserved + remaining // (len(sections) - index)
        text = doc.content_text[:allowance]
        remaining -= len(text) - reserved
        truncated |= len(text) < len(doc.content_text)
        parts.append(f"{header}{text}")
    return prefix + "\n\n".join(parts), [doc.id for doc, _, _ in sections], truncated


def summarise_entity(cfg: Config, Session, entity_id: int, client=None) -> int:
    with Session() as s:
        if not s.get(Entity, entity_id):
            raise EntityNotFoundError(entity_id)
        target_id, group_ids = entity_group_ids(s, entity_id)
        entity = s.get(Entity, target_id)
        docs = s.scalars(
            select(Document)
            .where(Document.id.in_(select(Mention.document_id).where(Mention.entity_id.in_(group_ids))))
            .order_by(Document.published_at.desc().nullslast(), Document.id.desc())
        ).all()
        name = entity.name

    prompt = Path(cfg.resolve_prompt("entity_symmary.md")).read_text(encoding="utf-8")
    if not prompt.strip():
        raise ValueError("Entity summary prompt is empty.")
    llm = LLMClient(cfg, "summary", client, system=prompt)
    user, document_ids, truncated = _article_input(name, docs, llm.task.max_input_chars)
    text = llm.chat_text(user).strip()
    if not text:
        raise ValueError("Empty entity summary response.")
    with Session() as s:
        entity = s.get(Entity, target_id)
        if entity is None:
            raise EntityNotFoundError(target_id)
        summary = entity.entity_summary
        if summary is None:
            summary = EntitySummary(entity_id=target_id)
            s.add(summary)
        summary.text = text
        summary.model = llm.profile.model
        summary.document_ids = document_ids
        summary.truncated = truncated
        summary.created_at = utcnow()
        s.commit()
    return target_id
