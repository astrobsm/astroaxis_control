"""The candidate's and the new employee's side of recruitment. NO SIGN-IN.

Three links, three stages, three tokens:

    /api/apply/<token>        the vacancy's application link, shared publicly
    /api/candidate/<token>    one candidate's own link, from submission on
    /api/onboarding/<token>   a new employee's handbook, exam and signature

THE TOKEN IN THE URL IS THE CREDENTIAL
======================================
There is no password and no account. Each token is 24 random bytes, and
only an HMAC fingerprint of it is stored -- with the purpose in the message,
so a candidate token cannot be replayed as an onboarding token even if the
strings were identical. A lost link cannot be recovered, only reissued,
which kills the old one.

That makes these links passwords, and the routes below behave accordingly:
no-store, noindex, no-referrer, frames denied, and nothing in any response
that the holder of the link is not entitled to.

WHAT THIS ROUTER MUST NEVER GAIN
================================
1. An administrative route. Issuing, screening, scoring and deciding live
   in `recruitment.py`, behind the module grant.
2. Any query that selects `correct_option`, `model_answer` or
   `marking_guide`. A candidate who can read the answer key has not been
   assessed. tests/test_recruitment.py::test_no_candidate_route_leaks fails
   the build if one appears -- including in a helper this file calls.
3. A list, a search or a count. Every route here answers about exactly one
   application or one pack, identified by the token. Nothing returns
   another person's name, score, rank or decision.
4. Unbounded writing from an anonymous caller. The apply route caps
   submissions per address per hour, and stops WRITING misses once the cap
   is reached rather than letting the trail grow without limit -- the
   failure mode where the monitoring becomes the outage.

WHY THE WRITTEN TEST SCORE IS NOT RETURNED HERE
===============================================
`POST /candidate/<token>/test/<attempt>/submit` answers "submitted", not a
mark. Returning the score would also hand out the answer key one submission
at a time, and the panel is entitled to see the paper before the candidate
knows the result. The HANDBOOK exam is the opposite -- it returns the score
and the sections to revisit -- because its purpose is for the person to
learn the handbook, not to be ranked against anybody.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.services import handbook
from app.services import hiring
from app.services import recruitment as svc
from app.services.audit import client_ip, device_position

router = APIRouter(prefix="/api", tags=["Apply and onboard (public)"])

SAFE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, private",
    "Pragma": "no-cache",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
}

# Applications accepted from one address in one hour. Generous enough for a
# family sharing a phone or a business centre filling forms for several
# people; low enough that a script cannot fill the table overnight.
APPLY_CAP_PER_HOUR = 12


def _where(request: Request) -> dict:
    pos = device_position(request)
    return {"lat": pos.get("gps_lat"), "lng": pos.get("gps_lng"),
            "accuracy_m": pos.get("gps_accuracy_m"),
            "gps_status": pos.get("gps_status"), "ip": client_ip(request)}


def _safe(payload: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=jsonable(payload), status_code=status_code,
                        headers=SAFE_HEADERS)


def jsonable(value):
    """Dates, times, Decimals and UUIDs out of raw SQL, into JSON.

    JSONResponse does not run FastAPI's encoder, and these routes return
    rows straight from the database.
    """
    from datetime import date, datetime, time
    from decimal import Decimal
    from uuid import UUID as _UUID

    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, _UUID):
        return str(value)
    return value


def _bad(exc: Exception) -> HTTPException:
    """Deliberately plain messages. A public endpoint should not explain the
    difference between "no such token" and "that token is for something
    else"."""
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc),
                             headers=SAFE_HEADERS)
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc),
                             headers=SAFE_HEADERS)
    return HTTPException(status_code=400, detail=str(exc),
                         headers=SAFE_HEADERS)


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

