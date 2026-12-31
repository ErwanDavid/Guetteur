# Guetteur

Guetteur collects UFO/UAP-related items from configured RSS feeds, web pages, and
YouTube channels, filters them using the global `keywords` list, and can summarize
matching documents with an OpenAI-compatible LLM. It also provides a web interface
for browsing collected documents.

## Setup

Install the project and its dependencies in a Python 3.11+ environment:

```bash
python -m pip install -e .
```

PDF exports use WeasyPrint and its native text-rendering libraries. If they are
missing on your system, follow the
[WeasyPrint installation instructions](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation).

Edit `config.yaml` to configure sources, storage, LLM settings, and keywords. LLM
profiles are defined as top-level `llm_*` mappings; choose one by setting `llm` to
its profile name:

```bash
# In config.yaml:
llm: llm_local
```

The sample config includes `llm_local`, `llm_mistral`, and `llm_mistral_big`.
Switch profiles by changing only the `llm:` selector. Set the API key environment
variable named by the selected profile's `api_key_env` (for example,
`MISTRAL_API_KEY` for the Mistral profiles). Existing configs with an inline `llm:`
mapping are still supported.

### PostgreSQL with Docker

To run a local PostgreSQL database:

```bash
docker run -d --name guetteur-db \
  -e POSTGRES_USER=guetteur -e POSTGRES_PASSWORD=guetteur -e POSTGRES_DB=guetteur \
  -p 5432:5432 -v guetteur-pgdata:/var/lib/postgresql/data \
  postgres:16
```

Then point Guetteur at it, either in `config.yaml` (`storage.url`) or with the
environment variable:

```bash
export GUETTEUR_DB_URL=postgresql+psycopg://guetteur:guetteur@localhost:5432/guetteur
```

Data is kept in the `guetteur-pgdata` volume. Use `docker stop guetteur-db` and
`docker start guetteur-db` to stop and restart it.

Commands use `config.yaml` by default. Select another config with `--config` or
`-c`, for example `guetteur fetch -c config.local.yaml`.

SQLite connections wait up to 60 seconds for a lock, including backup and restore
connections. SQLite still permits only one writer at a time; long transactions or
competing processes can cause lock errors even with this timeout.

Commands write timestamped logs to `log/guetteur.log` relative to the current
working directory and also print logs to the console. The log file rotates at
5 MiB, retaining up to five previous files.

### Minimal PythonAnywhere web installation

The separate [web-only package](deploy/web/pyproject.toml) installs the WSGI
application and browsing dependencies without the full collector, AI, PDF, or
speech packages. It does not replace the main project manifest. On PythonAnywhere,
create a fresh environment with an available Python 3.11 or newer and install
from the repository root:

```bash
python3.11 -m venv ~/guetteur-web-venv
source ~/guetteur-web-venv/bin/activate
python -m pip install --no-cache-dir ./deploy/web
du -sh ~/guetteur-web-venv
```

For PostgreSQL, install `./deploy/web[postgres]` instead. Set the web app's
virtualenv path to `~/guetteur-web-venv` and configure its WSGI file, replacing
the example paths with your own:

```python
import os
os.environ["GUETTEUR_CONFIG"] = "/home/youruser/Guetteur/config.yaml"
os.environ["GUETTEUR_DB_URL"] = "sqlite:////home/youruser/Guetteur/guetteur_live.sqlite3"
from guetteur.wsgi import application
```

Reload the PythonAnywhere web app after installation or upgrades. Reinstall
`./deploy/web` after changing the source. Keep the existing environment until
the replacement is working. The configuration, database, and any audio files
must be deployed separately; browsing and the observation map use existing
data. Map tiles require network access. SQLite should be updated via a consistent
database backup, not by copying a live database without its WAL.

Document import, AI extraction/summarisation/translation, PDF export, and
Piper audio generation require additional dependencies and are not available
in this profile. The corresponding web actions may remain visible and report
that the feature is unavailable. Existing audio files and browser speech can
still be used. This package has no `guetteur` CLI; run ingestion, geocoding,
and other processing in a full installation. Use a separate virtualenv for
the full package, since both distributions contain the same Python modules.

## Image warehouse (first stage)

The separate [image source catalog](image_sources.json) lists search and archive
starting points, their access caveats, and the local warehouse paths. These are
discovery links, not automated collectors. Search results are not the original
source: record the original page and image URLs and check each site's access and
reuse terms before obtaining an image. An image's presence in a UAP archive does
not establish what it depicts.

