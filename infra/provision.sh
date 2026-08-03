#!/usr/bin/env bash
# Provisions all Azure resources required to run the FPSDataUpload app.
#
# What this creates:
#   - Resource group
#   - Linux App Service Plan (B2)
#   - App Service (Python 3.11) with system-assigned managed identity
#   - Entra app registration (for MSAL OAuth2 auth-code flow)
#   - Service principal for that registration
#   - Federated identity credential: App Service managed identity → app registration
#     (so the app authenticates to Entra without a client secret)
#   - Microsoft Graph User.Read + GroupMember.Read.All delegated permissions + admin consent
#   - App Service application settings (env vars the app reads via config.py)
#
# Optionally also creates a second app registration used by GitHub Actions to
# deploy via OIDC federated credentials (set INFRA_CONFIGURE_GITHUB_OIDC=true
# in infra/.env.infra).
#
# Prerequisites:
#   - infra/.env.infra exists and is filled in (copy from .env.infra.example)
#   - Azure CLI (az) installed and logged in: az login
#   - Sufficient permissions:
#       * Contributor or Owner on the target subscription (for Azure resources)
#       * Application Administrator or Global Administrator in Entra (for app
#         registrations, service principals, and admin consent)
#   - jq installed (used to parse CLI JSON output)
#
# Usage:
#   bash infra/provision.sh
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

# Microsoft Graph API IDs (stable — do not change)
GRAPH_APP_ID="00000003-0000-0000-c000-000000000000"
USER_READ_SCOPE_ID="e1fe6dd8-ba31-4d61-89e7-88639da4683d"
GROUP_MEMBER_READ_ALL_SCOPE_ID="bc024368-1153-4739-b217-4326f2e966d0"

# =============================================================================
# PREFLIGHT CHECKS
# =============================================================================

echo ""
echo "=== Preflight checks ==="

if ! command -v az &>/dev/null; then
    echo "ERROR: Azure CLI not found. Install from https://aka.ms/azure-cli"
    exit 1
fi

if ! command -v jq &>/dev/null; then
    echo "ERROR: jq not found. Install via 'brew install jq' or your package manager."
    exit 1
fi

if ! az account show &>/dev/null; then
    echo "ERROR: Not logged in to Azure. Run: az login"
    exit 1
fi

if [ -z "${AZURE_SUBSCRIPTION_ID:-}" ]; then
    AZURE_SUBSCRIPTION_ID="$(az account show --query id -o tsv)"
    echo "AZURE_SUBSCRIPTION_ID not set — using current account: $AZURE_SUBSCRIPTION_ID"
fi

if [ -z "${INFRA_ENTRA_GROUP_ID:-}" ]; then
    echo "ERROR: INFRA_ENTRA_GROUP_ID not set. Fill it in infra/.env.infra with the"
    echo "       Object ID of the (already-existing) Entra security group authorized"
    echo "       to use the app."
    exit 1
fi

az account set --subscription "$AZURE_SUBSCRIPTION_ID"
TENANT_ID="$(az account show --query tenantId -o tsv)"

echo "Subscription : $AZURE_SUBSCRIPTION_ID"
echo "Tenant       : $TENANT_ID"
echo "Location     : $AZURE_LOCATION"
echo ""

if [ "${INFRA_CONFIGURE_GITHUB_OIDC:-false}" = "true" ]; then
    if [ -z "${INFRA_GITHUB_ORG:-}" ] || [ -z "${INFRA_GITHUB_REPO:-}" ]; then
        echo "ERROR: INFRA_CONFIGURE_GITHUB_OIDC=true requires INFRA_GITHUB_ORG and INFRA_GITHUB_REPO."
        exit 1
    fi
fi

# =============================================================================
# RESOURCE GROUP
# =============================================================================

echo "=== Resource group: $INFRA_RESOURCE_GROUP ==="
if az group show --name "$INFRA_RESOURCE_GROUP" &>/dev/null; then
    echo "  Already exists — skipping."
else
    az group create \
        --name "$INFRA_RESOURCE_GROUP" \
        --location "$AZURE_LOCATION" \
        --output none
    echo "  Created."
fi

# =============================================================================
# APP SERVICE PLAN (Linux, B2)
# =============================================================================

