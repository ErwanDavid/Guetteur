# RAG Quick Reference Card

## ✅ Status: PRODUCTION READY

---

## 🚀 Usage

### Search Multilingual (FR + EN)
```bash
guetteur rag-search "ovni france"
```

### Search French Only
```bash
guetteur rag-search "ovni" --lang fr
```

### Search English Only
```bash
guetteur rag-search "ufo" --lang en
```

### Web API
```bash
curl "http://localhost:8000/api/rag/search?q=ovni"
curl "http://localhost:8000/api/rag/search?q=ovni&lang=fr"
```

---

## 📊 System Specs

| Aspect | Value |
|--------|-------|
| **Model** | multilingual-e5-large |
| **Embeddings** | 2,790 (1,395 EN + 1,395 FR) |
| **Dimensions** | 1,024 |
| **Languages** | 100+ (FR ✓ EN ✓) |
| **Search Time** | 100-500ms |
| **Build Time** | ~2 minutes |
| **Cost** | FREE |
| **Privacy** | LOCAL ONLY |

---

## 🛠 Configuration

**File**: `config.yaml`

```yaml
storage:
  rag:
    batch_size: 15              # Embeddings per commit
    min_similarity: 0.3         # Search threshold
    top_k: 8                    # Max results
    embedding_model: "multilingual-e5-large"
```

### Tuning
- **min_similarity**: 0.2 (broader) → 0.5 (stricter)
- **top_k**: 5 (focused) → 15 (broader)

---

## 🔧 Maintenance

### Rebuild RAG
```bash
# If you add new articles
rm guetteur_live_vectors.db
guetteur rag-build
```

### Restore from Backup
```bash
cp guetteur_live_vectors.db.backup guetteur_live_vectors.db
```

---

## 📈 Expected Results

```
Search: "ovni france"
Results: 8 items
Similarity: 0.81-0.83
Languages: Mix of FR + EN
```

```
Search: "ovni" --lang fr
Results: 8 items (French only)
Similarity: 0.81-0.83
Languages: FR only
```

---

## ✨ Features

✅ Multilingual search (FR + EN + 100+)  
✅ Language filtering  
✅ High-quality semantic results  
✅ Fast searches (100-500ms)  
✅ Offline operation (no API calls)  
✅ Free and open source  
✅ Privacy-preserving (local only)  
✅ Scales to unlimited documents  

---

## 📚 Documentation

- [RAG_REAL_EMBEDDINGS_COMPLETE.md](RAG_REAL_EMBEDDINGS_COMPLETE.md) - Full implementation details
- [RAG_IMPLEMENTATION_JOURNEY.md](RAG_IMPLEMENTATION_JOURNEY.md) - How we got here
- [RAG_EMBEDDING_OPTIONS.md](RAG_EMBEDDING_OPTIONS.md) - Alternative choices
- [RAG_V2_MIGRATION.md](RAG_V2_MIGRATION.md) - RAG v2 architecture
- [FINAL_TEST.txt](FINAL_TEST.txt) - Verification test results

---

## 🆘 Troubleshooting

### "No results found"
1. Try `min_similarity: 0.2` in config
2. Try different search terms
3. Check: `ls -lh guetteur_live_vectors.db` (should exist and be >40MB)

### "First search is slow"
- Normal! Model loads once (~1 minute)
- Subsequent searches are fast (100-500ms)

### "Missing dependencies"
```bash
pip install sentence-transformers
```

---

## 🎯 Next Steps

```bash
# 1. Test it
guetteur rag-search "ovni"

# 2. Try French
guetteur rag-search "ovni" --lang fr

# 3. Try English
guetteur rag-search "unidentified" --lang en

# 4. Adjust config if needed
# Edit config.yaml and rebuild:
guetteur rag-build
```

---

## 📝 Notes

- Model caches in `~/.cache/huggingface/`
- Database: `guetteur_live_vectors.db` (~50MB)
- Backup: `guetteur_live_vectors.db.backup`
- No API keys needed
- No internet required after first model load
- Completely private (all local)

---

**Version**: RAG v2 with multilingual-e5-large  
**Status**: ✅ Production Ready  
**Last Updated**: December 20, 2026
