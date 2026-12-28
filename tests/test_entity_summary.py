from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from guetteur.config import Config, Endpoint, Task
from guetteur.db import (Document, Entity, EntitySummary, EntitySynonym, Mention, archive_and_reset,
                         export_to_sqlite, make_session_factory)
from guetteur.llm.entity_summary import _article_input
from guetteur.web.app import create_app


class FakeLLM:
    def __init__(self):
        self.requests = []
        self.response = ("Reported by Alpha and Beta.\n\n**Key fact**\n\n- First\n- Second\n\n"
                         "<script>unsafe</script>\n\n[bad link](javascript:alert(1))")
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.response))])


def test_entity_summary_from_gui_uses_summary_config_and_persists(tmp_path, monkeypatch):
    Session = make_session_factory(f"sqlite:///{tmp_path}/entity-summary.db")
    with Session() as session:
        session.add_all([
            Entity(id=1, type="EVENT", key="incident", name="Colares Island incident"),
            Entity(id=2, type="EVENT", key="alias", name="Alias"),
            Entity(id=3, type="PERSON", key="other", name="Other"),
            Entity(id=4, type="PERSON", key="empty", name="Empty"),
            Document(id=1, source_id="Alpha", url="https://example.test/1", title="First",
                     content_hash="h1", content_text="First article text."),
            Document(id=2, source_id="Beta", url="https://example.test/2", title="Second",
                     content_hash="h2", content_text="Second article text."),
            Document(id=3, source_id="Other", url="https://example.test/3", title="Unrelated",
                     content_hash="h3", content_text="Unrelated article text."),
        ])
        session.flush()
        session.add_all([
            EntitySynonym(entity_id=2, target_id=1),
            Mention(document_id=1, entity_id=1, local_id="a", surface="Colares Island incident"),
            Mention(document_id=1, entity_id=2, local_id="b", surface="Alias"),
            Mention(document_id=2, entity_id=2, local_id="c", surface="Alias"),
            Mention(document_id=3, entity_id=3, local_id="d", surface="Other"),
        ])
        session.commit()

    fake = FakeLLM()
    calls = []

    def openai(**kwargs):
        calls.append(kwargs)
        return fake

    monkeypatch.setattr("guetteur.llm.client.OpenAI", openai)
    cfg = Config(
        endpoints={"chosen": Endpoint(base_url="https://llm.example.test/v1", model="chosen-model")},
        tasks={"summary": Task(endpoint="chosen", max_input_chars=2000)},
        llm_log=str(tmp_path / "llm.jsonl"),
    )
    client = TestClient(create_app(cfg, Session))
    assert "Summarise entity" in client.get("/entity/1").text
    assert not calls
    response = client.post("/entity/2/summarise", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/entity/1#entity-summary"
    assert calls[0]["base_url"] == "https://llm.example.test/v1"
    request = fake.requests[0]
    assert request["model"] == "chosen-model"
    assert "response_format" not in request
    system, user = (message["content"] for message in request["messages"])
    assert "5-10 lines" in system and "mention the sources" in system
    assert "Entity: Colares Island incident" in user
    assert "Source: Alpha" in user and "First article text." in user
    assert "Source: Beta" in user and "Second article text." in user
    assert "Unrelated article text." not in user
    assert user.count("Article [1]") == 1
    page = client.get("/entity/1").text
    assert "Reported by Alpha and Beta." in page
    assert "<strong>Key fact</strong>" in page
    assert "<li>First</li>" in page and "<li>Second</li>" in page
    assert "&lt;script&gt;unsafe&lt;/script&gt;" in page
    assert 'href="javascript:' not in page
    assert "2 article(s) used" in page and 'href="/doc/1"' in page and 'href="/doc/2"' in page
    assert "Regenerate summary" in page
    with Session() as session:
        assert session.get(EntitySummary, 1).document_ids == [2, 1]

    fake.response = ""
    failed = client.post("/entity/1/summarise", follow_redirects=False)
    assert "summary_failed=1" in failed.headers["location"]
    page = client.get(failed.headers["location"]).text
    assert "Entity summary failed" in page and "Reported by Alpha and Beta." in page
    request_count = len(fake.requests)
    no_articles = client.post("/entity/4/summarise", follow_redirects=False)
    assert "summary_failed=1" in no_articles.headers["location"]
    assert len(fake.requests) == request_count
    assert client.post("/entity/999/summarise").status_code == 404

    fake.response = "A replacement summary."
    assert client.post("/entity/1/summarise", follow_redirects=False).status_code == 303
    assert "A replacement summary." in client.get("/entity/1").text

    cfg.tasks["summary"].max_input_chars = 160
    assert client.post("/entity/1/summarise", follow_redirects=False).status_code == 303
    assert "Some article text or articles were omitted" in client.get("/entity/1").text
    assert len(fake.requests[-1]["messages"][1]["content"]) <= 160

    cfg.tasks["summary"].endpoint = "missing"
    failed_config = client.post("/entity/1/summarise", follow_redirects=False)
    assert "summary_failed=1" in failed_config.headers["location"]
    assert "A replacement summary." in client.get("/entity/1").text
    backup = export_to_sqlite(str(Session.kw["bind"].url), tmp_path / "backup.db")
    restored = make_session_factory(f"sqlite:///{backup}")
    with restored() as session:
        assert session.get(EntitySummary, 1).text == "A replacement summary."
        session.delete(session.get(Entity, 1))
        session.commit()
        assert session.get(EntitySummary, 1) is None


def test_entity_summary_input_respects_limit_and_reports_omissions():
    docs = [
        Document(id=1, source_id="A", title="One", url="u1", content_hash="h1", content_text="A" * 200),
        Document(id=2, source_id="B", title="Two", url="u2", content_hash="h2", content_text="B" * 200),
        Document(id=3, source_id="C", title="Empty", url="u3", content_hash="h3", content_text=""),
    ]
    text, ids, truncated = _article_input("Entity", docs, 200)
    assert len(text) <= 200 and ids == [1, 2] and truncated
    assert "Source: A" in text and "Source: B" in text
    assert "A" * 10 in text and "B" * 10 in text
    with pytest.raises(ValueError):
        _article_input("Entity", docs, 10)
    with pytest.raises(ValueError):
        _article_input("Entity", docs[2:], 200)


@pytest.mark.parametrize("archive", [False, True])
def test_backup_accepts_database_without_entity_summary_table(tmp_path, archive):
    url = f"sqlite:///{tmp_path}/legacy.db"
    Session = make_session_factory(url)
    with Session.begin() as session:
        session.execute(text("DROP TABLE entity_summary"))
    backup = (archive_and_reset(url, tmp_path / "archives") if archive
              else export_to_sqlite(url, tmp_path / "backup.db"))
    with make_session_factory(f"sqlite:///{backup}")() as session:
        assert session.query(EntitySummary).count() == 0
