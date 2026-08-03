"""Tests for config.py's AZURE_ENTRA_GROUP_ID validation and GRAPH_SCOPES default (FR-01-5)."""
from __future__ import annotations

import pytest


def test_missing_group_id_raises(valid_env, import_config, monkeypatch):
    monkeypatch.delenv("AZURE_ENTRA_GROUP_ID", raising=False)
    with pytest.raises(EnvironmentError, match="AZURE_ENTRA_GROUP_ID"):
        import_config()


def test_non_uuid_group_id_raises(valid_env, import_config, monkeypatch):
    monkeypatch.setenv("AZURE_ENTRA_GROUP_ID", "not-a-uuid")
    with pytest.raises(EnvironmentError, match="AZURE_ENTRA_GROUP_ID must be a valid UUID"):
        import_config()


def test_valid_config_loads(valid_env, import_config):
    config = import_config()
    assert config.AZURE_ENTRA_GROUP_ID == valid_env["AZURE_ENTRA_GROUP_ID"]


def test_graph_scopes_default_includes_group_scope(valid_env, import_config):
    config = import_config()
    assert "User.Read" in config.GRAPH_SCOPES
    assert "GroupMember.Read.All" in config.GRAPH_SCOPES


def test_graph_scopes_override_respected(valid_env, import_config, monkeypatch):
    monkeypatch.setenv("GRAPH_SCOPES", "User.Read")
    config = import_config()
    assert config.GRAPH_SCOPES == ["User.Read"]