echo "=== App Service Plan: $INFRA_APP_SERVICE_PLAN ==="
if az appservice plan show \
        --name "$INFRA_APP_SERVICE_PLAN" \
        --resource-group "$INFRA_RESOURCE_GROUP" &>/dev/null; then
    echo "  Already exists — skipping."
else
    az appservice plan create \
        --name "$INFRA_APP_SERVICE_PLAN" \
        --resource-group "$INFRA_RESOURCE_GROUP" \
        --sku B2 \
        --is-linux \
        --output none
    echo "  Created (Linux, B2)."
fi

# =============================================================================
# APP SERVICE (Python 3.11)
# =============================================================================

echo "=== App Service: $INFRA_APP_NAME ==="
if az webapp show \
        --name "$INFRA_APP_NAME" \
        --resource-group "$INFRA_RESOURCE_GROUP" &>/dev/null; then
    echo "  Already exists — skipping creation."
else
    az webapp create \
        --name "$INFRA_APP_NAME" \
        --resource-group "$INFRA_RESOURCE_GROUP" \
        --plan "$INFRA_APP_SERVICE_PLAN" \
        --runtime "PYTHON:3.11" \
        --output none
    echo "  Created."
fi

# Enable system-assigned managed identity
echo "  Enabling system-assigned managed identity..."
IDENTITY_JSON="$(az webapp identity assign \
    --name "$INFRA_APP_NAME" \
    --resource-group "$INFRA_RESOURCE_GROUP" \
    --identities '[system]' \
    --output json)"
WEBAPP_PRINCIPAL_ID="$(echo "$IDENTITY_JSON" | jq -r '.principalId')"
echo "  Managed identity principal ID: $WEBAPP_PRINCIPAL_ID"

APP_URL="https://${INFRA_APP_NAME}.azurewebsites.net/"

# =============================================================================
# ENTRA APP REGISTRATION (for MSAL OAuth2 auth-code flow)
# =============================================================================

echo "=== Entra app registration: $INFRA_APP_REGISTRATION_NAME ==="
EXISTING_APP_ID="$(az ad app list \
    --display-name "$INFRA_APP_REGISTRATION_NAME" \
    --query "[0].appId" -o tsv 2>/dev/null || true)"

if [ -n "$EXISTING_APP_ID" ] && [ "$EXISTING_APP_ID" != "None" ]; then
    echo "  Already exists (appId: $EXISTING_APP_ID) — updating redirect URIs."
    MSAL_CLIENT_ID="$EXISTING_APP_ID"
else
    echo "  Creating..."
    MSAL_CLIENT_ID="$(az ad app create \
        --display-name "$INFRA_APP_REGISTRATION_NAME" \
        --sign-in-audience AzureADMyOrg \
        --query appId -o tsv)"
    echo "  Created (appId: $MSAL_CLIENT_ID)."
fi

az ad app update \
    --id "$MSAL_CLIENT_ID" \
    --web-redirect-uris "http://localhost:8501/" "$APP_URL" \
    --output none
echo "  Redirect URIs: http://localhost:8501/  $APP_URL"

# =============================================================================
# SERVICE PRINCIPAL for the app registration
# =============================================================================

echo "=== Service principal for app registration ==="
EXISTING_SP="$(az ad sp show --id "$MSAL_CLIENT_ID" --query id -o tsv 2>/dev/null || true)"
if [ -n "$EXISTING_SP" ] && [ "$EXISTING_SP" != "None" ]; then
    echo "  Already exists — skipping."
else
    az ad sp create --id "$MSAL_CLIENT_ID" --output none
    echo "  Created."
fi

# =============================================================================
# MICROSOFT GRAPH API PERMISSIONS (User.Read, GroupMember.Read.All delegated)
# =============================================================================

echo "=== Microsoft Graph delegated permissions: User.Read, GroupMember.Read.All ==="
az ad app permission add \
    --id "$MSAL_CLIENT_ID" \
    --api "$GRAPH_APP_ID" \
    --api-permissions "${USER_READ_SCOPE_ID}=Scope" "${GROUP_MEMBER_READ_ALL_SCOPE_ID}=Scope" \
    --output none 2>/dev/null || true

echo "  Granting admin consent..."
az ad app permission admin-consent --id "$MSAL_CLIENT_ID" --output none 2>/dev/null || \
    echo "  WARNING: admin-consent failed — grant it manually in the Entra portal."

