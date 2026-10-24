from __future__ import annotations
import logging
from datetime import timedelta
from pathlib import Path
from typing import get_args
from fastapi import FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from ..config import Config
from ..db import Document, Entity, Mention, Relation, SourceState, StatusCheck, Summary, Translation, utcnow
from ..llm.extract import EntityType, Predicate, extract_by_id
from ..llm.summarise import summarise_by_id
from ..llm.translate import translate_by_id
from ..summary_data import normalize_key_points

log = logging.getLogger("guetteur.web")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
LANGS = {"en": "English", "fr": "Français"}


def current_lang(request: Request) -> str:
    lang = request.cookies.get("lang", "en")
    return lang if lang in LANGS else "en"


def build_graph(s, entity: int | None = None, depth: int = 1, doc: int | None = None, type: str | None = None,
                q: str | None = None, predicate: str | None = None, limit: int = 60) -> dict:
    """Return {nodes, edges} for Cytoscape. Scope: one entity's neighbourhood, one document, or the top-N overview."""
    rq = select(Relation)
    if predicate:
        rq = rq.where(Relation.predicate == predicate)
    if entity:
        ids, frontier = {entity}, {entity}
        for _ in range(max(1, min(depth, 3))):
            rels = s.scalars(rq.where(or_(Relation.subject_id.in_(frontier), Relation.object_id.in_(frontier)))).all()
            frontier = {x for r in rels for x in (r.subject_id, r.object_id)} - ids
            ids |= frontier
            if not frontier or len(ids) > 300:
                break
    elif doc:
        ids = {x for r in s.scalars(rq.where(Relation.document_id == doc)).all() for x in (r.subject_id, r.object_id)}
    else:
        n_rel = func.count(Relation.id)
        cand = (select(Entity.id).join(Relation, or_(Relation.subject_id == Entity.id, Relation.object_id == Entity.id)))
        if type:
            cand = cand.where(Entity.type == type)
        if q:
            cand = cand.where(Entity.name.ilike(f"%{q}%"))
        if predicate:
            cand = cand.where(Relation.predicate == predicate)
        ids = set(s.scalars(cand.group_by(Entity.id).order_by(n_rel.desc()).limit(max(1, min(limit, 300)))).all())
    if not ids:
        return {"nodes": [], "edges": []}
    rels = s.scalars(rq.where(Relation.subject_id.in_(ids), Relation.object_id.in_(ids))).all()
    docs = dict(s.execute(select(Mention.entity_id, func.count(func.distinct(Mention.document_id)))
                          .where(Mention.entity_id.in_(ids)).group_by(Mention.entity_id)).all())
    nodes = [{"data": {"id": f"e{e.id}", "eid": e.id, "label": e.name, "type": e.type,
                       "docs": docs.get(e.id, 0), "aliases": e.aliases or [], "focus": e.id == entity}}
             for e in s.scalars(select(Entity).where(Entity.id.in_(ids))).all()]
    edges: dict[tuple, dict] = {}
    for r in rels:
        e = edges.setdefault((r.subject_id, r.predicate, r.object_id), {"data": {
            "id": f"r{r.id}", "source": f"e{r.subject_id}", "target": f"e{r.object_id}", "label": r.predicate,
            "asserted": set(), "evidence": []}})
        e["data"]["asserted"].add(r.asserted_as)
        e["data"]["evidence"].append({"quote": r.evidence, "doc": r.document_id, "confidence": r.confidence,
                                      "asserted_as": r.asserted_as})
    for e in edges.values():
        a = e["data"].pop("asserted")
        e["data"]["asserted_as"] = "denial" if "denial" in a else "fact" if "fact" in a else "claim"
    return {"nodes": nodes, "edges": list(edges.values())}


