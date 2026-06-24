#!/usr/bin/env bash
# Destroys all Azure and Entra resources created by infra/provision.sh.
#
# THIS IS DESTRUCTIVE AND IRREVERSIBLE. It will:
#   - Delete the resource group (App Service Plan + App Service)
#   - Delete the Entra app registration for the app (and its service principal)
#   - Optionally delete the GitHub Actions OIDC app registration
#     (set INFRA_DELETE_GITHUB_OIDC_APP=true in infra/.env.infra)
#
# The script asks for explicit confirmation before deleting anything.
# It does NOT delete Key Vault secrets or resources outside this project's
# resource group.
#
# Prerequisites:
#   - infra/.env.infra exists and is filled in (copy from .env.infra.example)
#   - Azure CLI logged in: az login
#   - Same permissions as provision.sh (Contributor + Application Administrator)
#
# Usage:
#   bash infra/teardown.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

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

# =============================================================================
# PREFLIGHT CHECKS
# =============================================================================

echo ""
echo "=== Preflight checks ==="

if ! command -v az &>/dev/null; then
    echo "ERROR: Azure CLI not found."
    exit 1
fi

if ! az account show &>/dev/null; then
    echo "ERROR: Not logged in to Azure. Run: az login"
    exit 1
fi

if [ -n "${AZURE_SUBSCRIPTION_ID:-}" ]; then
    az account set --subscription "$AZURE_SUBSCRIPTION_ID"
fi

CURRENT_SUB="$(az account show --query id -o tsv)"
CURRENT_SUB_NAME="$(az account show --query name -o tsv)"
echo "  Subscription: $CURRENT_SUB_NAME ($CURRENT_SUB)"
echo ""

GH_APP_NAME="${INFRA_APP_REGISTRATION_NAME}-github-actions"

# =============================================================================
# CONFIRMATION
# =============================================================================

echo "============================================================"
echo "  WARNING: DESTRUCTIVE OPERATION"
echo "============================================================"
echo ""
echo "  This will permanently delete:"
echo "    - Resource group : $INFRA_RESOURCE_GROUP"
echo "      (includes App Service Plan '$INFRA_APP_SERVICE_PLAN'"
echo "       and App Service '$INFRA_APP_NAME')"
echo "    - Entra app registration: $INFRA_APP_REGISTRATION_NAME"
if [ "${INFRA_DELETE_GITHUB_OIDC_APP:-false}" = "true" ]; then
    echo "    - Entra app registration: $GH_APP_NAME"
fi
echo ""
echo "  Subscription: $CURRENT_SUB_NAME ($CURRENT_SUB)"
echo ""
read -rp "Type 'yes' to confirm deletion: " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
    echo "Aborted — nothing was deleted."
    exit 0
fi
echo ""

# =============================================================================
# DELETE RESOURCE GROUP (App Service Plan + App Service)
# =============================================================================

echo "=== Deleting resource group: $INFRA_RESOURCE_GROUP ==="
if az group show --name "$INFRA_RESOURCE_GROUP" &>/dev/null; then
    az group delete \
        --name "$INFRA_RESOURCE_GROUP" \
        --yes \
        --no-wait \
        --output none
    echo "  Deletion initiated (runs asynchronously in Azure)."
    echo "  Monitor: az group show --name $INFRA_RESOURCE_GROUP"
else
    echo "  Resource group not found — skipping."
fi

# =============================================================================
# DELETE ENTRA APP REGISTRATION (app + service principal)
# =============================================================================

echo "=== Deleting Entra app registration: $INFRA_APP_REGISTRATION_NAME ==="
APP_ID="$(az ad app list \
    --display-name "$INFRA_APP_REGISTRATION_NAME" \
    --query "[0].appId" -o tsv 2>/dev/null || true)"

if [ -n "$APP_ID" ] && [ "$APP_ID" != "None" ]; then
    SP_ID="$(az ad sp show --id "$APP_ID" --query id -o tsv 2>/dev/null || true)"
    if [ -n "$SP_ID" ] && [ "$SP_ID" != "None" ]; then
        az ad sp delete --id "$SP_ID" --output none 2>/dev/null || true
        echo "  Service principal deleted."
    fi
    az ad app delete --id "$APP_ID" --output none
    echo "  App registration deleted (appId: $APP_ID)."
else
    echo "  App registration not found — skipping."
fi

# =============================================================================
# DELETE GITHUB ACTIONS OIDC APP REGISTRATION (optional)
# =============================================================================

if [ "${INFRA_DELETE_GITHUB_OIDC_APP:-false}" = "true" ]; then
    echo "=== Deleting GitHub Actions OIDC app registration: $GH_APP_NAME ==="
    GH_APP_ID="$(az ad app list \
        --display-name "$GH_APP_NAME" \
        --query "[0].appId" -o tsv 2>/dev/null || true)"

    if [ -n "$GH_APP_ID" ] && [ "$GH_APP_ID" != "None" ]; then
        GH_SP_ID="$(az ad sp show --id "$GH_APP_ID" --query id -o tsv 2>/dev/null || true)"
        if [ -n "$GH_SP_ID" ] && [ "$GH_SP_ID" != "None" ]; then
            az ad sp delete --id "$GH_SP_ID" --output none 2>/dev/null || true
            echo "  Service principal deleted."
        fi
        az ad app delete --id "$GH_APP_ID" --output none
        echo "  App registration deleted (appId: $GH_APP_ID)."
    else
        echo "  GitHub Actions app registration not found — skipping."
    fi
fi

# =============================================================================
# SUMMARY
# =============================================================================

echo ""
echo "============================================================"
echo "  Teardown complete"
echo "============================================================"
echo ""
echo "  Resource group deletion runs asynchronously. To confirm:"
echo "    az group show --name $INFRA_RESOURCE_GROUP"
echo ""
echo "  The following are NOT deleted by this script:"
echo "    - GitHub repository secrets"
echo "    - Local .env and infra/.env.infra files"
echo "    - Any resources outside $INFRA_RESOURCE_GROUP"
echo ""
