# CLAUDE.md

Project context for Claude Code. Read this fully before making changes.

## What this project is

A small **Streamlit + Python** web app that authenticates a user against the
company's **Microsoft Entra** directory and, on success, displays as much of the
user's Entra profile as possible (via **Microsoft Graph**). On failure it shows a
clear failure page. It is hosted on **Azure App Service (Linux, Python 3.11)** and
deployed via **GitHub Actions** on push to `main`.

This is a learning/sample app, but it must be written to production security
standards because it runs in the company's Azure subscription.

## Golden rules (do not violate)

1. **No secrets in the repo, ever.** No client secrets, tenant IDs, client IDs,
   tokens, connection strings, or publish profiles in source, comments, commit
   messages, or test fixtures. All config comes from environment variables /
   App Service application settings. Maintain `.env.example` with placeholder
   keys only.
2. **Never log, print, or render tokens or raw claims** containing secrets.
   Access tokens and ID tokens must not appear in the UI or logs.
3. **Pin dependencies** in `requirements.txt` with explicit versions.
4. **Ask before destructive or irreversible actions** (deleting files, force
   pushing, rewriting git history, changing deploy config).
5. **Prefer reading the live official docs over memory** for MSAL/Entra/Graph,
   since these APIs change. See "Authoritative references" below and fetch them
   when implementing auth.
6. **Plan before large changes.** For anything beyond a small edit, propose the
   plan and file list first, then wait for confirmation.
7. **Commit in small, reviewable steps** with clear messages so diffs can be
   reviewed in VS Code before anything reaches `main`.

## Authentication architecture

The app authenticates users **in-app with MSAL** (`msal` Python library). There is
a single auth backend; do NOT add an App Service Easy Auth path. App Service
authentication ("Easy Auth") must be left **disabled** on the App Service so the
platform passes auth through to the app code.

The auth module exposes a small interface so the UI stays decoupled:

- `get_user_claims(cache_key)` -> dict of the signed-in user's identity claims
- `get_graph_token(cache_key)` -> a Microsoft Graph access token (or None)

The token cache is per-session: `get_authorization_url()` and `acquire_token()`
return a `cache_key` that the caller (`app.py`) stores in `st.session_state` and
passes back into every subsequent auth call, so concurrent users on the same App
Service instance never share a token cache.

### MSAL in-app authentication

- Use `msal.ConfidentialClientApplication` with the **OAuth2 authorization code
  flow** only.
- Authority: `https://login.microsoftonline.com/<TENANT_ID>`.
- Flow: `get_authorization_request_url` -> capture returned `code` via
  `st.query_params` -> `acquire_token_by_authorization_code`.
- Use a **state** parameter for CSRF protection and use the MSAL token cache.
- **Client credential: managed identity only.** Always authenticate via
  federated/managed identity (`IDENTITY_ENDPOINT`/`IDENTITY_HEADER` on App
  Service, or IMDS) — no stored client secret, ever, in any environment. There
  is intentionally no client-secret fallback path in `auth.py`; do not add one.
  Requires MSAL Python >= 1.29.
- **Forbidden flows:** do NOT use username/password (ROPC) or device-code flow.

Since managed identity only resolves on Azure, the live sign-in flow cannot be
exercised from a local machine. See "Local development" below for what that
means in practice.

## Microsoft Graph profile

`graph.py` takes a Graph access token and fetches as much profile as permissions
allow, degrading gracefully when a field, scope, or endpoint is unavailable:
- `/me` selecting common fields: displayName, givenName, surname,
  userPrincipalName, mail, jobTitle, department, officeLocation, mobilePhone,
  businessPhones, employeeId, companyName, preferredLanguage, etc.
- `/me/manager` and `/me/memberOf` (groups) where permitted.
- `/me/photo/$value` (attempt; tolerate absence).
- Use `requests` with timeouts and explicit error handling. Return a structured
  dict; never raise raw exceptions to the UI.

Delegated scope baseline: `User.Read`. Note in code comments when a field needs a
broader scope the tenant may not have granted.

