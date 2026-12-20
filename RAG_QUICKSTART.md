# RAG Quick Start Guide

Get semantic search over your articles in 2 minutes.

## Installation

No additional dependencies needed! RAG uses your existing SQLite and LLM setup.

## First Run: Build the Index

```bash
# This chunks all articles and generates embeddings (takes 5-30 min depending on corpus size)
guetteur rag-build
```

That's it! Your RAG index is now ready.

## Search

### From Command Line

```bash
guetteur rag-search "government UAP disclosure"
guetteur rag-search "electromagnetic phenomena" --top 10
```

### From Web Browser

```
http://localhost:8000/api/rag/search?q=UAP%20sightings&top_k=5
```

Returns JSON:
```json
{
  "query": "UAP sightings",
  "count": 3,
  "results": [
    {
      "similarity": 0.87,
      "title": "Article Title",
      "text": "Chunk of relevant text...",
      "url": "https://source.com/article"
    }
  ]
}
```

### From Python

```python
from guetteur.rag import RAGSystem, initialize_rag
from guetteur.llm.client import LLMClient
from guetteur.db import make_session_factory
from guetteur.config import load_config

cfg = load_config("config.yaml")
Session = make_session_factory(cfg.storage.url)
llm = LLMClient(cfg)

with Session() as s:
    rag = initialize_rag(s, llm)
    results = rag.search("your query", top_k=5)
    
    for result in results:
        print(f"{result['similarity']:.0%} - {result['title']}")
```

## Incremental Updates

After new articles are fetched, update the index:

```bash
# Option 1: Full rebuild (safest)
guetteur rag-build

# Option 2: Manual incremental
guetteur rag-chunk
guetteur rag-embed
```

## Customize

### Chunk Size

Control how text is split (larger = broader context):

```bash
guetteur rag-build --chunk-size 1500 --overlap 150
```

Options:
- Smaller (500): More precise, more chunks
- Default (1000): Balanced
- Larger (2000): More context, fewer chunks

### Search Sensitivity

Adjust how selective the search is:

```bash
guetteur rag-search "query" --min-sim 0.2  # Lenient (more results)
guetteur rag-search "query" --min-sim 0.5  # Strict (fewer results)
```

Default: 0.3 (good balance)

## Examples

### Question Answering

```bash
# Find relevant context for a question
guetteur rag-search "What is the latest government disclosure about UAPs?"
```

### Topic Discovery

```bash
# Find articles about specific topics
guetteur rag-search "electromagnetic phenomena UAP sightings"
```

### Similarity Search

```bash
# Find articles similar to a given text
guetteur rag-search "military pilot eyewitness account"
```

## Status Check

```bash
# Check how many chunks you have
sqlite3 guetteur_live.sqlite3 "SELECT COUNT(*) FROM document_chunk;"

# Check embeddings
sqlite3 guetteur_live.sqlite3 "SELECT COUNT(*) FROM embedding;"

# Check by document
sqlite3 guetteur_live.sqlite3 "
  SELECT d.id, d.title, COUNT(c.id) as chunks, COUNT(e.id) as embeddings
  FROM document d
  LEFT JOIN document_chunk c ON d.id = c.document_id
  LEFT JOIN embedding e ON c.id = e.chunk_id
  GROUP BY d.id
  ORDER BY chunks DESC
  LIMIT 20;
"
```

## Performance Tips

**For large corpus (100k+ documents):**
1. Build incrementally: chunk a few thousand, embed, then more
2. Use larger chunk size (1500+) to reduce total chunks
3. Run at off-peak times (chunking/embedding can be CPU intensive)

**For searches:**
- Specific queries work better than very broad ones
- Use 2-5 key terms for best results
- Adjust `--min-sim` if you're not getting results

## Troubleshooting

| Problem | Solution |
|---------|----------|
| No results | Lower `--min-sim` to 0.1; check chunk/embedding counts |
| Slow search | Temporarily reduce top_k; consider indexing (future) |
| Memory issues | Use smaller `--chunk-size` (500) or build incrementally |
| Wrong results | Try different query terms; higher `--min-sim` for precision |

## What's Happening Behind the Scenes

1. **Chunking**: Articles split into ~1000 char overlapping pieces
2. **Embedding**: Each chunk converted to 384-dimensional vector
3. **Search**: Query vector compared to all chunk vectors
4. **Ranking**: Results sorted by cosine similarity

## Full Documentation

For detailed information, see [docs/RAG.md](docs/RAG.md)

Enjoy semantic search! 🚀
