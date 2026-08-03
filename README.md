# Entra Profile App

A Streamlit web app that authenticates users against your company's Microsoft Entra
directory via MSAL and displays their Microsoft Graph profile.

## Overview

- **Auth**: MSAL Python, OAuth 2.0 authorization-code flow
- **Profile**: Microsoft Graph `/me`, `/me/manager`, `/me/memberOf`, `/me/photo`
- **Hosting**: Azure App Service (Linux, Python 3.11)
- **Deploy**: GitHub Actions on push to `main`

## Prerequisites

- Python 3.11
- An Azure app registration with:
  - Redirect URI registered (e.g. `http://localhost:8501/` for local dev)
  - `User.Read` and `GroupMember.Read.All` delegated permissions
  - Client secret **or** a system-assigned managed identity with federated credentials

## Repository Layout

```
.
├── app.py                        # Streamlit UI
├── auth.py                       # MSAL authentication (authorization code flow)
├── graph.py                      # Microsoft Graph profile fetching
├── config.py                     # Loads all config from env; no literals
├── requirements.txt              # Pinned runtime dependencies
├── requirements-dev.txt          # Dev/lint/test dependencies
├── pyproject.toml                # Tool configuration (ruff, black, mypy, etc.)
├── .env.example                  # Placeholder env keys only (committed)
├── .env                          # Real local values (NEVER committed)
├── .gitignore
├── README.md
├── CLAUDE.md
├── infra/
│   ├── .env.infra.example        # Placeholder infra env keys only (committed)
│   ├── .env.infra.               # Real infra env keys (NEVER committed)
│   ├── provision.sh              # Create App Service + app registration
│   ├── deploy.sh                 # Manual deploy (az cli)
│   ├── teardown.sh               # Destroy resources
├── validation/
│   ├── run_local.sh              # Convenience wrapper for local dev
│   └── run_tests.sh              # Convenience wrapper for running tests
├── validation/
└── .github/workflows/
    └── deploy.yml                # CI/CD to Azure App Service
```

## Local Setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # fill in real values
streamlit run app.py
```

Open `http://localhost:8501` in your browser.

Alternatively use the convenience wrapper:

```bash
bash infra/run_local.sh
```

## Required Environment Variables

| Variable | Required | Description |
|---|---|---|
| `AZURE_TENANT_ID` | Yes | Entra tenant (directory) ID |
| `AZURE_CLIENT_ID` | Yes | App registration client ID |
| `REDIRECT_URI` | Yes | e.g. `http://localhost:8501/` (must be registered in Entra) |
| `AZURE_ENTRA_GROUP_ID` | Yes | Object ID of the Entra security group authorized to use the app |
| `GRAPH_SCOPES` | No | Space-delimited; default `User.Read GroupMember.Read.All` |

On Azure App Service, set these as **Application settings** (not in source).

## Azure App Service Startup Command

Set this in App Service → Configuration → General settings → Startup Command:

```
python -m streamlit run app.py --server.port 8000 --server.address 0.0.0.0
```

## Deploy

The GitHub Actions workflow (`.github/workflows/deploy.yml`) deploys on push to
`main`. The pipeline uses OIDC federated credentials by default and requires these
GitHub repository secrets (Settings → Secrets and variables → Actions — set by your
CI/CD team; do **not** commit values):

| Secret | Purpose |
|---|---|
| `AZURE_DEPLOY_CLIENT_ID` | Service principal client ID for OIDC login |
| `AZURE_DEPLOY_TENANT_ID` | Tenant ID for OIDC login |
| `AZURE_DEPLOY_SUBSCRIPTION_ID` | Azure subscription ID |
| `AZURE_APP_NAME` | App Service resource name to deploy to |

Note: the `AZURE_DEPLOY_*` prefix distinguishes these CI/CD credentials from the
app's own MSAL credentials (`AZURE_CLIENT_ID` / `AZURE_TENANT_ID` in App Service
application settings).

The app registration must also have a federated credential configured with subject:
`repo:<org>/<repo>:ref:refs/heads/main`.

**Alternative — publish profile:** If OIDC is not available, see the commented
section at the bottom of `deploy.yml`. Add a `AZURE_PUBLISH_PROFILE` secret
containing the full publish-profile XML and follow the inline instructions to switch
steps.

## Development

Install dev dependencies (linting, type checking, testing):

```bash
pip install -r requirements-dev.txt
```

Run the linter:

```bash
ruff check .
```

Run tests (if a `tests/` directory is present):

```bash
pytest tests/ --tb=short
```

Or use the convenience wrapper:

```bash
bash infra/run_tests.sh
```

## Security Notes

- No secrets are committed to this repository; `.env` is gitignored.
- Tokens are never logged or rendered in the UI.
- App Service Easy Auth is **disabled**; authentication is handled entirely in app code.
- The MSAL token cache is stored in temp files (`fps_msal_token_cache.bin`) on the
  server between the OAuth redirect and token exchange. Production deployments with
  multiple instances should consider a more durable, shared store (e.g. Azure Cache
  for Redis or a database).
