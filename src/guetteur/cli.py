from __future__ import annotations
import logging
from pathlib import Path
import typer
from .config import load_config
from .db import archive_and_reset, export_to_sqlite, make_session_factory, restore_from_sqlite
from .ingest import run_source
from .library import import_library
from .llm.extract import extract_pending
from .llm.summarise import summarise_pending
from .llm.translate import translate_pending
from .logging_config import configure_logging
from .web.static_export import export_website

app = typer.Typer(help="Guetteur - UAP/UFO intelligence monitor")
STATE = {"llm_verbose": False}
Cfg = typer.Option(None, "--config", "-c", help="Path to config.yaml")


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
        versions = data["model_versions"]
        for task in ("summary", "extraction"):
            distribution = ", ".join(
                f"{item['model']} / {item['version']}={item['count']}" for item in versions[task]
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
