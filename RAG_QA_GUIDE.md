#  RAG Q&A: Chat with Your Data

> This historical guide describes the previous Q&A implementation. For current
> configuration and behavior, see [Questions and answers](README.md#questions-and-answers).

The "Q&A the Data" feature allows you to query your RAG-indexed articles using natural language questions and optionally receive AI-generated answers based on the retrieved documents.

## Overview

This feature combines two powerful capabilities:

1. **RAG Search**: Finds the most relevant articles based on semantic similarity to your question
2. **LLM Analysis** (optional): Sends the retrieved articles to an LLM for analysis and answer generation

## Features

- 🔍 **Natural Language Search**: Ask questions in plain English or French
- 📚 **Multi-Language Support**: Search both English and French articles or filter by language
- 💡 **AI-Powered Answers**: Optional LLM integration to generate answers based on retrieved articles
- 🎯 **Transparency**: Always shows which source articles were used for the answer
- ⚙️ **Configurable**: Full control over LLM model, context size, and system prompt

## Setup

### Prerequisites

1. RAG must be enabled and indexed in your Guetteur instance
   ```bash
   guetteur rag-build  # Build the RAG index from article summaries
   ```

2. For Q&A with LLM analysis, you need:
   - An LLM running locally (e.g., Ollama) or remote API access
   - The `openai` Python package (installed with Guetteur)

### Configuration

Add the following to your `config.yaml` under `storage.rag`:

```yaml
storage:
  url: sqlite:///guetteur_live.sqlite3
  rag_url: sqlite:///guetteur_live_vectors.db  # Optional: separate vector DB
  rag:
    # RAG settings (search configuration)
    enabled: true
    batch_size: 15
    min_similarity: 0.3
    top_k: 8
    embedding_model: "multilingual-e5-large"
    
    # RAG Q&A settings (chat interface)
    llm_enabled: true                    # Enable Q&A chat
    llm_endpoint: null                   # null = use default llm config
    llm_model: null                      # null = use endpoint's default
    llm_system_prompt: "You are a helpful assistant answering questions based on provided articles about UAP/UFO phenomena."
    llm_max_context_chars: 8000          # Max context from RAG results
    llm_top_results: 3                   # Number of articles to send to LLM
```

### Using an Alternative LLM Endpoint

If you want to use a different LLM endpoint than your default, you can configure it in the `endpoints:` section:

```yaml
endpoints:
  gpt4:
    base_url: "https://api.openai.com/v1"
    api_key_env: "OPENAI_API_KEY"
    model: "gpt-4"

storage:
  rag:
    llm_enabled: true
    llm_endpoint: "gpt4"      # Use the GPT-4 endpoint
    llm_model: null           # Use gpt-4 from the endpoint
```

## Usage

### Web Interface

1. Navigate to the **Q&A the Data** page in the web interface
2. Enter your question in the search box
3. Toggle **Include LLM analysis** to enable/disable AI answer generation
4. Optionally filter by language (English, Français, or both)
5. Click **Ask** to submit your question

The page will show:
- **Answer** (if LLM is enabled): AI-generated response based on the articles
- **Source Documents**: List of matching articles with similarity scores

### CLI

You can also use the existing CLI commands for RAG search:

```bash
# Search without LLM analysis
guetteur rag-search "your question here"

# Filter by language
guetteur rag-search "your question" --lang en
```

## Configuration Details

### `llm_enabled` (boolean)
- **Default**: `false`
- **Description**: Enables the Q&A chat interface and LLM analysis in the web UI

### `llm_endpoint` (string or null)
- **Default**: `null`
- **Description**: Which endpoint from the `endpoints:` section to use. If `null`, uses the default `llm:` configuration

### `llm_model` (string or null)
- **Default**: `null`
- **Description**: LLM model name. If `null`, uses the endpoint's default model

### `llm_system_prompt` (string)
- **Default**: `"You are a helpful assistant answering questions based on provided articles."`
- **Description**: System prompt given to the LLM. Customize for your use case

### `llm_max_context_chars` (integer)
- **Default**: `8000`
- **Description**: Maximum characters from RAG results to include in LLM context. Prevents oversized prompts

### `llm_top_results` (integer)
- **Default**: `3`
- **Description**: Number of top RAG results to send to the LLM. Recommended: 1-5

## Performance Considerations

1. **Search Performance**: RAG search is fast and uses local embeddings (no API calls)
2. **LLM Response Time**: LLM responses depend on:
   - Model size (larger models are slower but more capable)
   - Network latency (if using remote API)
   - System load
3. **Context Size**: Increasing `llm_max_context_chars` and `llm_top_results` will:
   - Provide more context to the LLM (better answers)
   - Increase response latency
   - Use more tokens (if using pay-per-token API)

## Troubleshooting

### "RAG is not enabled" error
- Ensure `storage.rag.enabled: true` in your config
- Run `guetteur rag-build` to index articles

### LLM responses not showing
- Check `llm_enabled: true` in config
- Verify your LLM is running and accessible
- Check the application logs for connection errors
- Try a simple test query first

### Slow LLM responses
- Reduce `llm_top_results` or `llm_max_context_chars`
- Use a faster/smaller LLM model
- Check your LLM server's performance

### Poor answer quality
- Adjust `llm_system_prompt` for better guidance
- Increase `llm_top_results` to give LLM more context
- Ensure your articles are well-summarized (better summaries = better answers)
- Try a more capable LLM model

## API Reference

### `/qa` (GET)
Web interface for the Q&A chat.

### `/api/rag/qa` (GET)
JSON API endpoint for Q&A queries.

**Parameters:**
- `q` (string, required): Your question
- `use_llm` (boolean, default: `true`): Include LLM analysis
- `lang` (string, optional): Language filter (`en`, `fr`, or empty for both)

**Response:**
```json
{
  "query": "What are non-human intelligences?",
  "rag_results": [
    {
      "document_id": 123,
      "language": "en",
      "title": "Article Title",
      "summary": "...",
      "similarity": 0.85,
      "url": "https://example.com"
    }
  ],
  "llm_response": "Based on the provided articles...",
  "error": null
}
```

## Examples

### Example 1: Enable Q&A with Ollama
```yaml
storage:
  rag:
    llm_enabled: true
    llm_model: "neural-chat"           # Ollama model
    llm_system_prompt: "Answer questions about UFO/UAP sightings concisely."
```

### Example 2: Use GPT-4 for Q&A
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
    llm_top_results: 5                 # GPT-4 can handle more context
    llm_max_context_chars: 12000
```

### Example 3: Conservative Q&A (fewer API calls, faster)
```yaml
storage:
  rag:
    llm_enabled: true
    llm_top_results: 1                 # Only 1 article
    llm_max_context_chars: 2000        # Small context
```

## Development Notes

The RAG Q&A feature is implemented in:
- **`src/guetteur/rag_qa.py`**: Core Q&A logic
- **`src/guetteur/web/app.py`**: Web endpoints
- **`src/guetteur/web/templates/qa.html`**: Frontend
- **`src/guetteur/config.py`**: Configuration schema

## Future Enhancements

Potential improvements for future versions:
- Chat history/conversation context
- Multi-turn conversations
- Result filtering by date range
- Citation links in LLM responses
- Streaming LLM responses
- Custom system prompts per user
- Usage analytics and cost tracking
