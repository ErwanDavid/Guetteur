import sqlite3
from contextlib import closing
from types import SimpleNamespace

from guetteur.db import Document, make_session_factory
from guetteur.llm import extract


def test_extraction_does_not_hold_write_lock_during_model_call(monkeypatch, tmp_path):
    path = tmp_path / "extract.db"
    Session = make_session_factory(f"sqlite:///{path}")
    with Session() as session:
        doc = Document(source_id="test", url="test", title="test", content_text="test",
                       content_hash="test", tags=[])
        session.add(doc)
        session.commit()
        doc_id = doc.id

    def run_model(*args):
        with closing(sqlite3.connect(path, timeout=0)) as connection:
            connection.execute("UPDATE document SET starred = 1 WHERE id = ?", (doc_id,))
            connection.commit()
        return {}, {}, []

    monkeypatch.setattr(extract, "extract_document", run_model)
    llm = SimpleNamespace(template="{{IS_A_CLASSES}}", task=SimpleNamespace(version=lambda: "v1"),
                          profile=SimpleNamespace(model="test"))
    with Session() as session:
        assert extract._extract_one(session, llm, session.get(Document, doc_id))
    with Session() as session:
        doc = session.get(Document, doc_id)
        assert doc.starred
        assert doc.extract_status == "done"
        assert doc.extract_attempts == 1
