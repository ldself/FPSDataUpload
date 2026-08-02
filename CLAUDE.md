# CLAUDE.md

Project context for Claude Code. Read this fully before making changes.

## What this project is

A **Streamlit + Python** web app — the **Data Upload Portal** — that
authenticates a user against the company's **Microsoft Entra** directory,
restricts access to members of a designated Entra ID security group, and
lets authorized data owners upload `.parquet`/`.csv` data files (up to 3 GB,
chunked over 100 MB) to a centralized **Azure Blob Storage** container with
structured metadata. Metadata is persisted to **Azure Table Storage**, and
the uploader plus an administrator distribution list are notified via email
(**Azure Communication Services**) and **Microsoft Teams** on completion. It
is hosted on **Azure App Service (Linux, Python 3.11)** and deployed via
**GitHub Actions** on push to `main`. Full requirements live in
`docs/DataUploadPortal_Requirements_Spec_v1.6.docx` (FR-01 through FR-05);
sections below reference the specific FR/NFR IDs they satisfy.

This is a learning/sample app, but it must be written to production security
standards because it runs in the company's Azure subscription.

### Roadmap and phase status

The app is built as a sequence of `step0N_<name>` branches, each merged to
`main` when reviewed and working. Do not skip ahead of this order — later
phases assume earlier ones are merged.

| Phase | Branch | Status | Scope |
|---|---|---|---|
| 1 | `step01_project_scaffolding` … `step05_deployment_and_actions` | **Complete** | Entra SSO sign-in, Graph profile display (FR-01-1–FR-01-4) |
| 2 | `step06_group_authorization` | Planned | Gate access on Entra group membership (FR-01-5, FR-01-6) |
| 3 | `step07_reference_data_and_metadata` | Planned | Reference data + Step-1 metadata collection UI (FR-02) |
| 4 | `step08_storage_module` | Planned | File selection/validation, blob upload, Table Storage metadata persistence (FR-03, FR-04) |
| 5 | `step09_notifications` | Planned | Email (ACS) + Teams notifications (FR-05) |
| 6 | `step10_streamlit_ui_integration` | Planned | Full 3-step wizard UI tying phases 2–5 together (Section 10) |
| 7 | `step11_infra_and_deployment` | Planned | Provision Storage/Key Vault/ACS/Teams webhook; update infra scripts and CI (Sections 6, 7.3, 11) |

Sections below describe **target design** for planned phases as well as
current behavior, each labeled with its phase so it's clear what's actually
implemented versus what a future phase should build. When in doubt, the
Roadmap table above is authoritative for status.

## Golden rules (do not violate)

1. **No secrets in the repo, ever.** No client secrets, tenant IDs, client IDs,
   tokens, connection strings, storage keys, ACS keys, Teams webhook URLs, or
   publish profiles in source, comments, commit messages, or test fixtures.
   All config comes from environment variables / App Service application
   settings, sourced from **Azure Key Vault** in production once Phase 7
   provisions it. Maintain `.env.example` with placeholder keys only.
2. **Never log, print, or render tokens or raw claims** containing secrets.
   Access tokens and ID tokens must not appear in the UI or logs.
3. **Pin dependencies** in `requirements.txt` with explicit versions.
4. **Ask before destructive or irreversible actions** (deleting files, force
   pushing, rewriting git history, changing deploy config).
5. **Prefer reading the live official docs over memory** for MSAL/Entra/Graph
   and, from Phase 4 onward, the Azure Storage/Table/Communication Services
   SDKs, since these APIs change. See "Authoritative references" below and
   fetch them when implementing each phase.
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
- **Spec conflict, resolved:** the requirements spec's IT admin checklist
  (Section 7.2, item 4) instructs creating an App Registration client secret.
  Do not follow that step — it contradicts this project's managed-identity-only
  rule, and `auth.py` already implements the correct federated-credential
  approach. When provisioning per the spec's checklist, skip client-secret
  creation and configure a federated identity credential on the App
  Registration instead (subject tied to the App Service / user-assigned
  managed identity, same pattern already used for the GitHub Actions OIDC
  federated credential — see "Deployment" below).

