from __future__ import annotations
import json
import logging
import re
import unicodedata
from typing import Literal
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from ..config import Config
from ..db import Document, Entity, Mention, Relation, Summary
from .client import LLMClient

log = logging.getLogger("guetteur.extract")

EntityType = Literal["PERSON", "ORG", "LOCATION", "DATE", "OBSERVATION", "OBJECT", "PROGRAM", "DOCUMENT", "EVENT"]
Predicate = Literal["WITNESSED", "REPORTED", "OCCURRED_AT", "OCCURRED_ON", "WORKS_FOR", "MEMBER_OF",
                    "TESTIFIED_BEFORE", "AUTHORED", "INVESTIGATED", "DESCRIBES", "FUNDED", "ALLEGES",
                    "DENIES", "RELATED_TO", "IS_A"]


class RawEntity(BaseModel):
    id: str
    type: EntityType
    name: str
    aliases: list[str] = Field(default_factory=list)
    attrs: dict = Field(default_factory=dict)


class RawRelation(BaseModel):
    subject: str
    predicate: Predicate
    object: str
    evidence: str
    confidence: float = 0.5
    asserted_as: Literal["fact", "claim", "denial"] = "claim"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^(the|dr\.?|mr\.?|mrs\.?|ms\.?)\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _squash(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def evidence_in_text(evidence: str, text_squashed: str) -> bool:
    ev = _squash(evidence)
    return len(ev) >= 8 and ev in text_squashed


def chunk(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for para in text.split("\n"):
        while len(para) > size:
            if cur:
                out.append(cur); cur = ""
            out.append(para[:size]); para = para[size:]
        if len(cur) + len(para) + 1 > size:
            out.append(cur); cur = ""
        cur += para + "\n"
    if cur.strip():
        out.append(cur)
    return out


def parse_and_validate(raw: str, text: str) -> tuple[list[RawEntity], list[RawRelation], list[str]]:
    """Parse LLM output; drop anything invalid or unsupported. Returns (entities, relations, warnings)."""
    warnings: list[str] = []
    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    ents: dict[str, RawEntity] = {}
    for e in data.get("entities", []):
        try:
            ent = RawEntity.model_validate(e)
            if ent.name.strip() and ent.id not in ents:
                ents[ent.id] = ent
        except ValidationError as ve:
            warnings.append(f"entity dropped: {e!r} ({ve.errors()[0]['msg']})")
    sq, rels = _squash(text), []
    for r in data.get("relations", []):
        try:
            rel = RawRelation.model_validate(r)
        except ValidationError as ve:
            warnings.append(f"relation dropped: {r!r} ({ve.errors()[0]['msg']})")
            continue
        rel.confidence = max(0.0, min(1.0, rel.confidence))
        if rel.subject not in ents or rel.object not in ents:
            warnings.append(f"relation dropped (unknown id): {r!r}")
        elif not evidence_in_text(rel.evidence, sq):
            warnings.append(f"relation dropped (evidence not in text): {r!r}")
        else:
            rels.append(rel)
    return list(ents.values()), rels, warnings


def extract_document(llm: LLMClient, title: str, text: str, doc_id: int | None = None):
    """Run extraction over chunks; merge entities across chunks by (type, normalised name)."""
    merged: dict[tuple, RawEntity] = {}
    idmap: dict[tuple[int, str], tuple] = {}
    relations: list[tuple[RawRelation, int]] = []
    warnings: list[str] = []
    for ci, part in enumerate(chunk(text, llm.task.max_input_chars)):
        raw = llm.chat_json(f"Title: {title}\n\n{part}", doc_id)
        try:
            ents, rels, w = parse_and_validate(raw, part)
        except Exception as e:
            llm.note_error(doc_id, repr(e))
            raise ValueError(f"invalid LLM JSON: {e}")
        warnings += w
        for e in ents:
            k = (e.type, norm(e.name))
            if k in merged:
                merged[k].aliases = sorted(set(merged[k].aliases + e.aliases))
                merged[k].attrs = {**e.attrs, **merged[k].attrs}
            else:
                merged[k] = e
            idmap[(ci, e.id)] = k
        relations += [(r, ci) for r in rels]
    if warnings:
        llm.note_error(doc_id, "; ".join(warnings)[:4000])
    return merged, idmap, relations


def resolve_entity(s, e: RawEntity) -> Entity:
    """v1 resolution: same type + normalised name or alias match; otherwise create."""
    names = {norm(e.name)} | {norm(a) for a in e.aliases}
    names.discard("")
    cands = s.scalars(select(Entity).where(Entity.type == e.type)).all()
    for c in cands:
        known = {c.key} | {norm(a) for a in c.aliases}
        if names & known:
            for n in [e.name, *e.aliases]:
                if n != c.name and n not in c.aliases:
                    c.aliases = [*c.aliases, n]
            return c
    ent = Entity(type=e.type, key=norm(e.name), name=e.name, aliases=list(e.aliases), attrs={})
    s.add(ent)
    s.flush()
    return ent


def store_extraction(s, doc: Document, merged, idmap, relations) -> None:
    for m in s.scalars(select(Mention).where(Mention.document_id == doc.id)).all():
        s.delete(m)
    for r in s.scalars(select(Relation).where(Relation.document_id == doc.id)).all():
        s.delete(r)
    s.flush()
    ents: dict[tuple, Entity] = {}
    for k, e in merged.items():
        ent = resolve_entity(s, e)
        ents[k] = ent
        if e.type != "OBSERVATION" and e.attrs:  # keep first-seen descriptive attrs on shared entities
            ent.attrs = {**e.attrs, **ent.attrs}
        s.add(Mention(document_id=doc.id, entity_id=ent.id, local_id=e.id, surface=e.name, attrs=e.attrs))
    for r, ci in relations:
        sub, obj = ents[idmap[(ci, r.subject)]], ents[idmap[(ci, r.object)]]
        if sub.id == obj.id:
            continue
        s.add(Relation(document_id=doc.id, subject_id=sub.id, predicate=r.predicate, object_id=obj.id,
                       evidence=r.evidence, confidence=r.confidence, asserted_as=r.asserted_as))


def is_a_classes(s, limit: int = 25, min_uses: int = 3) -> str:
    """Most reused IS_A target classes in the database, as 'TYPE: name; ...'."""
    n = func.count(Relation.id)
    rows = s.execute(select(Entity.type, Entity.name).join(Relation, Relation.object_id == Entity.id)
                     .where(Relation.predicate == "IS_A").group_by(Entity.id).having(n >= min_uses)
                     .order_by(n.desc(), Entity.name).limit(limit)).all()
    return "; ".join(f"{t}: {name}" for t, name in rows) or "(none yet)"


def render_prompt(template: str, s) -> str:
    """Replace the {{IS_A_CLASSES}} wildcard with a live database query (no-op if absent)."""
    return template.replace("{{IS_A_CLASSES}}", is_a_classes(s)) if "{{IS_A_CLASSES}}" in template else template


def _extract_one(s, llm: LLMClient, d: Document) -> bool:
    d.extract_attempts += 1
    llm.system = render_prompt(llm.template, s)
    try:
        store_extraction(s, d, *extract_document(llm, d.title, d.content_text, d.id))
        d.extract_status = "done"
        d.extract_prompt_version, d.extract_model = llm.task.version(), llm.profile.model
        s.commit()
        return True
    except Exception:
        log.exception("extraction failed for doc %s", d.id)
        s.rollback()
        d = s.get(Document, d.id)
        d.extract_attempts += 1
        d.extract_status = "failed"
        s.commit()
        return False


def extract_by_id(cfg: Config, Session, doc_id: int, client=None) -> bool:
    """Extract one document on demand, ignoring the relevance threshold and attempt limit."""
    llm = LLMClient(cfg, "extract", client)
    with Session() as s:
        d = s.get(Document, doc_id)
        if d is None:
            raise KeyError(doc_id)
        return _extract_one(s, llm, d)


def extract_pending(cfg: Config, Session, limit: int | None = None, client=None, force: bool = False) -> int:
    llm = LLMClient(cfg, "extract", client)
    done = 0
    with Session() as s:
        stmt = (select(Document).outerjoin(Summary, Summary.document_id == Document.id)
                .where(Document.extract_attempts < 3)
                .order_by(Document.published_at.desc().nullslast()).limit(limit or llm.task.batch_size))
        if not force:
            stmt = stmt.where(Document.extract_status.in_(["pending", "failed"]))
        if llm.task.min_relevance > 0:
            # unscored documents wait for their summary; low-scored ones are skipped below
            stmt = stmt.where(Summary.relevance.is_not(None))
        for d in s.scalars(stmt).all():
            if d.summary and d.summary.relevance < llm.task.min_relevance:
                d.extract_status = "skipped"
                s.commit()
                continue
            done += _extract_one(s, llm, d)
    return done
