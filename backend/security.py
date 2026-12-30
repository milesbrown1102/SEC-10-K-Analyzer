# backend/security.py
"""
Request-level protections for the API.

The API runs on 127.0.0.1, but a browser on the same machine will send
requests to it from any website the user visits. Two defences:

1. CORS is limited to the app's own origins, so other sites can't READ
   responses (follow list, alerts, reports).
2. State-changing requests (anything but GET/HEAD/OPTIONS) from a browser
   must come from an allowed origin. Simple cross-site POSTs skip the CORS
   preflight, so CORS alone doesn't stop them starting jobs. Requests with
   no browser origin headers (curl, scripts, tests) are allowed: they can't
   be forged by a web page.

Set MILESTONE_ALLOWED_ORIGINS (comma-separated) when serving from another
host. This is not authentication: before exposing the API beyond localhost,
add user accounts (see ROADMAP.md).
"""

import os
from typing import List

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

DEFAULT_ORIGINS = [
    "http://127.0.0.1:8000", "http://localhost:8000",
    "http://127.0.0.1:5173", "http://localhost:5173",
]
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def allowed_origins() -> List[str]:
    extra = os.environ.get("MILESTONE_ALLOWED_ORIGINS", "")
    return DEFAULT_ORIGINS + [o.strip().rstrip("/") for o in extra.split(",") if o.strip()]


def is_forbidden(method: str, origin: str, fetch_site: str, allowed: List[str]) -> bool:
    """Pure function: should this request be refused as cross-site?"""
    if method.upper() in SAFE_METHODS:
        return False
    if origin:
        return origin.rstrip("/") not in allowed
    # Browsers that omit Origin still label cross-site requests.
    return fetch_site.lower() == "cross-site"


class CrossSiteWriteGuard(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if is_forbidden(request.method, request.headers.get("origin", ""),
                        request.headers.get("sec-fetch-site", ""), allowed_origins()):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        return await call_next(request)
