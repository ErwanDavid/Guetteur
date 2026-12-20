from __future__ import annotations
import logging
import json
from pathlib import Path
import sqlite3
import typer
from sqlalchemy import func
from .config import load_config
from .collections import import_collections
from .db import Entity, Mention, Relation, archive_and_reset, export_to_sqlite, make_session_factory, restore_from_sqlite
from .entity_recalculate import recalculate_entities
from .ingest import run_source
from .library import import_library
from .llm.extract import extract_pending
from .llm.observation import extract_pending_observations
from .llm.corpus import corpus_summarise, translate_corpus_summaries
from .llm.summarise import summarise_pending
from .llm.translate import translate_pending
from .logging_config import configure_logging
from .tts import tts_pending
from .web.static_export import export_website

app = typer.Typer(help="Guetteur - UAP/UFO intelligence monitor")
images_app = typer.Typer(help="Manage the local image warehouse.")
app.add_typer(images_app, name="images")
STATE = {"llm_verbose": False}
Cfg = typer.Option(None, "--config", "-c", help="Path to config.yaml")
ImageCfg = typer.Option(Path("image_sources.json"), "--config", "-c", help="Image warehouse JSON config.")


@images_app.command("init")
def images_init(config: Path = ImageCfg, fake: bool = typer.Option(False, "--fake", help="Add a synthetic placeholder.")):
    """Create the image directory and SQLite database."""
    from contextlib import closing
    from .image_warehouse import connect, load_image_config, seed_fake
    try:
        cfg = load_image_config(config)
        with closing(connect(cfg)):
            pass
        typer.echo(f"database: {cfg['database']}\nimages: {cfg['image_directory']}")
        if fake:
            image_id, created = seed_fake(cfg)
            typer.echo(f"synthetic placeholder: image {image_id} ({'new' if created else 'existing'})")
    except (OSError, ValueError, sqlite3.Error) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)


@images_app.command("import")
def images_import(
    path: Path = typer.Argument(..., help="Local PNG, JPEG, GIF, or WebP file."),
    source: str = typer.Option(..., "--source", help="Source ID in the image config."),
    page_url: str = typer.Option(None, "--page-url", help="URL of the source page."),
    image_url: str = typer.Option(None, "--image-url", help="Original image URL."),
    metadata: Path = typer.Option(None, "--metadata", help="JSON file containing additional provenance."),
    fake: bool = typer.Option(False, "--fake", help="Mark this observation as synthetic."),
    config: Path = ImageCfg,
):
    """Copy a local image into the warehouse and record its provenance."""
    from .image_warehouse import import_image, load_image_config
    try:
        extra = json.loads(metadata.read_text(encoding="utf-8")) if metadata else {}
        image_id, created = import_image(load_image_config(config), path, source, page_url=page_url,
                                         image_url=image_url, metadata=extra, is_fake=fake)
    except (OSError, ValueError, sqlite3.Error) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)
    typer.echo(f"image {image_id}: {'stored' if created else 'duplicate'}; provenance recorded")


@images_app.command("list")
def images_list(config: Path = ImageCfg):
    """List stored images and the number of source observations."""
    from contextlib import closing
    from .image_warehouse import connect, load_image_config
    try:
        with closing(connect(load_image_config(config))) as db:
            rows = db.execute("""
                SELECT images.id, images.sha256, images.relative_path, images.media_type,
                       images.size_bytes, COUNT(image_observations.id) AS observations,
                       SUM(image_observations.is_fake) AS fake_observations
                FROM images LEFT JOIN image_observations ON image_observations.image_id = images.id
                GROUP BY images.id ORDER BY images.id
            """).fetchall()
            typer.echo(json.dumps([dict(row) for row in rows], indent=2))
    except (OSError, ValueError, sqlite3.Error) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)


@images_app.command("show")
def images_show(image_id: int = typer.Argument(...), config: Path = ImageCfg):
    """Show an image and all recorded provenance."""
    from contextlib import closing
    from .image_warehouse import connect, load_image_config
    try:
        with closing(connect(load_image_config(config))) as db:
            row = db.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                raise ValueError(f"image not found: {image_id}")
            result = dict(row)
            result["observations"] = []
            for observation in db.execute(
                "SELECT * FROM image_observations WHERE image_id = ? ORDER BY id", (image_id,)
            ):
                entry = dict(observation)
                entry["source_snapshot"] = json.loads(entry["source_snapshot"])
                entry["metadata"] = json.loads(entry["metadata"])
                result["observations"].append(entry)
            typer.echo(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)