Initialize the SQLite catalog and content-addressed image directory, optionally
with a clearly labeled synthetic 1-by-1 GIF placeholder:

```bash
guetteur images init --fake
guetteur images list
guetteur images show 1
```

By default the database is `image_data/catalog.sqlite3` and files are in
`image_data/images/`; both are ignored by Git. Paths in the JSON file are resolved
relative to that file, not the current working directory. Supply `--config path/to/image_sources.json`
to any `images` command to use another catalog. Back up the database **and** image
directory together.

Import a local file after obtaining it lawfully:

```bash
guetteur images import ./photo.jpg --source nuforc \
  --page-url 'https://example.org/case' \
  --image-url 'https://example.org/photo.jpg' \
  --metadata ./photo-metadata.json
guetteur images list
guetteur images show 1
```

The optional metadata file is a JSON object; preserve available details such as
photographer, observation date and place, case number, caption, rights and license,
and how the image was obtained. Use `--fake` on synthetic imports. Each import
records a separate observation, including the original filename, URLs, timestamp,
metadata and a snapshot of the configured source. Files are stored once by their
SHA-256 hash, even when discovered through multiple sources. This detects identical
bytes, not visually similar, edited or re-encoded copies. Re-importing an identical
file restores it if the stored copy is missing and reports a corrupted stored copy.
PNG, JPEG, GIF and WebP signatures are accepted; imports do not fully validate or
decode images. Treat downloaded files and metadata as untrusted.

The synthetic placeholder is explicitly marked as fake and is not a sighting.
Repeated imports, including repeated `init --fake` commands, record additional
observations. The catalog is separate from the existing document database; no images
are downloaded automatically, sent to a model, scored or reviewed in this first
stage. Vision-model analysis and manual curation remain future work.

## Commands

### Run the scheduled service and web interface

```bash
guetteur run
```

By default the daemon starts the web interface and summarizes and extracts pending
documents every 10 minutes, but it does **not** scan for new documents. Add `--scan`
to also fetch the enabled sources (using each source's interval, or the configured
default) and import the document library (hourly):

```bash
guetteur run --scan
```

Use `--no-web` to run the scheduled jobs without the interface:

```bash
guetteur run --no-web
```

### Fetch sources once

Fetch all configured sources:

```bash
guetteur fetch
```

Fetch only one source by its configured ID:

```bash
guetteur fetch aaro
```

Source scans wait at least five seconds between page, PDF, and YouTube transcript
requests, including across sources. The same interval applies to daemon scans.
Matching documents are saved as each one is fetched, so completed work remains
available if a scan is interrupted.

### Import curated documents (PDF or web pages)

Besides the monitored sources, you can add one-off documents (a report PDF, a
Wikipedia article, ...) listed in a dedicated YAML file, `documents.yaml` next to
`config.yaml`:

```yaml
documents:
  - title: Cometa Report EN
    source: cometa            # optional source id, defaults to library; max 100 characters
    kind: official            # free label, max 20 characters
    author: COMETA            # optional
    url: "https://archive.org/download/.../The%20Cometa%20Report.pdf"
  - title: Phoenix Lights
    kind: wikipedia
    url: https://en.wikipedia.org/wiki/Phoenix_Lights
    published_at: 1997-03-13  # optional, as are `tags: [..]`
```

```bash
guetteur import-docs                    # files/folders from `library:` in config.yaml
guetteur import-docs extra.yaml docs/   # explicit YAML files or folders (one file per document works too)
guetteur import-docs --refresh          # download already stored documents again
```

A file may hold a `documents:` list, a plain list, or a single entry. PDFs are detected
automatically and converted to text; other URLs are cleaned with trafilatura. Imported
documents use the specified `source` id, or `library` when omitted, are not filtered by
keywords, and then go through the normal summary and extraction steps. Documents already
stored are not downloaded again; for the same source, their title, author, kind and
date are updated and tags are merged. An explicit `source` reassigns existing versions
of the same URL, even if they were imported from another source. With `--refresh`, a
changed page is stored as a new version. A failing URL is reported and does not stop
the others.
Point `library:` in `config.yaml` at other files or folders (relative to the config
directory); `guetteur run` imports them at startup and then hourly.

### Import document collections

For Majestic Documents listing pages, add collections to `config.yaml`:

