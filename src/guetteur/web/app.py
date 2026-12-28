from __future__ import annotations
import logging
from importlib.util import find_spec
import re
from html import escape
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from urllib.parse import parse_qs, urlencode
import markdown
from markupsafe import Markup
from fastapi import FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import aliased, selectinload
from ..config import Config
from ..db import CorpusSummary, CorpusTranslation, Document, Entity, EntitySynonym, GeocodeCache, Mention, ObservationExtraction, ObservationRecord, Relation, SourceState, StatusCheck, Summary, Translation, utcnow
from ..entity_synonyms import entity_group_ids, merge_entities
from ..geocoding import location_key
from ..llm.schema import EntityType, Predicate
from ..summary_data import normalize_key_points
from ..tts import audio_path, tts_by_id

log = logging.getLogger("guetteur.web")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
LANGS = {"en": "English", "fr": "Français"}


def require_web_dependencies(feature: str, *modules: str) -> None:
    if any(find_spec(module) is None for module in modules):
        raise HTTPException(503, f"{feature} is unavailable in this deployment; install its optional dependencies.")


def extract_by_id(cfg, session_factory, doc_id):
    from ..llm.extract import extract_by_id as extract
    return extract(cfg, session_factory, doc_id)


def render_markdown(text: str) -> Markup:
    """Markdown to HTML; raw HTML in the input is escaped and only http(s)/mailto/relative links survive."""
    html = markdown.markdown(escape(text or "", quote=False), extensions=["extra", "sane_lists"])
    html = re.sub(r'(href|src)="\s*(?!https?:|mailto:|/|#)[^"]*"', r'\1="#"', html, flags=re.IGNORECASE)
    return Markup(html)


TEMPLATES.env.filters["markdown"] = render_markdown


def count_entity_references(text: str, names_by_entity: dict[int, set[str]]) -> dict[int, int]:
    entities_by_name: dict[str, set[int]] = {}
    for entity_id, names in names_by_entity.items():
        for name in names:
            normalized = name.strip().casefold()
            if normalized:
                entities_by_name.setdefault(normalized, set()).add(entity_id)
    if not entities_by_name:
        return {}

    alternatives = "|".join(
        re.escape(name) for name in sorted(entities_by_name, key=len, reverse=True)
    )
    pattern = re.compile(rf"(?<!\w)(?P<name>{alternatives})(?!\w)", re.IGNORECASE)
    counts: dict[int, int] = {}
    for match in pattern.finditer(text):
        for entity_id in entities_by_name.get(match.group("name").casefold(), ()):
            counts[entity_id] = counts.get(entity_id, 0) + 1
    return counts


def current_lang(request: Request) -> str:
    lang = request.cookies.get("lang", "en")
    return lang if lang in LANGS else "en"


