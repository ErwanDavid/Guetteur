import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from sqlalchemy import event

from guetteur import db
from guetteur.image_warehouse import connect as connect_images
from importers import gp_json


def test_all_sqlalchemy_sqlite_connections_use_timeout(monkeypatch, tmp_path):
    create_engine = db.create_engine
    timeouts = []

    def tracked_engine(*args, **kwargs):
        engine = create_engine(*args, **kwargs)

        @event.listens_for(engine, "connect")
        def record_timeout(connection, _):
            timeouts.append(connection.execute("PRAGMA busy_timeout").fetchone()[0])

        return engine

    monkeypatch.setattr(db, "create_engine", tracked_engine)
    url = f"sqlite:///{tmp_path / 'live.db'}"
    session_factory = db.make_session_factory(url)
    backup = db.export_to_sqlite(url, tmp_path / "backup.db")
    db.restore_from_sqlite(f"sqlite:///{tmp_path / 'restored.db'}", backup)
    db.archive_and_reset(url, tmp_path / "archives")
    session_factory.kw["bind"].dispose()

    assert len(timeouts) >= 7
    assert all(timeout == 60000 for timeout in timeouts)


def test_non_sqlite_engine_does_not_receive_sqlite_timeout(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "create_engine", lambda *args, **kwargs: calls.append(kwargs))
    db._create_engine("postgresql://localhost/example")
    assert calls == [{"future": True, "connect_args": {}}]


def test_waits_for_another_writer(tmp_path):
    path = tmp_path / "locked.db"
    engine = db._create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE example (value INTEGER)")
    started = threading.Event()
    try:
        with closing(sqlite3.connect(path)) as lock:
            lock.execute("BEGIN IMMEDIATE")

            def write():
                with engine.begin() as conn:
                    started.set()
                    conn.exec_driver_sql("INSERT INTO example VALUES (1)")

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(write)
                assert started.wait(5)
                time.sleep(0.2)
                assert not future.done()
                lock.commit()
                future.result(timeout=5)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT value FROM example").scalar_one() == 1
    finally:
        engine.dispose()


def test_direct_sqlite_connections_use_timeout(monkeypatch, tmp_path):
    timeouts = []
    original_connect = sqlite3.connect

    def tracked_connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        timeouts.append(connection.execute("PRAGMA busy_timeout").fetchone()[0])
        return connection

    monkeypatch.setattr(sqlite3, "connect", tracked_connect)
    with closing(connect_images({"database": tmp_path / "images.db", "image_directory": tmp_path / "images"})):
        pass

    path = tmp_path / "import.db"
    with closing(original_connect(path)) as connection:
        connection.execute(
            "CREATE TABLE document (id, source_id, url, title, author, kind, published_at, fetched_at, "
            "content_text, content_hash, tags, summary_status, summary_attempts, extract_status, extract_attempts)"
        )
    monkeypatch.setattr(gp_json, "DB_PATH", path)
    gp_json.insert_into_sql({"id": 1, "source_id": "test", "url": "test", "title": "test", "content_text": "test"})
    assert timeouts == [60000, 60000]
