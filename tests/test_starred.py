from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from guetteur.config import Config
from guetteur.db import Document, export_to_sqlite, make_session_factory, restore_from_sqlite
from guetteur.web.app import create_app


def test_star_is_shared_persistent_and_filterable(tmp_path):
    url = f"sqlite:///{tmp_path}/articles.db"
    session = make_session_factory(url)
    with session() as db:
        db.add_all([
            Document(source_id="source", url="first", title="First article", content_hash="first"),
            Document(source_id="source", url="second", title="Second article", content_hash="second"),
        ])
        db.commit()

    client = TestClient(create_app(Config(), session))
    assert 'aria-label="Star article"' in client.get("/doc/1").text
    result = client.post("/doc/1/star", params={"next": "/?q=First&starred=true"}, follow_redirects=False)
    assert result.status_code == 303
    assert result.headers["location"] == "/?q=First&starred=true"
    assert 'aria-pressed="true"' in client.get("/doc/1").text
    assert "&#9733;" in client.get("/doc/1").text

    result = client.post("/doc/1/star", headers={"X-Requested-With": "XMLHttpRequest"})
    assert result.status_code == 200
    assert result.json() == {"starred": False}
    assert 'aria-pressed="false"' in client.get("/doc/1").text
    result = client.post("/doc/1/star", headers={"X-Requested-With": "XMLHttpRequest"})
    assert result.json() == {"starred": True}

    other_session = make_session_factory(url)
    other_client = TestClient(create_app(Config(), other_session))
    with other_session() as db:
        assert db.get(Document, 1).starred is True
        assert db.get(Document, 2).starred is False
    page = other_client.get("/", params={"starred": "true"}).text
    assert "First article" in page and "Second article" not in page
    assert 'aria-label="Unstar article"' in page

    result = other_client.post("/doc/1/star", params={"next": "//example.com"}, follow_redirects=False)
    assert result.status_code == 303 and result.headers["location"] == "/doc/1"
    with session() as db:
        assert db.get(Document, 1).starred is False
    assert client.post("/doc/999/star", follow_redirects=False).status_code == 404


def test_migrate_existing_documents_default_to_unstarred(tmp_path):
    url = f"sqlite:///{tmp_path}/old.db"
    session = make_session_factory(url)
    with session() as db:
        db.add(Document(source_id="source", url="first", title="Article", content_hash="first"))
        db.commit()
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE document DROP COLUMN starred"))
    engine.dispose()

    migrated = make_session_factory(url)
    with migrated() as db:
        assert db.get(Document, 1).starred is False
    migrated_again = make_session_factory(url)
    with migrated_again() as db:
        assert db.get(Document, 1).starred is False


def test_stars_survive_export_and_older_exports_restore(tmp_path):
    url = f"sqlite:///{tmp_path}/source.db"
    session = make_session_factory(url)
    with session() as db:
        db.add(Document(source_id="source", url="first", title="Article", content_hash="first", starred=True))
        db.commit()
    exported = export_to_sqlite(url, tmp_path / "export.db")
    restored_url = f"sqlite:///{tmp_path}/restored.db"
    restore_from_sqlite(restored_url, exported)
    with make_session_factory(restored_url)() as db:
        assert db.get(Document, 1).starred is True

    engine = create_engine(f"sqlite:///{exported}")
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE document DROP COLUMN starred"))
    engine.dispose()
    restore_from_sqlite(restored_url, exported, replace=True)
    with make_session_factory(restored_url)() as db:
        assert db.get(Document, 1).starred is False