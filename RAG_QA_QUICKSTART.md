# RAG Q&A Quick Start

> This historical quick start describes the previous Q&A implementation. For
> current setup, see [Questions and answers](README.md#questions-and-answers).

Get the Q&A chat interface running in 5 minutes.

## 1. Enable RAG Q&A in config.yaml

Edit your `config.yaml` and find the `storage.rag` section. Set:

```yaml
storage:
  rag:
    enabled: true                    # Ensure RAG is enabled
    llm_enabled: true                # Enable Q&A chat
    llm_top_results: 3               # Number of articles to send to LLM
```

## 2. Build the RAG Index

If you haven't already, build the RAG index from your articles:

```bash
guetteur rag-build
```

This creates embeddings for all article summaries. It runs once and can take a few minutes depending on your article count.

## 3. Ensure LLM is Running

Make sure your LLM is accessible:

**For Ollama (local):**
```bash
ollama serve  # In one terminal
# App will connect to http://localhost:11434/v1
```

**For other services:** Ensure your LLM endpoint is configured in `config.yaml` under `llm:` or `endpoints:`

## 4. Start Guetteur

```bash
guetteur web
```

Navigate to http://localhost:8000/qa

## 5. Ask Your First Question

Type a question like:
- "What are non-human intelligences?"
- "Recent UAP sightings in France"
- "Tell me about Roswell"

The interface will:
1. Search for matching articles using RAG
2. Send the top results to your LLM
3. Display both the AI answer and source articles

## Customization

### Use a Different LLM Model

In `config.yaml`:

```yaml
storage:
  rag:
    llm_enabled: true
    llm_model: "neural-chat"         # Ollama: use different model
```

### Adjust Answer Quality

```yaml
storage:
  rag:
    llm_top_results: 5               # Give LLM more context (slower but better)
    llm_max_context_chars: 12000     # More character budget
    llm_system_prompt: "You are an expert analyzing UFO/UAP phenomena. Answer concisely with references to the provided articles."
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
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "RAG is not enabled" | Run `guetteur rag-build` and ensure `storage.rag.enabled: true` |
| No LLM responses | Ensure LLM is running, check logs, verify `llm_enabled: true` |
| Slow responses | Reduce `llm_top_results` or use a faster/smaller model |
| Poor answers | Increase `llm_top_results`, adjust `llm_system_prompt` |

## Next Steps

- Read [RAG_QA_GUIDE.md](RAG_QA_GUIDE.md) for complete documentation
- Use the CLI: `guetteur rag-search "your query"`
- Check logs for performance insights: `tail -f logs/llm.json`
