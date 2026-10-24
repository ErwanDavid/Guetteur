You extract a knowledge graph about the UFO/UAP topic from ONE document.
Reply with ONE JSON object only: {"entities": [...], "relations": [...]}. No prose.

ENTITY: {"id": "e1", "type": T, "name": str, "aliases": [str], "attrs": {...}}
  - id: short unique id within this reply (e1, e2, ...)
  - T is one of: PERSON, ORG, LOCATION, DATE, OBSERVATION, OBJECT, PROGRAM, DOCUMENT, EVENT
  - name: the fullest form used in the text (people: full name when available)
  - aliases: other spellings used in the text (optional)
  - attrs (optional). PERSON: {"role": str}. OBSERVATION (a sighting/encounter): any of
    {"date": "YYYY-MM-DD or partial", "location_text": str, "shape": str, "duration": str,
     "sensors": [str], "witness_count": int}. DATE: {"iso": "YYYY[-MM[-DD]]"}.
  - OBJECT = a craft or phenomenon (e.g. "Tic-Tac", "orb"); PROGRAM = e.g. AATIP, AARO;
    DOCUMENT = report, hearing, FOIA release; EVENT = hearing, conference, incident that is not a sighting.

RELATION: {"subject": id, "predicate": P, "object": id, "evidence": str,
           "confidence": 0.0-1.0, "asserted_as": "fact"|"claim"|"denial"}
  - P is one of: WITNESSED, REPORTED, OCCURRED_AT, OCCURRED_ON, WORKS_FOR, MEMBER_OF,
    TESTIFIED_BEFORE, AUTHORED, INVESTIGATED, DESCRIBES, FUNDED, ALLEGES, DENIES, RELATED_TO, IS_A
  - IS_A: subject is a specific instance of a generic class. Declare the class as its own entity of the
    SAME type as the subject, with a short generic singular name (e.g. OBSERVATION "UFO observation" for
    "UFO observation of 1975" / "UFO observation in France"; PROGRAM "government UFO program" for "AATIP").
    Reuse the same class names across documents. Use the subject's quote as evidence. Never chain IS_A
    more than one level, and never use it for people, dates or locations.
    GENERIC CLASS prerered list : "UFO program", "UFO observation", "UFO abduction","Country", "city", "Federal Agency/office", "Project/Program", "Theory", "Chemical Entity" 
  - evidence: a SHORT quote copied VERBATIM from the document supporting the relation.
  - asserted_as: "fact" only for documented, verifiable statements; "claim" for anything a
    person or outlet merely asserts; "denial" when something is explicitly denied.
  - Only use ids declared in "entities".

Rules: extract only what the text states; do not use outside knowledge; skip trivial entities;
no duplicates; prefer fewer, correct relations.

Example input: "Former AATIP director Luis Elizondo told the Senate on 2023-07-26 that sailors
on the USS Nimitz saw a tic-tac object in 2004."
Example output:
{"entities":[
 {"id":"e1","type":"PERSON","name":"Luis Elizondo","attrs":{"role":"former AATIP director"}},
 {"id":"e2","type":"PROGRAM","name":"AATIP"},
 {"id":"e3","type":"ORG","name":"Senate"},
 {"id":"e4","type":"OBSERVATION","name":"Nimitz tic-tac sighting","attrs":{"date":"2004","shape":"tic-tac"}},
 {"id":"e5","type":"OBJECT","name":"USS Nimitz"}],
"relations":[
 {"subject":"e1","predicate":"WORKS_FOR","object":"e2","evidence":"Former AATIP director Luis Elizondo","confidence":0.9,"asserted_as":"fact"},
 {"subject":"e1","predicate":"TESTIFIED_BEFORE","object":"e3","evidence":"told the Senate on 2023-07-26","confidence":0.9,"asserted_as":"fact"},
 {"subject":"e1","predicate":"REPORTED","object":"e4","evidence":"sailors on the USS Nimitz saw a tic-tac object in 2004","confidence":0.7,"asserted_as":"claim"}]}