## UI behavior (`app.py`)

- Unauthenticated load: show a clear "Sign in" action that triggers the MSAL
  sign-in flow.
- Success: a "Success" header, the profile rendered cleanly — photo if available,
  key fields prominent, remaining fields in an expandable section.
- Failure: a "Sign-in failed" page showing the error reason and a retry control.
- Never render tokens or secrets.

## Repository layout

```
.
├── app.py                  # Streamlit UI
├── auth.py                 # MSAL authentication (authorization code flow)
├── graph.py                # Microsoft Graph profile fetching
├── config.py               # Loads all config from env; no literals
├── requirements.txt        # Pinned dependencies
├── .env.example            # Placeholder env keys only (committed)
├── .env                    # Real local values (NEVER committed)
├── .gitignore
├── README.md
├── CLAUDE.md
└── .github/workflows/
    └── deploy.yml          # CI/CD to Azure App Service
```

## Configuration (environment variables)

All read in `config.py`. Real values live in `.env` locally (gitignored) and in
App Service application settings in Azure. `.env.example` lists keys only.

| Variable | Purpose |
|---|---|
| `AZURE_TENANT_ID` | Entra tenant ID |
| `AZURE_CLIENT_ID` | App registration client ID |
| `REDIRECT_URI` | e.g. `https://<app>.azurewebsites.net/` (and localhost for dev) |
| `GRAPH_SCOPES` | space-delimited, default `User.Read` |
| `APP_RUNTIME` | `azure-app-service` in production (requires App Service's `WEBSITE_INSTANCE_ID`) or `test` for automated tests / local UI work. `config.py` refuses to start otherwise. |

`AZURE_CLIENT_SECRET` is not used — see "Client credential: managed identity
only" above. Do not reintroduce it as a read config value.

## Local development

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then fill in real values locally, plus APP_RUNTIME=test
streamlit run app.py
```

Because auth is managed-identity-only, **the live sign-in flow cannot be
completed on a local machine** — there is no reachable IMDS/App Service
identity endpoint outside Azure, so `acquire_token()` will fail past the
redirect step. Local `streamlit run app.py` is for UI layout and
`graph.py` parsing work, exercised with a manually-obtained token or
temporarily stubbed claims — not for validating the end-to-end sign-in
flow. Verify real sign-in by deploying to an Azure dev slot / App Service
instance where managed identity is actually available.

If a localhost redirect URI (e.g. `http://localhost:8501/`) is exercised
against real Entra (e.g. from a dev VM with IMDS access), it must also be
registered on the app registration in Entra.

## Deployment (App Service + GitHub Actions)

- Workflow triggers on push to `main`: checkout, set up Python 3.11, install
  `requirements.txt`, optional lint/tests, then `azure/webapps-deploy`.
- **Azure login is owned by the company CI/CD team.** The workflow defaults to
  **OIDC federated credentials** (`azure/login` with `id-token: write`) and
  includes a commented publish-profile fallback. Do NOT invent secret values;
  document the exact secret names the workflow expects and let the team supply
  them.
- App Service **startup command** for Streamlit (document in README), e.g.:
  `python -m streamlit run app.py --server.port 8000 --server.address 0.0.0.0`
- How the pipeline authenticates to Azure does NOT affect app code — keep them
  decoupled.

## Definition of done for a change

- No secrets added anywhere; `.gitignore` still covers `.env`, caches, `.venv`.
- Dependencies pinned.
- Tokens never logged or rendered.
- MSAL auth logic stays isolated behind the shared `get_user_claims()` /
  `get_graph_token()` interface; no Easy Auth path is introduced.
- README updated if behavior, env vars, or run/deploy steps changed.
- Small, descriptive commit.

## Authoritative references (fetch when implementing auth)

- MSAL for Python: https://learn.microsoft.com/en-us/entra/msal/python/
- Client applications (MSAL Python): https://learn.microsoft.com/en-us/entra/msal/python/getting-started/client-applications
- Microsoft Graph /me user resource: https://learn.microsoft.com/en-us/graph/api/user-get
