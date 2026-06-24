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
  - `User.Read` delegated permission (add `Directory.Read.All` for group membership)
  - Client secret **or** a system-assigned managed identity with federated credentials

## Local Setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # fill in real values
streamlit run app.py
```

Open `http://localhost:8501` in your browser.

## Required Environment Variables

| Variable | Required | Description |
|---|---|---|
| `AZURE_TENANT_ID` | Yes | Entra tenant (directory) ID |
| `AZURE_CLIENT_ID` | Yes | App registration client ID |
| `AZURE_CLIENT_SECRET` | No | Client secret — leave unset to use managed identity |
| `REDIRECT_URI` | Yes | e.g. `http://localhost:8501/` (must be registered in Entra) |
| `GRAPH_SCOPES` | No | Space-delimited; default `User.Read` |

On Azure App Service, set these as **Application settings** (not in source).

## Azure App Service Startup Command

Set this in App Service → Configuration → General settings → Startup Command:

```
python -m streamlit run app.py --server.port 8000 --server.address 0.0.0.0
```

## Deploy

The GitHub Actions workflow (`.github/workflows/deploy.yml`) deploys on push to
`main`. The pipeline uses OIDC federated credentials and requires these GitHub
repository secrets (set by your CI/CD team — do **not** commit values):

| Secret | Purpose |
|---|---|
| `AZURE_CLIENT_ID` | App registration client ID for OIDC login |
| `AZURE_TENANT_ID` | Tenant ID for OIDC login |
| `AZURE_SUBSCRIPTION_ID` | Azure subscription ID |
| `AZURE_APP_NAME` | App Service name to deploy to |

## Security Notes

- No secrets are committed to this repository; `.env` is gitignored.
- Tokens are never logged or rendered in the UI.
- App Service Easy Auth is **disabled**; authentication is handled entirely in app code.
- The MSAL token cache is stored in the OS temp directory; production deployments
  should consider a more durable, multi-instance-safe store (e.g. Azure Cache for
  Redis or a database).