@app.callback()
def main(
    ctx: typer.Context,
    debug: bool = typer.Option(False, "--debug", help="Enable verbose DEBUG-level logging."),
    llm_verbose: bool = typer.Option(
        False, "--llm-verbose", help="Log full LLM requests and responses to the llm_log file."
    ),
):
    ctx.ensure_object(dict)
    ctx.obj["debug"] = debug
    ctx.obj["llm_verbose"] = llm_verbose
    STATE["llm_verbose"] = llm_verbose


def _cfg(path):
    cfg = load_config(path)
    cfg.llm_verbose = cfg.llm_verbose or STATE["llm_verbose"]
    return cfg


def _setup(debug: bool = False):
    log_path = configure_logging(level=logging.DEBUG if debug else logging.INFO)
    logging.getLogger("guetteur").info("logging to %s", log_path)


@app.command()
def run(
    ctx: typer.Context,
    config: str = Cfg,
    no_web: bool = False,
    scan: bool = typer.Option(False, "--scan", help="Also scan sources and the document library for new documents."),
):
    """Run the daemon: summariser + extractor + web UI. Source scanning is off unless --scan is given."""
    _setup(ctx.obj["debug"])
    from .daemon import run_daemon
    run_daemon(_cfg(config), with_web=not no_web, scan=scan)


@app.command()
def fetch(ctx: typer.Context, source: str = typer.Argument(None), config: str = Cfg):
    """Fetch one source (or all) once."""
    _setup(ctx.obj["debug"])
    logging.getLogger("guetteur").info("manual fetch requested%s", f" for {source}" if source else "")
    cfg = _cfg(config)
    S = make_session_factory(cfg.storage.url)
    for src in cfg.sources:
        if not src.enabled:
            if source == src.id:
                typer.echo(f"{src.id}: skipped (disabled)")
            continue
        if source in (None, src.id):
            typer.echo(f"{src.id}: {run_source(cfg, S, src)} new")


@app.command("geocode-observations")
def geocode_observations_command(
    cities: Path = typer.Option(..., "--cities", exists=True, dir_okay=False, readable=True, help="Uncompressed GeoNames cities file."),
    countries: Path = typer.Option(..., "--countries", exists=True, dir_okay=False, readable=True, help="GeoNames countryInfo.txt."),
    limit: int = typer.Option(0, "--limit", min=0, help="Maximum locations to process (0 = all)."),
    retry: bool = typer.Option(False, "--retry", help="Retry unmatched and ambiguous locations."),
    config: str = Cfg,
):
    """Resolve observation cities offline and cache approximate coordinates."""
    from .geocoding import geocode_observations
    try:
        result = geocode_observations(make_session_factory(_cfg(config).storage.url), cities, countries, limit, retry)
    except (OSError, ValueError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)
    typer.echo(f"{result['matched']} matched, {result['ambiguous']} ambiguous, {result['not_found']} not found")


