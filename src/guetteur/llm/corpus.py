from __future__ import annotations
import logging
from sqlalchemy import select
from ..config import Config
from ..db import CorpusSummary, CorpusTranslation, Document, Summary
from .client import LLMClient
from .translate import LANGUAGES

log = logging.getLogger("guetteur.llm")

TRANSLATE_PROMPT = "corpus-translate.v1.md"


def _render(d: Document, per_doc: int) -> str:
    data = d.summary.data if d.summary else {}
    body = data.get("summary") or d.content_text
    points = "\n".join(f"- {p}" for p in data.get("key_points", []) if isinstance(p, str))
    date = d.published_at.date().isoformat() if d.published_at else "undated"
    return f"### [{d.id}] {date} - {d.title}\n{body}\n{points}"[:per_doc]


def corpus_summarise(cfg: Config, Session, source_id: str, limit: int = 40, client=None) -> CorpusSummary:
    """Summarise the `limit` most recent summarised documents of a source into one chronological overview."""
    llm = LLMClient(cfg, "corpus_summary", client)
    with Session() as s:
        docs = s.scalars(select(Document).join(Summary, Summary.document_id == Document.id)
                         .where(Document.source_id == source_id)
                         .order_by(Document.published_at.desc().nullslast(), Document.id.desc())
                         .limit(limit)).all()
        if not docs:
            raise ValueError(f"no summarised documents for source {source_id!r}")
        docs.reverse()  # oldest first
        per_doc = max(500, llm.task.max_input_chars // len(docs))
        user = f"Source: {source_id}\nArticles: {len(docs)}\n\n" + "\n\n".join(_render(d, per_doc) for d in docs)
        text = llm.chat_text(user).strip()
        if not text:
            raise ValueError("empty LLM response")
        row = CorpusSummary(source_id=source_id, limit=limit, document_ids=[d.id for d in docs],
                            model=llm.profile.model, prompt_version=llm.task.version(), text=text)
        s.add(row)
        s.commit()
        return row


def translate_corpus_summaries(cfg: Config, Session, source_id: str | None = None, lang: str = "fr",
                               force: bool = False, client=None) -> int:
    """Translate corpus summaries lacking a `lang` translation (all of them with force)."""
    llm = LLMClient(cfg, "summary", client, system=open(cfg.resolve_prompt(TRANSLATE_PROMPT)).read())
    system_lang = f"Target language: {LANGUAGES.get(lang, lang)}\n\n"
    done = 0
    with Session() as s:
        stmt = select(CorpusSummary).order_by(CorpusSummary.created_at)
        if source_id:
            stmt = stmt.where(CorpusSummary.source_id == source_id)
        if not force:
            stmt = stmt.where(CorpusSummary.id.not_in(
                select(CorpusTranslation.corpus_summary_id).where(CorpusTranslation.lang == lang)))
        for cs in s.scalars(stmt).all():
            try:
                text = llm.chat_text(system_lang + cs.text).strip()
                if not text:
                    raise ValueError("empty LLM response")
                old = s.scalar(select(CorpusTranslation).where(CorpusTranslation.corpus_summary_id == cs.id,
                                                               CorpusTranslation.lang == lang))
                if old:
                    s.delete(old)
                    s.flush()
                s.add(CorpusTranslation(corpus_summary_id=cs.id, lang=lang, model=llm.profile.model,
                                        prompt_version="v1", text=text))
                s.commit()
                done += 1
            except Exception:
                log.exception("corpus translation failed for corpus summary %s", cs.id)
                s.rollback()
    return done
