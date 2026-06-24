#!/usr/bin/env bash
# Mirrors the Lint and Test steps from .github/workflows/deploy.yml.
# Run from the project root or from this directory; the script resolves the root itself.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "=== Lint ==="
pip install "ruff>=0.6.2"
ruff check .

echo "=== Test ==="
if [ -f requirements-dev.txt ]; then
    pip install -r requirements-dev.txt
fi
if [ -d tests ]; then
    python -m pytest tests/ --tb=short
else
    echo "No tests/ directory found — skipping pytest."
fi
