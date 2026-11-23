from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from ..db import Document, Entity, EntitySynonym, Mention, Relation, Summary

STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = (
    "export-site.css",
    "export-site.js",
    "cytoscape.min.js",
)

_SUMMARY_FIELDS = ("summary", "key_points", "claims", "topics", "credibility_notes", "strangeness_reasons")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _summary_json(summary: Summary | None) -> dict | None:
    if summary is None:
        return None
    data = summary.data or {}
    result = {}
    for key in _SUMMARY_FIELDS:
        if key not in data:
            continue
        value = data[key]
        if key in ("key_points", "topics", "strangeness_reasons") and isinstance(value, str):
            value = [item.strip() for item in value.split(",") if item.strip()]
        if key == "claims" and not isinstance(value, list):
            value = []
        result[key] = value
    result.update(
        relevance=summary.relevance,
        strangeness=summary.strangeness,
        model=summary.model,
        prompt_version=summary.prompt_version,
    )
    return result


def export_website(Session, directory: str | Path) -> Path:
    """Write a static, text-free website snapshot to a directory.

    Only generated site files are overwritten; unrelated files in the target directory
    are left untouched.
    """
    target = Path(directory)
    if target.exists() and not target.is_dir():
        raise ValueError(f"website destination is not a directory: {target}")
    target.mkdir(parents=True, exist_ok=True)

    with Session() as session:
        docs = session.scalars(select(Document).order_by(Document.id)).all()
        summaries = {
            summary.document_id: summary
            for summary in session.scalars(select(Summary)).all()
        }
        entities = session.scalars(select(Entity).order_by(Entity.type, Entity.name)).all()
        canonical_ids = {synonym.entity_id: synonym.target_id for synonym in session.scalars(select(EntitySynonym))}
        entities_by_id = {entity.id: entity for entity in entities}
        entity_data = {
            entity.id: {
                "id": entity.id,
                "type": entity.type,
                "name": entity.name,
                "aliases": entity.aliases or [],
                "document_ids": set(),
            }
            for entity in entities if entity.id not in canonical_ids
        }
        for source_id, target_id in canonical_ids.items():
            entity_data[target_id]["aliases"] = sorted(set(
                entity_data[target_id]["aliases"] + [entities_by_id[source_id].name] + (entities_by_id[source_id].aliases or [])
            ))
        doc_entities: dict[int, dict[int, dict]] = {}
        for mention, entity in session.execute(
            select(Mention, Entity).join(Entity, Entity.id == Mention.entity_id)
        ).all():
            target_entity = entities_by_id[canonical_ids.get(entity.id, entity.id)]
            entity_data[target_entity.id]["document_ids"].add(mention.document_id)
            doc_entities.setdefault(mention.document_id, {})[target_entity.id] = {
                "id": target_entity.id,
                "type": target_entity.type,
                "name": target_entity.name,
            }

        documents_json = []
        for doc in docs:
            summary = summaries.get(doc.id)
            documents_json.append(
                {
                    "id": doc.id,
                    "title": doc.title,
                    "url": doc.url,
                    "author": doc.author,
                    "kind": doc.kind,
                    "source_id": doc.source_id,
                    "published_at": _iso(doc.published_at),
                    "fetched_at": _iso(doc.fetched_at),
                    "summary_status": doc.summary_status,
                    "extract_status": doc.extract_status,
                    "summary": _summary_json(summary),
                    "entities": sorted(
                        doc_entities.get(doc.id, {}).values(),
                        key=lambda e: (e["type"].casefold(), e["name"].casefold()),
                    ),
                }
            )

        entities_json = [
            {
                **entity,
                "document_ids": sorted(entity["document_ids"]),
                "document_count": len(entity["document_ids"]),
            }
            for entity in entity_data.values()
        ]
        doc_titles = {doc.id: doc.title or doc.url for doc in docs}
        relations_json = [
            {
                "id": relation.id,
                "document_id": relation.document_id,
                "document_title": doc_titles.get(relation.document_id, ""),
                "subject": {
                    "id": canonical_ids.get(relation.subject_id, relation.subject_id),
                    "type": entities_by_id[canonical_ids.get(relation.subject_id, relation.subject_id)].type,
                    "name": entities_by_id[canonical_ids.get(relation.subject_id, relation.subject_id)].name,
                },
                "predicate": relation.predicate,
                "object": {
                    "id": canonical_ids.get(relation.object_id, relation.object_id),
                    "type": entities_by_id[canonical_ids.get(relation.object_id, relation.object_id)].type,
                    "name": entities_by_id[canonical_ids.get(relation.object_id, relation.object_id)].name,
                },
                "evidence": relation.evidence,
                "confidence": relation.confidence,
                "asserted_as": relation.asserted_as,
            }
            for relation in session.scalars(select(Relation).order_by(Relation.id)).all()
        ]

    export_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "documents": documents_json,
        "entities": entities_json,
        "relations": relations_json,
    }
    (target / "data.json").write_text(
        json.dumps(export_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    pages = {
        "index.html": ("articles", "Articles"),
        "doc.html": ("document", "Article"),
        "entities.html": ("entities", "Entities & relations"),
        "entity.html": ("entity", "Entity"),
        "graph.html": ("graph", "Entity graph"),
    }
    for filename, (page, title) in pages.items():
        graph_script = '<script src="cytoscape.min.js"></script>' if page == "graph" else ""
        if page == "articles":
            body = """
<section class="toolbar">
  <input type="search" name="q" placeholder="Search title, summary, source or entity">
  <select name="source"><option value="">All sources</option></select>
  <label>Min relevance <input name="min-relevance" type="number" min="0" max="10" value="0"></label>
  <label>Min strangeness <input name="min-strangeness" type="number" min="0" max="10" value="0"></label>
  <select name="sort" aria-label="Sort">
    <option value="published" selected>Published date</option><option value="latest">Latest activity</option>
    <option value="fetched">Fetched date</option><option value="relevance">Relevance</option>
    <option value="strangeness">Strangeness</option>
  </select>
  <span id="article-count" class="meta"></span>
</section><section id="article-list" class="grid"></section>"""
        elif page == "document":
            body = '<main id="document-detail"></main>'
        elif page == "entities":
            body = """
<section class="toolbar"><input type="search" name="q" placeholder="Search entities">
<span id="entity-count" class="meta"></span></section>
<div class="columns"><section><h2>Entities</h2><div id="entity-list"></div></section>
<section><h2>Relations</h2><div id="relation-list"></div></section></div>"""
        elif page == "entity":
            body = '<main id="entity-detail"></main>'
        else:
            body = '<p id="graph-selection" class="meta">Select an entity to open its details.</p><div id="graph"></div>'
        root_id = {
            "articles": "article-page",
            "document": "document-detail",
            "entities": "entities-page",
            "entity": "entity-detail",
            "graph": "graph-page",
        }[page]
        html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Guetteur</title><link rel="stylesheet" href="export-site.css">
{graph_script}<script defer src="export-site.js"></script></head><body>
<header><h1><a href="index.html">Guetteur</a></h1><nav>
<a href="index.html">Articles</a><a href="entities.html">Entities &amp; relations</a><a href="graph.html">Graph</a>
</nav></header><main id="{root_id}" data-page="{page}">{body}</main>
<footer class="meta"><p>Static snapshot generated {export_data["generated_at"]}. Article full text is not included.</p></footer>
</body></html>
"""
        (target / filename).write_text(html, encoding="utf-8")

    for filename in STATIC_FILES:
        source = STATIC_DIR / filename
        if source.is_file():
            (target / filename).write_bytes(source.read_bytes())
        elif filename == "cytoscape.min.js":
            raise FileNotFoundError(f"required graph asset is missing: {source}")

    (target / "README.txt").write_text(
        "Guetteur static website export\n\n"
        "Open index.html locally or publish this directory with GitHub Pages.\n"
        "The data.json file contains summaries, scores, entities and relations, but not full article text.\n"
        "This is a public snapshot: regenerate and publish it to update the site.\n",
        encoding="utf-8",
    )
    return target
