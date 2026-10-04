"""Paystack callbacks. THIS ROUTER IS UNAUTHENTICATED.

It lives in its own module so that fact is impossible to miss in main.py,
where it is registered without the bearer-token dependency every other router
carries. A payment provider cannot hold a session token, so the credential is
a long random secret in the URL path -- which makes that URL a password. Give
it to Paystack and to nobody else, keep it out of logs, and rotate it if it is
ever exposed.

The same shape as app/api/telephony_webhook.py, for the same reasons:

  * The path secret is compared in constant time, so the endpoint cannot be
    probed a character at a time by measuring how long a wrong guess takes.
  * A wrong secret is answered with a flat 404 -- indistinguishable from a
    path that does not exist, so a prober learns nothing.
  * Every request is recorded before it is interpreted, so a stream of
    failures is visible rather than silently dropped.

AND ONE MORE, SPECIFIC TO MONEY
===============================
A valid signature is not enough to settle an invoice. The service re-queries
Paystack's own API and acts on what IT holds -- see app/services/payments.py.
"""
from __future__ import annotations

import hmac
import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.services import paystack
from app.services import payments as svc

router = APIRouter(prefix='/api/paystack', tags=['Paystack'])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get('x-forwarded-for', '')
    return forwarded.split(',')[0].strip() or (
        request.client.host if request.client else '')


@router.post('/webhook/{path_secret}')
async def webhook(
    path_secret: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Paystack calls this. Nothing else should.

    Always answers 200 once the secret matches, whatever the outcome: a
    provider that receives an error retries, and a callback this system has
    deliberately refused should not be retried for ever. What happened is in
    `paystack_events` either way.
    """
    try:
        expected = paystack.webhook_path()
    except Exception:
        # Not configured on this server: indistinguishable from a wrong path.
        return Response(status_code=404)

    if not hmac.compare_digest(path_secret, expected):
        return Response(status_code=404)

    raw = await request.body()
    try:
        payload = json.loads(raw.decode('utf-8'))
    except Exception:
        payload = {}

    result = await svc.apply_webhook(
        session, payload=payload, raw_body=raw,
        signature=request.headers.get('x-paystack-signature'),
        source_ip=_client_ip(request))
    await session.commit()
    return {'received': True, 'outcome': result['outcome']}
