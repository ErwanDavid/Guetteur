# RAG Configuration Settings

**Last Updated**: December 19, 2024

This guide explains all configurable RAG parameters in `config.yaml`.

---

## Configuration Location

RAG settings are located under `storage.rag` in your `config.yaml`:

```yaml
storage:
  url: sqlite:///./guetteur.db
  rag_url: sqlite:///./vectors.db  # Optional: separate database
  rag:
    enabled: true
    chunk_size: 1000
    overlap: 200
    batch_size: 10
    min_similarity: 0.3
    top_k: 5
    embedding_model: "text-embedding-3-small"
```

---

## Configuration Options

### `enabled` (boolean)
**Default**: `true`

Enable or disable the RAG system entirely.

```yaml
storage:
  rag:
    enabled: true  # Set to false to disable RAG
```

**Use when**: You want to temporarily disable RAG without removing configuration.

---

### `chunk_size` (integer)
**Default**: `1000` characters  
**Range**: > 0

The target size (in characters) for each text chunk.

```yaml
storage:
  rag:
    chunk_size: 1000  # 1000 character chunks
```

**Implications**:
- **Smaller chunks** (500-800): More granular search, more chunks to store, potentially more noise
- **Medium chunks** (1000-2000): Balanced, recommended for most use cases
- **Larger chunks** (3000+): Fewer chunks, less granular search, faster indexing

**When to adjust**:
- Smaller for detailed search results
- Larger for faster indexing with fewer chunks
- Very small (<200) for precise sentence-level search

**Example - Detailed Search**:
```yaml
storage:
  rag:
    chunk_size: 500  # Smaller chunks for more precise results
    overlap: 100     # Smaller overlap for efficiency
```

**Example - Fast Indexing**:
```yaml
storage:
  rag:
    chunk_size: 2000  # Larger chunks, fewer total chunks
    overlap: 300      # Still maintain context
```

---

### `overlap` (integer)
**Default**: `200` characters  
**Range**: >= 0

Characters to repeat at the boundary between chunks (context preservation).

```yaml
storage:
  rag:
    overlap: 200  # 200 character overlap between chunks
```

**How it works**:
When splitting text, the last N characters of one chunk also appear at the start of the next.

This ensures:
- Context is preserved across chunk boundaries
- Semantic relationships don't get lost at breaks
- Search results include surrounding context

**Relationship with chunk_size**:
- Typically: `overlap = chunk_size / 5`
- Never exceed `chunk_size`
- Can be 0 (no overlap) but not recommended

**When to adjust**:
- **Increase overlap**: When losing context at boundaries (increase to 300-400)
- **Decrease overlap**: When storage is critical (decrease to 50-100)
- **Zero overlap**: Only if memory/storage is severely constrained

**Example - Maximum Context**:
```yaml
storage:
  rag:
    chunk_size: 1000
    overlap: 400   # 40% overlap = maximum context
```

**Example - Minimal Storage**:
```yaml
storage:
  rag:
    chunk_size: 1000
    overlap: 50    # 5% overlap = minimal redundancy
```

---

### `batch_size` (integer)
**Default**: `10` embeddings  
**Range**: > 0

Number of embeddings to process before database commit.

```yaml
storage:
  rag:
    batch_size: 10  # Commit every 10 embeddings
```

**Impact on performance**:
- **Smaller batch** (1-5): More commits = slower but more stable
- **Medium batch** (10-20): Balanced, recommended
- **Larger batch** (50+): Fewer commits = faster but more memory usage

**When to adjust**:
- **Increase** (20-50): When generating many embeddings (10k+)
- **Decrease** (1-5): On low-memory systems
- **For stability**: Use smaller batches

**Example - Large Scale Build**:
```yaml
storage:
  rag:
    batch_size: 50  # Optimize for 100k+ articles
```

**Example - Low Memory**:
```yaml
storage:
  rag:
    batch_size: 5   # Smaller batches for stability
```

---

### `min_similarity` (float)
**Default**: `0.3`  
**Range**: 0.0 to 1.0

Minimum similarity score (0-1) to include in search results.

```yaml
storage:
  rag:
    min_similarity: 0.3  # Require 30% similarity
```

**Similarity scale**:
- 1.0 = Identical text
- 0.7 = Very similar
- 0.5 = Somewhat related
- 0.3 = Loosely related (default)
- 0.0 = Any result