# =============================================================================
# FEDERATED IDENTITY CREDENTIAL
# Allows the App Service managed identity to authenticate as the app registration
# so the app never needs a stored client secret on App Service.
# =============================================================================

echo "=== Federated identity credential (managed identity → app registration) ==="
FED_CRED_NAME="app-service-managed-identity"

EXISTING_FED="$(az ad app federated-credential list --id "$MSAL_CLIENT_ID" \
    --query "[?name=='$FED_CRED_NAME'].id" -o tsv 2>/dev/null || true)"

if [ -n "$EXISTING_FED" ] && [ "$EXISTING_FED" != "None" ]; then
    echo "  Federated credential '$FED_CRED_NAME' already exists — skipping."
else
    az ad app federated-credential create \
        --id "$MSAL_CLIENT_ID" \
        --parameters "{
            \"name\": \"$FED_CRED_NAME\",
            \"issuer\": \"https://login.microsoftonline.com/${TENANT_ID}/v2.0\",
            \"subject\": \"$WEBAPP_PRINCIPAL_ID\",
            \"description\": \"App Service system-assigned managed identity\",
            \"audiences\": [\"api://AzureADTokenExchange\"]
        }" \
        --output none
    echo "  Created (subject: $WEBAPP_PRINCIPAL_ID)."
fi

# =============================================================================
# APP SERVICE APPLICATION SETTINGS
# These become environment variables that config.py reads at runtime.
# =============================================================================

echo "=== App Service application settings ==="
az webapp config appsettings set \
    --name "$INFRA_APP_NAME" \
    --resource-group "$INFRA_RESOURCE_GROUP" \
    --settings \
        AZURE_TENANT_ID="$TENANT_ID" \
        AZURE_CLIENT_ID="$MSAL_CLIENT_ID" \
        REDIRECT_URI="$APP_URL" \
        AZURE_ENTRA_GROUP_ID="$INFRA_ENTRA_GROUP_ID" \
        GRAPH_SCOPES="User.Read GroupMember.Read.All" \
        APP_RUNTIME="azure-app-service" \
        WEBSITES_PORT=8000 \
        SCM_DO_BUILD_DURING_DEPLOYMENT=true \
        WEBSITES_CONTAINER_START_TIME_LIMIT=1800 \
    --output none
echo "  Set: AZURE_TENANT_ID, AZURE_CLIENT_ID, REDIRECT_URI, AZURE_ENTRA_GROUP_ID, GRAPH_SCOPES, APP_RUNTIME"
echo "  NOTE: AZURE_CLIENT_SECRET is intentionally never set — managed identity only, no fallback."

az webapp config set \
    --name "$INFRA_APP_NAME" \
    --resource-group "$INFRA_RESOURCE_GROUP" \
    --startup-file "python -m streamlit run app.py --server.port 8000 --server.address 0.0.0.0" \
    --output none
echo "  Startup command set."

# =============================================================================
# GITHUB ACTIONS OIDC APP REGISTRATION (optional)
# =============================================================================

