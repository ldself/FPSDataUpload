"""Fetch the signed-in user's profile from Microsoft Graph.

Degrades gracefully: partial data is returned with an 'errors' list when
a field, scope, or endpoint is unavailable. Never raises to the UI.
"""
from __future__ import annotations

import requests


_BASE = "https://graph.microsoft.com/v1.0"
_TIMEOUT = 10

# Fields available under User.Read (default scope).
# Broader scopes (e.g. User.ReadBasic.All) may be needed for some fields.
_ME_SELECT = (
    "displayName,givenName,surname,userPrincipalName,mail,"
    "jobTitle,department,officeLocation,mobilePhone,businessPhones,"
    "employeeId,companyName,preferredLanguage,id"
)


def get_profile(access_token: str) -> dict:
    """Return a dict with keys: me, manager, groups, photo (bytes|None), errors."""
    headers = {"Authorization": f"Bearer {access_token}"}
    profile: dict = {
        "me": {},
        "manager": None,
        "groups": [],
        "photo": None,
        "errors": [],
    }

    # /me ── core identity fields
    try:
        r = requests.get(
            f"{_BASE}/me",
            headers=headers,
            params={"$select": _ME_SELECT},
            timeout=_TIMEOUT,
        )
        r.raise_for_status()
        profile["me"] = r.json()
    except Exception as exc:
        profile["errors"].append(f"/me: {exc}")

    # /me/manager ── 403/404 expected when not permitted or not set
    try:
        r = requests.get(f"{_BASE}/me/manager", headers=headers, timeout=_TIMEOUT)
        if r.status_code not in (403, 404):
            r.raise_for_status()
            profile["manager"] = r.json()
    except Exception as exc:
        profile["errors"].append(f"/me/manager: {exc}")

    # /me/memberOf ── needs Directory.Read.All or similar for full results
    try:
        r = requests.get(f"{_BASE}/me/memberOf", headers=headers, timeout=_TIMEOUT)
        if r.status_code not in (403, 404):
            r.raise_for_status()
            profile["groups"] = [
                g.get("displayName") or g.get("id", "")
                for g in r.json().get("value", [])
                if g.get("displayName") or g.get("id")
            ]
    except Exception as exc:
        profile["errors"].append(f"/me/memberOf: {exc}")

    # /me/photo/$value ── absent or 404 when no photo is set
    try:
        r = requests.get(f"{_BASE}/me/photo/$value", headers=headers, timeout=_TIMEOUT)
        if r.status_code == 200:
            profile["photo"] = r.content
    except Exception as exc:
        profile["errors"].append(f"/me/photo: {exc}")

    return profile
