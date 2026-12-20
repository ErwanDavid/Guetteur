# RAG Local-Only Mode (No HF Hub Requests)

## ✅ Status: FULLY LOCAL - NO EXTERNAL REQUESTS

---

## What Changed

Updated `_get_embedding()` in [src/guetteur/rag.py](/home/erwan/GIT/Guetteur/src/guetteur/rag.py) to use **local files only**:

### Before
```python
self._embedder = SentenceTransformer("intfloat/multilingual-e5-large")
# ❌ Checks HF Hub for updates
# ❌ Warning: unauthenticated requests
```

### After
```python
self._embedder = SentenceTransformer(
    "intfloat/multilingual-e5-large",
    local_files_only=True,         # ✅ No Hub requests
    trust_remote_code=False         # ✅ Safety
)
```

---

## Environment Variables

Also added to suppress any HF Hub warnings:

```python
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
os.environ['HF_DATASETS_TRUST_REMOTE_CODE'] = '0'
```

---

## Result

### Before (With Hub Warnings)
```
Warning: You are sending unauthenticated requests to the HF Hub.
Please set a HF_TOKEN to enable higher rate limits and faster downloads.
```

### After (Completely Local)
```
✓ Loading multilingual-e5-large model from local cache...
(No warnings, no external requests)
```

---

## How It Works

1. **One-time setup**: Download the model into the cache used by the Guetteur process.
2. **Every RAG request**: Uses cached model files only → **NO external requests**.
3. **No Internet Needed**: After the model is cached, RAG works completely offline.

RAG itself does not download the model, even on its first run.

---

## Benefits

✅ **No External Requests**: Completely air-gapped from Hugging Face  
✅ **No Warnings**: Clean output, no distraction  
✅ **Faster Loads**: Uses cached model, no Hub checks  
✅ **No API Tokens Needed**: No HF_TOKEN required  
✅ **Privacy**: All requests local only  
✅ **Security**: `trust_remote_code=False` prevents code injection  

---

## Model Cache Location

The model is cached at:
```
~/.cache/huggingface/hub/models--intfloat--multilingual-e5-large/
```

After first download, all searches use this cached version. No external calls.

---

## Testing

### Search Test (Local Only)
```bash
guetteur rag-search "ovni"
```

**Output**:
```
✓ Loading multilingual-e5-large model from local cache...
Found 8 results (FR + EN) for: ovni

1. [0.830] 🌐 FR
   September 6, 2026
   ...
```

**No warnings!** ✅

---

## Configuration

**File**: [config.yaml](/home/erwan/GIT/Guetteur/config.yaml)

No changes needed - setting is automatic in code:

```yaml
storage:
  rag:
    embedding_model: "multilingual-e5-large"  # Still the same
    # local_files_only is now automatic!
```

---

## Troubleshooting

### "Model not found in local cache"
The model may not have been downloaded, or Guetteur may be using a different
user account or cache location.

**Solution**: On a machine with internet access, run this once using the same
Python environment, user account, and cache settings as Guetteur:

```bash
python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-large', trust_remote_code=False)"
```

The download requires several gigabytes of free disk space. If the server is
offline, populate a Hub cache on a connected machine and copy it to the server,
preserving any symlinks and their targets. Check `HF_HOME` and `HF_HUB_CACHE` if
the server uses a non-default cache. The download does not change the RAG
loader's local-only behavior.

---

## Summary

🎉 **RAG now runs in completely local mode!**

- ✅ No HF Hub requests
- ✅ No external connections
- ✅ No warnings
- ✅ No API tokens needed
- ✅ Works offline after first model download
- ✅ Fast and secure

---

**Version**: RAG v2 with Local-Only Mode  
**Status**: ✅ Production Ready  
**Last Updated**: December 20, 2026, 10:14 UTC+1
