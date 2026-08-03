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

APP_RUNTIME: str = os.getenv("APP_RUNTIME", "")
if APP_RUNTIME == "test":
    _runtime_allowed = True
elif APP_RUNTIME == "azure-app-service":
    _runtime_allowed = bool(os.getenv("WEBSITE_INSTANCE_ID"))
else:
    _runtime_allowed = False

if not _runtime_allowed:
    raise EnvironmentError(
        "Unsupported runtime. This application only runs on Azure App Service. "
        "Set APP_RUNTIME=test only for automated tests."
    )

_REQUIRED = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "REDIRECT_URI", "AZURE_ENTRA_GROUP_ID")
_missing = [k for k in _REQUIRED if not os.getenv(k)]
if _missing:
    raise EnvironmentError(f"Missing required environment variables: {', '.join(_missing)}")

AZURE_TENANT_ID: str = os.environ["AZURE_TENANT_ID"]
if not _UUID_RE.match(AZURE_TENANT_ID):
    raise EnvironmentError(
        "AZURE_TENANT_ID must be a valid UUID (e.g. xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx)"
    )
AZURE_CLIENT_ID: str = os.environ["AZURE_CLIENT_ID"]
REDIRECT_URI: str = os.environ["REDIRECT_URI"]
AZURE_ENTRA_GROUP_ID: str = os.environ["AZURE_ENTRA_GROUP_ID"]
if not _UUID_RE.match(AZURE_ENTRA_GROUP_ID):
    raise EnvironmentError(
        "AZURE_ENTRA_GROUP_ID must be a valid UUID (e.g. xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx)"
    )
GRAPH_SCOPES: list[str] = os.getenv("GRAPH_SCOPES", "User.Read GroupMember.Read.All").split()
AUTHORITY: str = f"https://login.microsoftonline.com/{AZURE_TENANT_ID}"