class ApplicationIn(BaseModel):
    full_name: str = Field(..., min_length=3, max_length=200)
    phone: str = Field(..., min_length=7, max_length=40)
    email: Optional[str] = Field(None, max_length=200)
    gender: Optional[str] = Field(None, max_length=20)
    date_of_birth: Optional[str] = None
    address: Optional[str] = Field(None, max_length=500)
    state_of_origin: Optional[str] = Field(None, max_length=80)
    highest_qualification: Optional[str] = Field(None, max_length=40)
    course_of_study: Optional[str] = Field(None, max_length=200)
    institution: Optional[str] = Field(None, max_length=200)
    graduation_year: Optional[int] = Field(None, ge=1950, le=2100)
    years_experience: Optional[float] = Field(None, ge=0, le=70)
    current_employer: Optional[str] = Field(None, max_length=200)
    current_position: Optional[str] = Field(None, max_length=200)
    expected_salary: Optional[float] = Field(None, ge=0)
    nysc_status: Optional[str] = Field(None, max_length=40)
    has_licence: bool = False
    cover_note: Optional[str] = Field(None, max_length=4000)
    referred_by: Optional[str] = Field(None, max_length=200)
    # Which of the advert's positions. Optional here and required by the
    # service only when the advert actually offers more than one, so a link
    # to a single-position advert keeps working unchanged -- including one
    # a candidate half-filled before a second position was added.
    staff_category: Optional[str] = Field(None, max_length=50)


class AnswerIn(BaseModel):
    question_id: UUID
    chosen_option: Optional[str] = Field(None, max_length=8)
    # What was typed for an essay. The limit is generous on purpose: a
    # candidate who writes a careful page should not lose it to a cap, and
    # the service refuses anything past 20,000 characters with a message
    # saying so rather than silently truncating their work.
    answer_text: Optional[str] = Field(None, max_length=20000)


class RespondIn(BaseModel):
    response: str = Field(..., description="accepted | declined")
    note: Optional[str] = Field(None, max_length=1000)


class SignIn(BaseModel):
    typed_name: str = Field(..., min_length=3, max_length=200)
    agreed: bool = False


# ---------------------------------------------------------------------------
# The advert's application link
# ---------------------------------------------------------------------------

@router.get("/apply/{token}")
async def view_opening(token: str, request: Request,
                       session: AsyncSession = Depends(get_session)):
    """What the advert says. No ids a caller could change, no counts, no
    other applicants."""
    try:
        opening = await svc.resolve_apply_token(session, token)
    except Exception as exc:
        raise _bad(exc)
    # The id is the opening's, and it is not accepted back as an input
    # anywhere in this router -- the token decides which opening is meant.
    opening.pop("id", None)
    opening["fee_notice"] = (
        "Bonnesante Medicals does not charge any fee to apply, to sit a "
        "test, or to be interviewed. If anybody asks you for money in "
        "connection with this vacancy, it is not from us.")
    return _safe(opening)


async def _apply_cap_reached(session: AsyncSession, ip: Optional[str]) -> bool:
    if not ip:
        return False
    n = (await session.execute(text("""
        SELECT count(*) FROM recruitment_events
        WHERE event_type = 'application_received'
          AND ip = :ip
          AND created_at > now() - INTERVAL '1 hour'
    """), {"ip": ip})).scalar() or 0
    return n >= APPLY_CAP_PER_HOUR


@router.post("/apply/{token}")
async def submit_application(token: str, body: ApplicationIn,
                             request: Request,
                             session: AsyncSession = Depends(get_session)):
    """Submit an application.

    Returns the candidate's own link ONCE. That link is how they sit a
    test, read the outcome and accept an offer, so the confirmation screen
    must show it and tell them to save it.
    """
    w = _where(request)
    if await _apply_cap_reached(session, w.get("ip")):
        raise HTTPException(
            status_code=429,
            detail=("Several applications have already been submitted from "
                    "this connection in the last hour. Please try again "
                    "later, or apply from a different connection. If you "
                    "are helping other people apply, space the "
                    "submissions out."),
            headers=SAFE_HEADERS)
    try:
        result = await svc.submit_application(
            session, token=token, data=body.model_dump(), where=w)
    except Exception as exc:
        raise _bad(exc)
    return _safe(result, status_code=201)


# ---------------------------------------------------------------------------
# The candidate's own link
# ---------------------------------------------------------------------------

@router.get("/candidate/{token}")
async def candidate_home(token: str, request: Request,
                         session: AsyncSession = Depends(get_session)):
    """The candidate's whole view: their status, their invitations, any test
    open to them, and the outcome once it has been published to them."""
    try:
        return _safe(await hiring.candidate_home(session, token))
    except Exception as exc:
        raise _bad(exc)


