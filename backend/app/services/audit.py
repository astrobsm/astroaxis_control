"""Carrying who, where and when from the request down to the database.

The trigger in migration s2023456789r reads Postgres session variables to
learn who made a change. Something has to put them there, and it has to do so
on the SAME connection the write will use -- a value set on a different
connection is invisible to the trigger and the change is recorded with no
actor, which looks exactly like a write nobody made.

So the chain is:

    middleware  ->  contextvar  ->  get_session()  ->  SET LOCAL  ->  trigger

`SET LOCAL` rather than `SET`: it is scoped to the transaction and is undone
when it ends, so a pooled connection handed to the next request cannot carry
the previous user's identity with it. That is the difference between an audit
trail and a defamation.
"""
from __future__ import annotations

import contextvars
import logging
import uuid
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Set by the middleware, read by get_session(). A contextvar rather than a
# global: one process serves many requests at once, and a global would hand
# one person's name to another person's write.
_ctx: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "audit_context", default=None)

# Only these are allowed into a SET LOCAL. The values are parameterised, but
# the SETTING NAMES are interpolated into SQL, so they come from this tuple
# and never from anything a request can influence.
SETTINGS = (
    "request_id", "user_id", "user_name", "user_role",
    "ip", "gps_lat", "gps_lng", "source",
)


def set_context(**values) -> None:
    _ctx.set({k: v for k, v in values.items() if k in SETTINGS})


def get_context() -> dict:
    return _ctx.get() or {}


def clear_context() -> None:
    _ctx.set(None)


async def apply_context(session: AsyncSession) -> None:
    """Put the current actor onto this session's connection.

    Never raises. If the audit context cannot be applied the change still has
    to happen -- a sale must not fail because the trail could not be stamped.
    The change is then recorded with no actor, which the trail shows as
    'direct-database' rather than silently attributing it to nobody.
    """
    ctx = get_context()
    if not ctx:
        return
    try:
        for name in SETTINGS:
            value = ctx.get(name)
            if value in (None, ""):
                continue
            # set_config(name, value, true) == SET LOCAL, and takes the value
            # as a bind parameter. Concatenating it would make every audited
            # write an injection point, which is a remarkable way to lose a
            # database.
            await session.execute(
                text(f"SELECT set_config('audit.{name}', :v, true)"),
                {"v": str(value)})
    except Exception:
        logger.exception("audit: could not stamp the session context")


def request_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Where the request came from
# ---------------------------------------------------------------------------

def client_ip(request) -> Optional[str]:
    """The caller's address, read through nginx.

    The app sits behind a reverse proxy, so `request.client.host` is always
    the proxy and recording it would make every action in the company appear
    to come from one machine. X-Forwarded-For's FIRST entry is the original
    client; the rest are the proxies it passed through.

    A client can forge this header. It is evidence of where a request came
    from, not proof, and the trail is read with that in mind.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first[:64]
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()[:64]
    return getattr(getattr(request, "client", None), "host", None)


def device_position(request) -> dict:
    """Coordinates the browser volunteered, and why there are none if not.

    The page sends `X-Geo-Position: <lat>,<lng>,<accuracy>` when the person
    has allowed it, and `X-Geo-Status: denied|unavailable|timeout|unsupported`
    when it could not. A refusal is recorded as a refusal: a blank where
    somebody said no looks identical to a blank where nobody asked, and only
    one of those is worth following up.
    """
    status = (request.headers.get("x-geo-status") or "").strip().lower()[:32]
    raw = (request.headers.get("x-geo-position") or "").strip()

    lat = lng = accuracy = None
    if raw:
        parts = raw.split(",")
        try:
            lat = float(parts[0])
            lng = float(parts[1])
            if len(parts) > 2 and parts[2]:
                accuracy = float(parts[2])
        except (ValueError, IndexError):
            lat = lng = accuracy = None
            status = status or "malformed"

    # Coordinates off the planet are not coordinates. A device that reports
    # them is broken or lying, and either way the number is worse than none.
    if lat is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180):
        lat = lng = accuracy = None
        status = "out-of-range"

    return {
        "gps_lat": lat,
        "gps_lng": lng,
        "gps_accuracy_m": accuracy,
        "gps_status": status or ("ok" if lat is not None else None),
    }
