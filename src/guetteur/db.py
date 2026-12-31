from __future__ import annotations
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import tempfile
from time import perf_counter
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, delete, event, false, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from sqlalchemy.engine import URL, make_url

log = logging.getLogger("guetteur.db")
SLOW_QUERY_SECONDS = 1.0
SQLITE_TIMEOUT_SECONDS = 60


def _log_slow_query_before(conn, cursor, statement, parameters, context, executemany):
    context._guetteur_query_started = perf_counter()


def _log_slow_query_after(conn, cursor, statement, parameters, context, executemany):
    elapsed = perf_counter() - context._guetteur_query_started
    if elapsed >= SLOW_QUERY_SECONDS:
        log.info("slow SQL query (%.3fs): %.2000s", elapsed, statement)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SourceState(Base):
    __tablename__ = "source_state"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(20))
    last_error: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(String(300))
    last_modified: Mapped[str | None] = mapped_column(String(100))
    items_total: Mapped[int] = mapped_column(Integer, default=0)


class StatusCheck(Base):
    __tablename__ = "status_check"
    id: Mapped[int] = mapped_column(primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    client_ip: Mapped[str | None] = mapped_column(String(45))


class Document(Base):
    __tablename__ = "document"
    __table_args__ = (UniqueConstraint("url", "content_hash"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[str] = mapped_column(String(100), index=True)
    url: Mapped[str] = mapped_column(String(1000), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str | None] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20), default="article")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    content_text: Mapped[str] = mapped_column(Text, default="")
    content_origin: Mapped[str] = mapped_column(String(30), default="document", server_default="document")
    content_hash: Mapped[str] = mapped_column(String(64))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    starred: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    summary_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    summary_attempts: Mapped[int] = mapped_column(Integer, default=0)
    extract_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    extract_attempts: Mapped[int] = mapped_column(Integer, default=0)
    extract_prompt_version: Mapped[str | None] = mapped_column(String(20))
    extract_model: Mapped[str | None] = mapped_column(String(100))
    summary: Mapped["Summary | None"] = relationship(
        back_populates="document", uselist=False, cascade="all, delete-orphan"
    )


Document.translations = relationship("Translation", cascade="all, delete-orphan", lazy="select")
Document.mentions = relationship("Mention", cascade="all, delete-orphan", lazy="select")
Document.relations = relationship("Relation", cascade="all, delete-orphan", lazy="select")
Document.descriptions = relationship("DocumentDescription", cascade="all, delete-orphan", lazy="select")
Document.observation_extraction = relationship("ObservationExtraction", cascade="all, delete-orphan",
                                             uselist=False, lazy="select")


class ObservationExtraction(Base):
    __tablename__ = "observation_extraction"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    data: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    observations: Mapped[list["ObservationRecord"]] = relationship(cascade="all, delete-orphan")


class ObservationRecord(Base):
    __tablename__ = "observation"
    id: Mapped[int] = mapped_column(primary_key=True)
    extraction_id: Mapped[int] = mapped_column(ForeignKey("observation_extraction.id"), index=True)
    observation: Mapped[str] = mapped_column(Text)
    country: Mapped[str | None] = mapped_column(Text, index=True)
    city: Mapped[str | None] = mapped_column(Text, index=True)
    location_details: Mapped[str | None] = mapped_column(Text)
    date: Mapped[str | None] = mapped_column(Text)
    time: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[str | None] = mapped_column(Text)
    witnesses: Mapped[list] = mapped_column(JSON, default=list)
    characteristics: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[str] = mapped_column(Text)

    @classmethod
    def from_data(cls, data: dict) -> "ObservationRecord":
        location = data.get("location") or {}
        return cls(observation=data["observation"], country=location.get("country"),
                   city=location.get("city"), location_details=location.get("details"),
                   date=data.get("date"), time=data.get("time"), duration=data.get("duration"),
                   witnesses=data.get("witnesses", []), characteristics=data.get("characteristics", []),
                   evidence=data["evidence"])


class GeocodeCache(Base):
    __tablename__ = "geocode_cache"
    __table_args__ = (UniqueConstraint("city_key", "country_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    city_key: Mapped[str] = mapped_column(Text)
    country_key: Mapped[str] = mapped_column(Text)
    city: Mapped[str] = mapped_column(Text)
    country: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    display_name: Mapped[str | None] = mapped_column(Text)
    precision: Mapped[str | None] = mapped_column(String(50))
    source: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DocumentDescription(Base):
    __tablename__ = "document_description"
    __table_args__ = (UniqueConstraint("document_id", "source_url"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    source_url: Mapped[str] = mapped_column(String(1000))
    text: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Summary(Base):
    __tablename__ = "summary"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), unique=True)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict] = mapped_column(JSON)  # summary, key_points, relevance, topics, claims...
    relevance: Mapped[int] = mapped_column(Integer, default=0, index=True)
    strangeness: Mapped[int | None] = mapped_column(Integer, index=True)  # 0-10; NULL = not scored (older prompts)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    document: Mapped[Document] = relationship(back_populates="summary")


class Translation(Base):
    __tablename__ = "translation"
    __table_args__ = (UniqueConstraint("document_id", "lang"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    lang: Mapped[str] = mapped_column(String(8), index=True)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict] = mapped_column(JSON)  # title, summary, key_points, claims, strangeness_reasons, credibility_notes
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CorpusSummary(Base):
    __tablename__ = "corpus_summary"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[str] = mapped_column(String(100), index=True)
    limit: Mapped[int] = mapped_column(Integer)
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CorpusTranslation(Base):
    __tablename__ = "corpus_translation"
    __table_args__ = (UniqueConstraint("corpus_summary_id", "lang"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    corpus_summary_id: Mapped[int] = mapped_column(ForeignKey("corpus_summary.id"), index=True)
    lang: Mapped[str] = mapped_column(String(8), index=True)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Entity(Base):
    __tablename__ = "entity"
    __table_args__ = (UniqueConstraint("type", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(20), index=True)
    key: Mapped[str] = mapped_column(String(300))  # normalised canonical name
    name: Mapped[str] = mapped_column(String(300))
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)
    entity_summary: Mapped["EntitySummary | None"] = relationship(
        cascade="all, delete-orphan", uselist=False
    )


class EntitySummary(Base):
    __tablename__ = "entity_summary"
    entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(100))
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EntitySynonym(Base):
    __tablename__ = "entity_synonym"
    entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), index=True)


class Mention(Base):
    __tablename__ = "mention"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), index=True)
    local_id: Mapped[str] = mapped_column(String(20))
    surface: Mapped[str] = mapped_column(String(300))
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)  # per-document detail, e.g. observation attributes
    entity: Mapped[Entity] = relationship()