@app.command("import-docs")
def import_docs(
    ctx: typer.Context,
    paths: list[Path] = typer.Argument(None, help="YAML files or folders; default: the `library` list in config.yaml."),
    refresh: bool = typer.Option(False, "--refresh", help="Download again documents that are already stored."),
    config: str = Cfg,
):
    """Import curated documents (PDF or web page URLs) listed in dedicated YAML files."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    res = import_library(cfg, make_session_factory(cfg.storage.url), paths or None, refresh=refresh)
    typer.echo(f"{res['new']} new, {res['updated']} updated, {res['unchanged']} unchanged")
    for url, err in res["failed"]:
        typer.echo(f"FAILED {url}: {err}", err=True)
    if res["failed"]:
        raise typer.Exit(1)


@app.command("import-collections")
def import_collections_command(
    ctx: typer.Context,
    source: str = typer.Option(None, "--source", help="Import only the collection with this source ID."),
    refresh: bool = typer.Option(False, "--refresh", help="Download already stored documents again."),
    config: str = Cfg,
):
    """Import configured document collection pages and their source descriptions."""
    _setup(ctx.obj["debug"])
    from sqlalchemy.engine import make_url
    cfg = load_config(overlay=config)
    cfg.llm_verbose = cfg.llm_verbose or STATE["llm_verbose"]
    typer.echo(f"database: {make_url(cfg.storage.url).render_as_string(hide_password=True)}")
    try:
        result = import_collections(cfg, make_session_factory(cfg.storage.url), source, refresh)
    except ValueError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1)
    typer.echo(f"{result['new']} new, {result['updated']} updated, {result['unchanged']} unchanged")
    for url, error in result["failed"]:
        typer.echo(f"FAILED {url}: {error}", err=True)
    if result["failed"]:
        raise typer.Exit(1)


@app.command()
def summarise(ctx: typer.Context, limit: int = 20, config: str = Cfg):
    """Summarise pending documents with the LLM."""
    _setup(ctx.obj["debug"])
    logging.getLogger("guetteur").info("manual summarisation requested (limit %d)", limit)
    cfg = _cfg(config)
    typer.echo(f"{summarise_pending(cfg, make_session_factory(cfg.storage.url), limit)} summarised")


@app.command()
def translate(
    ctx: typer.Context,
    lang: str = typer.Option("fr", "--lang", help="Target language code."),
    limit: int = typer.Option(0, help="Maximum documents to translate (0 = all)."),
    force: bool = typer.Option(False, help="Re-translate documents that already have a translation"),
    config: str = Cfg,
):
    """Translate summaries (with the summary LLM config) and store them in the database."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    n = translate_pending(cfg, make_session_factory(cfg.storage.url), lang, limit or None, force=force)
    typer.echo(f"{n} translated")


@app.command()
def tts(
    ctx: typer.Context,
    lang: str = typer.Option(None, "--lang", help="Language code; default: tts.languages from config.yaml."),
    limit: int = typer.Option(0, help="Maximum audio files to generate (0 = all)."),
    force: bool = typer.Option(False, help="Regenerate audio that already exists"),
    config: str = Cfg,
):
    """Generate speech audio (Piper) for summaries and translations."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    try:
        n = tts_pending(cfg, make_session_factory(cfg.storage.url), lang, limit or None, force=force)
    except (RuntimeError, ValueError) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
    typer.echo(f"{n} audio files generated")


@app.command("corpus-summarise")
def corpus_summarise_command(
    ctx: typer.Context,
    source: str = typer.Argument(..., help="Source id."),
    limit: int = typer.Option(40, "--limit", min=1, help="Number of most recent articles to include."),
    config: str = Cfg,
):
    """Write a chronological overview of the latest articles of a source and store it."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    try:
        row = corpus_summarise(cfg, make_session_factory(cfg.storage.url), source, limit)
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Corpus summary {row.id} stored ({len(row.document_ids)} articles)")


