# RAG System Architecture

## Data Flow Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                    GUETTEUR RAG SYSTEM                          │
└─────────────────────────────────────────────────────────────────┘

                        INPUT: ARTICLES
                              │
                              ▼
                    ┌──────────────────┐
                    │  Document        │
                    │  (content_text)  │
                    └──────────────────┘
                              │
                    PHASE 1: CHUNKING
                    (rag-chunk CLI)
                              │
                              ▼
                    ┌──────────────────┐
                    │ DocumentChunk    │
                    │ ├─ text          │
                    │ ├─ chunk_index   │
                    │ ├─ char_start    │
                    │ └─ char_end      │
                    └──────────────────┘
                    (~1000 chars each)
                              │
                    PHASE 2: EMBEDDING
                    (rag-embed CLI)
                              │
                              ▼
                    ┌──────────────────┐
                    │ Embedding        │
                    │ ├─ vector (384d) │
                    │ ├─ model         │
                    │ └─ created_at    │
                    └──────────────────┘
                    (Google Gemini API)
                              │
                    PHASE 3: SEARCH
                    (rag-search CLI)
                              │
                    Query → Vector ──┐
                                     │
                        Cosine Similarity
                        with all chunks
                                     │
                              ▼
                    Top-K Results ───→ Ranked by similarity
```

## Database Schema

```
                    ┌─────────────────────────────┐
                    │      document               │
                    ├─────────────────────────────┤
                    │ id (PK)                     │
                    │ source_id                   │
                    │ url                         │
                    │ title                       │
                    │ content_text                │
                    │ ... (other fields)          │
                    └────────────┬────────────────┘
                                 │ 1
                                 │
                                 │ N
                    ┌────────────▼────────────┐
                    │  document_chunk        │
                    ├────────────────────────┤
                    │ id (PK)                │
                    │ document_id (FK) ──────┼─→ document
                    │ chunk_index            │
                    │ text                   │
                    │ char_start             │
                    │ char_end               │
                    │ created_at             │
                    └────────────┬────────────┘
                                 │ 1
                                 │
                                 │ 1
                    ┌────────────▼────────────┐
                    │  embedding             │
                    ├────────────────────────┤
                    │ id (PK)                │
                    │ chunk_id (FK) ─────────┼─→ document_chunk
                    │ model                  │
                    │ vector (JSON)          │
                    │ vector_dimension       │
                    │ created_at             │
                    └────────────────────────┘
```

## Processing Pipeline

```
STAGE 1: INGESTION (Existing Guetteur)
┌───────────────────────────────────┐
│ guetteur fetch/ingest             │
│ → Articles fetched from sources   │
│ → Stored in document table        │
│ → content_text populated          │
└───────────────────────────────────┘
                 │
                 ▼
STAGE 2: CHUNKING (guetteur rag-chunk)
┌───────────────────────────────────┐
│ Recursive Text Splitting:         │
│ 1. Split by sentences             │
│ 2. Group into ~1000 char chunks   │
│ 3. Add 200 char overlap           │
│ 4. Store in document_chunk        │
└───────────────────────────────────┘
                 │
                 ▼
STAGE 3: EMBEDDING (guetteur rag-embed)
┌───────────────────────────────────┐
│ Vector Generation:                │
│ 1. For each chunk                 │
│ 2. Call embedding API (Gemini)    │
│ 3. Get 384-dim vector             │
│ 4. Store in embedding table       │
└───────────────────────────────────┘
                 │
                 ▼
STAGE 4: SEARCH (guetteur rag-search)
┌───────────────────────────────────┐
│ Semantic Search:                  │
│ 1. User enters query              │
│ 2. Generate query vector          │
│ 3. Calculate cosine similarity    │
│ 4. Sort by relevance              │
│ 5. Return top-k results           │
└───────────────────────────────────┘
```

## Command Flow

```
guetteur rag-build
    │
    ├─→ rag_chunk()
    │       └─→ RAGSystem.chunk_and_store_document()
    │           ├─→ chunk_text()
    │           └─→ Save to document_chunk table
    │
    └─→ rag_embed()
            └─→ RAGSystem.generate_embeddings()
                ├─→ Fetch chunks without embeddings
                ├─→ Call LLMClient._get_embedding()
                └─→ Save to embedding table

guetteur rag-search "query"
    │
    └─→ rag_search()
            └─→ RAGSystem.search()
                ├─→ Generate query embedding
                ├─→ Fetch all embeddings
                ├─→ Calculate cosine_similarity()
                ├─→ Filter by min_similarity
                └─→ Return sorted results
```

## API Endpoints

```
Web API (FastAPI)
│
└─→ GET /api/rag/search
        Parameters:
        ├─ q (required): Query string
        ├─ top_k: Number of results (default 5)
        └─ min_sim: Similarity threshold (default 0.3)
        
        Returns:
        {
            "query": "...",
            "count": N,
            "results": [
                {
                    "chunk_id": int,
                    "document_id": int,
                    "text": str,
                    "similarity": float,
                    "url": str,
                    "title": str
                }
            ]
        }
```

## Performance Characteristics

```
Operation          | Time        | Notes
─────────────────────────────────────────────────────────
Chunk 100 docs     | ~30-60s     | Depends on article size
Embed 100 chunks   | ~10-30s     | API calls dominant cost
Search (100k chunks) | ~100-500ms | O(n) comparison
Memory per chunk   | ~1KB        | text + metadata
Memory per embedding | ~2KB      | 384 floats as JSON
```

## Configuration Points

```
Tunable Parameters:

1. Chunking
   ├─ chunk_size: 500-2000 chars (default 1000)
   └─ overlap: 50-500 chars (default 200)

2. Search
   ├─ top_k: 1-100 results (default 5)
   ├─ min_similarity: 0.0-1.0 (default 0.3)
   └─ embedding_model: "text-embedding-3-small" (Gemini)

3. Processing
   ├─ batch_size: for embedding generation
   └─ timeout: LLM API timeouts
```

## Scaling Considerations

```
Current Setup (SQLite):
├─ ✓ Suitable for: 1-100k documents
├─ ✓ No external services
├─ ✓ Single database file
└─ ⚠ Limitations: O(n) search, in-memory similarity

Future Optimization (sqlite-vec):
├─ Indexed vector search
├─ Faster similarity computation
└─ ✓ Suitable for 100k-1M+ documents

Enterprise Scale (Dedicated Vector DB):
├─ Replace with: Milvus, Weaviate, Pinecone
├─ Separate embedding generation service
└─ ✓ Suitable for 1M+ documents
```
