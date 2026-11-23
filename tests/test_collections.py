import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from guetteur.cli import app
from guetteur.collections import import_collections, parse_majestic_page
from guetteur.config import Config, DocumentCollection, load_config
from guetteur.db import (Document, DocumentDescription, SourceState, Summary, archive_and_reset,
                         export_to_sqlite, make_session_factory, restore_from_sqlite)
from guetteur.web.app import create_app


PAGE = "https://example.org/collection/"
HTML = """
<div class="divTableRow">
  <div class="divTableCell left"><a href="/pdf/report.pdf"><img alt="thumbnail"></a></div>
  <div class="divTableCell">
    <p><a href="/pdf/report.pdf">A report</a>, 1947</p>
    <p>Source description with <a href="/pdf/other.pdf">another reference</a>.</p>
    <ul><li>First point</li><li>Second point</li></ul>
  </div>
</div>
"""


def test_majestic_collection_import_and_reimport(tmp_path, monkeypatch):
    import guetteur.library as library

    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/collections.db"}, document_collections=[
        {"type": "majestic_documents", "pages": [PAGE], "source": "MJ12_prior-to-1948",
         "kind": "report", "tags": ["majestic"]},
    ])
    Session = make_session_factory(cfg.storage.url)
    monkeypatch.setattr(library, "fetch_text", lambda cfg, url: "PDF content")
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: httpx.Response(
        200, text=HTML, request=httpx.Request("GET", url)))

    assert import_collections(cfg, Session)["new"] == 1
    assert import_collections(cfg, Session)["unchanged"] == 1
    with Session() as session:
        document = session.query(Document).one()
        assert (document.source_id, document.url, document.tags) == (
            "MJ12_prior-to-1948", "https://example.org/pdf/report.pdf", ["majestic"])
        assert document.summary_status == "pending"
        description = session.query(DocumentDescription).one()
        assert description.source_url == PAGE
        assert description.text == "Source description with another reference .\n\nFirst point Second point"
        assert session.get(SourceState, "MJ12_prior-to-1948").items_total == 1
        session.add(Summary(document_id=document.id, model="test", prompt_version="v1",
                            data={"summary": "AI summary"}, relevance=1))
        session.commit()
        doc_id = document.id

    other_page = "https://example.org/other/"
    cfg.document_collections[0].source = "another-source"
    cfg.document_collections[0].pages = [other_page]
    assert import_collections(cfg, Session)["updated"] == 1
    with Session() as session:
        assert session.query(Document).count() == 1
        assert session.query(Document).one().source_id == "MJ12_prior-to-1948"
        assert session.query(DocumentDescription).count() == 2
        assert session.query(Summary).one().data["summary"] == "AI summary"

    response = TestClient(create_app(cfg, Session)).get(f"/doc/{doc_id}")
    assert response.status_code == 200
    assert "Source description" in response.text
    assert "AI summary" in response.text
    assert other_page in response.text


def test_collection_missing_source_and_invalid_pages(tmp_path):
    with pytest.raises(ValueError):
        DocumentCollection(type="majestic_documents", pages=[PAGE], source=" ")
    collection = DocumentCollection(type="majestic_documents", pages=[PAGE], source="test")
    with pytest.raises(ValueError, match="no PDF entries"):
        parse_majestic_page("<p>nothing here</p>", PAGE, collection)
    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/empty.db"})
    with pytest.raises(ValueError, match="unknown document collection source"):
        import_collections(cfg, make_session_factory(cfg.storage.url), source="missing")


def test_collection_uses_description_when_pdf_has_no_text(tmp_path, monkeypatch):
    import guetteur.library as library

    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/collections.db"}, document_collections=[
        {"type": "majestic_documents", "pages": [PAGE], "source": "mj12"},
    ])
    Session = make_session_factory(cfg.storage.url)
    monkeypatch.setattr(library, "fetch_text", lambda cfg, url: " \n")
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: httpx.Response(
        200, text=HTML, request=httpx.Request("GET", url)))
    assert import_collections(cfg, Session)["new"] == 1
    assert import_collections(cfg, Session)["unchanged"] == 1
    with Session() as session:
        document = session.query(Document).one()
        assert document.content_origin == "source_description"
        assert document.content_text == session.query(DocumentDescription).one().text
        assert document.summary is None
        assert document.summary_status == "pending"
        document_id = document.id
    response = TestClient(create_app(cfg, Session)).get(f"/doc/{document_id}")
    assert response.status_code == 200
    assert "No text was extracted from the PDF" in response.text
    assert "Source description used for analysis" in response.text


def test_collection_command_registered():
    result = CliRunner().invoke(app, ["import-collections", "--help"])
    assert result.exit_code == 0
    assert "--source" in result.output


def test_collection_config_inherits_and_overrides_main(tmp_path, monkeypatch):
    main = tmp_path / "config.yaml"
    main.write_text(
        "storage:\n  url: sqlite:///main.db\n"
        "sources:\n  defaults:\n    user_agent: MainAgent\n    interval_minutes: 42\n"
        "  keywords: [UFO]\n  items: []\n"
        "web:\n  port: 9000\n  host: 127.0.0.1\n"
    )
    overlay = tmp_path / "subdir" / "collections.yaml"
    overlay.parent.mkdir()
    overlay.write_text(
        "web:\n  port: 9001\n"
        "document_collections:\n  - type: majestic_documents\n"
        f"    pages: [{PAGE}]\n    source: mj12\n"
    )
    monkeypatch.setenv("GUETTEUR_CONFIG", str(main))
    monkeypatch.delenv("GUETTEUR_DB_URL", raising=False)
    cfg = load_config(overlay=overlay)
    assert cfg.storage.url == f"sqlite:///{tmp_path}/main.db"
    assert cfg.defaults.user_agent == "MainAgent"
    assert cfg.defaults.interval_minutes == 42
    assert cfg.keywords == ["UFO"]
    assert cfg.web.port == 9001 and cfg.web.host == "127.0.0.1"
    assert cfg.document_collections[0].source == "mj12"

    overlay.write_text(overlay.read_text() + "storage:\n  url: sqlite:///override.db\n"
                       "defaults:\n  user_agent: OverrideAgent\n")
    cfg = load_config(overlay=overlay)
    assert cfg.defaults.user_agent == "OverrideAgent"
    assert cfg.defaults.interval_minutes == 42
    assert load_config(overlay=overlay).storage.url == f"sqlite:///{overlay.parent}/override.db"
    monkeypatch.setenv("GUETTEUR_DB_URL", "sqlite:///environment.db")
    assert load_config(overlay=overlay).storage.url == f"sqlite:///{tmp_path}/environment.db"


def test_collection_command_inherits_main_database(tmp_path, monkeypatch):
    import guetteur.library as library

    main = tmp_path / "config.yaml"
    main.write_text("storage:\n  url: sqlite:///main.db\nsources:\n  keywords: [UFO]\n  items: []\n")
    overlay = tmp_path / "subdir" / "collections.yaml"
    overlay.parent.mkdir()
    overlay.write_text("document_collections:\n  - type: majestic_documents\n"
                       f"    pages: [{PAGE}]\n    source: mj12\n")
    monkeypatch.setenv("GUETTEUR_CONFIG", str(main))
    monkeypatch.delenv("GUETTEUR_DB_URL", raising=False)
    monkeypatch.setattr(library, "fetch_text", lambda cfg, url: "UFO report")
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: httpx.Response(
        200, text=HTML, request=httpx.Request("GET", url)))
    result = CliRunner().invoke(app, ["import-collections", "-c", str(overlay)])
    assert result.exit_code == 0, result.output
    assert f"sqlite:///{tmp_path}/main.db" in result.output
    with make_session_factory(f"sqlite:///{tmp_path}/main.db")() as session:
        assert session.query(Document).one().tags == ["UFO"]
    assert not (overlay.parent / "guetteur.db").exists()


def test_collection_command_imports_selected_source(tmp_path, monkeypatch):
    import guetteur.library as library

    config = tmp_path / "config.yaml"
    config.write_text(
        "storage:\n  url: sqlite:///test.db\n"
        "document_collections:\n  - type: majestic_documents\n"
        f"    pages: [{PAGE}]\n    source: MJ12_prior-to-1948\n    tags: [majestic]\n"
    )
    monkeypatch.setattr(library, "fetch_text", lambda cfg, url: "PDF content")
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: httpx.Response(
        200, text=HTML, request=httpx.Request("GET", url)))
    result = CliRunner().invoke(app, ["import-collections", "--source", "MJ12_prior-to-1948", "-c", str(config)])
    assert result.exit_code == 0, result.output
    assert "1 new" in result.output
    with make_session_factory(f"sqlite:///{tmp_path}/test.db")() as session:
        assert session.query(Document).one().source_id == "MJ12_prior-to-1948"


def test_descriptions_survive_export_and_restore(tmp_path):
    url = f"sqlite:///{tmp_path}/source.db"
    Session = make_session_factory(url)
    with Session() as session:
        document = Document(source_id="mj12", url="https://example.org/a.pdf", title="A", kind="report",
                            content_text="PDF", content_hash="hash", tags=[])
        session.add(document)
        session.flush()
        session.add(DocumentDescription(document_id=document.id, source_url=PAGE, text="Original description"))
        session.commit()
    exported = export_to_sqlite(url, tmp_path / "export.db")
    restored_url = f"sqlite:///{tmp_path}/restored.db"
    assert restore_from_sqlite(restored_url, exported)["document_description"] == 1
    with make_session_factory(restored_url)() as session:
        assert session.query(DocumentDescription).one().text == "Original description"


@pytest.mark.parametrize("archive", [False, True])
def test_backup_accepts_database_without_description_table(tmp_path, archive):
    from sqlalchemy import text

    url = f"sqlite:///{tmp_path}/old.db"
    Session = make_session_factory(url)
    with Session.begin() as session:
        session.execute(text("DROP TABLE document_description"))
        session.execute(text("ALTER TABLE document DROP COLUMN content_origin"))
    backup = (archive_and_reset(url, tmp_path / "archives") if archive
              else export_to_sqlite(url, tmp_path / "export.db"))
    with make_session_factory(f"sqlite:///{backup}")() as session:
        assert session.query(DocumentDescription).count() == 0