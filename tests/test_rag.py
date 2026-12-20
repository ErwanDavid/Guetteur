"""Tests for RAG system."""

import pytest
from guetteur.rag import chunk_text, TextChunk, cosine_similarity


class TestTextChunking:
    """Test document chunking."""
    
    def test_chunk_simple_text(self):
        """Test chunking basic text."""
        text = "This is a test. This is another sentence. And a third one."
        chunks = chunk_text(text, chunk_size=20, overlap=5)
        
        assert len(chunks) > 0
        assert all(isinstance(c, TextChunk) for c in chunks)
        assert all(c.text for c in chunks)
        # Verify positions
        for chunk in chunks:
            assert chunk.char_start < chunk.char_end
            assert text[chunk.char_start:chunk.char_end]  # Text exists at position
    
    def test_chunk_empty_text(self):
        """Empty text returns no chunks."""
        chunks = chunk_text("", chunk_size=100)
        assert chunks == []
    
    def test_chunk_short_text(self):
        """Short text that fits in one chunk."""
        text = "Short text."
        chunks = chunk_text(text, chunk_size=100)
        
        assert len(chunks) == 1
        assert chunks[0].text == text
    
    def test_chunk_overlap(self):
        """Test overlap between chunks."""
        text = "Word one. Word two. Word three. Word four. Word five."
        chunks = chunk_text(text, chunk_size=20, overlap=10)
        
        # With overlap, consecutive chunks should share some text
        if len(chunks) > 1:
            for i in range(len(chunks) - 1):
                # Check if there's overlap
                assert chunks[i].char_end > chunks[i + 1].char_start


class TestCosineSimilarity:
    """Test similarity calculation."""
    
    def test_identical_vectors(self):
        """Identical vectors have similarity 1.0."""
        a = [1.0, 0.0, 0.0]
        b = [1.0, 0.0, 0.0]
        assert cosine_similarity(a, b) == pytest.approx(1.0)
    
    def test_orthogonal_vectors(self):
        """Orthogonal vectors have similarity 0.0."""
        a = [1.0, 0.0, 0.0]
        b = [0.0, 1.0, 0.0]
        assert cosine_similarity(a, b) == pytest.approx(0.0)
    
    def test_opposite_vectors(self):
        """Opposite vectors have similarity -1.0."""
        a = [1.0, 0.0, 0.0]
        b = [-1.0, 0.0, 0.0]
        assert cosine_similarity(a, b) == pytest.approx(-1.0)
    
    def test_empty_vectors(self):
        """Empty vectors return 0."""
        assert cosine_similarity([], []) == 0.0
        assert cosine_similarity([1.0], []) == 0.0
    
    def test_mismatched_dimensions(self):
        """Vectors of different dimensions return 0."""
        a = [1.0, 0.0]
        b = [1.0, 0.0, 0.0]
        assert cosine_similarity(a, b) == 0.0


class TestRAGSystem:
    """Test RAG system functionality."""
    
    def test_rag_system_creation(self, tmpdir):
        """RAG system can be created."""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from guetteur.db import Base, Document, utcnow
        from guetteur.rag import RAGSystem
        from guetteur.llm.client import LLMClient
        from guetteur.config import Config, LLMEndpoint
        from unittest.mock import MagicMock
        
        # Create in-memory SQLite database
        db_path = str(tmpdir / "test.db")
        engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        
        # Create mock LLM client
        llm_client = MagicMock(spec=LLMClient)
        
        session = Session()
        try:
            rag = RAGSystem(session, llm_client)
            assert rag.session == session
            assert rag.embedding_model == "text-embedding-3-small"
        finally:
            session.close()
    
    def test_chunk_and_store_document(self, tmpdir):
        """Test chunking and storing document."""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from guetteur.db import Base, Document, utcnow
        from guetteur.rag import RAGSystem
        from guetteur.llm.client import LLMClient
        from unittest.mock import MagicMock
        
        # Setup database
        db_path = str(tmpdir / "test.db")
        engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        session = Session()
        
        # Create test document
        doc = Document(
            id=1,
            source_id="test",
            url="https://example.com",
            content_text="This is a test. Second sentence. Third sentence.",
            content_hash="abc123",
        )
        session.add(doc)
        session.commit()
        
        # Create RAG and chunk
        llm_client = MagicMock(spec=LLMClient)
        rag = RAGSystem(session, llm_client)
        
        num_chunks = rag.chunk_and_store_document(doc, chunk_size=20, overlap=5)
        
        assert num_chunks > 0
        
        # Verify chunks stored
        from guetteur.db import DocumentChunk
        chunks = session.query(DocumentChunk).filter_by(document_id=1).all()
        assert len(chunks) == num_chunks
        
        session.close()
