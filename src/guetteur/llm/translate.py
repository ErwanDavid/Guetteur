from __future__ import annotations
import json
import logging
import sys
from sqlalchemy import select
from ..config import Config
from ..db import Document, Summary, Translation
from .client import LLMClient

log = logging.getLogger("guetteur.llm")

LANGUAGES = {"fr": "French"}
PROMPT = "translate.v1.md"


def _source(d: Document, sm: Summary) -> dict:
    data = sm.data
    return {
        "title": d.title,
        "summary": data.get("summary", ""),
        "key_points": data.get("key_points", []),
        "claims": [c.get("claim", "") for c in data.get("claims", []) if isinstance(c, dict)],
        "strangeness_reasons": data.get("strangeness_reasons", []),
        "credibility_notes": data.get("credibility_notes", ""),
    }


def translate_text(llm: LLMClient, source: dict, lang: str, doc_id: int | None = None) -> dict:
    user = (f"Target language: {LANGUAGES.get(lang, lang)}\n"
            "Reply with ONE JSON object with the same keys and structure as the input, translating only the "
            f"string values.\n\n{json.dumps(source, ensure_ascii=False)}")
    last = None
    for _ in range(2):
        raw = llm.chat_json(user, doc_id)
        try:
            start, end = raw.find("{"), raw.rfind("}")
            if start < 0 or end < start:
                raise ValueError("LLM response did not contain a JSON object")
            out = json.loads(raw[start:end + 1])
            if not isinstance(out, dict) or not isinstance(out.get("summary"), str):
                raise ValueError("missing translated summary")
            return out
        except Exception as e:
            last = e
            llm.note_error(doc_id, repr(e))
    raise ValueError(f"invalid LLM JSON: {last}")


def _translate_doc(llm: LLMClient, s, d: Document, lang: str) -> None:
    out = translate_text(llm, _source(d, d.summary), lang, d.id)
    old = s.scalar(select(Translation).where(Translation.document_id == d.id, Translation.lang == lang))
    if old:
        s.delete(old)
        s.flush()
    s.add(Translation(document_id=d.id, lang=lang, model=llm.profile.model,
                      prompt_version=llm.task.version(), data=out))


def translate_by_id(cfg: Config, Session, doc_id: int, lang: str = "fr", client=None) -> bool:
    """(Re)translate one summarised document on demand. A failure keeps any existing translation."""
    llm = LLMClient(cfg, "summary", client, system=open(cfg.resolve_prompt(PROMPT)).read())
    with Session() as s:
        d = s.get(Document, doc_id)
        if d is None:
            raise KeyError(doc_id)
        if d.summary is None:
            return False
        try:
            _translate_doc(llm, s, d, lang)
            s.commit()
            return True
        except Exception:
            log.exception("translation failed for doc %s", d.id)
            s.rollback()
            return False


def translate_pending(cfg: Config, Session, lang: str = "fr", limit: int | None = None,
                      force: bool = False, client=None) -> int:
    """Translate the summaries of documents that have none in `lang` (or all with force)."""
    llm = LLMClient(cfg, "summary", client, system=open(cfg.resolve_prompt(PROMPT)).read())
    done = 0
    with Session() as s:
        stmt = select(Document).join(Summary, Summary.document_id == Document.id) \
            .order_by(Document.published_at.desc().nullslast())
        if not force:
            have = select(Translation.document_id).where(Translation.lang == lang)
            stmt = stmt.where(Document.id.not_in(have))
        if limit:
            stmt = stmt.limit(limit)
        for d in s.scalars(stmt).all():
            try:
                log.debug("translating doc %s", d.id)
                _translate_doc(llm, s, d, lang)
                log.info("translated doc %s", d.id)
                done += 1
            except Exception:
                log.exception("translation failed for doc %s", d.id)
                s.rollback()
            else:
                s.commit()
    return done
