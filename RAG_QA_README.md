# RAG Q&A: Chat with Your Data

> This historical document describes the previous Q&A implementation. For
> current setup, see [Questions and answers](README.md#questions-and-answers).

A new **Q&A the Data** feature for Guetteur that enables natural language conversations with RAG-indexed articles using local semantic search and optional LLM-powered answers.

## 🎯 What is Q&A the Data?

**Q&A the Data** is an interactive web interface that lets you:
1. **Ask questions** about articles in your RAG database using natural language
2. **Get instant results** using local semantic search (fast, no API calls)
3. **Receive AI answers** optionally powered by your LLM of choice
4. **See source articles** with full transparency and similarity scores

It's a chat interface for your data - powered by RAG embeddings and LLMs.

## ✨ Features

- 🔍 **Semantic Search**: Find relevant articles using local embeddings (multilingual)
- 🤖 **AI-Powered Answers**: Optional LLM integration for intelligent responses
- 📚 **Full Transparency**: Always shows which articles were used
- 🌍 **Bilingual**: Search English + French simultaneously or filter by language
- ⚙️ **Fully Configurable**: Choose your LLM, adjust context size, customize prompts
- 🚀 **Fast**: RAG search is local (< 1 second), LLM response depends on model (2-10 seconds)
- 💰 **Cost-Effective**: RAG search is free (no API), LLM calls optional

## 🚀 Quick Start (5 Minutes)

### 1. Enable in Configuration
Edit `config.yaml`:
```yaml
storage:
  rag:
    llm_enabled: true
```

### 2. Build RAG Index
```bash
guetteur rag-build
```

### 3. Start Guetteur
```bash
guetteur web
```

### 4. Navigate
Open http://localhost:8000/qa

### 5. Ask Questions
Type a question like:
- "What are non-human intelligences?"
- "Recent UAP sightings in France"
- "Tell me about Roswell"

## 📖 Documentation

| Document | Purpose | Read Time |
|----------|---------|-----------|
| **[RAG_QA_QUICKSTART.md](RAG_QA_QUICKSTART.md)** | 5-minute setup guide | 5 min |
| **[RAG_QA_GUIDE.md](RAG_QA_GUIDE.md)** | Complete documentation | 15 min |
| **[RAG_QA_IMPLEMENTATION.md](RAG_QA_IMPLEMENTATION.md)** | Technical details | 20 min |
| **[RAG_QA_DOCUMENTATION_INDEX.md](RAG_QA_DOCUMENTATION_INDEX.md)** | Navigation guide | 5 min |
| **[CHANGELOG_RAG_QA.md](CHANGELOG_RAG_QA.md)** | Release notes | 10 min |

**Recommended reading order:**
1. This file (overview) - 2 minutes
2. [RAG_QA_QUICKSTART.md](RAG_QA_QUICKSTART.md) - 5 minutes
3. [RAG_QA_GUIDE.md](RAG_QA_GUIDE.md) - 15 minutes (optional for full details)

## ⚙️ Configuration

### Minimal Setup
```yaml
storage:
  rag:
    llm_enabled: true
```

### Full Configuration
```yaml
storage:
  rag:
    enabled: true                           # Ensure RAG is enabled
    llm_enabled: true                       # Enable Q&A
    llm_endpoint: null                      # null = use default llm
    llm_model: null                         # null = use endpoint's default
    llm_system_prompt: "You are a helpful assistant..."
    llm_max_context_chars: 8000             # Max chars from RAG results
    llm_top_results: 3                      # Number of articles per query
```

### Use GPT-4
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
    llm_top_results: 5                      # GPT-4 can handle more
```

## 🔗 Web Interface

### `/qa` - Chat Interface
Interactive web UI for asking questions.

### `/api/rag/qa` - JSON API
```bash
curl 'http://localhost:8000/api/rag/qa?q=What%20are%20non-human%20intelligences&use_llm=true'
```

**Parameters:**
- `q` (required): Your question
- `use_llm` (optional, default: true): Include LLM analysis
- `lang` (optional): Language filter (en/fr)

**Response:**
```json
{
  "query": "What are non-human intelligences?",
  "rag_results": [
    {
      "document_id": 123,
      "language": "en",
      "title": "Article About NHI",
      "summary": "...",
      "similarity": 0.87,
      "url": "https://source.com"
    }
  ],
  "llm_response": "Based on the provided articles, non-human intelligences refer to...",
  "error": null
}
```

## 🎯 Use Cases

### Research Assistant
Ask questions about your article database to quickly find relevant information and get summaries.

### Content Discovery
Discover connections and patterns across your collection of articles.

### Decision Support
Get quick answers with full source attribution for fact-checking.

### Learning Tool
Learn about topics through curated, sourced information.

## ⚡ Performance

| Operation | Speed | Notes |
|-----------|-------|-------|
| RAG Search | <1 second | Local embeddings, no API |
| LLM Response | 2-10 seconds | Depends on model |
| Total | 3-11 seconds | Search + LLM combined |

## 🔧 Customization

### Fast Q&A (Prioritize Speed)
```yaml
storage:
  rag:
    llm_top_results: 1
    llm_max_context_chars: 2000
```

### Quality Q&A (Prioritize Accuracy)
```yaml
storage:
  rag:
    llm_top_results: 5
    llm_max_context_chars: 12000
```

### Custom System Prompt
```yaml
storage:
  rag:
    llm_system_prompt: "You are an expert analyzing UFO/UAP phenomena. Answer concisely with references to the provided articles."
```

## ❓ Troubleshooting

### "RAG is not enabled"
Run `guetteur rag-build` and ensure `storage.rag.enabled: true`

### No LLM responses
1. Check if your LLM is running
2. Verify the endpoint URL in config
3. Ensure `storage.rag.llm_enabled: true`
4. Check logs: `tail -f logs/llm.json`

### Slow responses
Reduce `llm_top_results` or `llm_max_context_chars`

### Poor answer quality
- Increase `llm_top_results` to give LLM more context
- Adjust `llm_system_prompt` for better guidance
- Use a more capable LLM model

## 🛡️ Security

✓ Input validation (minimum query length)
✓ No API keys in logs
✓ Support for multiple isolated endpoints
✓ Error messages don't expose sensitive data

## 🔄 Backward Compatibility

✓ Feature is opt-in (disabled by default)
✓ No breaking changes to existing configs
✓ Existing features unaffected
✓ Safe to upgrade

## 📝 Files Created/Modified

**New Files:**
- `src/guetteur/rag_qa.py` - Core Q&A logic
- `src/guetteur/web/templates/qa.html` - Web interface
- `RAG_QA_GUIDE.md` - Full documentation
- `RAG_QA_QUICKSTART.md` - Quick start guide
- `RAG_QA_IMPLEMENTATION.md` - Technical docs
- `CHANGELOG_RAG_QA.md` - Release notes
- `RAG_QA_DOCUMENTATION_INDEX.md` - Navigation guide

**Modified Files:**
- `src/guetteur/config.py` - Added RAG LLM config
- `src/guetteur/web/app.py` - Added /qa page and /api/rag/qa endpoint
- `src/guetteur/web/templates/base.html` - Added navigation
- `config.yaml` - Added RAG Q&A settings
- `config.rag.example.yaml` - Added examples

## 🚀 Next Steps

1. **Quick Setup**: Follow [RAG_QA_QUICKSTART.md](RAG_QA_QUICKSTART.md) (5 minutes)
2. **Full Guide**: Read [RAG_QA_GUIDE.md](RAG_QA_GUIDE.md) for complete documentation
3. **Technical Details**: See [RAG_QA_IMPLEMENTATION.md](RAG_QA_IMPLEMENTATION.md) if needed
4. **Ask Questions**: Navigate to http://localhost:8000/qa

## 📚 Related Documentation

- [RAG_QUICKSTART.md](RAG_QUICKSTART.md) - RAG system overview
- [RAG_REAL_EMBEDDINGS.md](RAG_REAL_EMBEDDINGS.md) - Embedding details
- [README.md](README.md) - Guetteur project overview

## 💬 Support

For issues or questions:
1. Check the troubleshooting section of [RAG_QA_GUIDE.md](RAG_QA_GUIDE.md)
2. Review [RAG_QA_DOCUMENTATION_INDEX.md](RAG_QA_DOCUMENTATION_INDEX.md) for navigation
3. Test RAG separately: `guetteur rag-search "your query"`
4. Check logs: `tail -f logs/llm.json`

---

**Start with [RAG_QA_QUICKSTART.md](RAG_QA_QUICKSTART.md) for a 5-minute setup!**