**When to adjust**:
- **Increase** (0.4-0.6): For stricter, more relevant results
- **Decrease** (0.1-0.2): For broader search, more results
- **Keep at 0.3**: For balanced general search

**Example - Strict Search**:
```yaml
storage:
  rag:
    min_similarity: 0.5  # Only highly similar results
    top_k: 3            # Even fewer results
```

**Example - Broad Search**:
```yaml
storage:
  rag:
    min_similarity: 0.1  # Include loosely related
    top_k: 10           # Return more options
```

---

### `top_k` (integer)
**Default**: `5` results  
**Range**: > 0

Maximum number of results to return per search.

```yaml
storage:
  rag:
    top_k: 5  # Return top 5 results
```

**Typical ranges**:
- 3-5: CLI/API quick results
- 10-20: Web application display
- 50+: Downstream processing/reranking

**When to adjust**:
- **Increase** (10-20): For web UI with pagination
- **Decrease** (1-3): For quick CLI feedback
- **For API**: Use moderate values (5-10)

**Example - Web Application**:
```yaml
storage:
  rag:
    top_k: 10  # Show top 10 results on web
```

**Example - CLI Tool**:
```yaml
storage:
  rag:
    top_k: 3   # Quick feedback for terminal
```

---

### `embedding_model` (string)
**Default**: `"text-embedding-3-small"`

Name of the embedding model to use.

```yaml
storage:
  rag:
    embedding_model: "text-embedding-3-small"
```

**Current state**:
- Currently uses hash-based deterministic vectors (placeholder)
- Ready for real API integration

**Future values** (when real API integrated):
- `"text-embedding-3-small"` - Recommended (1536 dimensions)
- `"text-embedding-3-large"` - Better quality (3072 dimensions, slower)
- `"mistral-embed"` - Alternative embedding model
- `"all-minilm-l6-v2"` - Lightweight local option

**Note**: This setting is currently informational; actual embedding generation will be implemented when API integration is added.

---

## Complete Configuration Examples

### Default (Recommended)
```yaml
storage:
  url: sqlite:///./guetteur.db
  rag:
    enabled: true
    chunk_size: 1000
    overlap: 200
    batch_size: 10
    min_similarity: 0.3
    top_k: 5
    embedding_model: "text-embedding-3-small"
```

### For Detailed Search
```yaml
storage:
  url: sqlite:///./guetteur.db
  rag_url: sqlite:///./vectors_detail.db
  rag:
    enabled: true
    chunk_size: 500      # Smaller chunks
    overlap: 100        # Still maintain context
    batch_size: 10
    min_similarity: 0.4  # Stricter matching
    top_k: 3           # Fewer results, more relevant
    embedding_model: "text-embedding-3-small"
```

### For Large Scale (10k+ articles)
```yaml
storage:
  url: postgresql://user:pass@db/guetteur
  rag_url: postgresql://user:pass@db/guetteur_vectors
  rag:
    enabled: true
    chunk_size: 1500    # Larger chunks = fewer total
    overlap: 300        # Still good context
    batch_size: 50      # Faster processing
    min_similarity: 0.3
    top_k: 10          # Return more options
    embedding_model: "text-embedding-3-small"
```

### For Web Application
```yaml
storage:
  url: sqlite:///./guetteur.db
  rag_url: sqlite:///./vectors.db
  rag:
    enabled: true
    chunk_size: 800     # Balance between results and relevance
    overlap: 150
    batch_size: 15
    min_similarity: 0.25  # Broader results for discovery
    top_k: 15          # Support pagination
    embedding_model: "text-embedding-3-small"
```

### For CLI Tool
```yaml
storage:
  url: sqlite:///./guetteur.db
  rag:
    enabled: true
    chunk_size: 1000
    overlap: 200
    batch_size: 10
    min_similarity: 0.35  # Stricter for focused results
    top_k: 3           # Quick output
    embedding_model: "text-embedding-3-small"
```

### For Memory-Constrained System
```yaml
storage:
  url: sqlite:///./guetteur.db
  rag:
    enabled: true
    chunk_size: 800     # Smaller chunks = fewer concurrent chunks
    overlap: 50        # Minimal overlap
    batch_size: 5      # Smaller batches = less memory
    min_similarity: 0.3
    top_k: 5
    embedding_model: "text-embedding-3-small"
```

