# RAG Embedding Implementation Guide

## Current Status: ⚠️ Placeholder Embeddings

The RAG system is built and working, but currently uses **hash-based placeholder embeddings**. These:
- ✅ Store correctly in the database
- ✅ Have the right structure (384 dimensions)
- ❌ Don't have semantic meaning
- ❌ Can't find similar documents

This was intentional for the v2 redesign - the architecture is correct but needs real embeddings.

---

## Solution: Choose Your Embedding Service

### Option 1: OpenAI Embeddings (Most Reliable)
**Pros:**
- Excellent quality, multilingual
- Well-tested, production-ready
- API key easy to get

**Cons:**
- Paid service ($$)
- Requires API key

**Setup:**
```python
def _get_embedding(self, text: str) -> list[float]:
    from openai import OpenAI
    
    client = OpenAI(api_key="your-key")
    response = client.embeddings.create(
        model="text-embedding-3-small",  # or text-embedding-3-large
        input=text
    )
    return response.data[0].embedding
```

---

### Option 2: Mistral Embeddings
**Pros:**
- Good quality, multilingual
- Competitive pricing
- European company (privacy-friendly)

**Cons:**
- Requires API key
- Less well-known than OpenAI

**Setup:**
```python
def _get_embedding(self, text: str) -> list[float]:
    from mistralai import Mistral
    
    client = Mistral(api_key="your-key")
    response = client.embeddings.create(
        model="mistral-embed",
        input=text
    )
    return response.data[0].embedding
```

---

### Option 3: Local Embeddings (Free, Private)
**Pros:**
- Free
- Private (no API calls)
- No dependencies on external services

**Cons:**
- Requires running model locally (slow first time)
- More setup needed
- Lower quality than commercial APIs

**Setup (using SentenceTransformers):**
```python
def _get_embedding(self, text: str) -> list[float]:
    from sentence_transformers import SentenceTransformer
    
    # Load once and cache
    if not hasattr(self, '_embedder'):
        self._embedder = SentenceTransformer("intfloat/multilingual-e5-large")
    
    embedding = self._embedder.encode(text, convert_to_tensor=False)
    return embedding.tolist()
```

Install: `pip install sentence-transformers`

---

### Option 4: Hugging Face API
**Pros:**
- Free tier available
- Good multilingual models
- Easy setup

**Cons:**
- Requires API key
- Free tier has rate limits

**Setup:**
```python
def _get_embedding(self, text: str) -> list[float]:
    from huggingface_hub import InferenceClient
    
    client = InferenceClient(api_key="your-key")
    embedding = client.feature_extraction(
        text,
        model="intfloat/multilingual-e5-large"
    )
    return embedding[0]
```

---

## Recommendation for Your Use Case

For a **French-focused system with potential cost sensitivity**:

### **Best: Option 3 (Local SentenceTransformers)**
- ✅ No API costs
- ✅ Private (all data local)
- ✅ Multilingual, FR-optimized
- ✅ Exactly the model mentioned in your config (`multilingual-e5-large`)
- ✅ Can scale to unlimited documents

**Cost:** One-time model download (~1 GB)  
**Latency:** ~200ms per embedding (cached after first load)

### **If you need production reliability: Option 1 (OpenAI)**
- More expensive but very reliable
- Better for real-time applications

### **If you want European privacy: Option 2 (Mistral)**
- Competitive quality
- GDPR-friendly

---

## Implementation Steps

### For Option 3 (Recommended):

1. **Install dependency:**
   ```bash
   pip install sentence-transformers
   ```

2. **Update [rag.py](/home/erwan/GIT/Guetteur/src/guetteur/rag.py) - Replace `_get_embedding()` method:**
   
   Around line 177-192, replace:
   ```python
   def _get_embedding(self, text: str) -> list[float]:
       """Get embedding for text using multilingual-e5-large model."""
       import hashlib
       # ... hash-based code ...
   ```
   
   With:
   ```python
   def _get_embedding(self, text: str) -> list[float]:
       """Get embedding for text using multilingual-e5-large model."""
       from sentence_transformers import SentenceTransformer
       
       # Load once and cache
       if not hasattr(self, '_embedder'):
           log.info("Loading multilingual-e5-large model (first time, ~30 seconds)...")
           self._embedder = SentenceTransformer("intfloat/multilingual-e5-large")
       
       # Encode text to embedding
       embedding = self._embedder.encode(text, convert_to_tensor=False)
       return embedding.tolist()
   ```

3. **Rebuild RAG (clears old embeddings):**
   ```bash
   rm guetteur_live_vectors.db
   guetteur rag-build
   ```

4. **Search (first search may be slow while model loads):**
   ```bash
   guetteur rag-search "ovni"
   guetteur rag-search "ovni" --lang fr
   ```

---

## Verification

After implementation, verify with:
```bash
# Should show results with scores > 0.3 (by default)
guetteur rag-search "ovni france"

# Should find French results
guetteur rag-search "ovni" --lang fr

# Check similarity scores
guetteur rag-search "unidentified flying object" --top 5
```

---

## Performance Notes

| Metric | Placeholder | Local (Option 3) | OpenAI (Option 1) |
|--------|------------|-----------------|------------------|
| **Cost** | Free | Free | $$ |
| **Privacy** | Local | Local | Sent to API |
| **Speed** | Instant | ~200ms | ~500ms |
| **Quality** | None (broken) | Excellent | Excellent |
| **Multilingual** | No | Yes (100+) | Yes (100+) |
| **Setup** | Done | 5 min | 10 min |

---

## Questions?

- Local model too slow? Use OpenAI or Mistral (faster API)
- Want free but reliable? Use local SentenceTransformers
- Want production-grade? Use OpenAI or Mistral with paid plans
- Want European privacy? Use Mistral

All options are drop-in replacements - just update `_get_embedding()` and rebuild!
