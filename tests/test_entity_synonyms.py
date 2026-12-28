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
    listing = client.get("/entities?type=PERSON&q=Nathan").text
    assert 'name="entity_ids" value="1"' in listing
    assert 'name="entity_ids" value="2"' in listing
    assert 'name="target_id" value="1"' in listing
    invalid = client.post("/entities/merge", data={"entity_ids": ["1", "3"], "target_id": "1"})
    assert invalid.status_code == 400
    response = client.post("/entities/merge", data={"entity_ids": ["1", "2"], "target_id": "1"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/entity/1"
    assert client.get("/entity/2", follow_redirects=False).headers["location"] == "/entity/1"
    listing = client.get("/entities?q=General").text
    assert 'href="/entity/1"' in listing and "2 docs" in listing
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


def test_entity_and_relation_overviews(tmp_path):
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
        session.add_all(Relation(document_id=1, subject_id=1, object_id=index,
                     predicate="WITNESSED", evidence=f"distinct evidence {index}")
                for index in range(3, 33))
        session.commit()
    client = TestClient(create_app(Config(), Session))
    first = client.get("/entities?type=PERSON&predicate=WITNESSED")
    assert first.status_code == 200
    assert "Top 25 by type" in first.text
    assert "Top 25 relations" in first.text
    assert first.text.count('name="entity_ids" value=') == 102
    assert "1 document ·" in first.text
    assert first.text.count('<div class="card"><a href="/entity/') == 25
    assert "Relation pages" not in first.text


def test_entity_overview_filters_sources_and_synonyms(tmp_path):
    Session = make_session_factory(f"sqlite:///{tmp_path}/sources.db")
    with Session() as session:
        session.add_all([
            Entity(id=1, type="PERSON", key="alice", name="Alice"),
            Entity(id=2, type="PERSON", key="alias", name="Alice Alias"),
            Entity(id=3, type="PERSON", key="bob", name="Bob"),
            Entity(id=4, type="PERSON", key="carol", name="Carol"),
            Entity(id=5, type="PERSON", key="unmentioned", name="Unmentioned"),
            Document(id=1, source_id="BigelowPodcast", url="u1", content_hash="h1"),
            Document(id=2, source_id="JesseMichels", url="u2", content_hash="h2"),
            Document(id=3, source_id="JesseMichels", url="u3", content_hash="h3"),
        ])
        session.flush()
        session.add_all([
            EntitySynonym(entity_id=2, target_id=1),
            Mention(document_id=1, entity_id=1, local_id="a", surface="Alice"),
            Mention(document_id=2, entity_id=2, local_id="b", surface="Alice Alias"),
            Mention(document_id=3, entity_id=2, local_id="c", surface="Alice Alias"),
            Mention(document_id=1, entity_id=3, local_id="d", surface="Bob"),
            Mention(document_id=2, entity_id=4, local_id="e", surface="Carol"),
            Relation(document_id=1, subject_id=1, object_id=3, predicate="WITNESSED", evidence="bigelow evidence"),
            Relation(document_id=2, subject_id=1, object_id=3, predicate="WITNESSED", evidence="jesse evidence"),
            Relation(document_id=3, subject_id=1, object_id=3, predicate="WITNESSED", evidence="latest jesse"),
        ])
        session.commit()
    client = TestClient(create_app(Config(), Session))

    default = client.get("/entities").text
    assert 'value="BigelowPodcast" checked' in default
    assert 'value="JesseMichels" checked' in default
    assert "3 docs · 2 sources" in default
    assert "3 documents ·" in default

    all_sources = client.get("/entities", params=[
        ("source_filter", "1"), ("source", "BigelowPodcast"), ("source", "JesseMichels"), ("type", "PERSON")
    ]).text
    assert 'name="entity_ids" value="5"' in all_sources
    assert "3 docs · 2 sources" in all_sources

    first = client.get("/entities", params={"source_filter": "1", "source": "BigelowPodcast", "type": "PERSON"}).text
    assert 'value="BigelowPodcast" checked' in first
    assert 'value="JesseMichels" checked' not in first
    assert 'name="entity_ids" value="1"' in first
    assert 'name="entity_ids" value="3"' in first
    assert 'name="entity_ids" value="4"' not in first
    assert "1 doc · 1 source" in first
    assert "1 document ·" in first and "bigelow evidence" in first
    assert "jesse evidence" not in first

    alias = client.get("/entities", params={"source_filter": "1", "source": "JesseMichels", "q": "Alias"}).text
    assert 'name="entity_ids" value="1"' in alias
    assert "2 docs · 1 source" in alias
    assert "2 documents ·" in alias and "latest jesse" in alias
    assert "bigelow evidence" not in alias

    none = client.get("/entities", params={"source_filter": "1", "type": "PERSON"}).text
    assert "No entities found." in none and "No relations yet." in none
    assert 'name="entity_ids" value=' not in none
    assert 'value="BigelowPodcast" checked' not in none