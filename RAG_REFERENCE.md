# RAG System - Quick Reference Card

## Configuration

```yaml
# Option 1: Same database (default, backward compatible)
storage:
  url: sqlite:///guetteur_live.sqlite3

# Option 2: Separate database (recommended)
storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_rag.sqlite3
```

## Commands

### Setup
```bash
# Build complete index (chunks + embeddings)
guetteur rag-build

# Or step by step
guetteur rag-chunk --size 1000 --overlap 200
guetteur rag-embed
```

### Search
```bash
# CLI search
guetteur rag-search "query terms"
guetteur rag-search "query" --top 10 --min-sim 0.2

# API search
curl "http://localhost:8000/api/rag/search?q=query&top_k=5"

# Python
from guetteur.rag import initialize_rag
from guetteur.db import make_session_factory
from guetteur.config import load_config
from guetteur.llm.client import LLMClient

cfg = load_config("config.yaml")
docs_sess = make_session_factory(cfg.storage.url)
rag_sess = make_session_factory(cfg.storage.rag_url or cfg.storage.url)
llm = LLMClient(cfg)

with docs_sess() as ds, rag_sess() as rs:
    rag = initialize_rag(ds, rs, llm)
    results = rag.search("query", top_k=5)
```

## Database Schema

### DocumentChunk Table
```
document_chunk:
  id              INTEGER PRIMARY KEY
  document_id     INTEGER FOREIGN KEY (document.id)
  chunk_index     INTEGER          -- order within document
  text            TEXT             -- chunk content
  char_start      INTEGER          -- position in original
  char_end        INTEGER          -- position in original
  created_at      DATETIME         -- creation time
```

### Embedding Table
```
embedding:
  id              INTEGER PRIMARY KEY
  chunk_id        INTEGER UNIQUE FOREIGN KEY (document_chunk.id)
  model           VARCHAR(100)     -- embedding model name
  vector          TEXT             -- JSON-encoded vector
  vector_dimension INTEGER          -- 384 for text-embedding-3-small
  created_at      DATETIME         -- creation time
```

## Options

### Chunking
```bash
guetteur rag-chunk
  --size 500-2000        # chunk size in characters (default 1000)
  --overlap 50-500       # overlap between chunks (default 200)
  --id <doc_id>          # chunk specific document
```

### Embedding
```bash
guetteur rag-embed
  --id <doc_id>          # embed chunks from specific document
```

### Search
```bash
guetteur rag-search "query"
  --top <k>              # number of results (default 5)
  --min-sim <0.0-1.0>    # similarity threshold (default 0.3)
```

## Performance Guide

### For Small Corpus (< 1,000 articles)
```bash
# Default settings work fine
guetteur rag-build
```

### For Medium Corpus (1,000-10,000 articles)
```bash
# Increase chunk size for faster processing
guetteur rag-build --chunk-size 1500 --overlap 150
```

### For Large Corpus (10,000+ articles)
```bash
# Use separate database to manage size
# Add to config.yaml:
# storage:
#   rag_url: sqlite:///guetteur_rag.sqlite3

# Increase chunk size more
guetteur rag-build --chunk-size 2000 --overlap 100

# Or build incrementally
for doc_id in {1..1000}; do
  guetteur rag-chunk --id $doc_id
done
guetteur rag-embed
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| No results | Lower `--min-sim` to 0.1; check if indexed with `sqlite3 guetteur_rag.sqlite3 "SELECT COUNT(*) FROM embedding;"` |
| Slow search | Reduce search to fewer results; use separate database |
| Database locked | Ensure only one RAG command running; use separate DB to avoid contention |
| Out of memory | Use larger chunk size; limit results |
| Wrong results | Try different query terms; adjust `--min-sim` threshold |

## Inspection

### Check index status
```bash
# Count chunks
sqlite3 guetteur_rag.sqlite3 "SELECT COUNT(*) FROM document_chunk;"

# Count embeddings
sqlite3 guetteur_rag.sqlite3 "SELECT COUNT(*) FROM embedding;"

# Documents with chunks
sqlite3 guetteur_rag.sqlite3 "
  SELECT d.id, d.title, COUNT(c.id) chunks, COUNT(e.id) embeddings
  FROM document_chunk c
  JOIN document d ON d.id = c.document_id
  LEFT JOIN embedding e ON c.id = e.chunk_id
  GROUP BY d.id ORDER BY chunks DESC LIMIT 10;
"
```

### Check database size
```bash
# Main database
sqlite3 guetteur_live.sqlite3 ".size"

# RAG database
sqlite3 guetteur_rag.sqlite3 ".size"
```

## Backup & Restore

```bash
# Backup both databases
cp guetteur_live.sqlite3 guetteur_live.backup.sqlite3
cp guetteur_rag.sqlite3 guetteur_rag.backup.sqlite3

# Restore
cp guetteur_live.backup.sqlite3 guetteur_live.sqlite3
cp guetteur_rag.backup.sqlite3 guetteur_rag.sqlite3

# Full backup
tar czf guetteur-backup-$(date +%Y%m%d).tar.gz guetteur_*.sqlite3
```

## Common Workflows

### Build Index from Scratch
```bash
guetteur rag-build --chunk-size 1000
# Takes 5-30 min depending on corpus size
```

### Add New Documents to Index
```bash
# After running guetteur fetch, automatically index new docs:
guetteur rag-chunk
guetteur rag-embed
# Or all at once:
guetteur rag-build
```

### Search Interactively
```bash
while true; do
  read -p "Query> " query
  guetteur rag-search "$query"
done
```

### Export Search Results
```bash
guetteur rag-search "query" > results.txt
# Or via API:
curl "http://localhost:8000/api/rag/search?q=query" | jq . > results.json
```

## Environment Variables

```bash
# LLM API key (for embeddings)
export GOOGLE_API_KEY="your-key-here"
export MISTRAL_API_KEY="your-key-here"
export OPENAI_API_KEY="your-key-here"

# Config file location
guetteur rag-search "query" --config /path/to/config.yaml
```

## Documentation

- **Full guide**: [docs/RAG.md](docs/RAG.md)
- **Configuration**: [docs/RAG_CONFIG.md](docs/RAG_CONFIG.md)
- **Architecture**: [docs/RAG_ARCHITECTURE.md](docs/RAG_ARCHITECTURE.md)
- **Quick start**: [RAG_QUICKSTART.md](RAG_QUICKSTART.md)
- **Implementation**: [IMPLEMENTATION_RAG.md](IMPLEMENTATION_RAG.md)
- **Database separation**: [SEPARATE_DATABASE_CHANGES.md](SEPARATE_DATABASE_CHANGES.md)

## API Response Format

```json
{
  "query": "search query",
  "count": 3,
  "results": [
    {
      "chunk_id": 123,
      "document_id": 456,
      "text": "Chunk text here...",
      "similarity": 0.87,
      "url": "https://source.com/article",
      "title": "Article Title"
    }
  ]
}
```

---

**Version**: 1.0  
**Last Updated**: 2024  
**Compatibility**: Guetteur 0.1+
