# RAG Configuration Quick Reference

**Last Updated**: December 19, 2024

Quick guide to configuring RAG in `config.yaml`.

---

## Basic Setup

```yaml
storage:
  url: sqlite:///./guetteur.db
  rag:
    chunk_size: 1000
    overlap: 200
    batch_size: 10
    min_similarity: 0.3
    top_k: 5
```

---

## Configuration Parameters

| Parameter | Default | Type | Purpose |
|-----------|---------|------|---------|
| `enabled` | `true` | bool | Enable/disable RAG |
| `chunk_size` | 1000 | int | Characters per chunk |
| `overlap` | 200 | int | Overlap between chunks |
| `batch_size` | 10 | int | Embeddings per commit |
| `min_similarity` | 0.3 | float | Minimum result score (0-1) |
| `top_k` | 5 | int | Maximum results |
| `embedding_model` | "text-embedding-3-small" | str | Model name |

---

## Common Configurations

### For Most Users (Balanced)
```yaml
rag:
  chunk_size: 1000
  overlap: 200
  batch_size: 10
  min_similarity: 0.3
  top_k: 5
```

### For Detailed Results
```yaml
rag:
  chunk_size: 500
  overlap: 100
  min_similarity: 0.4
  top_k: 3
```

### For Large Scale (10k+ articles)
```yaml
rag:
  chunk_size: 1500
  overlap: 300
  batch_size: 50
  top_k: 10
```

### For Memory-Constrained Systems
```yaml
rag:
  chunk_size: 800
  overlap: 50
  batch_size: 5
```

---

## Impact of Each Parameter

### `chunk_size`
- **Smaller** (500): More precise, more chunks, slower search
- **Larger** (2000): Faster, fewer chunks, less precise

### `overlap`
- **Smaller** (50): Less storage, less context
- **Larger** (400): More storage, better context

### `batch_size`
- **Smaller** (5): More stable, slower
- **Larger** (50): Faster, needs more memory

### `min_similarity`
- **Lower** (0.1): More results, less relevant
- **Higher** (0.5): Fewer results, more relevant

### `top_k`
- **Lower** (1-3): Quick results
- **Higher** (10-20): More options

---

## To Use Configuration

1. **Edit** `config.yaml`:
   ```yaml
   storage:
     rag:
       chunk_size: 1000
   ```

2. **Run** commands (all use config automatically):
   ```bash
   guetteur rag-build           # Uses chunk_size from config
   guetteur rag-search "query"  # Uses top_k, min_similarity from config
   ```

---

## Examples

**Fine-tune search results** (fewer, better):
```yaml
rag:
  chunk_size: 500      # Smaller chunks
  min_similarity: 0.4  # Stricter matching
  top_k: 3            # Fewer results
```

**Optimize for speed** (more chunks, faster indexing):
```yaml
rag:
  chunk_size: 2000     # Larger chunks
  batch_size: 50       # Faster batches
```

**Optimize for storage** (minimize database size):
```yaml
rag:
  chunk_size: 1000
  overlap: 50          # Minimal overlap
  batch_size: 10
```

---

## See Also

- [RAG_CONFIG_SETTINGS.md](RAG_CONFIG_SETTINGS.md) - Detailed parameter guide
- [RAG_QUICKSTART.md](RAG_QUICKSTART.md) - Getting started
- [docs/RAG.md](docs/RAG.md) - Full documentation

---

**All settings automatically applied to**:
- `guetteur rag-build`
- `guetteur rag-chunk`
- `guetteur rag-embed`
- `guetteur rag-search`
- `GET /api/rag/search`