```yaml
document_collections:
  - type: majestic_documents
    pages:
      - https://majesticdocuments.com/documents/majestic-documents/documents-dated-prior-to-1948/
    kind: report
    source: MJ12_prior-to-1948
    tags: [majestic]
```

Run `guetteur import-collections` to import all configured collections, or
`guetteur import-collections --source MJ12_prior-to-1948` for one source ID.
To keep collections in a separate file, run
`guetteur import-collections -c path/to/collections.yaml`. The file is merged
over `config.yaml` (or `GUETTEUR_CONFIG`): its settings override the main
configuration, while omitted settings, including the database and keywords, are
inherited. An explicitly overridden relative database path is resolved from the
collection file's directory; an inherited path is resolved from the main config's
directory. `GUETTEUR_DB_URL` overrides both. The command displays the database it
will use before importing.
Use `--refresh` to download known PDFs again. These collections are imported
manually, not by the daemon. The source ID is assigned to new documents; an
already imported PDF retains its existing source ID, while each listing page's
description is stored separately and shown with a link to that page. Descriptions
do not replace PDF text or the generated summary. Re-importing updates changed
descriptions. When a PDF has no extractable text, its source description is used
as the document text for AI summary and entity extraction, and is labelled as
such on the document page. PDFs without text or a description still fail; OCR is
not currently performed. Check the source's terms before republishing descriptions.

### Summarize pending documents

```bash
guetteur summarise
```

Set the maximum number of documents to process in one run:

```bash
guetteur summarise --limit 5
```

Failed summaries remain eligible for retry, with a warning logged after three
attempts. Documents with fewer attempts are processed first.

### Translate summaries

```bash
guetteur translate                # French, documents without a translation yet
guetteur translate --limit 5
guetteur translate --force        # redo existing translations
```

Translates the title, summary, key points, claims and notes with the `summary` task's endpoint and model,
using the `prompts/translate.v1.md` prompt, and stores the result in the `translation` table (one row
per document and language; the language is chosen with `--lang`, but only `fr` is offered in the web
UI). Re-summarising a document deletes its translations. Not part of `guetteur run`: run it after
`summarise`.

### Extract observations

```bash
guetteur extract_observation
guetteur extract_observation --limit 25
guetteur extract_observation --force --limit 25
```

This independent, manually run task analyzes the complete text of each document
in chunks, without waiting for a summary. It uses
`prompts/extract-observation.v1.md` and the `tasks.extract_observation` settings
(see `config_example.yaml`). If no endpoint or model is specified it inherits
them from `tasks.extract`, then from the default LLM. `TIME_WAIT_SEC` applies
between calls. Set an appropriate endpoint and model before running it: document
text is sent to that provider.

On an article page, use **Extract observations** or **Re-extract observations**
to run this task for that article.
Previous observations are retained if extraction fails.

The `observation_extraction` table stores a JSON array per document, along with
status, attempts, model, prompt version, time and the last error. Each observation
contains a description, location, date, time, duration, witnesses,
characteristics and a purported supporting quotation. The `observation` table also
stores each observation separately, with searchable `country`, `city`,
`location_details`, `date`, `time`, `duration`, `observation`, and `evidence`
columns. `extraction_id` links it to `observation_extraction`, which identifies
the document. Existing observations are copied to this table when the database
is opened, without another LLM call. Witnesses and characteristics remain JSON
arrays. For example:

```sql
SELECT e.document_id, o.city, o.observation
FROM observation AS o
JOIN observation_extraction AS e ON e.id = o.extraction_id
WHERE o.country = 'France';
```

The prompt requests an exact
quotation, but the extractor does not verify it against the source text. Unknown
fields are null or empty arrays; the observations remain unverified claims. An empty array with
status `done` means the model found none. The document page displays the result;
`guetteur status` and `/status` show counts of pending, done and failed
documents. Failures remain eligible for retry, with a warning logged after three
attempts; documents with fewer attempts are processed first. `--force` also includes
completed documents; a failed retry retains any previously saved observations.
Check model output before relying on it.
This task does not run in the daemon, change entity extraction, or modify the
original documents.

### Geocode observation cities

