"""Shared pytest fixtures for the FPSDataUpload test suite."""
from __future__ import annotations

import sys

import pytest


_REQUIRED_ENV = {
    "APP_RUNTIME": "test",
    "AZURE_TENANT_ID": "11111111-1111-1111-1111-111111111111",
    "AZURE_CLIENT_ID": "test-client-id",
    "REDIRECT_URI": "http://localhost:8501/",
    "AZURE_ENTRA_GROUP_ID": "22222222-2222-2222-2222-222222222222",
}


@pytest.fixture
def valid_env(monkeypatch):
    """Set a complete, valid set of config.py environment variables."""
    for key, value in _REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GRAPH_SCOPES", raising=False)
    return dict(_REQUIRED_ENV)


@pytest.fixture
def import_config(monkeypatch):
    """Import (or re-import) config.py fresh, picking up the current env vars.

    Patches out dotenv.load_dotenv so a developer's local .env file can never
    supply values the test didn't explicitly set.
    """
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    def _import():
        sys.modules.pop("config", None)
        import config

        return config

    yield _import
    sys.modules.pop("config", None)
