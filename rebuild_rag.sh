#!/bin/bash

set -e

echo "🚀 RAG Rebuild with Real Embeddings (multilingual-e5-large)"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# Source venv
source /home/erwan/venv_geutteur/bin/activate

# Step 1: Verify dependencies
echo "✓ Step 1: Verifying dependencies..."
python -c "import sentence_transformers" 2>/dev/null || {
    echo "  Installing sentence-transformers..."
    pip install sentence-transformers -q
}

# Step 2: Backup old RAG database
echo "✓ Step 2: Backing up old RAG database..."
if [ -f guetteur_live_vectors.db ]; then
    cp guetteur_live_vectors.db guetteur_live_vectors.db.backup
    echo "  Backed up to guetteur_live_vectors.db.backup"
fi

# Step 3: Clear old embeddings
echo "✓ Step 3: Clearing old placeholder embeddings..."
rm -f guetteur_live_vectors.db

# Step 4: Build new RAG with real embeddings
echo "✓ Step 4: Building RAG index with real embeddings..."
echo "  (First run: model downloads ~1GB, may take 5-10 minutes)"
echo ""

python -m guetteur.cli rag-build

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "✅ RAG rebuild complete!"
echo ""
echo "Try searching:"
echo "  guetteur rag-search 'ovni'"
echo "  guetteur rag-search 'ovni' --lang fr"
echo "  guetteur rag-search 'unidentified aerial phenomenon'"
echo ""
