# RAG Configuration Guide

This guide shows how to configure the RAG system for separate vector storage.

## Default Configuration

If you don't specify a RAG database, everything uses the same SQLite file:

```yaml
storage:
  url: sqlite:///guetteur_live.sqlite3
  # rag_url is optional; defaults to same as url
```

This works fine and is backward compatible with existing setups.

## Recommended Configuration

For better organization, use a separate vector database:

```yaml
storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_rag.sqlite3
```

This creates two databases:
- **guetteur_live.sqlite3** (~100MB-1GB): Articles, summaries, entities, translations
- **guetteur_rag.sqlite3** (~1-50GB depending on scale): Text chunks and embeddings

## PostgreSQL Configuration (Future)

If you're using PostgreSQL for the main database, you can keep RAG in SQLite or use PostgreSQL for both:

```yaml
storage:
  url: postgresql+psycopg://user:pass@localhost:5432/guetteur
  rag_url: sqlite:///guetteur_rag.sqlite3  # Keep RAG in SQLite
```

Or both in PostgreSQL:

```yaml
storage:
  url: postgresql+psycopg://user:pass@localhost:5432/guetteur
  rag_url: postgresql+psycopg://user:pass@localhost:5432/guetteur_rag
```

## Migration Path

### From Single Database to Separate

If you already have RAG data in your single database:

1. Update config to use separate database:
   ```yaml
   storage:
     url: sqlite:///guetteur_live.sqlite3
     rag_url: sqlite:///guetteur_rag.sqlite3
   ```

2. Rebuild RAG index (this will migrate data automatically):
   ```bash
   guetteur rag-build
   ```

3. The new database file `guetteur_rag.sqlite3` will be created with all chunks and embeddings

### From Separate Back to Single

If you want to consolidate:

1. Update config back to single database:
   ```yaml
   storage:
     url: sqlite:///guetteur_live.sqlite3
   ```

2. Rebuild RAG index:
   ```bash
   guetteur rag-build
   ```

3. Can optionally delete the separate `guetteur_rag.sqlite3` file

## Relative vs Absolute Paths

Use relative paths (relative to config.yaml location):

```yaml
storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_rag.sqlite3
```

Or absolute paths:

```yaml
storage:
  url: sqlite:////home/user/guetteur/guetteur_live.sqlite3
  rag_url: sqlite:////home/user/guetteur/guetteur_rag.sqlite3
```

## Environment-Specific Configuration

### Development

```yaml
storage:
  url: sqlite:///./dev.sqlite3
  rag_url: sqlite:///./dev_rag.sqlite3
```

### Production

```yaml
storage:
  url: postgresql+psycopg://prod_user:${DB_PASSWORD}@db.example.com:5432/guetteur_prod
  rag_url: sqlite:////data/guetteur_rag/prod.sqlite3
```

## Backup Strategy

With separate databases, you can backup independently:

### Backup main database only (small, frequent)
```bash
cp guetteur_live.sqlite3 backups/guetteur_live.$(date +%Y%m%d).sqlite3
```

### Backup RAG database (large, less frequent)
```bash
cp guetteur_rag.sqlite3 backups/guetteur_rag.$(date +%Y%m%d).sqlite3
```

### Full backup
```bash
tar czf backup-$(date +%Y%m%d).tar.gz guetteur_*.sqlite3
```

## Performance Tuning

### For large RAG databases (50GB+)

Increase SQLite performance settings in code or via PRAGMA:

```bash
# Check current settings
sqlite3 guetteur_rag.sqlite3 "PRAGMA cache_size; PRAGMA page_size;"

# Optimize for large datasets
sqlite3 guetteur_rag.sqlite3 << EOF
PRAGMA cache_size = -64000;  -- 64MB cache
PRAGMA page_size = 4096;
PRAGMA synchronous = NORMAL;
VACUUM;
EOF
```

## Troubleshooting

### "No such table: document_chunk"

The RAG database hasn't been created yet. Run:
```bash
guetteur rag-build
```

### "Database is locked"

Multiple processes trying to access RAG database. Solution:
- Use separate `rag_url` to avoid contention
- Ensure only one `guetteur rag-*` command running at a time
- For PostgreSQL, increase max connections

### Slow search performance

If RAG database is very large:
1. Check database size: `sqlite3 guetteur_rag.sqlite3 ".tables"`
2. Consider rebuilding with larger chunk size: `guetteur rag-build --size 1500`
3. Future: Use sqlite-vec extension for indexed search

## Full Example Config

```yaml
keywords:
  - UFO
  - UAP
  - extraterrestrial

storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_rag.sqlite3
  llm_log: logs/llm.json

web:
  host: 0.0.0.0
  port: 8000

# ... rest of config ...
```

For more details, see [docs/RAG.md](../docs/RAG.md) and [RAG_QUICKSTART.md](../RAG_QUICKSTART.md).