def build_graph(s, entity: int | None = None, depth: int = 1, doc: int | None = None, type: str | None = None,
                q: str | None = None, predicate: str | None = None, limit: int = 60) -> dict:
    """Return {nodes, edges} for Cytoscape. Scope: one entity's neighbourhood, one document, or the top-N overview."""
    synonyms = {link.entity_id: link.target_id for link in s.scalars(select(EntitySynonym))}

    def canonical(entity_id):
        return synonyms.get(entity_id, entity_id)

    def members(ids):
        return set(ids) | {source for source, target in synonyms.items() if target in ids}

    entity = canonical(entity) if entity else None
    rq = select(Relation)
    if predicate:
        rq = rq.where(Relation.predicate == predicate)
    if entity:
        ids, frontier = {entity}, {entity}
        for _ in range(max(1, min(depth, 3))):
            expanded = members(frontier)
            rels = s.scalars(rq.where(or_(Relation.subject_id.in_(expanded), Relation.object_id.in_(expanded)))).all()
            frontier = {canonical(x) for r in rels for x in (r.subject_id, r.object_id)} - ids
            ids |= frontier
            if not frontier or len(ids) > 300:
                break
    elif doc:
        ids = {canonical(x) for r in s.scalars(rq.where(Relation.document_id == doc)).all() for x in (r.subject_id, r.object_id)}
    else:
        n_rel = func.count(Relation.id)
        cand = (select(Entity.id).join(Relation, or_(Relation.subject_id == Entity.id, Relation.object_id == Entity.id)))
        if type:
            cand = cand.where(Entity.type == type)
        if q:
            cand = cand.where(Entity.name.ilike(f"%{q}%"))
        if predicate:
            cand = cand.where(Relation.predicate == predicate)
        ids = {canonical(eid) for eid in s.scalars(cand.group_by(Entity.id).order_by(n_rel.desc()).limit(max(1, min(limit, 300)))).all()}
    if not ids:
        return {"nodes": [], "edges": []}
    expanded = members(ids)
    rels = s.scalars(rq.where(Relation.subject_id.in_(expanded), Relation.object_id.in_(expanded))).all()
    documents_by_entity: dict[int, set[int]] = {}
    for entity_id, document_id in s.execute(select(Mention.entity_id, Mention.document_id).where(Mention.entity_id.in_(expanded))):
        documents_by_entity.setdefault(canonical(entity_id), set()).add(document_id)
    nodes = [{"data": {"id": f"e{e.id}", "eid": e.id, "label": e.name, "type": e.type,
                       "docs": len(documents_by_entity.get(e.id, set())), "aliases": e.aliases or [], "focus": e.id == entity}}
             for e in s.scalars(select(Entity).where(Entity.id.in_(ids))).all()]
    edges: dict[tuple, dict] = {}
    for r in rels:
        subject_id, object_id = canonical(r.subject_id), canonical(r.object_id)
        if subject_id == object_id:
            continue
        e = edges.setdefault((subject_id, r.predicate, object_id), {"data": {
            "id": f"r{r.id}", "source": f"e{subject_id}", "target": f"e{object_id}", "label": r.predicate,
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

    def lang_records(rows):
        return [{"model": f"{lang}: {model}", "version": version, "count": count}
                for lang, model, version, count in rows]

    translations = s.execute(
        select(Translation.lang, Translation.model, Translation.prompt_version, func.count(Translation.id))
        .group_by(Translation.lang, Translation.model, Translation.prompt_version)
        .order_by(Translation.lang, Translation.model, Translation.prompt_version)
    ).all()
    corpus = s.execute(
        select(CorpusSummary.model, CorpusSummary.prompt_version, func.count(CorpusSummary.id))
        .group_by(CorpusSummary.model, CorpusSummary.prompt_version)
        .order_by(CorpusSummary.model, CorpusSummary.prompt_version)
    ).all()
    corpus_translations = s.execute(
        select(CorpusTranslation.lang, CorpusTranslation.model, CorpusTranslation.prompt_version,
               func.count(CorpusTranslation.id))
        .group_by(CorpusTranslation.lang, CorpusTranslation.model, CorpusTranslation.prompt_version)
        .order_by(CorpusTranslation.lang, CorpusTranslation.model, CorpusTranslation.prompt_version)
    ).all()

    return {"summary": records(summaries), "extraction": records(extractions),
            "translation": lang_records(translations), "corpus_summary": records(corpus),
            "corpus_translation": lang_records(corpus_translations)}


def create_app(cfg: Config, Session) -> FastAPI:
    app = FastAPI(title="Guetteur")
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/import")
    def index_url(url: str, refresh: bool = False):
        require_web_dependencies("Document import", "httpx", "trafilatura", "pypdf")
        from ..library import LibraryEntry, import_entries, require_public_http_url
        try:
            url = require_public_http_url(url)
        except ValueError as e:
            raise HTTPException(400, str(e))
        entry = LibraryEntry(url=url, title=url[:200], kind="web")
        res = import_entries(cfg, Session, [entry], refresh=refresh)
        if res["failed"]:
            raise HTTPException(502, res["failed"][0][1])
        return {"url": url, **{k: res[k] for k in ("new", "updated", "unchanged")}}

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
                observation_extraction = dict(s.execute(
                    select(func.coalesce(ObservationExtraction.status, "pending"), func.count(Document.id))
                    .outerjoin(ObservationExtraction, ObservationExtraction.document_id == Document.id)
                    .group_by(func.coalesce(ObservationExtraction.status, "pending"))
                ).all())
                model_versions = model_version_counts(s)
                s.commit()
            return {"status": "ok", "database": "ok", "counts": counts,
                    "summary": summary, "extraction": extraction, "observation_extraction": observation_extraction,
                    "model_versions": model_versions}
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
    def digest(request: Request, hours: int = 0, page: int = 1, min_relevance: int = 0, min_strangeness: int = 0,
               source: str | None = None, q: str | None = None, topic: str | None = None, sort: str = "published",
               starred: bool = False):
        sort = sort if sort in ("relevance", "strangeness", "latest", "published", "fetched") else "relevance"
        hours = max(0, hours)
        page = max(1, page)
        lang = current_lang(request)
        since = utcnow() - timedelta(hours=hours) if hours > 0 else None
        with Session() as s:
            stmt = (select(Document, Summary).outerjoin(Summary, Summary.document_id == Document.id)
                    )
            if since:
                stmt = stmt.where(Document.fetched_at >= since)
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
            if starred:
                stmt = stmt.where(Document.starred.is_(True))
            if min_relevance:
                stmt = stmt.where(Summary.relevance >= min_relevance)
            if min_strangeness:
                stmt = stmt.where(Summary.strangeness >= min_strangeness)
            if q:
                like = f"%{q}%"
                stmt = stmt.where(or_(Document.title.ilike(like), Document.content_text.ilike(like)))
            page_size = cfg.web.main_page_limit
            if topic:
                matching_rows = [(d, sm) for d, sm in s.execute(stmt).all()
                                 if sm and topic in sm.data.get("topics", [])]
                total = len(matching_rows)
                pages = max(1, (total + page_size - 1) // page_size)
                page = min(page, pages)
                start = (page - 1) * page_size
                rows = matching_rows[start:start + page_size]
            else:
                total = s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
                pages = max(1, (total + page_size - 1) // page_size)
                page = min(page, pages)
                stmt = stmt.limit(page_size).offset((page - 1) * page_size)
                rows = s.execute(stmt).all()
            entities_by_doc: dict[int, list[tuple[str, str, int]]] = {}
            observation_counts: dict[int, int] = {}
            tr: dict[int, dict] = {}
            if rows and lang != "en":
                tr = {t.document_id: t.data for t in s.scalars(select(Translation).where(
                    Translation.lang == lang, Translation.document_id.in_([d.id for d, _ in rows])))}
            if rows:
                doc_ids = [d.id for d, _ in rows]
                observation_counts = {row.document_id: len(row.data) for row in s.scalars(
                    select(ObservationExtraction).where(ObservationExtraction.document_id.in_(doc_ids))
                ) if row.data}
                original_entity = aliased(Entity)
                entity_rows = s.execute(
                    select(Mention.document_id, Mention.surface, Entity.type, Entity.name,
                           Entity.id, Entity.aliases, original_entity.name, original_entity.aliases)
                    .join(original_entity, original_entity.id == Mention.entity_id)
                    .outerjoin(EntitySynonym, EntitySynonym.entity_id == Mention.entity_id)
                    .join(Entity, Entity.id == func.coalesce(EntitySynonym.target_id, Mention.entity_id))
                    .where(Mention.document_id.in_(doc_ids))
                ).all()
                mentions_by_doc: dict[int, dict[int, dict]] = {}
                for doc_id, surface, entity_type, name, entity_id, aliases, original_name, original_aliases in entity_rows:
                    entity = mentions_by_doc.setdefault(doc_id, {}).setdefault(entity_id, {
                        "type": entity_type, "name": name, "surfaces": set(),
                    })
                    entity["surfaces"].update([surface, name, original_name, *(aliases or []), *(original_aliases or [])])
                docs_by_id = {document.id: document for document, _ in rows}
                for doc_id, entities in mentions_by_doc.items():
                    document = docs_by_id[doc_id]
                    article_text = f"{document.title or ''}\n{document.content_text or ''}"
                    reference_counts = count_entity_references(
                        article_text,
                        {entity_id: entity["surfaces"] for entity_id, entity in entities.items()},
                    )
                    entities_by_doc[doc_id] = [
                        (entity["type"], entity["name"], entity_id,
                         reference_counts.get(entity_id, 0))
                        for entity_id, entity in entities.items()
                    ]
                for doc_id, entities in entities_by_doc.items():
                    entities_by_doc[doc_id] = [
                        (entity_type, name, entity_id)
                        for entity_type, name, entity_id, _ in sorted(
                            entities, key=lambda e: (-e[3], e[0].casefold(), e[1].casefold())
                        )
                    ]
            stats = {
                "documents": s.scalar(select(func.count(Document.id))),
                "pending": s.scalar(select(func.count(Document.id)).where(Document.summary_status != "done")),
                "unextracted": s.scalar(select(func.count(Document.id)).where(Document.extract_status.in_(["pending", "failed"]))),
                "entities": s.scalar(select(func.count(Entity.id))),
            }
            sources = s.scalars(select(Document.source_id).distinct().order_by(Document.source_id)).all()
            model_versions = model_version_counts(s)
        audio = {d.id: al for d, sm in rows if sm and (al := lang if d.id in tr else "en") in cfg.tts.voices
                 and audio_path(cfg, d.id, al).exists()}
        page_params = dict(request.query_params)
        page_params["hours"] = str(hours)

        def page_url(target: int) -> str:
            return f"/?{urlencode({**page_params, 'page': target})}"

        return TEMPLATES.TemplateResponse(request, "digest.html", {
            "section": "articles", "lang": lang, "tr": tr, "rows": rows, "entities_by_doc": entities_by_doc,
            "observation_counts": observation_counts,
            "stats": stats, "model_versions": model_versions, "hours": hours, "page": page, "pages": pages,
            "total": total, "previous_url": page_url(page - 1) if page > 1 else None,
            "next_url": page_url(page + 1) if page < pages else None,
            "min_relevance": min_relevance, "min_strangeness": min_strangeness, "sort": sort, "source": source, "q": q or "", "topic": topic,
            "starred": starred, "sources": sources, "audio": audio})

    @app.get("/observations")
    def observations(request: Request, page: int = 1):
        page_size = cfg.web.main_page_limit
        with Session() as s:
            total = s.scalar(select(func.count(ObservationRecord.id))) or 0
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(max(1, page), pages)
            rows = s.execute(
                select(ObservationRecord, ObservationExtraction, Document)
                .join(ObservationExtraction, ObservationRecord.extraction_id == ObservationExtraction.id)
                .join(Document, ObservationExtraction.document_id == Document.id)
                .order_by(ObservationRecord.id.desc())
                .limit(page_size).offset((page - 1) * page_size)
            ).all()
        return TEMPLATES.TemplateResponse(request, "observations.html", {
            "section": "observations", "rows": rows, "total": total, "page": page, "pages": pages,
        })

    @app.get("/api/observations/map")
    def observation_map_data():
        with Session() as s:
            locations = {(entry.city_key, entry.country_key): entry for entry in s.scalars(
                select(GeocodeCache).where(GeocodeCache.status == "matched",
                                           GeocodeCache.latitude.is_not(None),
                                           GeocodeCache.longitude.is_not(None)))}
            rows = s.execute(
                select(ObservationRecord, Document)
                .join(ObservationExtraction, ObservationRecord.extraction_id == ObservationExtraction.id)
                .join(Document, ObservationExtraction.document_id == Document.id)
                .order_by(ObservationRecord.id.desc())
            )
            points = []
            total = 0
            for observation, document in rows:
                total += 1
                if not observation.city or not observation.country:
                    continue
                location = locations.get((location_key(observation.city), location_key(observation.country)))
                if location is None:
                    continue
                points.append({"id": observation.id, "latitude": location.latitude, "longitude": location.longitude,
                               "location": location.display_name, "observation": observation.observation,
                               "date": observation.date, "document_id": document.id,
                               "document_title": document.title or document.url})
        return {"total": total, "mapped": len(points), "observations": points}

    @app.get("/sources")
    def sources(request: Request):
        with Session() as s:
            states = s.scalars(select(SourceState).order_by(SourceState.id)).all()
        return TEMPLATES.TemplateResponse(request, "sources.html", {
            "section": "sources", "states": states})

    @app.get("/doc/{doc_id}")
    def doc(request: Request, doc_id: int, extract_failed: int = 0, summary_failed: int = 0, translate_failed: int = 0,
            tts_failed: int = 0):
        with Session() as s:
            d = s.get(Document, doc_id)
            if not d:
                raise HTTPException(404)
            sm = d.summary
            descriptions = list(d.descriptions)
            lang = current_lang(request)
            t = s.scalar(select(Translation).where(Translation.document_id == doc_id, Translation.lang == lang)) \
                if sm and lang != "en" else None
            tdata = t.data if t else None
            canonical_id = func.coalesce(EntitySynonym.target_id, Mention.entity_id)
            document_entity_ids = (select(canonical_id).select_from(Mention)
                                   .outerjoin(EntitySynonym, EntitySynonym.entity_id == Mention.entity_id)
                                   .where(Mention.document_id == doc_id))
            canonical_entities = s.scalars(select(Entity).where(Entity.id.in_(document_entity_ids))).all()
            mentions = [SimpleNamespace(entity=entity, entity_id=entity.id) for entity in canonical_entities]
            mention_counts = dict(s.execute(
                select(canonical_id, func.count(func.distinct(Mention.document_id)))
                .outerjoin(EntitySynonym, EntitySynonym.entity_id == Mention.entity_id)
                .where(canonical_id.in_([m.entity_id for m in mentions]))
                .group_by(canonical_id)
            ).all()) if mentions else {}
            mentions.sort(key=lambda m: (-mention_counts.get(m.entity_id, 0), m.entity.name.casefold()))
            rels = s.scalars(select(Relation).where(Relation.document_id == doc_id)).all()
            for r in rels:
                r.subject, r.object
            observation_extraction = d.observation_extraction
        key_points = normalize_key_points((tdata or sm.data).get("key_points", [])) if sm else []
        audio_lang = (lang if tdata else "en") if sm else None
        if audio_lang not in cfg.tts.voices:
            audio_lang = None
        audio_ready = bool(audio_lang) and audio_path(cfg, doc_id, audio_lang).exists()
        return TEMPLATES.TemplateResponse(
            request, "doc.html", {"section": "articles", "lang": lang, "t": tdata, "d": d, "sm": sm, "descriptions": descriptions, "key_points": key_points, "mentions": mentions, "mention_counts": mention_counts, "rels": rels,
            "observation_extraction": observation_extraction, "extract_failed": bool(extract_failed), "summary_failed": bool(summary_failed),
            "translate_failed": bool(translate_failed), "audio_lang": audio_lang, "audio_ready": audio_ready,
            "tts_failed": bool(tts_failed)}
        )

    @app.get("/doc/{doc_id}/audio/{lang}")
    def doc_audio(doc_id: int, lang: str):
        path = audio_path(cfg, doc_id, lang) if lang in cfg.tts.voices else None
        if not path or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="audio/wav")

    @app.post("/doc/{doc_id}/tts/{lang}")
    def tts_doc(doc_id: int, lang: str):
        try:
            ok = tts_by_id(cfg, Session, doc_id, lang)
        except KeyError:
            raise HTTPException(404)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?tts_failed=1"), status_code=303)

    @app.get("/corpus")
    def corpus(request: Request, source: str | None = "war-ufo-pursue-r1"):
        lang = current_lang(request)
        with Session() as s:
            stmt = select(CorpusSummary)
            if source:
                stmt = stmt.where(CorpusSummary.source_id == source)
            stmt = stmt.order_by(CorpusSummary.created_at.desc(), CorpusSummary.id.desc()).limit(50)
            rows = s.scalars(stmt).all()
            tr = {}
            if rows and lang != "en":
                tr = {t.corpus_summary_id: t.text for t in s.scalars(select(CorpusTranslation).where(
                    CorpusTranslation.lang == lang, CorpusTranslation.corpus_summary_id.in_([r.id for r in rows])))}
            sources = s.scalars(select(CorpusSummary.source_id).distinct().order_by(CorpusSummary.source_id)).all()
        return TEMPLATES.TemplateResponse(request, "corpus.html", {
            "section": "corpus", "rows": rows, "tr": tr, "lang": lang, "source": source, "sources": sources})

    @app.get("/corpus/{summary_id}/export")
    def export_corpus_summary(request: Request, summary_id: int):
        with Session() as s:
            summary = s.get(CorpusSummary, summary_id)
            if not summary:
                raise HTTPException(404)
            lang = current_lang(request)
            translation = s.scalar(select(CorpusTranslation).where(
                CorpusTranslation.corpus_summary_id == summary_id,
                CorpusTranslation.lang == lang,
            )) if lang != "en" else None
            documents_by_id = {
                document.id: document
                for document in s.scalars(select(Document).where(
                    Document.id.in_(summary.document_ids or [])
                )).all()
            }
            documents = [documents_by_id[doc_id] for doc_id in summary.document_ids or []
                         if doc_id in documents_by_id]

        require_web_dependencies("PDF export", "bs4", "weasyprint")
        from .corpus_pdf import create_corpus_pdf, export_filename
        template = TEMPLATES.env.get_template("corpus_pdf.html")
        pdf = create_corpus_pdf(template, summary, translation, documents, lang)
        return Response(
            pdf, media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{export_filename(summary.source_id, summary_id)}"'},
        )

    @app.get("/qa")
    def qa_page(request: Request):
        """Q&A chat interface with RAG data."""
        require_web_dependencies("RAG Q&A", "sqlalchemy")
        return TEMPLATES.TemplateResponse(request, "qa.html", {"section": "qa"})

    @app.get("/entities")
    def entities(request: Request, type: str | None = None, q: str | None = None,
                 predicate: str | None = None):
        top_limit = 25
        filtering_sources = "source_filter" in request.query_params or "source" in request.query_params
        selected_sources = request.query_params.getlist("source")
        with Session() as s:
            sources = s.scalars(select(Document.source_id).distinct().order_by(Document.source_id)).all()
            if sources and set(selected_sources) == set(sources):
                filtering_sources = False
            canonical_id = func.coalesce(EntitySynonym.target_id, Mention.entity_id)
            counts_stmt = (
                select(canonical_id, func.count(func.distinct(Mention.document_id)))
                .select_from(Mention).outerjoin(EntitySynonym, EntitySynonym.entity_id == Mention.entity_id)
                .group_by(canonical_id))
            if filtering_sources:
                counts_stmt = counts_stmt.join(Document, Document.id == Mention.document_id).where(
                    Document.source_id.in_(selected_sources))
            doc_counts = dict(s.execute(counts_stmt).all())

            def with_docs(found):
                """Load full entities for the lightweight rows, as (entity, document count)."""
                loaded = {e.id: e for e in s.scalars(select(Entity).where(Entity.id.in_([r.id for r in found])))}
                return [(loaded[r.id], doc_counts.get(r.id, 0)) for r in found]

            def with_sources(found):
                """Append the number of distinct config sources (synonyms included) to (entity, documents) rows."""
                ids = [e.id for e, _ in found]
                owner = {i: i for i in ids}
                owner.update(s.execute(select(EntitySynonym.entity_id, EntitySynonym.target_id)
                                       .where(EntitySynonym.target_id.in_(ids))).all())
                seen: dict[int, set[str]] = {i: set() for i in ids}
                source_stmt = (select(Mention.entity_id, Document.source_id).distinct()
                               .join(Document, Document.id == Mention.document_id)
                               .where(Mention.entity_id.in_(list(owner))))
                if filtering_sources:
                    source_stmt = source_stmt.where(Document.source_id.in_(selected_sources))
                for entity_id, source_id in s.execute(source_stmt):
                    seen[owner[entity_id]].add(source_id)
                return [(e, n, len(seen[e.id])) for e, n in found]

            stmt = select(Entity.id, Entity.name, Entity.type).where(~Entity.id.in_(select(EntitySynonym.entity_id)))
            if type:
                stmt = stmt.where(Entity.type == type)
            if q:
                synonym_targets = (select(EntitySynonym.target_id).join(Entity, Entity.id == EntitySynonym.entity_id)
                                   .where(Entity.name.ilike(f"%{q}%")))
                stmt = stmt.where(or_(Entity.name.ilike(f"%{q}%"), Entity.id.in_(synonym_targets)))
            found = s.execute(stmt).all()
            if filtering_sources:
                found = [r for r in found if r.id in doc_counts]
            ranked = sorted(found, key=lambda r: (-doc_counts.get(r.id, 0), r.name, r.id))
            top: dict[str, list] = {}
            per_type: dict[str, list] = {t: [] for t in ([type] if type else get_args(EntityType))}
            for r in ranked:
                if r.type in per_type and len(per_type[r.type]) < top_limit and doc_counts.get(r.id, 0):
                    per_type[r.type].append(r)
            top = {t: with_sources(with_docs(items)) for t, items in per_type.items()}
            rstmt = select(
                Relation.subject_id, Relation.predicate, Relation.object_id,
                func.count(func.distinct(Relation.document_id)).label("documents"),
                func.max(Relation.id).label("latest_id"),
            ).group_by(Relation.subject_id, Relation.predicate, Relation.object_id)
            if filtering_sources:
                rstmt = rstmt.join(Document, Document.id == Relation.document_id).where(
                    Document.source_id.in_(selected_sources))
            if predicate:
                rstmt = rstmt.where(Relation.predicate == predicate)
            if type or q:
                ids = [r.id for r in ranked]
                ids += list(s.scalars(select(EntitySynonym.entity_id).where(EntitySynonym.target_id.in_(ids))))
                rstmt = rstmt.where(or_(Relation.subject_id.in_(ids), Relation.object_id.in_(ids)))
            relation_rows = s.execute(rstmt.order_by(
                func.count(func.distinct(Relation.document_id)).desc(), func.max(Relation.id).desc()
            ).limit(top_limit)).all()
            latest_ids = [row.latest_id for row in relation_rows]
            latest = {r.id: r for r in s.scalars(
                select(Relation).options(selectinload(Relation.subject), selectinload(Relation.object))
                .where(Relation.id.in_(latest_ids))
            )}
            rels = [(latest[row.latest_id], row.documents) for row in relation_rows]

        predicates = list(get_args(Predicate))
        types = list(get_args(EntityType))
        return TEMPLATES.TemplateResponse(request, "entities.html", {
            "section": "entities", "top": top, "rels": rels, "types": types, "type": type,
            "predicates": predicates, "predicate": predicate, "q": q or "",
            "sources": sources, "selected_sources": selected_sources if filtering_sources else sources,
            "search_results": ranked if type or q else None})

    @app.post("/entities/merge")
    async def merge_entity_selection(request: Request):
        try:
            form = parse_qs((await request.body()).decode("utf-8"))
            selected = [int(value) for value in form.get("entity_ids", [])]
            target_id = int(form.get("target_id", [""])[0])
            with Session() as s:
                merge_entities(s, selected, target_id)
                s.commit()
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/entity/{target_id}", status_code=303)

    @app.post("/entity/{entity_id}/synonyms/{synonym_id}/remove")
    def remove_synonym(entity_id: int, synonym_id: int):
        with Session() as s:
            synonym = s.get(EntitySynonym, synonym_id)
            if not synonym or synonym.target_id != entity_id:
                raise HTTPException(404)
            s.delete(synonym)
            s.commit()
        return RedirectResponse(f"/entity/{entity_id}", status_code=303)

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
    def entity(request: Request, entity_id: int, summary_failed: int = 0):
        with Session() as s:
            e = s.get(Entity, entity_id)
            if not e:
                raise HTTPException(404)
            target_id, group_ids = entity_group_ids(s, entity_id)
            if target_id != entity_id:
                return RedirectResponse(f"/entity/{target_id}", status_code=303)
            synonyms = s.scalars(select(Entity).where(Entity.id.in_(group_ids[1:])).order_by(Entity.name)).all()
            # IN-subquery rather than DISTINCT: Postgres cannot compare json columns (document.tags)
            docs = s.scalars(select(Document)
                             .where(Document.id.in_(select(Mention.document_id).where(Mention.entity_id.in_(group_ids))))
                             .order_by(Document.published_at.desc().nullslast())).all()
            rels = s.scalars(select(Relation).where(or_(Relation.subject_id.in_(group_ids),
                                                        Relation.object_id.in_(group_ids)))).all()
            for r in rels:
                r.subject, r.object
            related = related_entities(s, entity_id)
            summary = e.entity_summary
            summary_docs = []
            if summary:
                docs_by_id = {d.id: d for d in s.scalars(select(Document).where(
                    Document.id.in_(summary.document_ids)))}
                summary_docs = [docs_by_id[doc_id] for doc_id in summary.document_ids if doc_id in docs_by_id]
        return TEMPLATES.TemplateResponse(request, "entity.html", {"section": "entities", "e": e, "docs": docs, "rels": rels,
                                                                   "related": related, "synonyms": synonyms,
                                                                   "entity_summary": summary, "summary_docs": summary_docs,
                                                                   "summary_failed": bool(summary_failed)})

    @app.post("/entity/{entity_id}/summarise")
    def summarise_entity_page(entity_id: int):
        with Session() as s:
            if not s.get(Entity, entity_id):
                raise HTTPException(404)
            target_id, _ = entity_group_ids(s, entity_id)
        require_web_dependencies("Entity summarisation", "openai")
        from ..llm.entity_summary import EntityNotFoundError, summarise_entity
        try:
            target_id = summarise_entity(cfg, Session, target_id)
        except EntityNotFoundError:
            raise HTTPException(404)
        except Exception:
            log.exception("entity summary failed for entity %s", target_id)
            return RedirectResponse(f"/entity/{target_id}?summary_failed=1#entity-summary", status_code=303)
        return RedirectResponse(f"/entity/{target_id}#entity-summary", status_code=303)

    @app.post("/doc/{doc_id}/extract")
    def extract_doc(doc_id: int):
        require_web_dependencies("Extraction", "openai")
        try:
            ok = extract_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?extract_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/extract-observations")
    def extract_observations_doc(doc_id: int):
        require_web_dependencies("Observation extraction", "openai")
        from ..llm.observation import extract_observations_by_id
        try:
            extract_observations_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}#observations", status_code=303)

    @app.post("/doc/{doc_id}/summarise")
    def summarise_doc(doc_id: int):
        require_web_dependencies("Summarisation", "openai")
        from ..llm.summarise import summarise_by_id
        try:
            ok = summarise_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?summary_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/translate")
    def translate_doc(doc_id: int):
        require_web_dependencies("Translation", "openai")
        from ..llm.translate import translate_by_id
        try:
            ok = translate_by_id(cfg, Session, doc_id)
        except KeyError:
            raise HTTPException(404)
        return RedirectResponse(f"/doc/{doc_id}" + ("" if ok else "?translate_failed=1"), status_code=303)

    @app.post("/doc/{doc_id}/star")
    def star_doc(doc_id: int, request: Request, next: str | None = None):
        with Session() as s:
            result = s.execute(update(Document).where(Document.id == doc_id).values(starred=~Document.starred))
            if result.rowcount == 0:
                raise HTTPException(404)
            s.commit()
            starred = s.scalar(select(Document.starred).where(Document.id == doc_id))
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JSONResponse({"starred": starred})
        if not next or not next.startswith("/") or next.startswith("//") or "\\" in next:
            next = f"/doc/{doc_id}"
        return RedirectResponse(next, status_code=303)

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

    @app.get("/api/rag/search")
    def rag_search_api(q: str):
        """Search documents using RAG.
        
        Query parameters:
        - q: search query
        
        Note: search settings (top_k, min_similarity) are configured in config.yaml under storage.rag
        """
        require_web_dependencies("RAG search", "sqlalchemy")
        from ..rag import initialize_rag
        
        if not q or len(q.strip()) < 2:
            raise HTTPException(400, "Query must be at least 2 characters")
        
        rag_config = cfg.storage.rag.model_dump()
        
        with Session() as doc_s:
            # Create separate RAG session
            from ..db import make_session_factory
            RAGSession = make_session_factory(cfg.storage.rag_url or cfg.storage.url)
            with RAGSession() as rag_s:
                rag = initialize_rag(doc_s, rag_s, None, rag_config)
                results = rag.search(q)
        
        return JSONResponse({
            "query": q,
            "count": len(results),
            "results": results,
        })

    @app.get("/api/rag/qa")
    def rag_qa_api(q: str, use_llm: bool = True, lang: str | None = None):
        """Query RAG with optional LLM answer generation.
        
        Query parameters:
        - q: search query / question
        - use_llm: whether to include LLM answer (default: true)
        - lang: language filter (fr/en, default: both)
        
        Returns:
            {
                "query": str,
                "rag_results": [{document_id, language, summary, similarity, title, url}, ...],
                "llm_response": str or null,
                "error": str or null
            }
        """
        require_web_dependencies("RAG Q&A", "sqlalchemy")
        from ..rag_qa import query_rag_qa
        
        if not q or len(q.strip()) < 2:
            raise HTTPException(400, "Query must be at least 2 characters")
        
        with Session() as doc_s:
            result = query_rag_qa(cfg, doc_s, q, use_llm=use_llm, language=lang)
        
        if result.get("error"):
            raise HTTPException(400, result["error"])
        
        return JSONResponse(result)

    return app