def related_entities(s, entity_id: int, limit: int = 10) -> list[dict]:
    """Entities of the same type ranked by shared documents plus shared relation neighbours."""
    e = s.get(Entity, entity_id)
    if not e:
        return []
    score: dict[int, dict] = {}

    def bump(cid: int, key: str, n: int = 1):
        c = score.setdefault(cid, {"docs": 0, "shared": 0})
        c[key] += n

    m2 = Mention.__table__.alias("m2")
    rows = s.execute(select(m2.c.entity_id, func.count(func.distinct(m2.c.document_id)))
                     .where(m2.c.document_id.in_(select(Mention.document_id).where(Mention.entity_id == entity_id)),
                            m2.c.entity_id != entity_id)
                     .group_by(m2.c.entity_id)).all()
    for cid, n in rows:
        bump(cid, "docs", n)
    rels = s.scalars(select(Relation).where(or_(Relation.subject_id == entity_id, Relation.object_id == entity_id))).all()
    neighbours = {x for r in rels for x in (r.subject_id, r.object_id)} - {entity_id}
    if neighbours:
        pairs = set()
        for r in s.scalars(select(Relation).where(or_(Relation.subject_id.in_(neighbours),
                                                      Relation.object_id.in_(neighbours)))).all():
            for a, b in ((r.subject_id, r.object_id), (r.object_id, r.subject_id)):
                if a in neighbours and b != entity_id:
                    pairs.add((b, a))
        for cid, _ in pairs:
            bump(cid, "shared")
    if not score:
        return []
    cands = s.scalars(select(Entity).where(Entity.id.in_(score), Entity.type == e.type)).all()
    out = [{"id": c.id, "name": c.name, "type": c.type, **score[c.id], "score": score[c.id]["docs"] + 2 * score[c.id]["shared"]}
           for c in cands]
    out = [o for o in out if o["score"] > 0]
    return sorted(out, key=lambda o: (-o["score"], o["name"].casefold()))[:max(1, min(limit, 50))]


def model_version_counts(s) -> dict[str, list[dict]]:
    summaries = s.execute(
        select(Summary.model, Summary.prompt_version, func.count(Summary.id))
        .group_by(Summary.model, Summary.prompt_version)
        .order_by(Summary.model, Summary.prompt_version)
    ).all()
    extractions = s.execute(
        select(Document.extract_model, Document.extract_prompt_version, func.count(Document.id))
        .where(Document.extract_model.is_not(None), Document.extract_prompt_version.is_not(None))
        .group_by(Document.extract_model, Document.extract_prompt_version)
        .order_by(Document.extract_model, Document.extract_prompt_version)
    ).all()

    def records(rows):
        return [{"model": model, "version": version, "count": count}
                for model, version, count in rows]

    return {"summary": records(summaries), "extraction": records(extractions)}


