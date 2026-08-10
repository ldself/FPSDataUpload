"""Fetch the signed-in user's profile from Microsoft Graph.

Degrades gracefully: partial data is returned with an 'errors' list when
a field, scope, or endpoint is unavailable. Never raises to the UI.
"""
from __future__ import annotations

import logging

import requests


_log = logging.getLogger(__name__)
_PHOTO_MAX_BYTES = 5 * 1024 * 1024  # 5 MB


_BASE = "https://graph.microsoft.com/v1.0"
_TIMEOUT = 10
_MEMBEROF_PAGE_LIMIT = 200  # max items to collect across pages

# All fields below are available under the default User.Read delegated scope.
# Fields marked [broader scope] may require additional grants (e.g.
# User.ReadBasic.All or User.Read.All) — they are included in $select but will
# simply be absent from the response if the scope is not consented.
_ME_SELECT = ",".join([
    "displayName",
    "givenName",
    "surname",
    "userPrincipalName",
    "mail",
    "jobTitle",
    "department",
    "officeLocation",
    "mobilePhone",
    "businessPhones",
    "employeeId",          # [broader scope] User.Read.All on some tenants
    "companyName",
    "preferredLanguage",
    "userType",
    "accountEnabled",
    "streetAddress",
    "city",
    "state",
    "postalCode",
    "country",
    "faxNumber",
    "imAddresses",
    "onPremisesSamAccountName",     # populated only for on-prem synced accounts
    "onPremisesUserPrincipalName",  # populated only for on-prem synced accounts
    "onPremisesLastSyncDateTime",   # populated only for on-prem synced accounts
    "createdDateTime",
    "id",
])

_MANAGER_SELECT = ",".join([
    "displayName",
    "mail",
    "userPrincipalName",
    "jobTitle",
    "department",
    "id",
])


def _get(url: str, headers: dict, **kwargs) -> requests.Response:
    return requests.get(url, headers=headers, timeout=_TIMEOUT, **kwargs)


def _fetch_memberof_pages(headers: dict) -> tuple[list[dict], list[str]]:
    """Collect all pages of /me/memberOf up to _MEMBEROF_PAGE_LIMIT items."""
    items: list[dict] = []
    errors: list[str] = []
    url: str | None = f"{_BASE}/me/memberOf?$top=100"

    while url and len(items) < _MEMBEROF_PAGE_LIMIT:
        try:
            r = _get(url, headers)
            if r.status_code in (403, 404):
                break
            r.raise_for_status()
            body = r.json()
            items.extend(body.get("value", []))
            url = body.get("@odata.nextLink")
        except Exception as exc:
            _log.warning("Graph /me request failed; error_type=: %s",
                        type(exc).__name__
            )
            break

    return items, errors


def get_member_group_ids(access_token: str) -> tuple[list[str], list[str]]:
    """Return (group_ids, errors) from /me/memberOf for authorization checks."""
    headers = {"Authorization": f"Bearer {access_token}"}
    raw_groups, errors = _fetch_memberof_pages(headers)
    return [g["id"] for g in raw_groups if g.get("id")], errors


def get_profile(access_token: str) -> dict:
    """Return a dict with keys: me, manager, groups, photo (bytes|None), errors.

    Groups is a list of dicts with keys: id, displayName, type (e.g.
    '#microsoft.graph.group' or '#microsoft.graph.directoryRole').
    The 'errors' list is non-empty only when an endpoint failed unexpectedly —
    403/404 responses for optional endpoints are silently skipped.
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    profile: dict = {
        "me": {},
        "manager": None,
        "groups": [],
        "photo": None,
        "errors": [],
    }

    # /me — core identity and contact fields
    try:
        r = _get(f"{_BASE}/me", headers, params={"$select": _ME_SELECT})
        r.raise_for_status()
        profile["me"] = r.json()
        profile["me"].pop("@odata.context", None)
    except Exception as exc:
        _log.warning(
            "Graph /me request failed; error_type=%s",
            type(exc).__name__,
        )
        profile["errors"].append("/me endpoint unavailable")

    # /me/manager — 403/404 expected when no manager is set or not permitted
    try:
        r = _get(f"{_BASE}/me/manager", headers, params={"$select": _MANAGER_SELECT})
        if r.status_code not in (403, 404):
            r.raise_for_status()
            manager = r.json()
            manager.pop("@odata.context", None)
            profile["manager"] = manager
    except Exception as exc:
        _log.warning(
            "Graph /me/manager request failed; error_type=%s",
            type(exc).__name__,
        )
        profile["errors"].append("/me/manager endpoint unavailable")

    # /me/memberOf — groups and directory roles; needs Directory.Read.All for
    # transitive memberships; User.Read gives direct memberships only
    raw_groups, group_errors = _fetch_memberof_pages(headers)
    profile["errors"].extend(group_errors)
    profile["groups"] = [
        {
            "id": g.get("id", ""),
            "displayName": g.get("displayName") or "",
            "type": g.get("@odata.type", ""),
        }
        for g in raw_groups
        if g.get("id")
    ]

    # /me/photo/$value — absent or 404 when no photo is set; not an error
    try:
        r = _get(f"{_BASE}/me/photo/$value", headers)
        if r.status_code == 200:
            ct = r.headers.get("Content-Type", "")
            if ct.startswith("image/") and len(r.content) <= _PHOTO_MAX_BYTES:
                profile["photo"] = r.content
    except Exception as exc:
        _log.warning(
            "Graph /me/photo request failed; error_type=%s",
            type(exc).__name__,
        )

    return profile
