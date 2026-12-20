"""
RAG (Retrieval-Augmented Generation) module for Guetteur - v2.
Builds embeddings from article summaries (FR + EN) instead of chunking full text.
"""

from __future__ import annotations
import os
import json
import logging
import math
from sqlalchemy.orm import Session
from sqlalchemy import and_

from guetteur.db import Document, SummaryEmbedding, Summary, Translation, utcnow

# Disable HF Hub warnings for local-only operation
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
os.environ['HF_DATASETS_TRUST_REMOTE_CODE'] = '0'

log = logging.getLogger("guetteur.rag")


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    
    dot_product = sum(x * y for x, y in zip(a, b))
    mag_a = math.sqrt(sum(x * x for x in a))
    mag_b = math.sqrt(sum(y * y for y in b))
    
    if mag_a == 0 or mag_b == 0:
        return 0.0
    
    return dot_product / (mag_a * mag_b)


class RAGSystem:
    """RAG system for embedding and querying article summaries."""
    
    def __init__(
        self,
        doc_session: Session,
        rag_session: Session,
        llm_client = None,
        config: dict | None = None,
    ):
        """Initialize RAG system for summaries.
        
        Args:
            doc_session: SQLAlchemy session for document database
            rag_session: SQLAlchemy session for RAG/vector database
            llm_client: Unused (kept for backward compatibility)
            config: RAG configuration dict with keys:
                    batch_size, min_similarity, top_k, embedding_model
        """
        self.doc_session = doc_session
        self.rag_session = rag_session
        self.llm_client = llm_client
        
        # Apply configuration with defaults
        self.batch_size = config.get("batch_size", 10) if config else 10
        self.min_similarity = config.get("min_similarity", 0.3) if config else 0.3
        self.top_k = config.get("top_k", 5) if config else 5
        self.embedding_model = config.get("embedding_model", "multilingual-e5-large") if config else "multilingual-e5-large"
    
    def build_summaries_index(self) -> int:
        """
        Build RAG index from article summaries.
        Creates embeddings for each summary in both FR and EN.
        
        Returns:
            Number of embeddings created
        """
        created_count = 0
        
        # Find all documents with summaries
        docs_with_summary = self.doc_session.query(Document).join(Summary).all()
        
        if not docs_with_summary:
            log.info("No documents with summaries found")
            return 0
        
        log.info(f"Building RAG index from {len(docs_with_summary)} article summaries")
        
        for doc_idx, doc in enumerate(docs_with_summary, 1):
            created = self._embed_document_summaries(doc)
            created_count += created
            
            if doc_idx % 10 == 0:
                log.info(f"  Processed {doc_idx}/{len(docs_with_summary)} documents ({created_count} embeddings)")
            
            # Batch commit
            if created_count % self.batch_size == 0:
                self.rag_session.commit()
                log.debug(f"Committed {created_count} embeddings")
        
        self.rag_session.commit()
        log.info(f"Created {created_count} total embeddings from summaries")
        return created_count
    
    def _embed_document_summaries(self, doc: Document) -> int:
        """
        Create embeddings for a document's summaries (FR + EN).
        
        Returns:
            Number of embeddings created for this document
        """
        created = 0
        
        # Check if document already has embeddings
        existing = self.rag_session.query(SummaryEmbedding).filter(
            SummaryEmbedding.document_id == doc.id
        ).count()
        
        if existing > 0:
            log.debug(f"Document {doc.id} already has {existing} embeddings, skipping")
            return 0
        
        # Get the original summary
        if doc.summary and doc.summary.data and "summary" in doc.summary.data:
            original_summary = doc.summary.data["summary"]
            # Detect language from language of the article/summary
            lang = "en"  # Default to English
            if doc.summary.prompt_version and "fr" in doc.summary.prompt_version.lower():
                lang = "fr"
            
            # Create embedding for original summary
            vector = self._get_embedding(original_summary)
            embedding = SummaryEmbedding(
                document_id=doc.id,
                language=lang,
                summary_text=original_summary,
                model=self.embedding_model,
                vector=json.dumps(vector),
                vector_dimension=len(vector),
            )
            self.rag_session.add(embedding)
            created += 1
            log.debug(f"Added {lang} embedding for doc {doc.id}")
        
        # Get translations (FR and EN)
        translations = self.doc_session.query(Translation).filter(
            and_(
                Translation.document_id == doc.id,
                Translation.lang.in_(["fr", "en"]),
                Translation.data != None
            )
        ).all()
        
        for trans in translations:
            if "summary" in trans.data:
                summary_text = trans.data["summary"]
                
                # Check if we already have this language
                existing_lang = self.rag_session.query(SummaryEmbedding).filter(
                    and_(
                        SummaryEmbedding.document_id == doc.id,
                        SummaryEmbedding.language == trans.lang
                    )
                ).first()
                
                if existing_lang:
                    log.debug(f"Document {doc.id} already has {trans.lang} embedding, skipping")
                    continue
                
                vector = self._get_embedding(summary_text)
                embedding = SummaryEmbedding(
                    document_id=doc.id,
                    language=trans.lang,
                    summary_text=summary_text,
                    model=self.embedding_model,
                    vector=json.dumps(vector),
                    vector_dimension=len(vector),
                )
                self.rag_session.add(embedding)
                created += 1
                log.debug(f"Added {trans.lang} embedding for doc {doc.id}")
        
        return created
    
    def _get_embedding(self, text: str) -> list[float]:
        """
        Get embedding for text using multilingual-e5-large model (local only).
        
        Uses sentence-transformers for local, private embeddings.
        No API calls, no HF Hub requests, no cost, supports 100+ languages including French.
        """
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            log.error("sentence-transformers not installed. Install with: pip install sentence-transformers")
            raise
        
        # Load model once and cache it (local files only, no Hub requests)
        if not hasattr(self, '_embedder'):
            log.info("Loading multilingual-e5-large model from local cache...")
            # local_files_only=True prevents any HF Hub requests
            # trust_remote_code=False is safe for this model
            self._embedder = SentenceTransformer(
                "intfloat/multilingual-e5-large",
                local_files_only=True,
                trust_remote_code=False
            )
        
        # Encode text to embedding
        embedding = self._embedder.encode(text, convert_to_tensor=False)
        return embedding.tolist()
    
    def search(self, query: str, language: str | None = None) -> list[dict]:
        """
        Search for summaries most similar to query.
        Uses top_k and min_similarity from configuration.
        
        Args:
            query: Query text
            language: Optional language filter ("fr", "en", or None for both)
            
        Returns:
            List of dicts with keys: document_id, language, summary, similarity, title, url
        """
        # Get query embedding
        query_vector = self._get_embedding(query)
        
        # Fetch all summary embeddings (don't join - use separate session for Document)
        q = self.rag_session.query(SummaryEmbedding)
        
        if language:
            q = q.filter(SummaryEmbedding.language == language)
        
        embeddings = q.all()
        
        if not embeddings:
            log.debug(f"No embeddings found in RAG database")
            return []
        
        # Calculate similarities
        results = []
        for emb in embeddings:
            emb_vector = json.loads(emb.vector)
            similarity = cosine_similarity(query_vector, emb_vector)
            
            if similarity >= self.min_similarity:
                # Get document details from doc_session
                doc = self.doc_session.query(Document).filter(Document.id == emb.document_id).first()
                if doc:
                    results.append({
                        "document_id": emb.document_id,
                        "language": emb.language,
                        "summary": emb.summary_text,
                        "similarity": similarity,
                        "title": doc.title or "Untitled",
                        "url": doc.url,
                    })
        
        # Sort by similarity and return top_k
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:self.top_k]
    
    def clear_embeddings(self, document_id: int | None = None) -> int:
        """
        Clear embeddings (for rebuild).
        
        Args:
            document_id: Optional document ID to clear only that document's embeddings
            
        Returns:
            Number of embeddings deleted
        """
        q = self.rag_session.query(SummaryEmbedding)
        if document_id:
            q = q.filter(SummaryEmbedding.document_id == document_id)
        
        count = q.count()
        q.delete()
        self.rag_session.commit()
        log.info(f"Cleared {count} embeddings")
        return count


def initialize_rag(
    doc_session: Session,
    rag_session: Session,
    llm_client = None,
    config: dict | None = None,
) -> RAGSystem:
    """Factory function to create RAG system instance for summaries.
    
    Args:
        doc_session: Session for document database
        rag_session: Session for RAG/vector database
        llm_client: Unused (kept for backward compatibility)
        config: Optional RAG configuration dict
        
    Returns:
        RAGSystem instance
    """
    return RAGSystem(doc_session, rag_session, llm_client, config)
