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
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

import msal
import portalocker
import requests as _requests

import config


_IMDS_TOKEN_URL = "http://169.254.169.254/metadata/identity/oauth2/token"
_MI_RESOURCE = "api://AzureADTokenExchange"


def _validate_identity_endpoint(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("IDENTITY_ENDPOINT must use http or https")
    if not parsed.netloc:
        raise ValueError("IDENTITY_ENDPOINT must include a host")
    if parsed.username or parsed.password:
        raise ValueError("IDENTITY_ENDPOINT must not include credentials")


def _safe_get(url: str, *, headers: dict[str, str], params: dict[str, str], timeout: int = 5):
    # Managed identity endpoints are local platform endpoints; disable proxy/env
    # settings and redirects to reduce token exfiltration risk.
    with _requests.Session() as session:
        session.trust_env = False
        return session.get(
            url,
            headers=headers,
            params=params,
            timeout=timeout,
            allow_redirects=False,
        )


def _get_managed_identity_assertion() -> str:
    """Return a managed identity token for use as a client_assertion.

    On App Service, IDENTITY_ENDPOINT and IDENTITY_HEADER are injected by the
    platform. We request a token for api://AzureADTokenExchange so that Entra
    will accept it as a federated identity credential for the app registration.
    """
    endpoint = os.environ.get("IDENTITY_ENDPOINT")
    header = os.environ.get("IDENTITY_HEADER")
    if endpoint and header:
        _validate_identity_endpoint(endpoint)
        resp = _safe_get(
            endpoint,
            headers={"X-IDENTITY-HEADER": header},
            params={"resource": _MI_RESOURCE, "api-version": "2019-08-01"},
            timeout=5,
        )
    else:
        resp = _safe_get(
            _IMDS_TOKEN_URL,
            headers={"Metadata": "true"},
            params={"resource": _MI_RESOURCE, "api-version": "2018-02-01"},
            timeout=5,
        )
    resp.raise_for_status()
    payload = resp.json()
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise ValueError("Managed identity endpoint response missing access_token")
    return token


# ── Paths for server-side persistence across the OAuth redirect ────────────────
_AUTH_DIR = Path(tempfile.gettempdir()) / "fps_msal"
_AUTH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
try:
    os.chmod(_AUTH_DIR, 0o700)
except OSError:
    pass

_LOCK_FILE = _AUTH_DIR / "storage.lock"
# Pending states: {state_value: {"ts": unix_timestamp, "cache_key": "..."}}.
_STATE_FILE = _AUTH_DIR / "states.json"
_STATE_MAX_AGE = 900  # 15 minutes; OAuth codes expire well before this
_CACHE_MAX_AGE = 7200  # Keep stale cache files for up to 2 hours.


def _cache_file(cache_key: str) -> Path:
    return _AUTH_DIR / f"cache_{cache_key}.bin"


def _cache_lock_file(cache_key: str) -> Path:
    return _AUTH_DIR / f"cache_{cache_key}.lock"


def _new_cache_key() -> str:
    return secrets.token_urlsafe(24)


@contextmanager
def _file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with portalocker.Lock(str(path), mode="a", timeout=5):
        yield


def _write_secure(path: Path, data: str) -> None:
    """Atomically write data to path with mode 0o600 where supported."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _prune_state_store(store: dict[str, dict], now: float) -> dict[str, dict]:
    pruned: dict[str, dict] = {}
    for state, meta in store.items():
        if not isinstance(meta, dict):
            continue
        ts = meta.get("ts")
        cache_key = meta.get("cache_key")
        if not isinstance(ts, (int, float)) or not isinstance(cache_key, str):
            continue
        if now - float(ts) >= _STATE_MAX_AGE:
            continue
        pruned[state] = {"ts": float(ts), "cache_key": cache_key}
    return pruned


def _cleanup_cache_files(now: float | None = None) -> None:
    now = now or time.time()
    cutoff = now - _CACHE_MAX_AGE
    for path in _AUTH_DIR.glob("cache_*.bin"):
        try:
            if path.stat().st_mtime < cutoff:
                cache_key = path.name.removeprefix("cache_").removesuffix(".bin")
                path.unlink()
                _cache_lock_file(cache_key).unlink(missing_ok=True)
        except OSError:
            continue
    # Prune any remaining old lock files (e.g., if the .bin was manually removed)
    for lock_path in _AUTH_DIR.glob("cache_*.lock"):
        try:
            if lock_path.stat().st_mtime < cutoff:
                lock_path.unlink()
        except OSError:
            continue


# ── Token cache helpers ────────────────────────────────────────────────────────

def _load_cache(cache_key: str) -> msal.SerializableTokenCache:
    cache = msal.SerializableTokenCache()
    path = _cache_file(cache_key)
    if path.exists():
        with _file_lock(_cache_lock_file(cache_key)):
            if path.exists():
                cache.deserialize(path.read_text(encoding="utf-8"))
    return cache


def _save_cache(cache_key: str, cache: msal.SerializableTokenCache) -> None:
    if cache.has_state_changed:
        with _file_lock(_cache_lock_file(cache_key)):
            _write_secure(_cache_file(cache_key), cache.serialize())


# ── CSRF state helpers ─────────────────────────────────────────────────────────

def _register_state(state: str, cache_key: str) -> None:
    now = time.time()
    with _file_lock(_LOCK_FILE):
        store = _prune_state_store(_read_json(_STATE_FILE), now)
        store[state] = {"ts": now, "cache_key": cache_key}
        _write_secure(_STATE_FILE, json.dumps(store, separators=(",", ":")))
        _cleanup_cache_files(now)


def _consume_state(state: str) -> str | None:
    """Consume and return the cache key for a valid state, else None."""
    now = time.time()
    with _file_lock(_LOCK_FILE):
        store = _prune_state_store(_read_json(_STATE_FILE), now)
        meta = store.pop(state, None)
        _write_secure(_STATE_FILE, json.dumps(store, separators=(",", ":")))
        _cleanup_cache_files(now)
    if not meta:
        return None
    cache_key = meta.get("cache_key")
    return cache_key if isinstance(cache_key, str) else None


# ── App factory ────────────────────────────────────────────────────────────────

def _build_app(cache: msal.SerializableTokenCache) -> msal.ConfidentialClientApplication:
    # Prefer workload identity federation (no stored secret) when AZURE_CLIENT_SECRET
    # is not set. Passes a callable so MSAL fetches a fresh assertion on each use.
    app_kwargs = {
        "client_id": config.AZURE_CLIENT_ID,
        "authority": config.AUTHORITY,
        "token_cache": cache,
    }
    app_kwargs.update(
        {
            "client_credential": {
                "client_assertion": _get_managed_identity_assertion,
            }
        }
    )

    return msal.ConfidentialClientApplication(**app_kwargs)


# ── Public interface ───────────────────────────────────────────────────────────

def get_authorization_url() -> tuple[str, str]:
    """Return (authorization_url, cache_key)."""
    state = secrets.token_urlsafe(16)
    cache_key = _new_cache_key()
    _register_state(state, cache_key)
    cache = _load_cache(cache_key)
    app = _build_app(cache)
    url = app.get_authorization_request_url(
        scopes=config.GRAPH_SCOPES,
        state=state,
        redirect_uri=config.REDIRECT_URI,
    )
    return url, cache_key


def acquire_token(code: str, state: str) -> tuple[dict | None, str | None]:
    """Exchange an auth code for tokens after verifying the CSRF state.

    Returns:
        (None, None)                      = CSRF state was invalid or not found.
        dict with "error" key             = MSAL authentication error; caller may
                                            display result["error_description"].
        dict with "access_token" key      = success.
    """
    cache_key = _consume_state(state)
    if not cache_key:
        return None, None
    cache = _load_cache(cache_key)
    app = _build_app(cache)
    result = app.acquire_token_by_authorization_code(
        code=code,
        scopes=config.GRAPH_SCOPES,
        redirect_uri=config.REDIRECT_URI,
    )
    _save_cache(cache_key, cache)
    return result, cache_key


def get_user_claims(cache_key: str | None) -> dict:
    """Return the signed-in user's identity claims, or {} if not signed in."""
    if not cache_key:
        return {}
    cache = _load_cache(cache_key)
    app = _build_app(cache)
    accounts = app.get_accounts()
    if not accounts:
        return {}
    result = app.acquire_token_silent(scopes=config.GRAPH_SCOPES, account=accounts[0])
    _save_cache(cache_key, cache)
    if not result or "access_token" not in result:
        return {}
    # id_token_claims is absent when MSAL returns a cached access token without
    # re-issuing an ID token; fall back to the account username so callers get a
    # non-empty dict as proof of authentication.
    claims = result.get("id_token_claims") or {}
    if not claims and accounts[0].get("username"):
        claims = {"preferred_username": accounts[0].get("username")}
    return claims


def sign_out(cache_key: str | None) -> None:
    """Remove all cached accounts and their tokens from the server-side cache."""
    if not cache_key:
        return
    cache = _load_cache(cache_key)
    app = _build_app(cache)
    for account in app.get_accounts():
        app.remove_account(account)
    _save_cache(cache_key, cache)
    try:
        _cache_file(cache_key).unlink(missing_ok=True)
    except OSError:
        pass


def get_graph_token(cache_key: str | None) -> str | None:
    """Return a valid Graph access token from the cache, or None."""
    if not cache_key:
        return None
    cache = _load_cache(cache_key)
    app = _build_app(cache)
    accounts = app.get_accounts()
    if not accounts:
        return None
    result = app.acquire_token_silent(scopes=config.GRAPH_SCOPES, account=accounts[0])
    _save_cache(cache_key, cache)
    if not result or "access_token" not in result:
        return None
    return result["access_token"]
