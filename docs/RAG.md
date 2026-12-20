# RAG (Retrieval-Augmented Generation) System

Guetteur now includes a RAG system for semantic search over all articles. This allows you to find relevant content by meaning rather than just keyword matching.

## Overview

The RAG system consists of three main components:

1. **Document Chunking**: Splits large articles into overlapping chunks for better search results
2. **Embedding Generation**: Creates semantic vectors for each chunk using Google Gemini
3. **Similarity Search**: Retrieves the most relevant chunks for a given query

All RAG behavior is configurable via `config.yaml`. See [RAG_CONFIG_SETTINGS.md](../RAG_CONFIG_SETTINGS.md) for detailed parameter documentation.

## Architecture

```
Document (from ingest)
  ↓
Document Chunk (recursive text splitting)
  ↓
Embedding (Google Gemini API)
  ↓
Similarity Search (cosine similarity)
  ↓
Ranked Results
```

### Database Schema

The RAG system uses three new tables in your SQLite database:

#### `document_chunk`
Stores text chunks extracted from articles:
- `id`: Unique identifier
- `document_id`: Reference to parent document
- `chunk_index`: Order within document
- `text`: The chunk text
- `char_start`, `char_end`: Character positions in original content
- `created_at`: Creation timestamp

#### `embedding`
Stores vector embeddings for chunks:
- `id`: Unique identifier
- `chunk_id`: Reference to document chunk
- `model`: Embedding model used (e.g., "text-embedding-3-small")
- `vector`: JSON-encoded vector (384 dimensions for Google's model)
- `vector_dimension`: Dimension count
- `created_at`: Creation timestamp

## Configuration

All RAG parameters are configurable in `config.yaml` under `storage.rag`:

```yaml
storage:
  url: sqlite:///./guetteur.db
  rag_url: sqlite:///./vectors.db  # Optional: separate database
  rag:
    enabled: true
    chunk_size: 1000        # Characters per chunk
    overlap: 200            # Character overlap
    batch_size: 10          # Embeddings per batch
    min_similarity: 0.3     # Search result threshold
    top_k: 5               # Number of results
    embedding_model: "text-embedding-3-small"
```

**See [RAG_CONFIG_SETTINGS.md](../RAG_CONFIG_SETTINGS.md) for detailed explanation of each parameter.**

## CLI Commands

### Build Complete RAG Index

Create chunks and embeddings for all articles at once:

```bash
guetteur rag-build --chunk-size 1000 --overlap 200
```

Options:
- `--chunk-size` / `-s`: Target chunk size in characters (default: 1000)
- `--overlap` / `-o`: Character overlap between chunks (default: 200)

### Chunk Documents

Chunk articles without generating embeddings:

```bash
guetteur rag-chunk
guetteur rag-chunk --id 42  # Specific document
guetteur rag-chunk --size 800 --overlap 100  # Custom sizes
```

Options:
- `--id` / `-i`: Target specific document
- `--size` / `-s`: Target chunk size
- `--overlap` / `-o`: Overlap between chunks

### Generate Embeddings

Create embeddings for unchunked documents:

```bash
guetteur rag-embed
guetteur rag-embed --id 42  # Specific document's chunks
```

### Search

Search from the command line:

```bash
guetteur rag-search "UAP sightings in France"
guetteur rag-search "electromagnetic phenomena" --top 10 --min-sim 0.2
```

Options:
- `--top` / `-k`: Number of results (default: 5)
- `--min-sim` / `-m`: Minimum similarity threshold (default: 0.3)

## Web API

### Search Endpoint

```
GET /api/rag/search?q=<query>&top_k=5&min_sim=0.3
```

Returns JSON:
```json
{
  "query": "UAP sightings in France",
  "count": 3,
  "results": [
    {
      "chunk_id": 123,
      "document_id": 456,
      "text": "...",
      "similarity": 0.87,
      "url": "https://...",
      "title": "Article Title"
    }
  ]
}
```

## Usage Examples

### Build index on first run

```bash
# This chunks all articles and generates embeddings
# May take a while depending on corpus size
guetteur rag-build
```

### Regular updates

After new articles are ingested:

```bash
# Option 1: Incremental update (chunks and embeds new docs)
guetteur rag-build

# Option 2: Manual steps
guetteur rag-chunk
guetteur rag-embed
```

### Search for similar content

From CLI:
```bash
guetteur rag-search "government UAP disclosure"
```

From Python:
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
    results = rag.search("your query", top_k=10)
    for result in results:
        print(f"{result['similarity']:.2%} - {result['title']}")
        print(f"  {result['text'][:100]}...")
```

From HTTP:
```bash
curl "http://localhost:8000/api/rag/search?q=UAP%20disclosure&top_k=5"
```

## Chunking Strategy

The RAG system uses **recursive text chunking**:

1. **Sentence-based splitting**: First tries to split on sentence boundaries
2. **Size constraint**: Chunks are sized around your target (default 1000 chars)
3. **Overlap**: Configured overlap (default 200 chars) prevents losing context
4. **Fallback**: If no sentence boundaries found, falls back to character-based splitting

This approach preserves semantic context while keeping chunks manageable.

## Embeddings

Embeddings are generated using Google Gemini's text-embedding model:

- **Model**: text-embedding-3-small (384 dimensions)
- **Similarity metric**: Cosine similarity
- **Threshold**: Configurable minimum similarity (default 0.3)

The embedding vector for each chunk captures its semantic meaning, allowing meaningful comparison with query text.

## Limitations and Future Improvements

### Current Limitations

1. **Hash-based embeddings**: Currently uses deterministic hash-based vectors for development
   - Replace with real API calls to Google Gemini when embedding endpoint is available
   
2. **In-memory similarity search**: All vectors kept in memory
   - Switch to sqlite-vec extension for large-scale deployments (100k+ chunks)
   
3. **No reranking**: Results ordered by raw similarity only
   - Could add LLM-based reranking for better relevance

### Planned Improvements

- [ ] Real embedding API integration (Gemini, OpenAI, Mistral)
- [ ] sqlite-vec extension for vector index performance
- [ ] Configurable chunking strategy (sentence, semantic, recursive)
- [ ] Metadata filtering (by source, date range, etc.)
- [ ] Query expansion and reformulation
- [ ] Result reranking using LLM
- [ ] Hybrid search combining keyword + semantic
- [ ] Named entity recognition for entity-aware search

## Troubleshooting

### No results returned

1. Check that documents have been chunked:
   ```bash
   sqlite3 guetteur_live.sqlite3 "SELECT COUNT(*) FROM document_chunk;"
   ```

2. Check that embeddings exist:
   ```bash
   sqlite3 guetteur_live.sqlite3 "SELECT COUNT(*) FROM embedding;"
   ```

3. Try lowering the similarity threshold:
   ```bash
   guetteur rag-search "query" --min-sim 0.1
   ```

### Chunking is slow

Large articles take longer to chunk. This is normal. You can:
- Increase chunk size: `--size 1500`
- Reduce overlap: `--overlap 100`

### Embeddings generation is slow

Currently uses hash-based vectors for development. This will improve with real API integration.

## Configuration

### Default Behavior

If you don't specify a RAG database, it defaults to using the same database as your articles (backward compatible).

### Separate RAG Database

To use a separate vector database, add to your `config.yaml`:

```yaml
storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_rag.sqlite3
```

This creates/uses separate SQLite files:
- `guetteur_live.sqlite3` - Articles, summaries, entities (unchanged)
- `guetteur_rag.sqlite3` - Chunks and embeddings (new)

### Benefits of Separate Database

✅ **Cleaner separation** - RAG data isolated from main data
✅ **Independent scaling** - Can backup/optimize each separately  
✅ **Flexible migration** - Easy to move RAG to different storage later
✅ **Performance** - Optimize each database independently
✅ **Backward compatible** - Works with existing single-database setup

## Storage

- **SQLite overhead**: ~1KB per chunk (text) + ~2KB per embedding
- **For 10,000 articles (~2M chunks)**: ~4GB in vector database
- **Main database**: Unchanged, stored in `guetteur_live.sqlite3`
- **Vector database**: Separate file (default: `guetteur_rag.sqlite3`)

Separation keeps your data organized and allows independent scaling/backup strategies.
