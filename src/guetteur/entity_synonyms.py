from sqlalchemy import select

from .db import Entity, EntitySynonym


def merge_entities(session, entity_ids: list[int], target_id: int) -> None:
    selected = set(entity_ids)
    if len(selected) < 2 or target_id not in selected:
        raise ValueError("Select at least two entities and choose one as the target.")
    entities = session.scalars(select(Entity).where(Entity.id.in_(selected))).all()
    if len(entities) != len(selected):
        raise ValueError("One or more entities no longer exist.")
    if len({entity.type for entity in entities}) != 1:
        raise ValueError("Entities must have the same type.")
    if session.scalars(select(EntitySynonym).where(EntitySynonym.entity_id.in_(selected))).first():
        raise ValueError("Only primary entities can be selected for merging.")

    sources = selected - {target_id}
    for synonym in session.scalars(select(EntitySynonym).where(EntitySynonym.target_id.in_(sources))):
        synonym.target_id = target_id
    session.add_all(EntitySynonym(entity_id=entity_id, target_id=target_id) for entity_id in sources)


def entity_group_ids(session, entity_id: int) -> tuple[int, list[int]]:
    synonym = session.get(EntitySynonym, entity_id)
    target_id = synonym.target_id if synonym else entity_id
    synonyms = session.scalars(select(EntitySynonym.entity_id).where(EntitySynonym.target_id == target_id)).all()
    return target_id, [target_id, *synonyms]