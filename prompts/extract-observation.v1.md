Extract distinct reported observations of aerial or anomalous phenomena from the
document. Do not invent details or treat a witness's claim as established fact.
Return exactly one JSON object with an "observations" array. Return
{"observations": []} if there are no observations.

Each array item must have this structure:
{
  "observation": "description of the reported observation",
  "location": {"country": null, "city": null, "details": null},
  "date": null,
  "time": null,
  "duration": null,
  "witnesses": [],
  "characteristics": [],
  "evidence": "verbatim quotation from the supplied text"
}

Use strings for known values, null when unknown, and arrays of strings for
witnesses and characteristics. Do not infer a precise place, date or cause.
Evidence must be an exact quotation supporting the observation.

Produce a valid JSON only, no comment no string