This optional manual step resolves city and country names against local
[GeoNames data](https://www.geonames.org/export/), without sending observations
to a geocoding service. Download `cities1000.zip` and `countryInfo.txt` from
https://download.geonames.org/export/dump/ and extract the ZIP, then run:

```bash
guetteur geocode-observations --cities /path/to/cities1000.txt --countries /path/to/countryInfo.txt
```

Use `--limit 100` to process at most 100 unique locations. Results are stored in
the database's `geocode_cache` table and reused on later runs, including after
observation re-extraction. `--retry` rechecks ambiguous and not-found entries
against the supplied files; already matched entries remain unchanged. Backups
include the cache. This command does not run automatically.

Only observations with both a city and country are considered. Matching ignores
case and surrounding whitespace; the country must match a name, ISO2 or ISO3
code from `countryInfo.txt`. City names and alternate names are matched within
that country. Multiple matches are marked `ambiguous`, and missing matches are
marked `not_found`; neither receives coordinates. A single match is only an
approximate populated-place center, not a verified observation location. The
cities dataset excludes smaller places, and even a single match may be wrong;
check the original sources before drawing conclusions. GeoNames data is licensed
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and requires
attribution to GeoNames.

The Observations view shows matched observations on a world map above the table.
Markers at the same city center are grouped, and nearby locations are clustered;
select a marker to open its observations and source documents. The map uses all
observations, not just the current table page, and excludes locations without a
matched cache entry. The count compares mapped observations with the total number
of observations. Tiles are loaded from OpenStreetMap and require network access;
the tile provider receives the browser's tile requests and IP address.

### Run only the web interface

```bash
guetteur web
```

The host and port are read from the `web` section in `config.yaml`.

### Export a source summary to PDF

On the Source Summary page, choose **Export PDF** for a summary. The PDF preserves
Markdown chapters, includes summary metadata and an ordered **Original documents**
section with document titles, IDs, publication dates when known, and visible,
clickable original URLs. Missing documents are identified by ID. The selected
language is exported when a translation exists, without repeating the original;
otherwise the original is used. PDF rendering does not fetch external resources
from the summary text. In the exported summary, known citations such as
`[835]` or `[835, 836]` are followed by the document titles and clickable original
URLs; unknown IDs are left unchanged.

### Export the database to SQLite

```bash
guetteur savedb                      # writes exports/guetteur-<timestamp>.sqlite3
guetteur savedb -o backup.sqlite3    # or choose the file (it must not exist yet)
guetteur savedb --dir /path/to/dir   # or choose the directory
```

Copies every table (documents, summaries, entities, mentions, relations, source state) into a
standalone SQLite file, whatever the configured database is. The source database is only read,
never modified, so it is safe to run while the daemon is running. On Postgres the copy is taken
in a single consistent snapshot. Open the result with any SQLite tool.

### Export a static website

```bash
guetteur export-website ./public-site
```

Writes a static HTML/CSS/JavaScript site and `data.json` to the chosen directory.
It includes article summaries and scores, entities, relations, searchable article
and entity lists, detail pages and an interactive graph. Article full text and
database credentials are not exported. There are no edit or delete controls:
the site is a read-only snapshot. Re-run the command and publish the updated
directory to refresh it.

To publish with GitHub Pages, push the generated directory contents to the
repository/branch configured for Pages. Treat the JSON as public: it includes
article metadata, summaries, extracted entities, relation evidence quotes and
source URLs. Review it before publishing.

### Restore the database from a SQLite file

```bash
guetteur restoredb exports/guetteur-20261018-021500.sqlite3            # target must be empty
guetteur restoredb backup.sqlite3 --replace                            # overwrite (asks to confirm; -y skips)
```

Loads a file written by `savedb` (or `archive-reset`) into the configured database. By default it
refuses to run unless the target is empty, so it cannot clobber existing data by accident; with
`--replace` the current data is deleted first. The restore is a single transaction, so a failure
leaves the database unchanged. On Postgres the id sequences are reset afterwards so new rows
continue after the restored ones. Stop the daemon first for a clean result.

### Archive the database and start fresh

```bash
guetteur archive-reset
```

After confirmation, this writes the Guetteur tables to a timestamped SQLite
database under `archives/`, then clears those tables from the configured database.
Choose another archive directory with `--archive-dir`:

```bash
guetteur archive-reset --archive-dir /path/to/archives
```

Keep the archive files somewhere safe; this command is intended to clear the
current data set while preserving the old data for later analysis.

### Extract entities and relations

```bash
guetteur extract --limit 10          # add --force to redo processed documents
```

See [Entity and relation extraction](#entity-and-relation-extraction).

### Add inferred `IS_A` relations

```bash
guetteur add_is_a
```

The command sorts entity names from shortest to longest. For each longer name
that contains a shorter name, it adds an `IS_A` relation from the longer entity
to the shorter entity. For example, it adds `Encelade surface --IS_A--> Encelade`.
Generated relations are attached to the earliest document that mentions the
longer entity. Re-running the command does not create duplicates.

### Command help

```bash
guetteur --help
guetteur fetch --help
guetteur status
guetteur archive-reset --help
guetteur add_is_a --help
```

`guetteur status` checks the web service at the configured host and port, then runs a database
connectivity check and reports document, summary, entity and relation counts. Each successful
`/status` request records the caller IP and timestamp in the database; the IP is also written to
the main application log. The web service must be running.

Add `--debug` before a command to enable verbose DEBUG-level logs:

```bash
guetteur --debug run
guetteur --debug fetch aaro
```

## Configuration notes

- `endpoints.<name>.response_format` controls JSON mode: `auto` (default) tries
  `json_object`, falls back to `json_schema` (LM Studio, which rejects `json_object`)
  and finally to no constraint, remembering what works. Force one with `json_object`,
  `json_schema` or `none`. The same key works in the legacy `llm_*` profiles.
- `keywords` is the global list used both to filter collected items and to tag
  stored documents.
- Sources accept `max_items` to configure how many feed entries or linked pages
  to inspect. YouTube's default Atom feed contains at most 15 videos; setting
  `max_items` above 15 uses yt-dlp to list older uploads from the channel.
- `storage.url` selects the database. The `GUETTEUR_DB_URL` environment variable,
  when set, overrides the value in the config file.
- `web.main_page_limit` sets the maximum number of article cards shown on the
  main page (default: `20`).
- The selected `llm_*` profile's `base_url`, `model`, `system_prompt`, and
  `api_key_env` configure summarization.
- Sources can be disabled with `enabled: false`.
- Additional sources include GEIPAN, NASA UAP, NARCAP, SCU, and Metabunk. NUFORC
  is configured but disabled because its site currently returns HTTP 403 to the
  collector; set `enabled: true` for that source if access becomes available.


## Entity and relation extraction

`guetteur extract [--limit N] [--force]` (also scheduled every 10 minutes by `guetteur run`)
asks an LLM for a strict JSON graph per document: entities (PERSON, ORG, LOCATION, DATE,
OBSERVATION, OBJECT, PROGRAM, DOCUMENT, EVENT) and relations (WITNESSED, REPORTED, OCCURRED_AT,
TESTIFIED_BEFORE, ...). Output is validated: unknown types, predicates or ids are dropped, and a
relation is kept only if its `evidence` quote appears verbatim in the document. Entities are
merged across documents by type plus normalised name/alias. Browse them at `/entities`.

On the entities page, select two or more entities of the same type, choose the
target in the merge menu, and select **Merge selected**. The target's page combines
their documents and relations; the graph combines their nodes. The original entities
and references remain intact, with links stored separately in `entity_synonym`.
Remove an individual link from the target's **Synonyms** list to separate it again.
The `recalculate-entity` command requires these links to be removed first because it
rebuilds the entity table.

Summary and extraction track their state independently (`summary_status`, `extract_status`:
pending / done / failed / skipped), so either can be re-run. Each task can use its own
endpoint, model and prompt: URLs and key variables are defined once under `endpoints:`, and each entry under `tasks:` (`summary`, `extract`) picks an `endpoint`, `model` and `prompt` file in `config.yaml`; prompts live in
`prompts/` next to `config.yaml` (edit them freely) and the version is taken from the file name (`extract.v1.md`).
Failed entity extractions also remain eligible for retry, with a warning after
three attempts; documents with fewer attempts are processed first. Extraction
still respects the configured summary relevance threshold.

### Questions and answers

The `/qa` page searches summary embeddings and sends the question, matching
summaries, titles and source URLs to the LLM. It displays the generated answer
instead of the search results. If there are no matches, no LLM call is made.
Configure its endpoint, optional model override, prompt and maximum summary
context like the other tasks:

```yaml
tasks:
  rag:
    endpoint: local
    prompt: rag_prompt.md
    max_input_chars: 50000
```

`storage.rag.top_k` controls the number of matches; `max_input_chars` limits
their combined context, truncating it when necessary. The default prompt is
`prompts/rag_prompt.md`. The old `storage.rag.llm_*` Q&A settings are no longer
used; configure `tasks.rag` instead. The `/api/rag/qa` endpoint still accepts
`use_llm=false` for search-only clients and returns `rag_results`.

### LLM call log

Every LLM call appends a metadata line (task, model, document, latency, usage, errors) to
`llm_log` (default `logs/llm.jsonl`). Add the global `--llm-verbose` flag (or set
`GUETTEUR_LLM_VERBOSE=1`) to also record full requests and responses:

```bash
guetteur --llm-verbose extract --limit 5
```

The log can contain full article text; keep it out of version control.


## Web interface

`guetteur run` or `guetteur web` serves the UI (default `http://127.0.0.1:8000`). A dropdown in
the header switches between three sections:

- **Articles** (`/`): documents shown as cards in a two-column grid (one column on narrow
  screens). Sort by summary relevance (default; ties broken by date), by strangeness (👽 badge, with a minimum-strangeness filter) or by latest (publication
  date, falling back to fetch date), by published date only (undated last) or by fetched
  date. Filter by time window, source, minimum relevance, text
  search or topic. Each card shows the summary, extracted entities as type-labeled links
  (for example, `person: Jay Stratton`), and a Delete button; click a title for the
  document page with key points, claims, extracted entities and relations (with evidence
  quotes) and the full extracted text. A document not yet extracted shows an **Extract now**
  button (and **Re-extract** once done) that runs extraction immediately, ignoring the queue. Likewise **Summarise now** / **Re-summarise**
  redo the summary, relevance and strangeness (a failed re-summary keeps the previous one). The page footer lists each source's last run and errors.
  A language selector in the header (English / Français, kept in a cookie) shows the stored French translation of titles and summaries when one exists, else the original. The document page has a **Translate now** / **Re-translate** button that translates that summary immediately.
- **Entities & relations** (`/entities`): entities on the left (type, aliases, number of
  documents mentioning them) and relations on the right (subject, predicate, object, fact /
  claim / denial label, confidence, evidence quote and a link to the document). Filter by entity
  type, relation type or name; filtering by type or name also limits the relations to those
  involving the matching entities on the current page. Entity and relation lists show 50 items
  per page, with separate navigation. `/entity/{id}` shows
  one entity's relations and documents.

- **Graph** (`/graph`): an interactive [Cytoscape.js](https://js.cytoscape.org/) graph of the
  entities and relations (the library is vendored in `web/static/`, so no internet access is
  needed). Nodes are coloured by entity type and sized by the number of documents mentioning
  them. Edges are labelled with the predicate: solid for facts, dashed for claims, red for
  denials. Click a node for its details (entity page, re-centre on it) or an edge for the
  evidence quotes and source documents. Three scopes are available: the top-N most connected
  entities (filter by type, name or relation), one entity's neighbourhood (1-3 hops, via
  "Open in graph" on an entity page) and one document's relations ("view as graph" on a
  document page). The JSON behind it is at `/api/graph` (same query parameters: `entity`,
  `depth`, `doc`, `type`, `q`, `predicate`, `limit`).

Restart the daemon after upgrading to pick up template changes.

## Data model

![Database schema](docs/schema.png)

- `document`: one row per fetched page, PDF or video (unique on URL plus content hash), with
  independent `summary_status` and `extract_status` (pending / done / failed / skipped) and the
  attempt counts. Extraction also stores the model and prompt version used.
- `summary`: one per document; the LLM JSON is in `data`, and `relevance` (0-10) and `strangeness`
  (0-10, NULL for summaries made before it existed) are columns. Relevance says how important the
  item is; strangeness says how extraordinary the reported phenomenon is (huge objects, impossible
  movements or appearances), whatever the source's credibility.
- `translation`: translated summary of a document, unique on `document_id` plus `lang`; `data` holds the
  translated title, summary, key points, claims, strangeness reasons and credibility notes.
- `entity`: a canonical thing, unique on `type` plus normalised `key`, with `aliases`.
- `mention`: links a document to an entity; `attrs` holds per-document detail such as a
  sighting's date, shape or sensors.
- `relation`: subject, predicate and object entities found in a document, with the verbatim
  `evidence` quote, `confidence` and `asserted_as` (fact / claim / denial).

The `source_state` table (source health) is not shown in the diagram, nor is `translation`. Older databases are
migrated automatically on startup (new tables, such as `translation`, are created; `savedb`, `restoredb` and
`archive-reset` include them, and exports made before a table existed restore fine without it).
