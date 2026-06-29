"""MSAL authorization-code flow.

Token cache and CSRF state are stored in temp files because Streamlit
WebSocket sessions don't survive a browser redirect (OAuth flow navigates
away from the app and back, creating a new session each time).
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from pathlib import Path

import msal
import requests as _requests

import config


def _get_managed_identity_assertion() -> str:
    """Return a managed identity token for use as a client_assertion.

    On App Service, IDENTITY_ENDPOINT and IDENTITY_HEADER are injected by the
    platform. We request a token for api://AzureADTokenExchange so that Entra
    will accept it as a federated identity credential for the app registration.
    """
    endpoint = os.environ.get("IDENTITY_ENDPOINT")
    header = os.environ.get("IDENTITY_HEADER")
    if endpoint and header:
        resp = _requests.get(
            endpoint,
            headers={"X-IDENTITY-HEADER": header},
            params={"resource": "api://AzureADTokenExchange", "api-version": "2019-08-01"},
            timeout=5,
        )
    else:
        resp = _requests.get(
            "http://169.254.169.254/metadata/identity/oauth2/token",
            headers={"Metadata": "true"},
            params={"resource": "api://AzureADTokenExchange", "api-version": "2018-02-01"},
            timeout=5,
        )
    resp.raise_for_status()
    return resp.json()["access_token"]


# ── Paths for server-side persistence across the OAuth redirect ────────────────
_CACHE_FILE = Path(tempfile.gettempdir()) / "fps_msal_token_cache.bin"
# Pending states: {state_value: unix_timestamp}. Cleaned up after use.
_STATE_FILE = Path(tempfile.gettempdir()) / "fps_msal_states.json"
_STATE_MAX_AGE = 900  # 15 minutes; OAuth codes expire well before this


def _write_secure(path: Path, data: str) -> None:
    """Write data to path with mode 0o600 (owner read/write only)."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)


# ── Token cache helpers ────────────────────────────────────────────────────────

def _load_cache() -> msal.SerializableTokenCache:
    cache = msal.SerializableTokenCache()
    if _CACHE_FILE.exists():
        cache.deserialize(_CACHE_FILE.read_text(encoding="utf-8"))
    return cache


def _save_cache(cache: msal.SerializableTokenCache) -> None:
    if cache.has_state_changed:
        _write_secure(_CACHE_FILE, cache.serialize())


# ── CSRF state helpers ─────────────────────────────────────────────────────────

def _register_state(state: str) -> None:
    store: dict[str, float] = {}
    if _STATE_FILE.exists():
        try:
            store = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    now = time.time()
    store = {k: v for k, v in store.items() if now - v < _STATE_MAX_AGE}
    store[state] = now
    _write_secure(_STATE_FILE, json.dumps(store))


def _consume_state(state: str) -> bool:
    """Return True and remove the state if it was registered and not expired; False otherwise."""
    if not _STATE_FILE.exists():
        return False
    try:
        store: dict[str, float] = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False
    if state not in store:
        return False
    now = time.time()
    expired = now - store[state] >= _STATE_MAX_AGE
    del store[state]
    _write_secure(_STATE_FILE, json.dumps(store))
    return not expired


# ── App factory ────────────────────────────────────────────────────────────────

def _build_app(cache: msal.SerializableTokenCache) -> msal.ConfidentialClientApplication:
    # Prefer workload identity federation (no stored secret) when AZURE_CLIENT_SECRET
    # is not set. Passes a callable so MSAL fetches a fresh assertion on each use.
    if config.AZURE_CLIENT_SECRET:
        credential: str | dict = config.AZURE_CLIENT_SECRET
    else:
        credential = {"client_assertion": _get_managed_identity_assertion}

    return msal.ConfidentialClientApplication(
        client_id=config.AZURE_CLIENT_ID,
        client_credential=credential,
        authority=config.AUTHORITY,
        token_cache=cache,
    )


# ── Public interface ───────────────────────────────────────────────────────────

def get_authorization_url() -> str:
    """Return the MSAL authorization URL. Registers a CSRF state token server-side."""
    state = secrets.token_urlsafe(16)
    _register_state(state)
    cache = _load_cache()
    app = _build_app(cache)
    return app.get_authorization_request_url(
        scopes=config.GRAPH_SCOPES,
        state=state,
        redirect_uri=config.REDIRECT_URI,
    )


def acquire_token(code: str, state: str) -> dict | None:
    """Exchange an auth code for tokens after verifying the CSRF state.

    Returns:
        None                              = CSRF state was invalid or not found.
        dict with "error" key             = MSAL authentication error; caller may
                                            display result["error_description"].
        dict with "access_token" key      = success.
    """
    if not _consume_state(state):
        return None
    cache = _load_cache()
    app = _build_app(cache)
    result = app.acquire_token_by_authorization_code(
        code=code,
        scopes=config.GRAPH_SCOPES,
        redirect_uri=config.REDIRECT_URI,
    )
    _save_cache(cache)
    return result  # caller checks for "error" key; None means CSRF failure only


def get_user_claims() -> dict:
    """Return the signed-in user's identity claims, or {} if not signed in."""
    cache = _load_cache()
    app = _build_app(cache)
    accounts = app.get_accounts()
    if not accounts:
        return {}
    result = app.acquire_token_silent(scopes=config.GRAPH_SCOPES, account=accounts[0])
    _save_cache(cache)
    if not result or "access_token" not in result:
        return {}
    # id_token_claims is absent when MSAL returns a cached access token without
    # re-issuing an ID token; fall back to the account username so callers get a
    # non-empty dict as proof of authentication.
    claims = result.get("id_token_claims") or {}
    if not claims:
        username = accounts[0].get("username") or ""
        if username:
            claims = {"preferred_username": username}
    return claims


def sign_out() -> None:
    """Remove all cached accounts and their tokens from the server-side cache."""
    cache = _load_cache()
    app = _build_app(cache)
    for account in app.get_accounts():
        app.remove_account(account)
    _save_cache(cache)


def get_graph_token() -> str | None:
    """Return a valid Graph access token from the cache, or None."""
    cache = _load_cache()
    app = _build_app(cache)
    accounts = app.get_accounts()
    if not accounts:
        return None
    result = app.acquire_token_silent(scopes=config.GRAPH_SCOPES, account=accounts[0])
    _save_cache(cache)
    if not result or "access_token" not in result:
        return None
    return result["access_token"]
