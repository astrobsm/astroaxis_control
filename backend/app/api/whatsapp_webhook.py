"""Inbound WhatsApp. THIS ROUTER IS UNAUTHENTICATED.

It lives in its own module so that fact is impossible to miss in main.py,
where it is registered without the bearer-token dependency every other router
carries. Meta cannot hold a session token, so the credential is a long random
secret in the URL path -- which makes that URL a password. Give it to Meta and
to nobody else, keep it out of logs, and rotate it if it is ever exposed.

Same shape as paystack_webhook.py and telephony_webhook.py, for the same
reasons: constant-time comparison of the path secret, a flat 404 on a wrong
one so a prober learns nothing, and a 200 once the secret matches whatever
the outcome, because a provider that receives an error retries for ever.

TWO ENDPOINTS, NOT ONE
======================
GET is Meta's one-time subscription handshake: it sends `hub.challenge` and
expects it echoed back as plain text. POST is every message afterwards. They
share the path and nothing else.

THE SIGNATURE IS CHECKED ON TOP OF THE PATH SECRET
==================================================
A secret URL leaks through proxy logs, browser history and screenshots in a
way an HMAC key does not. Both are required. A request with a good path and a
bad signature is answered 200 and ignored -- NOT acted on, and not retried
for ever either.

WHY A FAILED SIGNATURE IS NOT A 403
===================================
Meta retries anything that is not 2xx, for days. Answering 403 to a request
this system has deliberately refused turns one bad delivery into a permanent
retry storm. It is accepted, dropped on the floor, and visible in the logs.
"""
from __future__ import annotations

import hmac
import json
import logging

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.services import conversations as convo
from app.services import whatsapp

log = logging.getLogger("whatsapp.webhook")

router = APIRouter(prefix='/api/whatsapp', tags=['WhatsApp'])


def _secret_ok(path_secret: str) -> bool:
    try:
        expected = whatsapp.webhook_path()
    except Exception:
        # Not configured on this server: indistinguishable from a wrong path.
        return False
    return hmac.compare_digest(path_secret, expected)


@router.get('/webhook/{path_secret}')
async def verify(path_secret: str, request: Request):
    """Meta's subscription handshake. Answers once, when the URL is saved."""
    if not _secret_ok(path_secret):
        return Response(status_code=404)

    params = request.query_params
    expected = whatsapp.verify_token()
    if (params.get('hub.mode') == 'subscribe' and expected
            and hmac.compare_digest(params.get('hub.verify_token') or '',
                                    expected)):
        # Plain text, not JSON. Meta compares the body byte for byte.
        return Response(content=params.get('hub.challenge') or '',
                        media_type='text/plain')
    return Response(status_code=403)


@router.post('/webhook/{path_secret}')
async def inbound(
    path_secret: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Every message a customer sends arrives here."""
    if not _secret_ok(path_secret):
        return Response(status_code=404)

    raw = await request.body()

    if not whatsapp.verify_signature(
            raw, request.headers.get('x-hub-signature-256')):
        # Accepted so Meta stops retrying, acted on by nothing.
        log.warning("whatsapp webhook: signature did not match; ignored")
        return {'received': True, 'outcome': 'REFUSED'}

    try:
        payload = json.loads(raw.decode('utf-8'))
    except Exception:
        return {'received': True, 'outcome': 'UNREADABLE'}

    filed = 0
    for m in whatsapp.parse_inbound(payload):
        if not m.get('from'):
            continue
        await convo.record_inbound(
            session, channel='WHATSAPP', peer_address=m['from'],
            body=m['body'], provider_message_id=m.get('provider_message_id'),
            display_name=m.get('display_name'))
        filed += 1

    # Delivery receipts for messages this system sent.
    updated = 0
    for s in whatsapp.parse_statuses(payload):
        if not s.get('provider_message_id'):
            continue
        updated += await convo.record_delivery(
            session, provider_message_id=s['provider_message_id'],
            status=s['status'], error=s.get('error'))

    await session.commit()
    return {'received': True, 'outcome': 'APPLIED',
            'messages': filed, 'statuses': updated}
