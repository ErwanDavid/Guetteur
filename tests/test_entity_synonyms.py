import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from guetteur.config import Config
from guetteur.db import Document, Entity, EntitySynonym, Mention, Relation, make_session_factory
from guetteur.entity_synonyms import entity_group_ids, merge_entities
from guetteur.web.app import create_app
from guetteur.web.static_export import export_website


def test_merge_and_remove_synonym_preserve_entities(tmp_path):
    Session = make_session_factory(f"sqlite:///{tmp_path}/synonyms.db")
    with Session() as session:
        session.add_all([
            Entity(id=1, type="PERSON", key="nathan-twining", name="Nathan Twining"),
            Entity(id=2, type="PERSON", key="general-nathan-twining", name="General Nathan Twining"),
            Entity(id=3, type="ORG", key="other", name="Other"),
        ])
        session.commit()
        with pytest.raises(ValueError):
            merge_entities(session, [1, 3], 1)
        merge_entities(session, [1, 2], 1)
        session.commit()
        assert entity_group_ids(session, 2) == (1, [1, 2])
        session.delete(session.get(EntitySynonym, 2))
        session.commit()
        assert entity_group_ids(session, 2) == (2, [2])
        assert len(session.scalars(select(Entity)).all()) == 3


def test_merge_workflow_aggregates_and_unlinks(tmp_path):
    Session = make_session_factory(f"sqlite:///{tmp_path}/workflow.db")
    with Session() as session:
        session.add_all([
            Entity(id=1, type="PERSON", key="nathan", name="Nathan Twining"),
            Entity(id=2, type="PERSON", key="general", name="General Nathan Twining"),
            Entity(id=3, type="ORG", key="air-force", name="Air Force"),
            Document(id=1, source_id="test", url="u1", content_hash="h1", title="First"),
            Document(id=2, source_id="test", url="u2", content_hash="h2", title="Second", extract_status="done"),
        ])
        session.flush()
        session.add_all([
            Mention(document_id=1, entity_id=1, local_id="a", surface="Nathan Twining"),
            Mention(document_id=2, entity_id=2, local_id="b", surface="General Nathan Twining"),
            Relation(document_id=2, subject_id=2, object_id=3, predicate="MEMBER_OF", evidence="evidence"),
        ])
        session.commit()
    client = TestClient(create_app(Config(), Session))
    invalid = client.post("/entities/merge", data={"entity_ids": ["1", "3"], "target_id": "1"})
    assert invalid.status_code == 400
    response = client.post("/entities/merge", data={"entity_ids": ["1", "2"], "target_id": "1"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/entity/1"
    assert client.get("/entity/2", follow_redirects=False).headers["location"] == "/entity/1"
    listing = client.get("/entities?q=General").text
    assert 'href="/entity/1"' in listing and 'title="documents">2</span>' in listing
    detail = client.get("/entity/1").text
    assert "First" in detail and "Second" in detail and "General Nathan Twining" in detail
    document = client.get("/doc/2").text
    assert 'href="/entity/1">Nathan Twining</a>' in document
    assert client.get("/").status_code == 200
    graph = client.get("/api/graph?entity=1").json()
    assert {node["data"]["eid"] for node in graph["nodes"]} == {1, 3}
    assert graph["edges"][0]["data"]["source"] == "e1"
    export_website(Session, tmp_path / "site")
    snapshot = json.loads((tmp_path / "site" / "data.json").read_text())
    assert {entity["id"] for entity in snapshot["entities"]} == {1, 3}
    assert snapshot["relations"][0]["subject"]["id"] == 1
    assert snapshot["documents"][1]["entities"][0]["id"] == 1
    assert client.post("/entity/1/synonyms/2/remove", follow_redirects=False).status_code == 303
    assert client.get("/entity/2", follow_redirects=False).status_code == 200
    assert "Second" not in client.get("/entity/1").text


def test_entity_and_relation_pagination(tmp_path):
    Session = make_session_factory(f"sqlite:///{tmp_path}/pages.db")
    with Session() as session:
        session.add_all(Entity(id=index, type="PERSON", key=f"person-{index}", name=f"Person {index:03d}")
                        for index in range(1, 103))
        session.add(Document(id=1, source_id="test", url="u1", content_hash="h1"))
        session.flush()
        session.add_all(Mention(document_id=1, entity_id=1, local_id=f"m{index}", surface="Person 001")
                        for index in range(2))
        session.add_all(Relation(document_id=1, subject_id=1, object_id=2,
                                 predicate="WITNESSED", evidence=f"evidence {index}")
                        for index in range(55))
        session.commit()
    client = TestClient(create_app(Config(), Session))
    first = client.get("/entities?type=PERSON&predicate=WITNESSED")
    assert first.status_code == 200
    assert first.text.count('name="entity_ids" value=') == 50
    assert 'title="documents">1</span>' in first.text
    assert "Relations (50)" in first.text
    assert "type=PERSON&amp;predicate=WITNESSED&amp;page=2&amp;relation_page=1" in first.text
    assert "type=PERSON&amp;predicate=WITNESSED&amp;relation_page=2" in first.text
    second = client.get("/entities?type=PERSON&predicate=WITNESSED&page=2")
    assert second.text.count('name="entity_ids" value=') == 50
    assert 'aria-label="Select Person 051"' in second.text
    assert 'aria-label="Select Person 001"' not in second.text
    last = client.get("/entities?type=PERSON&page=3")
    assert last.text.count('name="entity_ids" value=') == 2
    relations = client.get("/entities?type=PERSON&predicate=WITNESSED&relation_page=2")
    assert "Relations (5)" in relations.text