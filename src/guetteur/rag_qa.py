"""RAG Q&A utilities - integrate RAG search with LLM for question answering."""

from __future__ import annotations
import logging
from typing import Optional
from sqlalchemy.orm import Session

from .rag import initialize_rag
from .config import Config
from .db import make_session_factory
from .llm.client import LLMClient

log = logging.getLogger("guetteur.rag_qa")


def query_rag_qa(
    cfg: Config,
    doc_session: Session,
    query: str,
    use_llm: bool = True,
    language: Optional[str] = None,
) -> dict:
    """
    Query RAG for documents and optionally use LLM to answer based on results.
    
    Args:
        cfg: Configuration object
        doc_session: SQLAlchemy session for document database
        query: User question/query
        use_llm: Whether to send RAG results to LLM for answering
        language: Optional language filter ("fr", "en", or None for both)
    
    Returns:
        Dict with keys:
            - query: The original query
            - rag_results: List of RAG search results
            - llm_response: LLM-generated answer (if use_llm=True and results exist)
            - error: Error message if any
    """
    result = {
        "query": query,
        "rag_results": [],
        "llm_response": None,
    }
    
    # Validate RAG is enabled
    if not cfg.storage.rag.enabled:
        result["error"] = "RAG is not enabled"
        return result
    
    # Search RAG
    try:
        rag_config = cfg.storage.rag.model_dump()
        RAGSession = make_session_factory(cfg.storage.rag_url or cfg.storage.url)
        
        with RAGSession() as rag_s:
            rag = initialize_rag(doc_session, rag_s, None, rag_config)
            rag_results = rag.search(query, language=language)
        
        result["rag_results"] = rag_results
        
        # Preserve search-only API requests and do not generate without sources.
        if not use_llm or not rag_results:
            return result
        
        result["llm_response"] = _get_llm_response(cfg, query, rag_results)
        
    except Exception as e:
        log.exception("Error in RAG Q&A")
        result["error"] = str(e)
    
    return result


def _get_llm_response(cfg: Config, query: str, rag_results: list[dict]) -> str:
    """Send retrieved summaries and their sources to the configured RAG task."""
    llm = LLMClient(cfg, "rag")
    max_context = llm.task.max_input_chars
    if max_context is None or max_context <= 0:
        raise ValueError("tasks.rag.max_input_chars must be positive")

    context_parts = []
    total_chars = 0
    separator = "\n\n---\n\n"
    for result in rag_results:
        header = (
            f"Title: {result.get('title', 'Unknown')}\n"
            f"Source: {result.get('url') or 'Unknown'}\n"
            f"Language: {result.get('language', 'unknown').upper()}\n"
            "Summary: "
        )
        remaining = max_context - total_chars - (len(separator) if context_parts else 0)
        if remaining <= len(header):
            break
        summary = result.get("summary", "")
        entry = header + summary[:remaining - len(header)]
        context_parts.append(entry)
        total_chars += len(entry) + (len(separator) if len(context_parts) > 1 else 0)
        if len(entry) < len(header) + len(summary):
            break

    if not context_parts:
        raise ValueError("tasks.rag.max_input_chars is too small to include a source and summary")

    context = separator.join(context_parts)
    answer = llm.chat_text(f"Question: {query}\n\nArticle summaries:\n\n{context}").strip()
    if not answer:
        raise ValueError("empty LLM response")
    return answer
