"""Every change that passes through the app, recorded once, by one thing.

`audit_logs` holds 583 rows and every one is an authentication event, because
writing to it was something each endpoint had to remember to do. Eighty-odd
routers later, almost none of them did. This replaces that with a middleware:
one place, no opt-in, and nothing to forget.

READS ARE NOT RECORDED. Only POST, PUT, PATCH and DELETE -- the requests that
change something. Logging every GET would multiply the trail by roughly fifty
and bury the twenty actions a day somebody actually wants to find. A
who-looked-at-what trail is a different feature with a different retention
question, and pretending this is one would be worse than not having it.

THE TRAIL NEVER FAILS A REQUEST. Every path through this file swallows its own
errors. A sale must not fail because the audit write did; the trail is there to
explain the business, not to stop it.
"""
from __future__ import annotations

import logging
import time
import uuid

from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from app.services import audit

logger = logging.getLogger(__name__)

TRACKED_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Paths whose body must never be written down, or whose events are already
# recorded better elsewhere.
#
#   auth/login     -- the body carries a password.
#   the webhooks   -- their URLs are secrets and the callers are machines.
#   health         -- noise.
SKIP_PREFIXES = (
    "/api/auth/login", "/api/auth/register", "/api/auth/password",
    "/api/paystack", "/api/telephony", "/api/whatsapp",
    "/api/health", "/docs", "/openapi.json",
)


def _module_of(path: str) -> str:
    """The part of the app this touched, for filtering the trail by area."""
    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == "api":
        parts = parts[1:]
    return parts[0] if parts else "root"


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        tracked = (request.method in TRACKED_METHODS
                   and not path.startswith(SKIP_PREFIXES))

        if not tracked:
            audit.clear_context()
            return await call_next(request)

        rid = str(uuid.uuid4())
        who = self._identify(request)
        where = audit.device_position(request)
        ip = audit.client_ip(request)

        audit.set_context(
            request_id=rid,
            user_id=who.get("user_id"),
            user_name=who.get("user_name"),
            user_role=who.get("user_role"),
            ip=ip,
            gps_lat=where.get("gps_lat"),
            gps_lng=where.get("gps_lng"),
            source="app",
        )

        started = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            elapsed = int((time.monotonic() - started) * 1000)
            try:
                await self._record(request, rid, who, where, ip, status, elapsed)
            except Exception:
                logger.exception("audit: could not record %s %s",
                                 request.method, path)
            audit.clear_context()

    # -- who -------------------------------------------------------------
    def _identify(self, request) -> dict:
        """Read the bearer token WITHOUT validating it here.

        The route's own dependency decides whether the token is acceptable;
        this only needs a name to put on the record. A request that is about
        to be rejected as unauthorised is still worth recording -- arguably
        more so -- and a middleware that raised on a bad token would turn
        every 401 into a 500.
        """
        header = request.headers.get("authorization") or ""
        if not header.lower().startswith("bearer "):
            return {}
        try:
            from app.api.auth import decode_token
            payload = decode_token(header[7:].strip())
            return {
                "user_id": payload.get("id") or payload.get("sub"),
                "user_name": (payload.get("full_name") or payload.get("name")
                              or payload.get("username")),
                "user_role": payload.get("role"),
            }
        except Exception:
            # Expired, forged or simply unparseable. The attempt is still
            # recorded, with no name on it.
            return {}

    # -- the row ---------------------------------------------------------
    async def _record(self, request, rid, who, where, ip, status, elapsed):
        """Written on its own connection, after the response.

        Its own connection because the request's session may have been rolled
        back -- and a failed attempt is exactly the kind of thing an audit
        trail exists to keep. Writing the event into the transaction that
        just failed would discard the record of the failure.
        """
        from app.db import AsyncSessionLocal

        user_id = who.get("user_id")
        try:
            user_id = str(uuid.UUID(str(user_id))) if user_id else None
        except (ValueError, TypeError):
            user_id = None

        async with AsyncSessionLocal() as session:
            await session.execute(text("""
                INSERT INTO audit_events (
                    request_id, user_id, user_name, user_role,
                    method, path, route, module, status_code, duration_ms,
                    ip_address, user_agent,
                    gps_lat, gps_lng, gps_accuracy_m, gps_status)
                VALUES (
                    :rid, :uid, :uname, :urole,
                    :method, :path, :route, :module, :status, :ms,
                    :ip, :ua,
                    :lat, :lng, :acc, :gstatus)
            """), {
                "rid": rid, "uid": user_id,
                "uname": (who.get("user_name") or None),
                "urole": who.get("user_role"),
                "method": request.method,
                "path": request.url.path[:500],
                # The route TEMPLATE (/api/sales/customers/{id}) rather than
                # the filled-in path, so "every customer edit" is one group
                # and not one group per customer.
                "route": self._route_of(request),
                "module": _module_of(request.url.path),
                "status": status, "ms": elapsed,
                "ip": ip,
                "ua": (request.headers.get("user-agent") or "")[:500] or None,
                "lat": where.get("gps_lat"), "lng": where.get("gps_lng"),
                "acc": where.get("gps_accuracy_m"),
                "gstatus": where.get("gps_status"),
            })
            await session.commit()

    @staticmethod
    def _route_of(request):
        route = request.scope.get("route")
        return getattr(route, "path", None) or None
