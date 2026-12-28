from __future__ import annotations
import json
import logging
from sqlalchemy import delete, select
from ..config import Config
from ..db import Document, Summary, Translation
from .client import LLMClient

log = logging.getLogger("guetteur.llm")


def summarise_text(llm: LLMClient, title: str, text: str, doc_id: int | None = None) -> dict:
    user = f"Title: {title}\n\n{text[: llm.task.max_input_chars]}"
    last = None
    for _ in range(2):
        raw = llm.chat_json(user, doc_id)
        try:
            data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            data["relevance"] = max(0, min(10, int(data.get("relevance", 0))))
            if data.get("strangeness") is not None:
                try:
                    data["strangeness"] = max(0, min(10, int(data["strangeness"])))
                except (TypeError, ValueError):
                    data["strangeness"] = None
            data.setdefault("summary", "")
            return data
        except Exception as e:
            last = e
            llm.note_error(doc_id, repr(e))
    raise ValueError(f"invalid LLM JSON: {last}")


def summarise_by_id(cfg: Config, Session, doc_id: int, client=None) -> bool:
    """(Re)summarise one document on demand. A failure keeps the old summary."""
    llm = LLMClient(cfg, "summary", client)
    with Session() as s:
        d = s.get(Document, doc_id)
        if d is None:
            raise KeyError(doc_id)
        d.summary_attempts += 1
        try:
            data = summarise_text(llm, d.title, d.content_text, d.id)
            if d.summary:
                s.delete(d.summary)
                s.execute(delete(Translation).where(Translation.document_id == d.id))
                s.flush()
            s.add(Summary(document_id=d.id, model=llm.profile.model, prompt_version=llm.task.version(),
                          data=data, relevance=data["relevance"], strangeness=data.get("strangeness")))
            d.summary_status = "done"
            ok = True
        except Exception:
            log.exception("summary failed for doc %s", d.id)
            if not d.summary:
                d.summary_status = "failed"
            ok = False
        s.commit()
        return ok


def summarise_pending(cfg: Config, Session, limit: int | None = None, client=None) -> int:
    llm = LLMClient(cfg, "summary", client)
    done = 0
    with Session() as s:
        docs = s.scalars(select(Document).where(Document.summary_status.in_(["pending", "failed"]))
                         .order_by(Document.summary_attempts, Document.published_at.desc().nullslast())
                         .limit(limit or llm.task.batch_size)).all()
        for d in docs:
            if d.summary_attempts >= 3:
                log.warning("retrying summary for doc %s after %s attempts", d.id, d.summary_attempts)
            d.summary_attempts += 1
            try:
                data = summarise_text(llm, d.title, d.content_text, d.id)
                if d.summary:
                    s.delete(d.summary)
                    s.execute(delete(Translation).where(Translation.document_id == d.id))
                    s.flush()
                s.add(Summary(document_id=d.id, model=llm.profile.model,
                              prompt_version=llm.task.version(), data=data,
                              relevance=data["relevance"], strangeness=data.get("strangeness")))
                d.summary_status = "done"
                done += 1
            except Exception:
                log.exception("summary failed for doc %s", d.id)
                d.summary_status = "failed"
            s.commit()
    return done