def create_app(cfg: Config, Session) -> FastAPI:
    app = FastAPI(title="Guetteur")
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/status")
    def status(request: Request):
        from sqlalchemy import text

        client_ip = request.client.host if request.client else None
        log.info("status check from %s", client_ip or "unknown")
        try:
            with Session() as s:
                s.execute(text("SELECT 1")).scalar_one()
                s.add(StatusCheck(client_ip=client_ip))
                counts = {
                    "documents": s.scalar(select(func.count(Document.id))),
                    "summaries": s.scalar(select(func.count(Summary.id))),
                    "entities": s.scalar(select(func.count(Entity.id))),
                    "relations": s.scalar(select(func.count(Relation.id))),
                    "sources": s.scalar(select(func.count(SourceState.id))),
                }
                summary = dict(s.execute(
                    select(Document.summary_status, func.count()).group_by(Document.summary_status)
                ).all())
                extraction = dict(s.execute(
                    select(Document.extract_status, func.count()).group_by(Document.extract_status)
                ).all())
                model_versions = model_version_counts(s)
                s.commit()
            return {"status": "ok", "database": "ok", "counts": counts,
                    "summary": summary, "extraction": extraction, "model_versions": model_versions}
        except Exception as exc:
            log.exception("status database check failed")
            raise HTTPException(503, "database unavailable") from exc

    @app.get("/help")
    def help_page(request: Request):
        return TEMPLATES.TemplateResponse(request, "help.html", {"section": "help"})

    @app.get("/lang/{code}", include_in_schema=False)
    def set_lang(code: str, next: str = "/"):
        if code not in LANGS:
            raise HTTPException(404)
        if not next.startswith("/") or next.startswith("//") or "\\" in next:
            next = "/"
        resp = RedirectResponse(next, status_code=303)
        resp.set_cookie("lang", code, max_age=365 * 86400, samesite="lax")
        return resp

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return RedirectResponse("/static/logo.png")

    @app.get("/")
    def digest(request: Request, hours: int = 12, min_relevance: int = 0, min_strangeness: int = 0, source: str | None = None,
               q: str | None = None, topic: str | None = None, sort: str = "published"):
        sort = sort if sort in ("relevance", "strangeness", "latest", "published", "fetched") else "relevance"
        lang = current_lang(request)
        since = utcnow() - timedelta(hours=hours)
        with Session() as s:
            stmt = (select(Document, Summary).outerjoin(Summary, Summary.document_id == Document.id)
                    .where(Document.fetched_at >= since)
                    )
            latest = func.coalesce(Document.published_at, Document.fetched_at).desc()
            if sort == "latest":
                stmt = stmt.order_by(latest, Document.id.desc())
            elif sort == "strangeness":
                stmt = stmt.order_by(func.coalesce(Summary.strangeness, -1).desc(),
                                     func.coalesce(Summary.relevance, -1).desc(), latest, Document.id.desc())
            elif sort == "published":
                stmt = stmt.order_by(Document.published_at.desc().nulls_last(), Document.fetched_at.desc(),
                                     Document.id.desc())
            elif sort == "fetched":
                stmt = stmt.order_by(Document.fetched_at.desc(), Document.id.desc())
            else:
                stmt = stmt.order_by(func.coalesce(Summary.relevance, -1).desc(), latest, Document.id.desc())
            if source:
                stmt = stmt.where(Document.source_id == source)
            if min_relevance:
                stmt = stmt.where(Summary.relevance >= min_relevance)
            if min_strangeness:
                stmt = stmt.where(Summary.strangeness >= min_strangeness)
            if q:
                like = f"%{q}%"
                stmt = stmt.where(or_(Document.title.ilike(like), Document.content_text.ilike(like)))
            rows = [(d, sm) for d, sm in s.execute(stmt).all()
                    if not topic or (sm and topic in sm.data.get("topics", []))]
            entities_by_doc: dict[int, list[tuple[str, str, int]]] = {}
            tr: dict[int, dict] = {}
            if rows and lang != "en":
                tr = {t.document_id: t.data for t in s.scalars(select(Translation).where(
                    Translation.lang == lang, Translation.document_id.in_([d.id for d, _ in rows])))}
            if rows:
                doc_ids = [d.id for d, _ in rows]
                entity_rows = s.execute(
                    select(Mention.document_id, Entity.type, Entity.name, Entity.id)
                    .join(Entity, Entity.id == Mention.entity_id)
                    .where(Mention.document_id.in_(doc_ids))
                ).all()
                for doc_id, entity_type, name, entity_id in entity_rows:
                    entities_by_doc.setdefault(doc_id, []).append((entity_type, name, entity_id))
                for entities in entities_by_doc.values():
                    entities[:] = sorted(set(entities), key=lambda e: (e[0].casefold(), e[1].casefold()))
            stats = {
                "documents": s.scalar(select(func.count(Document.id))),
                "pending": s.scalar(select(func.count(Document.id)).where(Document.summary_status != "done")),
                "unextracted": s.scalar(select(func.count(Document.id)).where(Document.extract_status.in_(["pending", "failed"]))),
                "entities": s.scalar(select(func.count(Entity.id))),
            }
            model_versions = model_version_counts(s)
            states = s.scalars(select(SourceState).order_by(SourceState.id)).all()
        return TEMPLATES.TemplateResponse(request, "digest.html", {
            "section": "articles", "lang": lang, "tr": tr, "rows": rows, "entities_by_doc": entities_by_doc,
            "stats": stats, "states": states, "model_versions": model_versions, "hours": hours,
            "min_relevance": min_relevance, "min_strangeness": min_strangeness, "sort": sort, "source": source, "q": q or "", "topic": topic,
            "sources": [x.id for x in cfg.sources]})

    @app.get("/doc/{doc_id}")
    def doc(request: Request, doc_id: int, extract_failed: int = 0, summary_failed: int = 0, translate_failed: int = 0):
        with Session() as s:
            d = s.get(Document, doc_id)
            if not d:
                raise HTTPException(404)
            sm = d.summary
            lang = current_lang(request)
            t = s.scalar(select(Translation).where(Translation.document_id == doc_id, Translation.lang == lang)) \
                if sm and lang != "en" else None
            tdata = t.data if t else None
            mentions = s.scalars(select(Mention).where(Mention.document_id == doc_id)).all()
            for m in mentions:
                m.entity
            rels = s.scalars(select(Relation).where(Relation.document_id == doc_id)).all()
            for r in rels:
                r.subject, r.object
        key_points = normalize_key_points((tdata or sm.data).get("key_points", [])) if sm else []
        return TEMPLATES.TemplateResponse(
            request, "doc.html", {"section": "articles", "lang": lang, "t": tdata, "d": d, "sm": sm, "key_points": key_points, "mentions": mentions, "rels": rels,
            "extract_failed": bool(extract_failed), "summary_failed": bool(summary_failed),
            "translate_failed": bool(translate_failed)}
        )

    @app.get("/entities")
    def entities(request: Request, type: str | None = None, q: str | None = None,
                 predicate: str | None = None):
        with Session() as s:
            n_docs = func.count(func.distinct(Mention.document_id))
            stmt = (select(Entity, n_docs.label("n")).outerjoin(Mention, Mention.entity_id == Entity.id)
                    .group_by(Entity.id).order_by(n_docs.desc(), Entity.name).limit(500))
            if type:
                stmt = stmt.where(Entity.type == type)
            if q:
                stmt = stmt.where(Entity.name.ilike(f"%{q}%"))
            rows = s.execute(stmt).all()
            rstmt = select(Relation).order_by(Relation.id.desc()).limit(200)
            if predicate:
                rstmt = rstmt.where(Relation.predicate == predicate)
            if type or q:
                ids = [e.id for e, _ in rows]
                rstmt = rstmt.where(or_(Relation.subject_id.in_(ids), Relation.object_id.in_(ids)))
            rels = s.scalars(rstmt).all()
            for r in rels:
                r.subject, r.object
        predicates = list(get_args(Predicate))
        types = list(get_args(EntityType))
        return TEMPLATES.TemplateResponse(request, "entities.html", {
            "section": "entities", "rows": rows, "rels": rels, "types": types, "type": type,
            "predicates": predicates, "predicate": predicate, "q": q or ""})

    @app.get("/api/graph")
    def api_graph(entity: int | None = None, depth: int = 1, doc: int | None = None, type: str | None = None,
                  q: str | None = None, predicate: str | None = None, limit: int = 60):
        with Session() as s:
            return build_graph(s, entity, depth, doc, type, q, predicate, limit)

    @app.get("/api/related/{entity_id}")
    def api_related(entity_id: int, limit: int = 10):
        with Session() as s:
            return related_entities(s, entity_id, limit)

    @app.get("/graph")
    def graph(request: Request, entity: int | None = None, depth: int = 1, doc: int | None = None,
              type: str | None = None, q: str | None = None, predicate: str | None = None, limit: int = 60):
        with Session() as s:
            focus = s.get(Entity, entity) if entity else None
        return TEMPLATES.TemplateResponse(request, "graph.html", {
            "section": "graph", "focus": focus, "doc": doc, "depth": depth, "type": type, "q": q or "",
            "predicate": predicate, "limit": limit, "types": list(get_args(EntityType)),
            "predicates": list(get_args(Predicate))})

    @app.get("/entity/{entity_id}")
    def entity(request: Request, entity_id: int):
        with Session() as s:
            e = s.get(Entity, entity_id)
            if not e:
                raise HTTPException(404)
            # IN-subquery rather than DISTINCT: Postgres cannot compare json columns (document.tags)
            docs = s.scalars(select(Document)
                             .where(Document.id.in_(select(Mention.document_id).where(Mention.entity_id == entity_id)))
                             .order_by(Document.published_at.desc().nullslast())).all()
            rels = s.scalars(select(Relation).where(or_(Relation.subject_id == entity_id,
                                                        Relation.object_id == entity_id))).all()
            for r in rels:
                r.subject, r.object
            related = related_entities(s, entity_id)
        return TEMPLATES.TemplateResponse(request, "entity.html", {"section": "entities", "e": e, "docs": docs, "rels": rels,
                                                                   "related": related})

    @app.post("/doc/{doc_id}/extract")
    def extract_doc(doc_id: int):
        try:
            ok = extract_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?extract_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/summarise")
    def summarise_doc(doc_id: int):
        try:
            ok = summarise_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?summary_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/translate")
    def translate_doc(doc_id: int):
        try:
            ok = translate_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?translate_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/delete")
    def delete_doc(doc_id: int):
        with Session() as s:
            d = s.get(Document, doc_id)
            if not d:
                raise HTTPException(404)
            s.delete(d)
            s.commit()
        log.info("deleted document %s", doc_id)
        return RedirectResponse("/", status_code=303)

    return app