@router.post("/candidate/{token}/invitations/{invitation_id}/confirm")
async def confirm_invitation(token: str, invitation_id: UUID,
                             request: Request,
                             session: AsyncSession = Depends(get_session)):
    try:
        return _safe(await hiring.confirm_invitation(
            session, token=token, invitation_id=invitation_id,
            where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/candidate/{token}/test/{bank_id}/start")
async def start_test(token: str, bank_id: UUID, request: Request,
                     session: AsyncSession = Depends(get_session)):
    """Begin or resume the written test.

    A refresh returns the SAME questions in the same order -- the paper is
    dealt once and recorded, so a dropped connection does not deal a new
    hand and a disputed paper can be reconstructed exactly.
    """
    try:
        return _safe(await hiring.start_attempt(
            session, token=token, bank_id=bank_id, where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/candidate/{token}/test/{attempt_id}/answer")
async def save_answer(token: str, attempt_id: UUID, body: AnswerIn,
                      request: Request,
                      session: AsyncSession = Depends(get_session)):
    """Save one answer. Saved as they go, so poor mobile data does not lose
    the paper. The response does not say whether it was right."""
    try:
        return _safe(await hiring.save_answer(
            session, token=token, attempt_id=attempt_id,
            question_id=body.question_id,
            chosen_option=body.chosen_option,
            answer_text=body.answer_text, where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/candidate/{token}/test/{attempt_id}/submit")
async def submit_test(token: str, attempt_id: UUID, request: Request,
                      session: AsyncSession = Depends(get_session)):
    """Finish the test. Answers "submitted", not a score -- see the module
    docstring."""
    try:
        return _safe(await hiring.submit_attempt(
            session, token=token, attempt_id=attempt_id,
            where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/candidate/{token}/respond")
async def respond_to_offer(token: str, body: RespondIn, request: Request,
                           session: AsyncSession = Depends(get_session)):
    """Accept or decline an offer. Once only."""
    try:
        return _safe(await hiring.record_candidate_response(
            session, token=token, response=body.response, note=body.note,
            where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# The new employee's onboarding link
# ---------------------------------------------------------------------------

@router.get("/onboarding/{token}")
async def onboarding_home(token: str, request: Request,
                          session: AsyncSession = Depends(get_session)):
    """The handbook as it was issued to this person, their assessment, their
    training memorandum, and the declaration they will sign.

    The sections returned are the exact versions recorded on their pack, not
    whatever is current -- so a handbook revised tomorrow does not silently
    change what they are reading and about to sign for.
    """
    try:
        return _safe(await handbook.pack_home(session, token,
                                              where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/onboarding/{token}/exam/start")
async def start_handbook_exam(token: str, request: Request,
                              session: AsyncSession = Depends(get_session)):
    """Begin or resume the handbook assessment. It may be retaken."""
    try:
        return _safe(await handbook.start_exam(session, token=token,
                                               where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/onboarding/{token}/exam/{attempt_id}/answer")
async def save_handbook_answer(token: str, attempt_id: UUID, body: AnswerIn,
                               request: Request,
                               session: AsyncSession = Depends(get_session)):
    try:
        return _safe(await handbook.save_exam_answer(
            session, token=token, attempt_id=attempt_id,
            question_id=body.question_id,
            chosen_option=body.chosen_option, where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/onboarding/{token}/exam/{attempt_id}/submit")
async def submit_handbook_exam(token: str, attempt_id: UUID, request: Request,
                               session: AsyncSession = Depends(get_session)):
    """Mark the handbook assessment.

    This one DOES return the score and the sections to go back over. The
    point is for the person to know the handbook before their first day, so
    telling them nothing would defeat it.
    """
    try:
        return _safe(await handbook.submit_exam(
            session, token=token, attempt_id=attempt_id,
            where=_where(request)))
    except Exception as exc:
        raise _bad(exc)


@router.post("/onboarding/{token}/sign")
async def sign_handbook(token: str, body: SignIn, request: Request,
                        session: AsyncSession = Depends(get_session)):
    """Sign the acknowledgement electronically. Once, and final.

    Refused unless the assessment has been passed: a signature saying "I
    have read and understood" on top of a failed assessment is a
    contradiction the company would have to explain.

    The row stores the typed name, the exact declaration shown, the document
    codes AND versions, a SHA-256 digest of the text, the attempt and score,
    the time, the address, the device position and the user agent -- in a
    table that is append-only by database trigger.
    """
    try:
        return _safe(await handbook.sign(
            session, token=token, typed_name=body.typed_name,
            agreed=body.agreed, where=_where(request),
            user_agent=request.headers.get("user-agent")))
    except Exception as exc:
        raise _bad(exc)
