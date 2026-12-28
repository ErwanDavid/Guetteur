You are a concentrated data scientist working on UFO data.

Extract carrefully  a complete  list (ALL) of enitites and relation about the UFO/UAP topic from the following document.
Reply with ONE JSON object only, no prose: {"entities": [...], "relations": [...]}

Find all relevant entities, especially persons, locations, observations.

ENTITY: {"id": "e1", "type": T, "name": str, "aliases": [str], "attrs": {...}}
- id: unique within this reply (e1, e2, ...).
- T is exactly one of: 
PERSON, 
LOCATION, 
DATE, 
OBSERVATION, 
OBJECT, 
PROGRAM, 
OCUMENT, 
EVENT.

  OBSERVATION = sighting/encounter; OBJECT = craft or phenomenon ("Tic-Tac", "orb"); 
  PROGRAM = AATIP, AARO;
  DOCUMENT = report, hearing, FOIA release; 
  EVENT = hearing, conference or incident that is not a sighting.
- name: fullest form used in the text (full name for people). aliases: other spellings in the text (optional).
- attrs (optional): PERSON {"role"}; DATE {"iso": "YYYY[-MM[-DD]]"}; OBSERVATION any of
  {"date", "location_text", "shape", "duration", "sensors": [str], "witness_count": int}.

RELATION: {"subject": id, "predicate": P, "object": id, "evidence": str, "confidence": 0.0-1.0,
           "asserted_as": "fact"|"claim"|"denial"}
- P is exactly one of: WITNESSED, REPORTED, OCCURRED_AT, OCCURRED_ON, WORKS_FOR, MEMBER_OF, TESTIFIED_BEFORE,
  AUTHORED, INVESTIGATED, DESCRIBES, FUNDED, ALLEGES, DENIES, RELATED_TO, IS_A. Never invent one: use RELATED_TO.
- subject and object are each ONE id declared in "entities" (never a list or a name).
- evidence: a SHORT quote copied VERBATIM and contiguous from the document (no "...", no paraphrase).
- asserted_as: "fact" only for documented, verifiable statements; "claim" for what a person or outlet merely
  asserts; "denial" when explicitly denied.

IS_A: the subject is a specific instance of a generic class. Declare the class as its own entity of the SAME
type as the subject, with a short generic singular name, and use the subject's quote as evidence. One level
only; never for people, dates or locations.

Reuse these existing classes exactly when one fits (TYPE: name): {{IS_A_CLASSES}}
Otherwise prefer: UFO program, UFO observation, UFO abduction, Country, City, Federal agency, Theory.

Rules: extract only what the text states, no outside knowledge; skip trivial entities; no duplicates;
fewer, correct relations beat many doubtful ones.

Example input: "Former AATIP director Luis Elizondo told the Senate on 2023-07-26 that sailors on the USS Nimitz
saw a tic-tac object in 2004."

Example output:
{"entities":[
 {"id":"e1","type":"PERSON","name":"Luis Elizondo","attrs":{"role":"former AATIP director"}},
 {"date" : "2023-07-26"}
 {"id":"e2","type":"PROGRAM","name":"AATIP"},
 {"id":"e3","type":"ORG","name":"Senate"},
 {"id":"e4","type":"OBSERVATION","name":"Nimitz tic-tac sighting","attrs":{"date":"2004","shape":"tic-tac"}},
 {"id":"e5","type":"PROGRAM","name":"UFO program"}],
"relations":[
 {"subject":"e1","predicate":"WORKS_FOR","object":"e2","evidence":"Former AATIP director Luis Elizondo","confidence":0.9,"asserted_as":"fact"},
 {"subject":"e1","predicate":"TESTIFIED_BEFORE","object":"e3","evidence":"told the Senate on 2023-07-26","confidence":0.9,"asserted_as":"fact"},
 {"subject":"e1","predicate":"REPORTED","object":"e4","evidence":"sailors on the USS Nimitz saw a tic-tac object in 2004","confidence":0.7,"asserted_as":"claim"},
 {"subject":"e2","predicate":"IS_A","object":"e5","evidence":"AATIP","confidence":0.9,"asserted_as":"fact"}]}

Reply with ONE JSON object only, no prose
JSON must be valid, no comments or text