@app.command("translate-corpus-summary")
def translate_corpus_summary_command(
    ctx: typer.Context,
    source: str = typer.Argument(None, help="Source id; default: all sources."),
    lang: str = typer.Option("fr", "--lang", help="Target language code."),
    force: bool = typer.Option(False, help="Re-translate corpus summaries that already have a translation"),
    config: str = Cfg,
):
    """Translate stored corpus summaries and store the translations."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    n = translate_corpus_summaries(cfg, make_session_factory(cfg.storage.url), source, lang, force=force)
    typer.echo(f"{n} translated")


@app.command("report_llm")
def report_llm(
    directory: Path = typer.Option(Path("logs"), "--dir", help="Directory containing the LLM log files."),
):
    """Total LLM tokens per day, model and task, from logs/*.json and logs/*.jsonl."""
    import json
    from collections import defaultdict
    totals = defaultdict(lambda: [0, 0, 0, 0])  # calls, prompt, completion, total tokens
    for path in sorted([*directory.glob("*.json"), *directory.glob("*.jsonl")]):
        for line in path.read_text().splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or "ts" not in rec or "latency_s" not in rec:
                continue
            usage = rec.get("usage") or {}
            t = totals[(str(rec["ts"])[:10], rec.get("model", "?"), rec.get("task", "?"))]
            prompt, completion = usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
            t[0] += 1
            t[1] += prompt
            t[2] += completion
            t[3] += usage.get("total_tokens") or prompt + completion
    if not totals:
        typer.echo(f"No LLM log records found in {directory}")
        return
    typer.echo(f"{'day':<10}  {'model':<40}  {'task':<14}  {'calls':>6}  {'prompt':>10}  {'completion':>10}  {'total':>10}")
    for (day, model, task), (n, p, c, tot) in sorted(totals.items()):
        typer.echo(f"{day:<10}  {model:<40}  {task:<14}  {n:>6}  {p:>10}  {c:>10}  {tot:>10}")


@app.command()
def savedb(
    ctx: typer.Context,
    config: str = Cfg,
    output: Path = typer.Option(None, "--output", "-o", help="Destination .sqlite3 file (must not exist)."),
    directory: Path = typer.Option(Path("exports"), "--dir", help="Directory for the timestamped file when --output is not given."),
):
    """Export the whole database to a SQLite file. The database itself is left untouched."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    path = export_to_sqlite(cfg.storage.url, output, directory)
    logging.getLogger("guetteur").info("database exported to %s", path)
    typer.echo(f"Exported database to {path}")


@app.command("export-website")
def export_website_command(
    ctx: typer.Context,
    directory: Path = typer.Argument(..., help="Output directory for the static website."),
    config: str = Cfg,
):
    """Export a text-free static website that can be published with GitHub Pages."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    output = export_website(make_session_factory(cfg.storage.url), directory)
    logging.getLogger("guetteur").info("static website exported to %s", output)
    typer.echo(f"Exported static website to {output}")


@app.command()
def restoredb(
    ctx: typer.Context,
    file: Path = typer.Argument(..., help="SQLite file written by `savedb` (or `archive-reset`)."),
    config: str = Cfg,
    replace: bool = typer.Option(False, "--replace", help="Overwrite a non-empty database."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt for --replace."),
):
    """Restore the configured database from a SQLite export. Refuses to touch a non-empty database without --replace."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    if replace and not yes:
        typer.confirm("This deletes ALL current data in the configured database and replaces it. Continue?", abort=True)
    try:
        counts = restore_from_sqlite(cfg.storage.url, file, replace=replace)
    except (ValueError, FileNotFoundError) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
    logging.getLogger("guetteur").warning("database restored from %s: %s", file, counts)
    typer.echo("Restored " + ", ".join(f"{n} {name}" for name, n in counts.items()))


@app.command("archive-reset")
def archive_reset(
    ctx: typer.Context,
    config: str = Cfg,
    archive_dir: Path = typer.Option(
        Path("archives"), "--archive-dir", help="Directory for the timestamped SQLite archive."
    ),
):
    """Archive all Guetteur data, then clear it from the configured database."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    typer.confirm(
        f"Archive the configured database to {archive_dir} and delete all its Guetteur data?",
        abort=True,
    )
    logging.getLogger("guetteur").warning("archiving and clearing configured database")
    path = archive_and_reset(cfg.storage.url, archive_dir)
    logging.getLogger("guetteur").info("database archived to %s and cleared", path)
    typer.echo(f"Archived database to {path}; configured database is now empty.")


@app.command()
def status(config: str = Cfg):
    """Check the web service and database, and show running `guetteur run` processes."""
    import os
    import subprocess
    import httpx
    from sqlalchemy.engine import make_url
    cfg = _cfg(config)
    out = subprocess.run(["ps", "-eo", "pid=,rss=,args="], capture_output=True, text=True).stdout
    procs = []
    for line in out.splitlines():
        pid, rss, args = line.split(None, 2)
        words = args.split()
        is_guetteur = any(Path(w).name == "guetteur" for w in words[:3]) or "guetteur.cli" in args
        if is_guetteur and "run" in words and int(pid) != os.getpid():
            procs.append((pid, int(rss) / 1024, args))
    if procs:
        for pid, mb, args in procs:
            typer.echo(f"process : PID {pid}, {mb:.1f} MB  ({args})")
    else:
        typer.echo("process : no running `guetteur run` found")
    typer.echo(f"database: {make_url(cfg.storage.url).render_as_string(hide_password=True)}")
    host = cfg.web.host
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    url = httpx.URL(scheme="http", host=host, port=cfg.web.port).copy_with(path="/status")
    try:
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        data = response.json()
        counts = data["counts"]
        typer.echo(f"web: {url} ({data['status']})")
        typer.echo("database: ok  " + ", ".join(f"{count} {name}" for name, count in counts.items()))
        typer.echo("summary: " + ", ".join(f"{name}={count}" for name, count in data["summary"].items()))
        typer.echo("extraction: " + ", ".join(f"{name}={count}" for name, count in data["extraction"].items()))
        if "observation_extraction" in data:
            typer.echo("observations: " + ", ".join(
                f"{name}={count}" for name, count in data["observation_extraction"].items()))
        versions = data["model_versions"]
        for task in ("summary", "extraction", "translation", "corpus_summary", "corpus_translation"):
            distribution = ", ".join(
                f"{item['model']} / {item['version']}={item['count']}" for item in versions.get(task, [])
            ) or "none"
            typer.echo(f"{task} models: {distribution}")
    except Exception as e:
        typer.echo(f"web/database: status check failed ({e.__class__.__name__}: {e})", err=True)
        raise typer.Exit(1)


@app.command()
def web(ctx: typer.Context, config: str = Cfg):
    """Run only the web UI."""
    _setup(ctx.obj["debug"])
    import uvicorn
    from .web.app import create_app
    cfg = _cfg(config)
    logging.getLogger("guetteur").info("starting web interface on %s:%s", cfg.web.host, cfg.web.port)
    uvicorn.run(create_app(cfg, make_session_factory(cfg.storage.url)), host=cfg.web.host,
                port=cfg.web.port, log_config=None)


@app.command()
def extract(
    ctx: typer.Context,
    limit: int = 10,
    force: bool = typer.Option(False, help="Re-extract already processed documents"),
    config: str = Cfg,
):
    """Extract entities and relations with the LLM."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    typer.echo(f"{extract_pending(cfg, make_session_factory(cfg.storage.url), limit, force=force)} extracted")


@app.command("extract_observation")
def extract_observation(
    ctx: typer.Context,
    limit: int = typer.Option(None, "--limit", min=1, help="Maximum number of documents."),
    force: bool = typer.Option(False, "--force", help="Re-extract documents, including after three failures."),
    config: str = Cfg,
):
    """Extract reported observations into structured JSON."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    done, failed = extract_pending_observations(cfg, make_session_factory(cfg.storage.url), limit, force=force)
    typer.echo(f"{done} documents extracted, {failed} failed")
    if failed:
        raise typer.Exit(1)


@app.command("recalculate-entity")
def recalculate_entity(
    ctx: typer.Context,
    config: str = Cfg,
    yes: bool = typer.Option(False, "--yes", "-y", help="Rebuild without prompting."),
):
    """Rebuild entities from document mentions, removing aliases created by fusion."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    if not yes:
        typer.confirm(
            "Rebuild the entity table from mentions and remap relation references?",
            abort=True,
        )
    with make_session_factory(cfg.storage.url)() as s:
        old_count, new_count = recalculate_entities(s)
        s.commit()
    typer.echo(f"Recalculated entity table: {old_count} -> {new_count} entities; aliases removed.")


@app.command("add_is_a")
def add_is_a(
    ctx: typer.Context,
    config: str = Cfg,
):
    """Add IS_A relations where one entity name contains another entity name."""
    _setup(ctx.obj["debug"])
    cfg = _cfg(config)
    with make_session_factory(cfg.storage.url)() as s:
        entities = sorted(s.query(Entity).all(), key=lambda entity: (len(entity.name), entity.name.casefold(), entity.id))
        existing_pairs = {
            (subject_id, object_id)
            for subject_id, object_id in s.query(Relation.subject_id, Relation.object_id)
            .filter(Relation.predicate == "IS_A")
        }
        document_ids = {
            entity_id: document_id
            for entity_id, document_id in s.query(Mention.entity_id, func.min(Mention.document_id))
            .group_by(Mention.entity_id)
        }
        created = 0
        for object_entity in entities:
            object_name = object_entity.name.casefold()
            if not object_name:
                continue
            for subject_entity in entities:
                if len(subject_entity.name) <= len(object_entity.name):
                    continue
                if object_name not in subject_entity.name.casefold():
                    continue
                pair = (subject_entity.id, object_entity.id)
                document_id = document_ids.get(subject_entity.id)
                if pair in existing_pairs or document_id is None:
                    continue
                s.add(Relation(
                    document_id=document_id,
                    subject_id=subject_entity.id,
                    predicate="IS_A",
                    object_id=object_entity.id,
                    evidence=f"Derived from entity name containment: {subject_entity.name} contains {object_entity.name}.",
                    confidence=1.0,
                    asserted_as="fact",
                ))
                existing_pairs.add(pair)
                created += 1
        s.commit()
    typer.echo(f"Added {created} IS_A relations.")


@app.command("rag-chunk")
@app.command("rag-build")
def rag_build(
    config: Path = Cfg,
):
    """Build RAG index from article summaries (FR + EN)."""
    from .db import Document, Summary
    from .rag import initialize_rag
    
    cfg = load_config(config)
    DocSession = make_session_factory(cfg.storage.url)
    RAGSession = make_session_factory(cfg.storage.rag_url or cfg.storage.url)
    
    rag_config = cfg.storage.rag.model_dump()
    
    with DocSession() as doc_s, RAGSession() as rag_s:
        rag = initialize_rag(doc_s, rag_s, None, rag_config)
        
        # Count documents with summaries
        doc_count = doc_s.query(Document).join(Summary).count()
        typer.echo(f"Building RAG index from {doc_count} article summaries...")
        typer.echo(f"Configuration: embedding_model={rag.embedding_model}, batch_size={rag.batch_size}")
        typer.echo(f"Languages: FR + EN (multilingual)")
        
        # Build index from summaries
        created = rag.build_summaries_index()
        typer.echo(f"✓ RAG index complete: {created} embeddings from {doc_count} articles")


def rag_chunk(
    config: Path = Cfg,
    document_id: int | None = typer.Option(None, "--id", "-i", help="Unused (summaries don't need chunking)"),
):
    """DEPRECATED: Chunking is no longer needed. RAG v2 uses article summaries directly."""
    typer.echo("⚠️  RAG v2 uses article summaries instead of chunking.")
    typer.echo("Run 'guetteur rag-build' instead to build the index.")


@app.command("rag-embed")
def rag_embed(
    config: Path = Cfg,
    document_id: int | None = typer.Option(None, "--id", "-i", help="Unused (embedded in rag-build)"),
):
    """DEPRECATED: Embedding is now done in rag-build. RAG v2 embeds all summaries at once."""
    typer.echo("⚠️  RAG v2 embeds summaries as part of rag-build.")
    typer.echo("Run 'guetteur rag-build' instead to build the complete index.")


@app.command("rag-search")
def rag_search(
    query: str = typer.Argument(..., help="Search query"),
    config: Path = Cfg,
    language: str = typer.Option(None, "--lang", "-l", help="Filter by language (fr/en, default: both)"),
):
    """Search article summaries using RAG (FR + EN)."""
    from .rag import initialize_rag
    
    cfg = load_config(config)
    DocSession = make_session_factory(cfg.storage.url)
    RAGSession = make_session_factory(cfg.storage.rag_url or cfg.storage.url)
    
    rag_config = cfg.storage.rag.model_dump()
    
    with DocSession() as doc_s, RAGSession() as rag_s:
        rag = initialize_rag(doc_s, rag_s, None, rag_config)
        results = rag.search(query, language=language)
        
        if not results:
            typer.echo("No results found")
            return
        
        lang_filter = f" ({language.upper()})" if language else " (FR + EN)"
        typer.echo(f"Found {len(results)} results{lang_filter} for: {query}\n")
        for i, result in enumerate(results, 1):
            typer.echo(f"{i}. [{result['similarity']:.3f}] 🌐 {result['language'].upper()}")
            typer.echo(f"   {result['title']}")
            typer.echo(f"   URL: {result['url']}")
            typer.echo(f"   Summary: {result['summary'][:150]}...")
            typer.echo()
