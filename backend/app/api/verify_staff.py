"""The check at the gate. UNAUTHENTICATED BY DESIGN.

Somebody holds a Bonnesante ID card and somebody else wants to know whether
it is real. The second person is a hospital storekeeper, a security guard,
a pharmacist -- they have no account here and will never have one, so the
long random token in the URL IS the credential, exactly as it is for the
distributor portal and the delivery code.

THE RULES THIS ROUTER LIVES BY
==============================
1. Only sha256(token) is stored. See services/idcards.py for why the token
   is derived from a server secret rather than kept.
2. One function turns a token into a card: `svc.verify`. There is no other
   route here that reads the cards table.
3. Every route is scoped to the ONE card that token resolves to. No route
   takes an id the caller could change, and there is no listing of
   anything.
4. The answer is a fixed set of fields, named one by one. The phone number
   printed on the card is not among them: showing a card to the person in
   front of you is a choice you make once, and a scannable number is not.
5. Every check is logged, including the ones that matched nothing, so a run
   of misses from one address is visible as what it is.
6. It is rate-limited per address.
7. THIS ROUTER MUST NEVER GAIN AN ADMIN ROUTE. Issuing, re-issuing and
   revoking are in api/idcards.py, behind the module grant.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.services import idcards as svc
from app.services.audit import client_ip

router = APIRouter(prefix="/api/verify-staff", tags=["Verify a staff card"])

# A verification result must never be cached, indexed, framed inside
# somebody else's page, or carried as a referrer to wherever the scanner
# goes next -- the URL is the credential, so leaking it in a Referer header
# hands the card to the next site the phone visits.
SAFE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, private",
    "Pragma": "no-cache",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
}


@router.get("/{token}")
async def verify(token: str, request: Request, response: Response,
                 session: AsyncSession = Depends(get_session)):
    for k, v in SAFE_HEADERS.items():
        response.headers[k] = v
    try:
        return await svc.verify(
            session, token=token, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"))
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc),
                            headers=dict(SAFE_HEADERS))


@router.get("/{token}/photo")
async def photo(token: str, session: AsyncSession = Depends(get_session)):
    """The face printed on that card.

    Served without logging a second check -- the page has already recorded
    one, and counting the image fetch as well would double every figure in
    the verification history for no gain.
    """
    data = await svc.verify_photo(session, token=token)
    if not data:
        raise HTTPException(status_code=404, detail="No photograph.",
                            headers=dict(SAFE_HEADERS))
    return Response(content=data, media_type="image/jpeg",
                    headers=dict(SAFE_HEADERS))