---

## Usage in Commands

All configuration is **automatic**. Commands use settings from `config.yaml`:

```bash
# Uses chunk_size, overlap from config
guetteur rag-build

# Uses batch_size from config
guetteur rag-embed

# Uses top_k, min_similarity from config
guetteur rag-search "query"

# API endpoint also uses config
curl "http://localhost:8000/api/rag/search?q=query"
```

No command-line overrides needed; configuration is centralized in `config.yaml`.

---

## Performance Tuning Guide

### Slow Indexing?
```yaml
storage:
  rag:
    chunk_size: 1500      # Larger chunks = fewer chunks = faster
    overlap: 250
    batch_size: 30        # Process more before commit
```

### Slow Search?
1. Database is too large - consider sqlite-vec extension
2. Use larger `chunk_size` to reduce total chunks
3. Increase `min_similarity` to skip low-scoring results

```yaml
storage:
  rag:
    min_similarity: 0.4   # Skip marginal results
    top_k: 5             # Return fewer results
```

### High Memory Usage?
```yaml
storage:
  rag:
    chunk_size: 800       # Smaller chunks in memory
    batch_size: 5         # Process fewer at once
    overlap: 100          # Less duplication
```

### Low Quality Results?
```yaml
storage:
  rag:
    chunk_size: 500       # Smaller chunks = more precise
    min_similarity: 0.2   # Include more candidates
    top_k: 10            # Return more options
```

---

## Reconfiguration Workflow

1. **Edit config.yaml**:
   ```yaml
   storage:
     rag:
       chunk_size: 1500  # Change from 1000
   ```

2. **Rebuild index**:
   ```bash
   guetteur rag-build
   ```
   This will:
   - Delete old chunks with old settings
   - Create new chunks with new settings
   - Regenerate embeddings

3. **Verify**:
   ```bash
   guetteur rag-search "test query"
   ```

---

## Impact Summary

| Setting | Affects | Increase | Decrease |
|---------|---------|----------|----------|
| chunk_size | Storage, Search Speed | ↑ Speed, ↓ Precision | ↓ Speed, ↑ Precision |
| overlap | Storage | ↑ Context, ↑ Size | ↓ Size, ↓ Context |
| batch_size | Build Speed | ↑ Speed, ↑ Memory | ↓ Memory, ↓ Speed |
| min_similarity | Result Count | ↓ Results, ↑ Relevance | ↑ Results, ↓ Relevance |
| top_k | Display | More results | Fewer results |
| embedding_model | Quality | Better (slower) | Faster (less accurate) |

---

## Default Behavior

If you don't specify RAG settings in `config.yaml`, defaults are used:

```python
RAG(
    enabled=True,
    chunk_size=1000,
    overlap=200,
    batch_size=10,
    min_similarity=0.3,
    top_k=5,
    embedding_model="text-embedding-3-small"
)
```

These defaults are suitable for most use cases.

---

## Troubleshooting

### "No results found"
- Lower `min_similarity` (e.g., 0.2 instead of 0.3)
- Increase `top_k` to see more results
- Check that `rag-build` has been run

### "Too many irrelevant results"
- Raise `min_similarity` (e.g., 0.4 instead of 0.3)
- Lower `top_k` to fewer results
- Reduce `chunk_size` for more precise chunks

### "Build is slow"
- Increase `chunk_size` (fewer chunks to process)
- Increase `batch_size` (batch process embeddings)

### "High memory usage during build"
- Decrease `chunk_size`
- Decrease `batch_size`
- Decrease `overlap`

### "Search results not covering edge cases"
- Decrease `min_similarity` to include marginal matches
- Increase `top_k` to return more options
- Decrease `chunk_size` to find exact phrase chunks

---

## Related Documentation

- [RAG_QUICKSTART.md](RAG_QUICKSTART.md) - Getting started
- [docs/RAG.md](docs/RAG.md) - Full RAG documentation
- [RAG_REFERENCE.md](RAG_REFERENCE.md) - Command reference
- [docs/RAG_CONFIG.md](docs/RAG_CONFIG.md) - Database configuration

---

**Version**: 1.0  
**Status**: Complete  
Last Updated: December 19, 2024
