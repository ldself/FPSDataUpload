"""Load all configuration from environment variables. No literals elsewhere."""
from __future__ import annotations

import os
import re

from dotenv import load_dotenv

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


load_dotenv()

_REQUIRED = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "REDIRECT_URI")
_missing = [k for k in _REQUIRED if not os.getenv(k)]
if _missing:
    raise EnvironmentError(f"Missing required environment variables: {', '.join(_missing)}")

AZURE_TENANT_ID: str = os.environ["AZURE_TENANT_ID"]
if not _UUID_RE.match(AZURE_TENANT_ID):
    raise EnvironmentError(
        "AZURE_TENANT_ID must be a valid UUID (e.g. xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx)"
    )
AZURE_CLIENT_ID: str = os.environ["AZURE_CLIENT_ID"]
# Leave unset to use managed identity (preferred on App Service).
AZURE_CLIENT_SECRET: str | None = os.getenv("AZURE_CLIENT_SECRET") or None
REDIRECT_URI: str = os.environ["REDIRECT_URI"]
GRAPH_SCOPES: list[str] = os.getenv("GRAPH_SCOPES", "User.Read").split()
AUTHORITY: str = f"https://login.microsoftonline.com/{AZURE_TENANT_ID}"
