"""Tests for graph.get_member_group_ids, used to gate access on group membership (FR-01-5)."""
from __future__ import annotations

from unittest.mock import Mock

import graph


def _make_response(status_code=200, json_data=None):
    resp = Mock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    if status_code >= 400:
        resp.raise_for_status.side_effect = Exception(f"HTTP {status_code}")
    else:
        resp.raise_for_status.return_value = None
    return resp


def test_returns_group_ids_from_single_page(monkeypatch):
    page = {
        "value": [
            {"id": "group-1", "displayName": "Group One"},
            {"id": "group-2", "displayName": "Group Two"},
        ]
    }
    monkeypatch.setattr(graph, "_get", lambda url, headers, **kw: _make_response(json_data=page))

    ids, errors = graph.get_member_group_ids("fake-token")

    assert ids == ["group-1", "group-2"]
    assert errors == []


def test_target_group_present(monkeypatch):
    page = {"value": [{"id": "target-group"}]}
    monkeypatch.setattr(graph, "_get", lambda url, headers, **kw: _make_response(json_data=page))

    ids, _errors = graph.get_member_group_ids("fake-token")

    assert "target-group" in ids


def test_target_group_absent(monkeypatch):
    page = {"value": [{"id": "other-group"}]}
    monkeypatch.setattr(graph, "_get", lambda url, headers, **kw: _make_response(json_data=page))

    ids, _errors = graph.get_member_group_ids("fake-token")

    assert "target-group" not in ids


def test_follows_pagination(monkeypatch):
    page1 = {
        "value": [{"id": "group-1"}],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/memberOf?$skiptoken=abc",
    }
    page2 = {"value": [{"id": "group-2"}]}
    responses = [_make_response(json_data=page1), _make_response(json_data=page2)]

    monkeypatch.setattr(graph, "_get", lambda url, headers, **kw: responses.pop(0))

    ids, errors = graph.get_member_group_ids("fake-token")

    assert ids == ["group-1", "group-2"]
    assert errors == []


def test_request_exception_returns_errors_not_raise(monkeypatch):
    def fake_get(url, headers, **kw):
        raise ConnectionError("network down")

    monkeypatch.setattr(graph, "_get", fake_get)

    ids, errors = graph.get_member_group_ids("fake-token")

    assert ids == []
    assert errors
