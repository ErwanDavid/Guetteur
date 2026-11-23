from __future__ import annotations

from collections import Counter, defaultdict

from sqlalchemy import select

from .db import Entity, EntitySynonym, Mention, Relation
from .llm.extract import norm


def recalculate_entities(s) -> tuple[int, int]:
    """Rebuild entities from mention surfaces and repair relation references."""
    if s.scalars(select(EntitySynonym)).first():
        raise ValueError("Remove entity synonyms before recalculating entities.")
    old_entities = s.scalars(select(Entity).order_by(Entity.id)).all()
    entities_by_id = {entity.id: entity for entity in old_entities}
    mentions = s.scalars(select(Mention).order_by(Mention.id)).all()
    relations = s.scalars(select(Relation).order_by(Relation.id)).all()

    name_counts: Counter[tuple[str, str]] = Counter()
    surfaces_by_key: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    attrs_by_key: dict[tuple[str, str], dict] = defaultdict(dict)
    first_mention: dict[tuple[str, str], int] = {}
    old_doc_candidates: dict[tuple[int, int], set[tuple[str, str]]] = defaultdict(set)
    old_candidates: dict[int, set[tuple[str, str]]] = defaultdict(set)
    mention_candidate: dict[int, tuple[str, str]] = {}

    for mention in mentions:
        old_entity = entities_by_id[mention.entity_id]
        name = (mention.surface or old_entity.name).strip()
        key = (old_entity.type, norm(name))
        if not key[1]:
            name = old_entity.name
            key = (old_entity.type, norm(name))
        name_counts[key] += 1
        surfaces_by_key[key][name] += 1
        if old_entity.type != "OBSERVATION":
            attrs_by_key[key] = {**(mention.attrs or {}), **attrs_by_key[key]}
        first_mention.setdefault(key, mention.id)
        old_doc_candidates[(old_entity.id, mention.document_id)].add(key)
        old_candidates[old_entity.id].add(key)
        mention_candidate[mention.id] = key

    for relation in relations:
        for entity_id in (relation.subject_id, relation.object_id):
            if old_candidates[entity_id]:
                continue
            entity = entities_by_id[entity_id]
            key = (entity.type, norm(entity.name))
            name_counts[key] += 1
            surfaces_by_key[key][entity.name] += 1
            old_candidates[entity_id].add(key)

    names = {
        key: min(
            surfaces_by_key[key],
            key=lambda surface: (-surfaces_by_key[key][surface], surface.casefold()),
        )
        for key in name_counts
    }

    new_entities = {
        key: Entity(type=key[0], key=key[1], name=names[key], aliases=[], attrs={})
        for key in name_counts
    }
    for key, entity in new_entities.items():
        entity.attrs = attrs_by_key[key]

    # Free the unique (type, key) constraint while the replacement rows are created.
    for entity in old_entities:
        entity.key = f"__recalculate_entity_{entity.id}"
    s.flush()
    s.add_all(new_entities.values())
    s.flush()

    def choose_entity(entity_id: int, document_id: int, evidence: str) -> Entity:
        candidates = old_doc_candidates.get((entity_id, document_id)) or old_candidates[entity_id]
        evidence_key = norm(evidence)
        matching = [key for key in candidates if key[1] and key[1] in evidence_key]
        if matching:
            selected = max(matching, key=lambda key: (len(key[1]), name_counts[key], -first_mention.get(key, 0)))
        else:
            selected = max(
                candidates,
                key=lambda key: (name_counts[key], -first_mention.get(key, 0), key[1]),
            )
        return new_entities[selected]

    for mention in mentions:
        mention.entity_id = new_entities[mention_candidate[mention.id]].id
    for relation in relations:
        relation.subject_id = choose_entity(
            relation.subject_id, relation.document_id, relation.evidence
        ).id
        relation.object_id = choose_entity(
            relation.object_id, relation.document_id, relation.evidence
        ).id
    s.flush()

    for entity in old_entities:
        s.delete(entity)
    s.flush()
    return len(old_entities), len(new_entities)