class Relation(Base):
    __tablename__ = "relation"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), index=True)
    predicate: Mapped[str] = mapped_column(String(30), index=True)
    object_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), index=True)
    evidence: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(default=0.5)
    asserted_as: Mapped[str] = mapped_column(String(10), default="claim")
    subject: Mapped[Entity] = relationship(foreign_keys=[subject_id])
    object: Mapped[Entity] = relationship(foreign_keys=[object_id])


class DocumentChunk(Base):
    __tablename__ = "document_chunk"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)  # order within document
    text: Mapped[str] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer)  # character offset in original content
    char_end: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Embedding(Base):
    __tablename__ = "embedding"
    id: Mapped[int] = mapped_column(primary_key=True)
    chunk_id: Mapped[int] = mapped_column(ForeignKey("document_chunk.id"), unique=True, index=True)
    model: Mapped[str] = mapped_column(String(100))  # e.g., "text-embedding-3-small"
    vector: Mapped[str] = mapped_column(Text)  # JSON-encoded vector for SQLite compatibility
    vector_dimension: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SummaryEmbedding(Base):
    """RAG embeddings built from article summaries (not chunks).
    
    One embedding per summary per language:
    - Original language summary (from Summary table)
    - French translation (from Translation table with lang='fr')
    - English translation (from Translation table with lang='en')
    """
    __tablename__ = "summary_embedding"
    __table_args__ = (UniqueConstraint("document_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    language: Mapped[str] = mapped_column(String(8), index=True)  # e.g., "en", "fr"
    summary_text: Mapped[str] = mapped_column(Text)  # The actual summary being embedded
    model: Mapped[str] = mapped_column(String(100))  # e.g., "multilingual-e5-large"
    vector: Mapped[str] = mapped_column(Text)  # JSON-encoded vector for SQLite compatibility
    vector_dimension: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def _migrate(engine) -> None:
    """Minimal in-place migration: replace document.status with per-stage statuses."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    if "document" not in insp.get_table_names():
        return
    if "summary" in insp.get_table_names() and "strangeness" not in {c["name"] for c in insp.get_columns("summary")}:
        with engine.begin() as c:
            c.execute(text("ALTER TABLE summary ADD COLUMN strangeness INTEGER"))
            c.execute(text("CREATE INDEX IF NOT EXISTS ix_summary_strangeness ON summary (strangeness)"))
    cols = {c["name"] for c in insp.get_columns("document")}
    if "content_origin" not in cols:
        with engine.begin() as c:
            c.execute(text("ALTER TABLE document ADD COLUMN content_origin VARCHAR(30) NOT NULL DEFAULT 'document'"))
    if "starred" not in cols:
        with engine.begin() as c:
            c.execute(text("ALTER TABLE document ADD COLUMN starred BOOLEAN NOT NULL DEFAULT FALSE"))
    if "summary_status" in cols:
        return
    stmts = [
        "ALTER TABLE document ADD COLUMN summary_status VARCHAR(10) DEFAULT 'pending'",
        "ALTER TABLE document ADD COLUMN summary_attempts INTEGER DEFAULT 0",
        "ALTER TABLE document ADD COLUMN extract_status VARCHAR(10) DEFAULT 'pending'",
        "ALTER TABLE document ADD COLUMN extract_attempts INTEGER DEFAULT 0",
        "ALTER TABLE document ADD COLUMN extract_prompt_version VARCHAR(20)",
        "ALTER TABLE document ADD COLUMN extract_model VARCHAR(100)",
        "UPDATE document SET summary_status = CASE status WHEN 'summarised' THEN 'done' "
        "WHEN 'failed' THEN 'failed' ELSE 'pending' END",
        "DROP INDEX IF EXISTS ix_document_status",
        "ALTER TABLE document DROP COLUMN status",
    ]
    with engine.begin() as c:
        for s in stmts:
            c.execute(text(s))


def _create_engine(url: str | URL):
    is_sqlite = make_url(url).get_backend_name() == "sqlite"
    return create_engine(url, future=True, connect_args={"timeout": SQLITE_TIMEOUT_SECONDS} if is_sqlite else {})


def make_session_factory(url: str):
    engine = _create_engine(url)
    is_sqlite = engine.url.get_backend_name() == "sqlite"
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

    event.listen(engine, "before_cursor_execute", _log_slow_query_before)
    event.listen(engine, "after_cursor_execute", _log_slow_query_after)
    _migrate(engine)
    had_observation_table = inspect(engine).has_table("observation")
    Base.metadata.create_all(engine)
    if not had_observation_table:
        with engine.begin() as conn:
            _backfill_observations(conn)
    return sessionmaker(engine, expire_on_commit=False)


def _backfill_observations(conn) -> None:
    from sqlalchemy import select
    with Session(bind=conn) as session:
        for extraction in session.scalars(select(ObservationExtraction)).yield_per(500):
            extraction.observations = [ObservationRecord.from_data(item) for item in extraction.data or []]
        session.flush()


def export_to_sqlite(url: str, output: str | Path | None = None, directory: str | Path = "exports") -> Path:
    """Copy every table into a standalone SQLite file. The source database is only read, never modified."""
    if output:
        dest = Path(output)
    else:
        dest = Path(directory) / f"guetteur-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite3"
    source_engine = _create_engine(url)
    if source_engine.url.get_backend_name() == "sqlite" and source_engine.url.database \
            and Path(source_engine.url.database).resolve() == dest.resolve():
        source_engine.dispose()
        raise ValueError("The export file must differ from the database being exported")
    if dest.exists():
        source_engine.dispose()
        raise FileExistsError(f"Refusing to overwrite existing file: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(prefix=f".{dest.stem}-", suffix=".tmp", dir=dest.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    dest_engine = _create_engine(URL.create("sqlite", database=str(temp_path)))
    try:
        Base.metadata.create_all(dest_engine)
        conn_opts = {"isolation_level": "REPEATABLE READ"} if source_engine.url.get_backend_name() == "postgresql" else {}
        with source_engine.connect().execution_options(**conn_opts) as src, dest_engine.begin() as out:
            present = set(inspect(src).get_table_names())
            for table in Base.metadata.sorted_tables:
                if table.name in {"document_description", "entity_synonym", "entity_summary", "observation_extraction", "observation", "geocode_cache"} and table.name not in present:
                    continue
                if table.name == "document":
                    columns = {column["name"] for column in inspect(src).get_columns(table.name)}
                    result = src.execute(table.select().with_only_columns(
                        *(column for column in table.c if column.name in columns))).mappings()
                else:
                    result = src.execute(table.select()).mappings()
                while batch := result.fetchmany(500):
                    out.execute(table.insert(), [dict(row) for row in batch])
            if "observation" not in present:
                _backfill_observations(out)
        dest_engine.dispose()
        temp_path.replace(dest)
    finally:
        dest_engine.dispose()
        source_engine.dispose()
        if temp_path.exists():
            temp_path.unlink()
    return dest


def restore_from_sqlite(url: str, source: str | Path, replace: bool = False) -> dict[str, int]:
    """Load a SQLite file (as written by export_to_sqlite) into the configured database.

    Runs in one transaction: on any error nothing changes. Without `replace` the target must be empty.
    Returns the number of rows restored per table.
    """
    from sqlalchemy import func, inspect, select, text
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"SQLite file not found: {source}")
    src_engine = _create_engine(f"sqlite+pysqlite:///file:{source.resolve()}?mode=ro&uri=true")
    dst_engine = _create_engine(url)
    if dst_engine.url.get_backend_name() == "sqlite" and dst_engine.url.database \
            and Path(dst_engine.url.database).resolve() == source.resolve():
        raise ValueError("The file to restore must differ from the configured database")
    try:
        present = set(inspect(src_engine).get_table_names())
        if "document" not in present:
            raise ValueError(f"{source} does not look like a Guetteur export (no 'document' table)")
        _migrate(dst_engine)
        Base.metadata.create_all(dst_engine)
        tables = Base.metadata.sorted_tables
        counts: dict[str, int] = {}
        with src_engine.connect() as src, dst_engine.begin() as dst:
            existing = sum(dst.execute(select(func.count()).select_from(tb)).scalar_one() for tb in tables)
            if existing and not replace:
                raise ValueError("The target database is not empty; use --replace to overwrite it")
            for tb in reversed(tables):
                dst.execute(delete(tb))
            for tb in tables:
                counts[tb.name] = 0
                if tb.name not in present:
                    continue
                # Older exports may lack newer columns: restore what exists, the rest takes defaults.
                cols = [tb.c[c["name"]] for c in inspect(src_engine).get_columns(tb.name) if c["name"] in tb.c]
                if tb.name == "document" and "summary_status" not in {c.name for c in cols}:
                    raise ValueError("Export predates the summary_status column; open it with an older version")
                result = src.execute(select(*cols)).mappings()
                while batch := result.fetchmany(500):
                    rows = [{k: (v.replace(tzinfo=timezone.utc) if isinstance(v, datetime) and v.tzinfo is None else v)
                             for k, v in row.items()} for row in batch]
                    dst.execute(tb.insert(), rows)
                    counts[tb.name] += len(rows)
            if "observation" not in present:
                _backfill_observations(dst)
                counts["observation"] = dst.execute(select(func.count()).select_from(ObservationRecord)).scalar_one()
            if dst_engine.url.get_backend_name() == "postgresql":
                for tb in tables:
                    if "id" in tb.c and tb.c.id.primary_key and tb.c.id.type.python_type is int:
                        dst.execute(text(
                            f"SELECT setval(pg_get_serial_sequence('\"{tb.name}\"', 'id'), "
                            f"COALESCE((SELECT MAX(id) FROM \"{tb.name}\"), 1), "
                            f"(SELECT MAX(id) IS NOT NULL FROM \"{tb.name}\"))"))
        return counts
    finally:
        src_engine.dispose()
        dst_engine.dispose()


def archive_and_reset(url: str, archive_dir: str | Path = "archives") -> Path:
    archive_dir = Path(archive_dir)
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    archive_path = archive_dir / f"guetteur-{stamp}.sqlite3"
    if archive_path.exists():
        raise FileExistsError(f"Archive already exists: {archive_path}")

    fd, temp_name = tempfile.mkstemp(prefix=f".{archive_path.stem}-", suffix=".tmp", dir=archive_dir)
    os.close(fd)
    temp_path = Path(temp_name)
    source_engine = _create_engine(url)
    archive_engine = _create_engine(URL.create("sqlite", database=str(temp_path)))
    try:
        Base.metadata.create_all(archive_engine)
        tables = Base.metadata.sorted_tables
        with source_engine.begin() as source_conn:
            present = set(inspect(source_conn).get_table_names())
            with archive_engine.begin() as archive_conn:
                for table in tables:
                    if table.name in {"document_description", "entity_synonym", "entity_summary", "observation_extraction", "observation"} and table.name not in present:
                        continue
                    if table.name == "document":
                        columns = {column["name"] for column in inspect(source_conn).get_columns(table.name)}
                        result = source_conn.execute(table.select().with_only_columns(
                            *(column for column in table.c if column.name in columns))).mappings()
                    else:
                        result = source_conn.execute(table.select()).mappings()
                    while batch := result.fetchmany(500):
                        archive_conn.execute(table.insert(), [dict(row) for row in batch])
                if "observation" not in present:
                    _backfill_observations(archive_conn)

            archive_engine.dispose()
            temp_path.replace(archive_path)
            for table in reversed(tables):
                if table.name in {"document_description", "entity_synonym", "entity_summary", "observation_extraction", "observation"} and table.name not in present:
                    continue
                source_conn.execute(delete(table))
    finally:
        archive_engine.dispose()
        source_engine.dispose()
        if temp_path.exists():
            temp_path.unlink()
    return archive_path