DEPLOY_CLIENT_ID=""
if [ "${INFRA_CONFIGURE_GITHUB_OIDC:-false}" = "true" ]; then
    GH_APP_NAME="${INFRA_APP_REGISTRATION_NAME}-github-actions"
    echo "=== GitHub Actions OIDC app registration: $GH_APP_NAME ==="

    EXISTING_GH_APP="$(az ad app list \
        --display-name "$GH_APP_NAME" \
        --query "[0].appId" -o tsv 2>/dev/null || true)"

    if [ -n "$EXISTING_GH_APP" ] && [ "$EXISTING_GH_APP" != "None" ]; then
        echo "  Already exists (appId: $EXISTING_GH_APP) — skipping creation."
        DEPLOY_CLIENT_ID="$EXISTING_GH_APP"
    else
        DEPLOY_CLIENT_ID="$(az ad app create \
            --display-name "$GH_APP_NAME" \
            --sign-in-audience AzureADMyOrg \
            --query appId -o tsv)"
        echo "  Created (appId: $DEPLOY_CLIENT_ID)."
    fi

    EXISTING_GH_SP="$(az ad sp show --id "$DEPLOY_CLIENT_ID" --query id -o tsv 2>/dev/null || true)"
    if [ -z "$EXISTING_GH_SP" ] || [ "$EXISTING_GH_SP" = "None" ]; then
        az ad sp create --id "$DEPLOY_CLIENT_ID" --output none
    fi
    DEPLOY_SP_ID="$(az ad sp show --id "$DEPLOY_CLIENT_ID" --query id -o tsv)"

    az role assignment create \
        --assignee "$DEPLOY_SP_ID" \
        --role Contributor \
        --scope "/subscriptions/${AZURE_SUBSCRIPTION_ID}/resourceGroups/${INFRA_RESOURCE_GROUP}" \
        --output none 2>/dev/null || \
        echo "  Role assignment already exists — skipping."
    echo "  Granted Contributor on resource group to GitHub Actions service principal."

    GH_FED_NAME="github-actions-main"
    EXISTING_GH_FED="$(az ad app federated-credential list --id "$DEPLOY_CLIENT_ID" \
        --query "[?name=='$GH_FED_NAME'].id" -o tsv 2>/dev/null || true)"

    if [ -n "$EXISTING_GH_FED" ] && [ "$EXISTING_GH_FED" != "None" ]; then
        echo "  Federated credential '$GH_FED_NAME' already exists — skipping."
    else
        az ad app federated-credential create \
            --id "$DEPLOY_CLIENT_ID" \
            --parameters "{
                \"name\": \"$GH_FED_NAME\",
                \"issuer\": \"https://token.actions.githubusercontent.com\",
                \"subject\": \"repo:${INFRA_GITHUB_ORG}/${INFRA_GITHUB_REPO}:ref:refs/heads/main\",
                \"description\": \"GitHub Actions deploy from main branch\",
                \"audiences\": [\"api://AzureADTokenExchange\"]
            }" \
            --output none
        echo "  Created federated credential for ${INFRA_GITHUB_ORG}/${INFRA_GITHUB_REPO} main."
    fi
fi

# =============================================================================
# SUMMARY
# =============================================================================

echo ""
echo "============================================================"
echo "  Provisioning complete"
echo "============================================================"
echo ""
echo "  App URL          : $APP_URL"
echo "  Resource group   : $INFRA_RESOURCE_GROUP"
echo "  App Service      : $INFRA_APP_NAME"
echo ""
echo "── Values for .env (local development) ──────────────────────"
echo "  AZURE_TENANT_ID=$TENANT_ID"
echo "  AZURE_CLIENT_ID=$MSAL_CLIENT_ID"
echo "  REDIRECT_URI=http://localhost:8501/"
echo "  AZURE_ENTRA_GROUP_ID=$INFRA_ENTRA_GROUP_ID"
echo "  GRAPH_SCOPES=User.Read GroupMember.Read.All"
echo "  APP_RUNTIME=test"
echo ""
echo "  NOTE: auth is managed-identity-only (no client-secret fallback), so the"
echo "        live sign-in flow can't complete on a local machine. APP_RUNTIME=test"
echo "        boots the app locally for UI/graph.py work; verify real sign-in on"
echo "        the deployed App Service. See CLAUDE.md, 'Local development'."
echo ""
if [ "${INFRA_CONFIGURE_GITHUB_OIDC:-false}" = "true" ]; then
    echo "── GitHub repository secrets (Settings → Secrets → Actions) ─"
    echo "  AZURE_DEPLOY_CLIENT_ID    = $DEPLOY_CLIENT_ID"
    echo "  AZURE_DEPLOY_TENANT_ID    = $TENANT_ID"
    echo "  AZURE_DEPLOY_SUBSCRIPTION_ID = $AZURE_SUBSCRIPTION_ID"
    echo "  AZURE_APP_NAME            = $INFRA_APP_NAME"
    echo ""
    echo "  (These use the AZURE_DEPLOY_* prefix to distinguish them from"
    echo "   the MSAL app credentials in .env. See deploy.yml.)"
    echo ""
fi
echo "── Next steps ──────────────────────────────────────────────"
echo "  1. Copy the values above into your local .env."
echo "  2. Verify redirect URIs in the Entra portal match your dev and prod URLs."
if [ "${INFRA_CONFIGURE_GITHUB_OIDC:-false}" = "true" ]; then
    echo "  3. Add the GitHub secrets listed above to your repository."
    echo "  4. Push to main to trigger the first deployment."
else
    echo "  3. Run infra/deploy.sh to push app code, or push to main if"
    echo "     GitHub Actions is configured."
fi
echo ""