Since managed identity only resolves on Azure, the live sign-in flow cannot be
exercised from a local machine. See "Local development" below for what that
means in practice.

### Group-based authorization (Phase 2 — planned)

FR-01-5 and FR-01-6 require gating all upload functionality behind Entra ID
security group membership, re-checked every session. `graph.py` already
fetches `/me/memberOf` (paginated) for profile display, but nothing today
denies access based on it — this is the gap Phase 2 closes.

Target design:
- Add a required `AZURE_ENTRA_GROUP_ID` config value (the group's Object ID)
  read in `config.py`, no literal group IDs in code.
- Add `GroupMember.Read.All` to the delegated `GRAPH_SCOPES` default alongside
  `User.Read`.
- After token acquisition, call Graph `GET /v1.0/me/memberOf` (reusing/
  extending the existing pagination logic in `graph.py`) and check whether
  `AZURE_ENTRA_GROUP_ID` is present among the returned group object IDs.
- If absent, `app.py` renders an "Access Denied" state — distinct from the
  existing "Sign-in failed" state — and must not render any upload UI.
- Re-evaluate membership on each new session (not cached across sign-ins),
  per FR-01-6.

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

Delegated scope baseline: `User.Read` (plus `GroupMember.Read.All` from Phase 2
onward — see above). Note in code comments when a field needs a broader scope
the tenant may not have granted.

## Reference data & metadata collection (Phase 3 — planned)

Satisfies FR-02. Reference data (projection types → valuation dates → base
scenarios → sensitivity scenarios) lives in `data/reference_data.json`
(source of truth) with an equivalent `data/reference_data.yaml`; both are
committed and updated by editing + redeploying, no in-app admin UI (per the
spec's Assumptions, Section 12.2). Step 1 of the UI presents Projection Type
and Valuation Date as `st.selectbox`, Base/Sensitivity Scenarios as
`st.multiselect`, cascading: valuation dates depend on projection type, base
scenarios depend on valuation date, sensitivity scenarios depend on base
scenario(s) and are optional. Projection Type, Valuation Date, and at least
one Base Scenario are mandatory before the upload button can enable
(FR-02-5). Uploader email/display name are taken from the Entra ID token,
never user-editable (FR-02-6).

## File storage & upload (Phase 4 — planned)

Satisfies FR-03 and FR-04. New module `storage.py`:
- Accepts multiple `.parquet`/`.csv` files (client-side extension check;
  reject others with a clear error) up to 3 GB each (FR-03-4, FR-03-5).
- Blob path: `{projection_type}/{valuation_date}/{upload_timestamp_utc}/{original_filename}`.
  Never overwrites an existing blob — the timestamp segment makes re-uploads
  distinct objects (FR-03-7).
- Files ≤100 MB use a single PUT; files >100 MB use chunked/block upload via
  the Azure Blob Storage SDK (FR-03-8).
- Per-file progress (`st.progress`) and per-file success/failure status;
  partial failures reported clearly; already-succeeded files are skipped on
  retry (FR-03-9–FR-03-11).
- `is_reupload` is set when a blob already exists under the same
  `{projection_type}/{valuation_date}/{original_filename}` regardless of
  timestamp; `prior_blob_path` records the most recent prior path
  (FR-04-4).
- For each successfully uploaded file, write a record to the `UploadRecords`
  Azure Table Storage table: `PartitionKey = {projection_type}_{valuation_date}`,
  `RowKey` = UUID per file, plus the full field list in FR-04-2 (uploader
  identity, metadata selections, blob path, size, timestamp, status,
  re-upload info, nullable error message) (FR-04-1–FR-04-3).
- Access to Blob Storage and Table Storage uses **managed identity** with
  least-privilege RBAC (`Storage Blob Data Contributor`, `Storage Table Data
  Contributor`) — same "no stored credentials" posture as golden rule 1 and
  the auth module, not a connection string.

## Notifications (Phase 5 — planned)

Satisfies FR-05. New module `notifications.py`:
- On successful completion of all uploads in a session, send an email via
  Azure Communication Services: To the uploader, CC the administrator
  distribution list (a comma-separated env var, admin-managed, no in-app UI)
  (FR-05-1). Body includes uploader identity, timestamp, all selected
  metadata, per-file name/size/blob-path, re-upload flag + prior path where
  applicable, and overall status (FR-05-2).
- Post an Adaptive Card to a configured Microsoft Teams channel via Incoming
  Webhook with the same key fields, collapsing the file list above 5 files
  (FR-05-3, FR-05-4).
- Notification failures are logged but never roll back or fail the upload
  transaction (FR-05-5) — same "don't let a secondary concern break the
  primary transaction" posture used for optional Application Insights
  telemetry.

## UI behavior (`app.py`)

### Current (Phase 1)
- Unauthenticated load: show a clear "Sign in" action that triggers the MSAL
  sign-in flow.
- Success: a "Success" header, the profile rendered cleanly — photo if available,
  key fields prominent, remaining fields in an expandable section.
- Failure: a "Sign-in failed" page showing the error reason and a retry control.
- Never render tokens or secrets.

### Target end-state (Phase 6 — `step10_streamlit_ui_integration`)
Per the spec's UI/UX wireframe (Section 10), `app.py` becomes a single-page
3-step wizard, replacing the profile-display page above:
- **Header bar:** app title, signed-in user's display name/email, Sign Out.
- **Access Denied state** (Phase 2): shown instead of the wizard when the
  user isn't a member of the required Entra group.
- **Step 1 — Provide Metadata:** the cascading dropdowns/multiselects from
  "Reference data & metadata collection" above.
- **Step 2 — Select Files:** `st.file_uploader(accept_multiple_files=True)`
  restricted to `.parquet`/`.csv`; table of selected files (name, size, type,
  re-upload indicator, remove button).
- **Step 3 — Upload:** Upload button disabled until the three mandatory
  metadata fields and at least one valid file are present; per-file progress
  bars and status indicators (✅/⚠️/❌); summary message on completion.
- **Session reset:** a "Start New Upload" button clears all wizard state
  after a successful upload.
- Never render tokens or secrets — unchanged from Phase 1.

## Repository layout

```
.
├── app.py                        # Streamlit UI (Phase 1: profile page; Phase 6: 3-step wizard)
├── auth.py                       # MSAL authentication (authorization code flow)
├── graph.py                      # Microsoft Graph profile + group membership fetching
├── config.py                     # Loads all config from env; no literals
├── storage.py                    # (Phase 4, planned) Blob upload + Table Storage metadata
├── notifications.py              # (Phase 5, planned) ACS email + Teams webhook notifications
├── data/
│   ├── reference_data.json       # (Phase 3, planned) Source of truth for dropdowns
│   └── reference_data.yaml       # (Phase 3, planned) Equivalent YAML representation
├── requirements.txt              # Pinned dependencies
├── requirements-dev.txt          # Dev/lint/test dependencies
├── tests/                        # (Phases 2-5, planned) pytest suite per module
├── docs/
│   └── DataUploadPortal_Requirements_Spec_v1.6.docx   # Full requirements spec
├── .env.example                  # Placeholder env keys only (committed)
├── .env                          # Real local values (NEVER committed)
├── .gitignore
├── README.md
├── CLAUDE.md
├── infra/                        # Provisioning scripts (extended in Phase 7 for
│                                  # Storage/Key Vault/ACS/Teams resources)
└── .github/workflows/
    └── deploy.yml                # CI/CD to Azure App Service
```

## Configuration (environment variables)

All read in `config.py`. Real values live in `.env` locally (gitignored) and in
App Service application settings in Azure — sourced from Key Vault references
once Phase 7 provisions it. `.env.example` lists keys only.

| Variable | Phase | Purpose |
|---|---|---|
| `AZURE_TENANT_ID` | 1 | Entra tenant ID |
| `AZURE_CLIENT_ID` | 1 | App registration client ID |
| `REDIRECT_URI` | 1 | e.g. `https://<app>.azurewebsites.net/` (and localhost for dev) |
| `GRAPH_SCOPES` | 1 | space-delimited, default `User.Read`; add `GroupMember.Read.All` in Phase 2 |
| `APP_RUNTIME` | 1 | `azure-app-service` in production (requires App Service's `WEBSITE_INSTANCE_ID`) or `test` for automated tests / local UI work. `config.py` refuses to start otherwise. |
| `AZURE_ENTRA_GROUP_ID` | 2 (planned) | Object ID of the Entra security group authorized to use the portal |
| `AZURE_STORAGE_ACCOUNT_URL` | 4 (planned) | Blob/Table Storage account endpoint; access via managed identity, not a connection string |
| `BLOB_CONTAINER_NAME` | 4 (planned) | Target container for uploads (spec default: `data-uploads`) |
| `UPLOAD_TABLE_NAME` | 4 (planned) | Table Storage table for upload metadata (spec default: `UploadRecords`) |
| `ACS_CONNECTION_INFO` | 5 (planned) | Azure Communication Services email sending config (exact shape TBD in Phase 5 — connection string vs. managed identity, per Key Vault storage) |
| `ADMIN_NOTIFICATION_LIST` | 5 (planned) | Comma-separated admin email addresses (CC on upload notifications) |
| `TEAMS_WEBHOOK_URL` | 5 (planned) | Microsoft Teams Incoming Webhook URL |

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

**Open question for Phase 4 (`step08_storage_module`):** since Blob/Table
Storage access is also managed-identity-only in production, decide then
whether local development exercises `storage.py` against a real dev Storage
Account (with a developer's own `az login` credentials, not a stored key) or
an emulator (e.g. Azurite) — not decided yet, do not assume either while
implementing earlier phases.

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
- **Phase 7 (planned):** provisioning/deployment extends to the new Azure
  resources the spec requires — Storage Account (Blob + Table), Key Vault,
  Azure Communication Services, and the Teams Incoming Webhook — all in US
  regions per the spec's data-residency requirement (Section 5, NFR Data
  Residency). Update `infra/provision.sh`/`deploy.sh` and this section's
  resource list when that phase lands; do not add resource provisioning
  ad hoc in earlier phases.

## Definition of done for a change

- No secrets added anywhere; `.gitignore` still covers `.env`, caches, `.venv`.
- Dependencies pinned.
- Tokens never logged or rendered.
- MSAL auth logic stays isolated behind the shared `get_user_claims()` /
  `get_graph_token()` interface; no Easy Auth path is introduced.
- For Phases 2+, changes reference the FR/NFR ID(s) they satisfy (e.g.
  FR-01-5) in the commit message or PR description, so implementation stays
  traceable to `docs/DataUploadPortal_Requirements_Spec_v1.6.docx`.
- README updated if behavior, env vars, or run/deploy steps changed.
- Small, descriptive commit.

## Authoritative references (fetch when implementing each phase)

- MSAL for Python: https://learn.microsoft.com/en-us/entra/msal/python/
- Client applications (MSAL Python): https://learn.microsoft.com/en-us/entra/msal/python/getting-started/client-applications
- Microsoft Graph /me user resource: https://learn.microsoft.com/en-us/graph/api/user-get
- Microsoft Graph /me/memberOf (Phase 2): https://learn.microsoft.com/en-us/graph/api/user-list-memberof
- Azure Blob Storage Python SDK quickstart (Phase 4): https://learn.microsoft.com/en-us/azure/storage/blobs/storage-quickstart-blobs-python
- Azure Table Storage Python SDK quickstart (Phase 4): https://learn.microsoft.com/en-us/azure/storage/tables/table-storage-quickstart-python
- Azure Communication Services email quickstart (Phase 5): https://learn.microsoft.com/en-us/azure/communication-services/quickstarts/email/send-email
- Microsoft Teams Incoming Webhook (Phase 5): https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook
