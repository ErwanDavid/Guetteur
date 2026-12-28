import json
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from typer.testing import CliRunner

from guetteur.cli import app
from guetteur.config import Config
from guetteur.db import Document, ObservationExtraction, ObservationRecord, export_to_sqlite, make_session_factory, restore_from_sqlite
from guetteur.llm.observation import extract_pending_observations
from guetteur.web.app import create_app


def observation(evidence="A triangle over Paris"):
    return {"observation": "A triangle", "location": {"country": "France", "city": "Paris", "details": None},
            "date": None, "time": None, "duration": None, "witnesses": [], "characteristics": ["triangular"],
            "evidence": evidence}


class Client:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(self.outputs)))])


@pytest.fixture
def env(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/db.sqlite3")
    cfg = Config(tasks={"extract_observation": {"prompt_text": "Extract observations", "prompt_version": "v1",
                                               "max_input_chars": 200, "batch_size": 5}},
                 llm_log=str(tmp_path / "llm.jsonl"))
    with S() as s:
        s.add(Document(source_id="source", url="https://example.test/1", title="Report",
                       content_text="A triangle over Paris. Then A light over Paris.", content_hash="hash"))
        s.commit()
    return cfg, S


def test_extract_multiple_status_and_backup(env, tmp_path):
    cfg, S = env
    c = Client([json.dumps({"observations": [observation(), observation("A light over Paris")]})])
    assert extract_pending_observations(cfg, S, client=c) == (1, 0)
    with S() as s:
        row = s.scalar(select(ObservationExtraction))
        assert row.status == "done" and row.attempts == 1
        assert len(row.data) == 2 and row.data[0]["location"]["city"] == "Paris"
        assert row.prompt_version == "v1"
        records = s.scalars(select(ObservationRecord).where(ObservationRecord.country == "France")).all()
        assert len(records) == 2 and records[0].city == "Paris"
        assert records[0].characteristics == ["triangular"] and records[0].evidence == "A triangle over Paris"
    assert extract_pending_observations(cfg, S, client=Client([])) == (0, 0)
    client = TestClient(create_app(cfg, S))
    assert client.get("/status").json()["observation_extraction"] == {"done": 1}
    page = client.get("/doc/1")
    assert "A triangle" in page.text and "Observations" in page.text
    assert "Paris, France" in page.text and "Reported evidence:" in page.text
    assert 'href="/doc/1#observations">2 observations</a>' in client.get("/").text
    path = export_to_sqlite(str(S.kw["bind"].url), tmp_path / "backup.sqlite3")
    target = f"sqlite:///{tmp_path}/restored.sqlite3"
    assert restore_from_sqlite(target, path)["observation_extraction"] == 1
    with make_session_factory(target)() as s:
        assert s.scalar(select(ObservationExtraction)).data[0]["evidence"] == "A triangle over Paris"
        assert len(s.scalars(select(ObservationRecord)).all()) == 2


def test_invalid_response_retries_and_force_preserves_previous_data(env, caplog):
    cfg, S = env
    good = json.dumps({"observations": [observation()]})
    assert extract_pending_observations(cfg, S, client=Client([good])) == (1, 0)
    assert extract_pending_observations(cfg, S, client=Client(['{"observations": [}']), force=True) == (0, 1)
    with S() as s:
        row = s.scalar(select(ObservationExtraction))
        assert row.status == "failed" and row.attempts == 2 and row.data[0]["observation"] == "A triangle"
        assert row.error
        assert len(s.scalars(select(ObservationRecord)).all()) == 1
    assert extract_pending_observations(cfg, S, client=Client(['{"observations": [}'])) == (0, 1)
    with caplog.at_level(logging.WARNING):
        assert extract_pending_observations(cfg, S, client=Client(['{"observations": []}'])) == (1, 0)
    assert "doc 1 after 3 attempts" in caplog.text
    with S() as s:
        row = s.scalar(select(ObservationExtraction))
        assert row.status == "done" and row.attempts == 4 and row.data == [] and row.error is None
        assert s.scalars(select(ObservationRecord)).all() == []
    assert "No observations found." in TestClient(create_app(cfg, S)).get("/doc/1").text
    assert '#observations">' not in TestClient(create_app(cfg, S)).get("/").text


def test_observation_retries_do_not_starve_new_documents(env):
    cfg, S = env
    with S() as s:
        s.add(ObservationExtraction(document_id=1, status="failed", attempts=3, data=[]))
        s.add(Document(source_id="source", url="https://example.test/2", title="New",
                       content_text="A report", content_hash="new"))
        s.commit()
    empty = '{"observations": []}'
    assert extract_pending_observations(cfg, S, limit=1, client=Client([empty])) == (1, 0)
    with S() as s:
        assert s.get(Document, 2).observation_extraction.status == "done"
        assert s.get(Document, 1).observation_extraction.attempts == 3
    assert extract_pending_observations(cfg, S, limit=1, client=Client([empty])) == (1, 0)
    with S() as s:
        assert s.get(Document, 1).observation_extraction.attempts == 4
        assert s.get(Document, 1).observation_extraction.status == "done"


def test_observation_evidence_is_not_checked_against_source(env):
    cfg, S = env
    response = json.dumps({"observations": [observation("invented evidence")]})
    assert extract_pending_observations(cfg, S, client=Client([response])) == (1, 0)
    with S() as s:
        assert s.scalar(select(ObservationExtraction)).data[0]["evidence"] == "invented evidence"


def test_pending_and_invalid_document_are_visible(env):
    cfg, S = env
    client = TestClient(create_app(cfg, S))
    assert client.get("/status").json()["observation_extraction"] == {"pending": 1}
    assert "pending" in client.get("/doc/1").text
    c = Client(['{"observations": [{"observation":"incomplete"}]}'])
    assert extract_pending_observations(cfg, S, client=c) == (0, 1)
    assert client.get("/status").json()["observation_extraction"] == {"failed": 1}
    assert "Last extraction failed" in client.get("/doc/1").text


def test_article_observation_extraction_and_retry(env, monkeypatch):
    from guetteur.llm import observation as observation_module

    cfg, S = env
    with S() as s:
        s.add(Document(source_id="source", url="https://example.test/2", title="Other",
                       content_text="Other report", content_hash="other"))
        s.commit()
    llm = Client([json.dumps({"observations": [observation()]}),
                  '{"observations": [}',
                  json.dumps({"observations": [observation("Updated evidence")]})])
    original = observation_module.extract_observations_by_id
    monkeypatch.setattr(observation_module, "extract_observations_by_id",
                        lambda cfg, session, doc_id: original(cfg, session, doc_id, client=llm))
    client = TestClient(create_app(cfg, S))

    assert 'action="/doc/1/extract-observations"' in client.get("/doc/1").text
    assert "Extract observations</button>" in client.get("/doc/1").text
    response = client.post("/doc/1/extract-observations", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/doc/1#observations"
    assert "Re-extract observations</button>" in client.get("/doc/1").text
    with S() as s:
        row = s.scalar(select(ObservationExtraction).where(ObservationExtraction.document_id == 1))
        row.attempts = 3
        s.commit()

    assert client.post("/doc/1/extract-observations", follow_redirects=False).status_code == 303
    page = client.get("/doc/1").text
    assert "Last extraction failed" in page and "A triangle over Paris" in page
    with S() as s:
        row = s.scalar(select(ObservationExtraction))
        assert row.status == "failed" and row.attempts == 4
        assert s.scalar(select(ObservationRecord)).evidence == "A triangle over Paris"
        assert s.get(Document, 2).observation_extraction is None

    assert client.post("/doc/1/extract-observations", follow_redirects=False).status_code == 303
    with S() as s:
        row = s.scalar(select(ObservationExtraction))
        assert row.status == "done" and row.attempts == 5 and row.error is None
        assert row.data[0]["evidence"] == "Updated evidence"
        assert [record.evidence for record in s.scalars(select(ObservationRecord))] == ["Updated evidence"]
    assert client.post("/doc/99/extract-observations", follow_redirects=False).status_code == 404


def test_observations_view_displays_records_and_paginates(env):
    cfg, S = env
    cfg.web.main_page_limit = 1
    client = TestClient(create_app(cfg, S))
    empty = client.get("/observations")
    assert empty.status_code == 200 and "No observations found." in empty.text
    assert '<option value="/observations" selected>Observations</option>' in empty.text

    first = observation("First evidence")
    first.update(date="2025-03-01", time="21:00", duration="5 minutes", witnesses=["Alice"])
    first["location"]["details"] = "Near the river"
    second = observation("Second evidence")
    second["observation"] = "A light"
    assert extract_pending_observations(cfg, S, client=Client([json.dumps({"observations": [first, second]})])) == (1, 0)
    page = client.get("/observations")
    assert page.status_code == 200 and "A light" in page.text and "Second evidence" in page.text
    assert 'href="/doc/1#observations">Report</a>' in page.text
    assert 'href="/observations?page=2">Next</a>' in page.text
    page = client.get("/observations?page=2")
    for value in ("A triangle", "France", "Paris", "Near the river", "2025-03-01", "21:00",
                  "5 minutes", "Alice", "triangular", "First evidence"):
        assert value in page.text
    assert 'href="/observations?page=1">Previous</a>' in page.text
    assert "Page 2 of 2" in client.get("/observations?page=100").text


def test_chunking_and_full_document(env):
    cfg, S = env
    cfg.tasks["extract_observation"].max_input_chars = 25
    first = json.dumps({"observations": [observation()]})
    second = json.dumps({"observations": [observation("A light over Paris")]})
    assert extract_pending_observations(cfg, S, client=Client([first, second])) == (1, 0)
    with S() as s:
        assert len(s.scalar(select(ObservationExtraction)).data) == 2


def test_command_and_invalid_limit():
    runner = CliRunner()
    help_result = runner.invoke(app, ["extract_observation", "--help"])
    assert help_result.exit_code == 0 and "--force" in help_result.output
    assert runner.invoke(app, ["extract_observation", "--limit", "0"]).exit_code != 0


def test_config_inherits_extract_endpoint(tmp_path):
    cfg = Config(endpoints={"remote": {"base_url": "https://example.test/v1", "model": "vision"}},
                 tasks={"extract": {"endpoint": "remote", "model": "analysis"}})
    task, profile = cfg.task("extract_observation")
    assert task.prompt.endswith("extract-observation.v1.md")
    assert profile.model == "analysis" and profile.base_url == "https://example.test/v1"


def test_existing_database_migrates_and_exports_without_observation_table(tmp_path):
    source = f"sqlite:///{tmp_path}/old.sqlite3"
    S = make_session_factory(source)
    with S() as s:
        s.add(Document(source_id="source", url="u", content_hash="hash"))
        s.commit()
        s.execute(text("DROP TABLE observation_extraction"))
        s.commit()
    backup = export_to_sqlite(source, tmp_path / "old-backup.sqlite3")
    target = f"sqlite:///{tmp_path}/target.sqlite3"
    assert restore_from_sqlite(target, backup)["observation_extraction"] == 0
    S = make_session_factory(source)
    with S() as s:
        assert s.scalar(select(ObservationExtraction)) is None
        assert s.query(Document).count() == 1


def test_deleting_document_removes_observations(env):
    cfg, S = env
    assert extract_pending_observations(
        cfg, S, client=Client([json.dumps({"observations": [observation()]})])
    ) == (1, 0)
    with S() as s:
        s.delete(s.get(Document, 1))
        s.commit()
        assert s.scalar(select(ObservationExtraction)) is None
        assert s.scalar(select(ObservationRecord)) is None


def test_existing_observations_are_migrated_and_old_backups_restore(env, tmp_path):
    cfg, S = env
    assert extract_pending_observations(cfg, S, client=Client([json.dumps({"observations": [observation()]})])) == (1, 0)
    with S.kw["bind"].begin() as conn:
        conn.execute(text("DROP TABLE observation"))
    source = str(S.kw["bind"].url)
    raw_target = f"sqlite:///{tmp_path}/restored-raw.sqlite3"
    assert restore_from_sqlite(raw_target, S.kw["bind"].url.database)["observation"] == 1
    with make_session_factory(raw_target)() as session:
        assert session.scalar(select(ObservationRecord)).city == "Paris"
    backup = export_to_sqlite(source, tmp_path / "old-observations.sqlite3")
    target = f"sqlite:///{tmp_path}/restored-observations.sqlite3"
    assert restore_from_sqlite(target, backup)["observation"] == 1
    with make_session_factory(target)() as session:
        assert session.scalar(select(ObservationRecord)).city == "Paris"
    with make_session_factory(source)() as session:
        assert session.scalar(select(ObservationRecord)).country == "France"
    with make_session_factory(source)() as session:
        assert len(session.scalars(select(ObservationRecord)).all()) == 1
