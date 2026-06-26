#!/usr/bin/env bash
# Deploys the application code to an existing Azure App Service.
#
# Use this for manual one-off deployments. Normal deployments run automatically
# via GitHub Actions on push to main (see .github/workflows/deploy.yml).
#
# What this does:
#   1. Runs ruff lint and pytest (mirrors CI checks)
#   2. Zips the deployable source files
#   3. Pushes the zip to App Service via 'az webapp deploy'
#   4. Tails the startup log briefly so you can confirm the app started
#
# Prerequisites:
#   - infra/.env.infra exists and is filled in (copy from .env.infra.example)
#   - Azure CLI logged in: az login
#   - App Service already provisioned (run infra/provision.sh first)
#   - zip installed
#
# Usage:
#   bash infra/deploy.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# =============================================================================
# LOAD ENVIRONMENT
# =============================================================================

ENV_FILE="$SCRIPT_DIR/.env.infra"
if [ ! -f "$ENV_FILE" ]; then
    echo "ERROR: $ENV_FILE not found."
    echo "       Copy infra/.env.infra.example to infra/.env.infra and fill in values."
    exit 1
fi
# shellcheck disable=SC1090
set -a; source "$ENV_FILE"; set +a

# Files to include in the deployment zip (excludes .env, .venv, caches, dev tooling)
INCLUDE_FILES=(
    "$ROOT/app.py"
    "$ROOT/auth.py"
    "$ROOT/graph.py"
    "$ROOT/config.py"
    "$ROOT/requirements.txt"
)
#    "$ROOT/.env.example"
#    "$ROOT/README.md"

# =============================================================================
# PREFLIGHT CHECKS
# =============================================================================

echo ""
echo "=== Preflight checks ==="

if ! command -v az &>/dev/null; then
    echo "ERROR: Azure CLI not found. Install from https://aka.ms/azure-cli"
    exit 1
fi

if ! command -v zip &>/dev/null; then
    echo "ERROR: zip not found. Install via 'brew install zip' or your package manager."
    exit 1
fi

if ! az account show &>/dev/null; then
    echo "ERROR: Not logged in to Azure. Run: az login"
    exit 1
fi

if [ -n "${AZURE_SUBSCRIPTION_ID:-}" ]; then
    az account set --subscription "$AZURE_SUBSCRIPTION_ID"
fi

if ! az webapp show \
        --name "$INFRA_APP_NAME" \
        --resource-group "$INFRA_RESOURCE_GROUP" &>/dev/null; then
    echo "ERROR: App Service '$INFRA_APP_NAME' not found in '$INFRA_RESOURCE_GROUP'."
    echo "       Run infra/provision.sh first."
    exit 1
fi

echo "  Target: $INFRA_APP_NAME ($INFRA_RESOURCE_GROUP)"
echo ""

# =============================================================================
# LINT AND TEST (mirrors CI)
# =============================================================================

cd "$ROOT"

echo "=== Lint ==="
if [ -d ".venv" ]; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
fi
pip install --quiet "ruff>=0.6.2"
ruff check .
echo "  Lint passed."

echo "=== Test ==="
if [ -f requirements-dev.txt ]; then
    pip install --quiet -r requirements-dev.txt
fi
if [ -d tests ]; then
    python -m pytest tests/ --tb=short
else
    echo "  No tests/ directory found — skipping pytest."
fi

# =============================================================================
# BUILD DEPLOYMENT ZIP
# =============================================================================

DEPLOY_ZIP="/tmp/fps-dataupload-deploy.zip"
echo "=== Building deployment zip: $DEPLOY_ZIP ==="
rm -f "$DEPLOY_ZIP"

zip -j "$DEPLOY_ZIP" "${INCLUDE_FILES[@]}" 2>/dev/null || {
    echo "ERROR: One or more source files are missing. Check INCLUDE_FILES in deploy.sh."
    exit 1
}

echo "  Zip built ($(du -h "$DEPLOY_ZIP" | cut -f1))."

# =============================================================================
# DEPLOY TO APP SERVICE
# =============================================================================

echo "=== Deploying to $INFRA_APP_NAME ==="
az webapp deploy \
    --name "$INFRA_APP_NAME" \
    --resource-group "$INFRA_RESOURCE_GROUP" \
    --src-path "$DEPLOY_ZIP" \
    --type zip \
    --async false \
    --clean true \
    --output none
echo "  Deployment complete."

rm -f "$DEPLOY_ZIP"

# =============================================================================
# VERIFY STARTUP
# =============================================================================

echo ""
APP_URL="https://${INFRA_APP_NAME}.azurewebsites.net/"
echo "=== Deployment summary ==="
echo "  App URL: $APP_URL"
echo ""
echo "  Streaming app logs for 30 seconds — press Ctrl+C to stop early."
echo "  Look for 'You can now view your Streamlit app' to confirm startup."
echo ""
timeout 30 az webapp log tail \
    --name "$INFRA_APP_NAME" \
    --resource-group "$INFRA_RESOURCE_GROUP" 2>/dev/null || true

echo ""
echo "  Done. Open $APP_URL in a browser to verify."

# logs
# az webapp log deployment show -g fps-dataupload-rg -n fps-dataupload-app
# az webapp log tail -g fps-dataupload-rg -n fps-dataupload-app
