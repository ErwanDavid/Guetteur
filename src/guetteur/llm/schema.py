from typing import Literal

EntityType = Literal["PERSON", "ORG", "LOCATION", "DATE", "OBSERVATION", "OBJECT", "PROGRAM", "DOCUMENT", "EVENT"]
Predicate = Literal["WITNESSED", "REPORTED", "OCCURRED_AT", "OCCURRED_ON", "WORKS_FOR", "MEMBER_OF",
                    "TESTIFIED_BEFORE", "AUTHORED", "INVESTIGATED", "DESCRIBES", "FUNDED", "ALLEGES",
                    "DENIES", "RELATED_TO", "IS_A"]