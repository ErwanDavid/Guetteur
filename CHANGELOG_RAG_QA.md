# RAG Q&A Feature - Changelog Entry

## Version: Next Release

### New Features

#### 🎯 Q&A the Data - Chat Interface with RAG

Added a new web-based question-answering feature that lets users query the RAG-indexed articles with natural language questions and receive AI-generated answers.

**Features:**
- 💬 Web UI chat interface at `/qa` with intuitive query submission
- 🔍 Semantic search using local RAG embeddings (no external API calls for search)
- 🤖 Optional LLM integration for AI-powered answer generation
- 📚 Full transparency - always shows source articles used for answers
- 🌍 Bilingual support - search both English and French articles
- ⚙️ Fully configurable - customize LLM endpoint, model, context size, and system prompt
- 📱 JSON API endpoint `/api/rag/qa` for programmatic access

**Configuration:**
New settings under `storage.rag`:
- `llm_enabled` - Enable/disable Q&A feature (default: false)
- `llm_endpoint` - LLM endpoint to use (default: null, uses main llm config)
- `llm_model` - Model name override (default: null)
- `llm_system_prompt` - Custom system prompt for the LLM
- `llm_max_context_chars` - Max characters from RAG to send to LLM (default: 8000)
- `llm_top_results` - Number of RAG results to send to LLM (default: 3)

**Usage:**
1. Enable in config: `storage.rag.llm_enabled: true`
2. Build RAG index: `guetteur rag-build`
3. Navigate to: `http://localhost:8000/qa`
4. Ask your questions!

**Documentation:**
- `RAG_QA_GUIDE.md` - Complete documentation
- `RAG_QA_QUICKSTART.md` - 5-minute quick start
- `RAG_QA_IMPLEMENTATION.md` - Technical implementation details

**Examples:**

Basic setup (uses default LLM):
```yaml
storage:
  rag:
    llm_enabled: true
```

With GPT-4:
```yaml
endpoints:
  gpt4:
    base_url: "https://api.openai.com/v1"
    api_key_env: "OPENAI_API_KEY"
    model: "gpt-4"

storage:
  rag:
    llm_enabled: true
    llm_endpoint: "gpt4"
    llm_top_results: 5
    llm_max_context_chars: 12000
```

**API:**
```
GET /api/rag/qa?q=<query>&use_llm=<true/false>&lang=<en/fr>
```

Returns JSON with:
- `query` - Original query
- `rag_results` - List of matching articles with similarity scores
- `llm_response` - AI-generated answer (if enabled and successful)
- `error` - Error message if any

**Breaking Changes:**
None - feature is opt-in, all defaults are backward compatible

**Files Changed:**
- `src/guetteur/config.py` - Added RAG Q&A configuration
- `src/guetteur/web/app.py` - Added /qa page and /api/rag/qa endpoint
- `src/guetteur/web/templates/base.html` - Added navigation menu option
- `src/guetteur/web/templates/qa.html` - New Q&A interface template
- `src/guetteur/rag_qa.py` - New module with Q&A logic
- `config.yaml` - Updated with RAG Q&A settings

**Tests:**
- Configuration schema validation
- Python syntax validation
- API endpoint error handling
- Frontend form validation

**Performance:**
- RAG search: <1 second (local embeddings)
- LLM response: 2-10 seconds (depends on model)
- Total: ~3-11 seconds per question

**Known Limitations:**
- No conversation history (each query is independent)
- No result pagination (shows top N results)
- LLM responses depend on model quality and context

**Future Enhancements:**
- Multi-turn conversation support
- Streaming responses
- Usage analytics
- Custom system prompts per user/role
- Result filtering by date/source

---

### Related Commands

- `guetteur rag-build` - Build/update RAG index from summaries
- `guetteur rag-search` - CLI tool for RAG queries (unchanged)

### Upgrade Notes

**For Existing Installations:**

1. The feature is disabled by default (`llm_enabled: false`)
2. No action required - existing functionality unchanged
3. To enable: Set `storage.rag.llm_enabled: true` in config.yaml
4. Run `guetteur rag-build` if RAG index not already created
5. Restart Guetteur and navigate to http://localhost:8000/qa

**Configuration Migration:**

If upgrading from previous version:
1. Add RAG Q&A section to your `config.yaml` (copy from example)
2. All settings have sensible defaults
3. No breaking changes to existing configs

### Verification

To verify the feature is working:

1. Enable in config: `llm_enabled: true`
2. Start Guetteur: `guetteur web`
3. Navigate to: http://localhost:8000/qa
4. Test query in browser
5. Check logs for any errors: `tail -f logs/llm.json`
