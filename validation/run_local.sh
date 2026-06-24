#!/usr/bin/env bash
# Executes the local run walkthrough from walk-me-through-running-humming-parrot.md.
# Run from the project root or from this directory; the script resolves the root itself.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# ── Step 1: Python 3.11 check ─────────────────────────────────────────────────
if ! command -v python3.11 &>/dev/null; then
    echo "ERROR: python3.11 not found. Install Python 3.11 and re-run."
    exit 1
fi
echo "=== Python $(python3.11 --version) found ==="

# ── Step 2: Virtual environment ───────────────────────────────────────────────
if [ ! -d ".venv" ]; then
    echo "=== Creating .venv ==="
    python3.11 -m venv .venv
fi
echo "=== Activating .venv ==="
# shellcheck disable=SC1091
source .venv/bin/activate

# ── Step 3: Install dependencies ──────────────────────────────────────────────
echo "=== Installing requirements.txt ==="
pip install -r requirements.txt

# ── Step 4: .env setup ────────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo ""
    echo "NOTE: .env created from .env.example."
    echo "Fill in the following values before re-running:"
    echo "  AZURE_TENANT_ID    - Your Entra tenant (directory) ID"
    echo "  AZURE_CLIENT_ID    - Your app registration (client) ID"
    echo "  AZURE_CLIENT_SECRET - Client secret (required for local dev)"
    echo "  REDIRECT_URI       - http://localhost:8501/"
    echo "  GRAPH_SCOPES       - User.Read (default; leave as-is)"
    echo ""
    exit 0
fi

# Warn if any required variable is still a placeholder
REQUIRED_VARS=("AZURE_TENANT_ID" "AZURE_CLIENT_ID" "REDIRECT_URI")
MISSING=()
for var in "${REQUIRED_VARS[@]}"; do
    value="$(grep -E "^${var}=" .env | cut -d= -f2- | tr -d '[:space:]')"
    if [ -z "$value" ] || [[ "$value" == *"your-"* ]]; then
        MISSING+=("$var")
    fi
done
if [ ${#MISSING[@]} -gt 0 ]; then
    echo "ERROR: Fill in these values in .env before running:"
    for var in "${MISSING[@]}"; do
        echo "  $var"
    done
    exit 1
fi

# ── Step 5: Run the app ───────────────────────────────────────────────────────
echo ""
echo "=== Starting Streamlit — opening http://localhost:8501/ ==="
echo "Expected: 'Welcome' page with 'Sign in with Microsoft' button."
echo "After sign-in: 'Success' page with your Entra profile."
echo "Press Ctrl+C to stop."
echo ""
streamlit run app.py
