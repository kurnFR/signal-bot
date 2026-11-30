"""Best-effort audit entries for state-changing routes.

``audit`` never raises: an audit-write failure must not block or roll back the
control the operator just used (``log_audit`` itself also swallows DB errors).
Never put secrets (API keys, tokens, passwords) in ``details``.
"""
import logging
from typing import Any, Dict, Optional

from fastapi import Request

from web.auth import log_audit

_logger = logging.getLogger("web.route_audit")


def audit(request: Optional[Request], action: str, details: Optional[Dict[str, Any]] = None) -> None:
    if request is None:
        return  # direct function call (unit test / internal use): no operator to attribute
    try:
        user = getattr(getattr(request, "state", None), "user", None) or {}
        ip = request.client.host if request.client else "unknown"
        log_audit(action, str(user.get("username", "unknown")), user.get("id"), details or {}, ip)
    except Exception:  # pragma: no cover - audit must never break a control
        _logger.warning("Audit entry failed for %s", action)
