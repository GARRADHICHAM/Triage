"""API-key authentication (``X-API-Key``), compared in constant time.

The client *name* is bound to the request's log context; the key itself is never logged.
"""

import hmac
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from triage.api.dependencies import get_app_settings
from triage.config import Settings

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    api_key: Annotated[str | None, Security(API_KEY_HEADER)],
) -> str:
    if api_key:
        candidate = api_key.encode()
        for name, secret in settings.api_keys.items():
            if hmac.compare_digest(candidate, secret.get_secret_value().encode()):
                structlog.contextvars.bind_contextvars(client=name)
                request.state.client = name
                return name
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid API key.",
        headers={"WWW-Authenticate": "APIKey"},
    )
