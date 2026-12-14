"""Recruitment, for the people doing the hiring.

Every route here needs a session and the `recruitment` module grant. The
candidate's own side of the process -- the application form, the test, the
outcome letter, the onboarding pack -- is `recruit_public.py`, a separate
router mounted in the public block of main.py so that the division is
visible there rather than buried in a decorator.

WHO IS AN "INTERVIEWER", CONCRETELY
===================================
The owner asked for oral questions whose answers and marking guide only
interviewers can see. In this app that line is the module grant: holding
`recruitment` is what makes somebody a panellist, and an admin grants it
per person in the access grid.

So the model answers and the marking guide are served by exactly two routes
here -- GET /banks/{id}?answers=1 and GET /applications/{id}/interview --
both behind the grant, and by nothing at all in the public router. A
candidate holding a link cannot reach a route that selects those columns,
and tests/test_recruitment.py fails the build if one ever does.

WHAT THIS MODULE WILL NOT DO FOR YOU
====================================
It does not send anything. No invitation, no letter and no memo leaves the
building from here -- the app writes them, you read them, and you send them
by whatever channel you already use. "Sent" is recorded as a human
assertion, flagged as one in the trail, because recording a send that never
happened is worse than recording nothing.

Nor does it decide. Every score is arithmetic over marks a person awarded;
every decision route stores what a person chose, and refuses a rejection or
a waitlisting with no written reason.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_authenticated_user, require_module_access
from app.db import get_session
from app.models import User
from app.services import handbook
from app.services import hiring
from app.services import job_profiles as profiles
from app.services import offers
from app.services import recruitment as svc
from app.services.audit import client_ip, device_position

router = APIRouter(prefix="/api/recruitment", tags=["Recruitment"])

may_recruit = require_module_access("recruitment")


def _where(request: Request) -> dict:
    """Where and from what this request came. Same source as the audit trail."""
    pos = device_position(request)
    return {"lat": pos.get("gps_lat"), "lng": pos.get("gps_lng"),
            "accuracy_m": pos.get("gps_accuracy_m"),
            "gps_status": pos.get("gps_status"), "ip": client_ip(request)}


def _bad(exc: Exception) -> HTTPException:
    """Service errors to status codes, one place.

    LookupError  -> 404, it is not there
    PermissionError -> 403, it is there and you may not
    ValueError   -> 400, you asked for something incoherent
    """
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

class OpeningIn(BaseModel):
    # Optional on purpose. The form offers "left blank, the category name is
    # used", and create_opening implements that fallback -- but a required
    # field here rejected the request before the fallback could run, so the
    # documented behaviour was unreachable. The minimum length now lives in
    # create_opening, applied to the title that is actually stored.
    title: Optional[str] = Field(None, max_length=200)
    staff_category: str
    department: Optional[str] = None
    location: Optional[str] = None
    employment_type: str = "full_time"
    positions: int = Field(1, ge=1, le=99)
    reports_to: Optional[str] = None
    grade: Optional[str] = None
    summary: Optional[str] = None
    responsibilities: Optional[str] = None
    requirements: Optional[str] = None
    remuneration: Optional[str] = None
    screen_criteria: Optional[dict] = None
    opens_on: Optional[date] = None
    closes_on: Optional[date] = None
    screen_weight: Optional[float] = None
    written_weight: Optional[float] = None
    oral_weight: Optional[float] = None
    pass_mark: Optional[float] = None


class OpeningCategoryIn(BaseModel):
    staff_category: str
    title: Optional[str] = Field(None, max_length=200)
    positions: int = Field(1, ge=1, le=99)
    screen_criteria: Optional[dict] = None


class OpeningCategoryPatch(BaseModel):
    """Only the fields sent are changed.

    `staff_category` is absent on purpose: turning a store keeper into a
    driver is not an edit. The thresholds, the written paper and anybody who
    already applied all belong to the old position, so that is a remove and
    an add -- which the server refuses once somebody has applied.
    """
    title: Optional[str] = Field(None, max_length=200)
    positions: Optional[int] = Field(None, ge=1, le=99)
    screen_criteria: Optional[dict] = None


class OpeningPatch(BaseModel):
    title: Optional[str] = None
    department: Optional[str] = None
    location: Optional[str] = None
    employment_type: Optional[str] = None
    positions: Optional[int] = Field(None, ge=1, le=99)
    reports_to: Optional[str] = None
    grade: Optional[str] = None
    summary: Optional[str] = None
    responsibilities: Optional[str] = None
    requirements: Optional[str] = None
    remuneration: Optional[str] = None
    screen_criteria: Optional[dict] = None
    opens_on: Optional[date] = None
    closes_on: Optional[date] = None
    screen_weight: Optional[float] = None
    written_weight: Optional[float] = None
    oral_weight: Optional[float] = None
    pass_mark: Optional[float] = None


class ReasonIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class StatusIn(BaseModel):
    status: str
    reason: Optional[str] = Field(None, max_length=500)


class GenerateBankIn(BaseModel):
    stage: str = Field("written_mcq", description="written_mcq | oral")
    title: Optional[str] = None
    serve_count: Optional[int] = Field(None, ge=1, le=200)
    duration_minutes: Optional[int] = Field(None, ge=5, le=240)
    pass_mark: Optional[float] = Field(None, ge=0, le=100)
    # The position this paper is for. An advert offering several needs one
    # bank per position; omitted, it is the advert's primary category.
    staff_category: Optional[str] = Field(None, max_length=50)


class BankPatch(BaseModel):
    title: Optional[str] = None
    instructions: Optional[str] = None
    duration_minutes: Optional[int] = Field(None, ge=5, le=240)
    pass_mark: Optional[float] = Field(None, ge=0, le=100)
    serve_count: Optional[int] = Field(None, ge=1, le=200)
    shuffle: Optional[bool] = None


class OptionIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=4)
    text: str = Field(..., min_length=1, max_length=500)


class QuestionIn(BaseModel):
    kind: Optional[str] = Field(None, description="mcq | oral")
    competency: Optional[str] = Field(None, max_length=120)
    prompt: str = Field(..., min_length=5)
    options: Optional[List[OptionIn]] = None
    correct_option: Optional[str] = None
    model_answer: Optional[str] = None
    marking_guide: Optional[str] = None
    max_marks: Optional[float] = Field(None, gt=0, le=100)
    seq: Optional[int] = None


class ImportQuestionsIn(BaseModel):
    """A whole paper at once, parsed from markdown by the browser.

    The browser owns the markdown SYNTAX (so the author sees a preview as
    they type, with no round trip); the server owns what a valid question
    IS. Neither duplicates the other, and a hand-built request cannot get
    past validate_question by skipping the editor.
    """
    questions: List[QuestionIn]
    mode: str = Field("append", description="append | replace")


class MarkEssayIn(BaseModel):
    marks: float = Field(..., ge=0, le=100)
    note: Optional[str] = Field(None, max_length=2000)


class QuestionPatch(BaseModel):
    competency: Optional[str] = None
    prompt: Optional[str] = None
    options: Optional[List[OptionIn]] = None
    correct_option: Optional[str] = None
    model_answer: Optional[str] = None
    marking_guide: Optional[str] = None
    max_marks: Optional[float] = Field(None, gt=0, le=100)
    seq: Optional[int] = None


class InvitationIn(BaseModel):
    stage: str = "oral"
    scheduled_for: Optional[datetime] = None
    duration_minutes: Optional[int] = Field(None, ge=5, le=480)
    mode: str = "in_person"
    venue: Optional[str] = Field(None, max_length=300)
    instructions: Optional[str] = None
    panel: Optional[List[str]] = None


class SentIn(BaseModel):
    via: str = Field("whatsapp", max_length=40)


class AttendanceIn(BaseModel):
    attended: bool


class ScoreIn(BaseModel):
    question_id: UUID
    marks: float = Field(..., ge=0)
    remark: Optional[str] = Field(None, max_length=1000)


class AssessmentSubmitIn(BaseModel):
    recommendation: str
    strengths: Optional[str] = None
    concerns: Optional[str] = None
    comments: Optional[str] = None


class DecisionIn(BaseModel):
    decision: str = Field(..., description="offer | reject | waitlist | hold")
    decision_note: Optional[str] = Field(None, max_length=2000)
    offer_position: Optional[str] = None
    offer_salary: Optional[float] = Field(None, ge=0)
    offer_currency: Optional[str] = "NGN"
    resumption_date: Optional[date] = None
    probation_months: Optional[int] = Field(None, ge=0, le=24)
    offer_expires_on: Optional[date] = None


class LetterIn(BaseModel):
    """Letterhead details. Optional -- sensible defaults are used."""
    company_name: Optional[str] = None
    company_address: Optional[str] = None
    signatory_name: Optional[str] = None
    signatory_title: Optional[str] = None


class MemoItemIn(BaseModel):
    topic: str = Field(..., min_length=3, max_length=300)
    why: Optional[str] = None
    mode: Optional[str] = None
    days: Optional[float] = Field(None, ge=0, le=60)
    owner: Optional[str] = None


class MemoIn(BaseModel):
    start_on: Optional[date] = None
    extra_items: Optional[List[MemoItemIn]] = None


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------

@router.get("/categories")
async def categories(user: User = Depends(may_recruit)):
    """The staff categories a vacancy may be for, and what the question
    library holds for each."""
    return {
        "categories": [{"key": k, "label": v}
                       for k, v in sorted(svc.STAFF_CATEGORIES.items(),
                                          key=lambda kv: kv[1])],
        "employment_types": list(svc.EMPLOYMENT_TYPES),
        "qualifications": sorted(svc.QUALIFICATION_RANK),
        "statuses": list(svc.APPLICATION_STATUSES),
        "decisions": list(hiring.DECISIONS),
        "recommendations": list(hiring.RECOMMENDATIONS),
        "library": hiring.library_coverage(),
    }


@router.get("/job-profile/{category}")
async def job_profile(category: str, user: User = Depends(may_recruit)):
    """A draft job profile to fill the "Advertise a position" form.

    Fetched when a category is chosen, not bundled into /categories: the
    thirteen profiles together are far larger than the rest of the reference
    payload, and the form needs exactly one of them.

    Everything returned is a DRAFT. It is company content, no regulator has
    reviewed it, it carries no salary figure, and the person advertising the
    role edits it before anything is saved. See services/job_profiles.py.
    """
    found = profiles.profile_for(category)
    if not found:
        raise HTTPException(
            status_code=404,
            detail=(f"There is no draft profile for {category!r}. "
                    "Fill the advert in by hand, or add a profile for this "
                    "category in services/job_profiles.py."))
    return found


# ---------------------------------------------------------------------------
# Openings
# ---------------------------------------------------------------------------

@router.get("/openings")
async def list_openings(status: Optional[str] = None,
                        staff_category: Optional[str] = None,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    return await svc.list_openings(session, status=status,
                                   staff_category=staff_category)


@router.post("/openings")
async def create_opening(body: OpeningIn, request: Request,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await svc.create_opening(session, data=body.model_dump(),
                                        user=user)
    except Exception as exc:
        raise _bad(exc)


@router.get("/openings/{opening_id}/categories")
async def list_opening_categories(opening_id: UUID,
                                  session: AsyncSession = Depends(get_session),
                                  user: User = Depends(may_recruit)):
    """Every position this advert covers, the primary one first."""
    return await svc.list_opening_categories(session, opening_id=opening_id)


@router.get("/openings/{opening_id}/share-message")
async def current_share_message(opening_id: UUID,
                                session: AsyncSession = Depends(get_session),
                                user: User = Depends(may_recruit)):
    """The advert's message as it reads TODAY, naming every position.

    The message stored at publish time is a record of what was sent. It
    goes stale the moment a position is added or removed, and this advert's
    positions have changed since. This rebuilds it.

    The link is NOT in the result, and cannot be: it is shown once and only
    its fingerprint is stored. Obtaining one from the server means
    reissuing, which stops the link already in circulation from working.
    The holder pastes their own link over the placeholder.
    """
    try:
        return await svc.current_share_message(session, opening_id=opening_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/openings/{opening_id}/categories")
async def add_opening_category(opening_id: UUID, body: OpeningCategoryIn,
                               request: Request,
                               session: AsyncSession = Depends(get_session),
                               user: User = Depends(may_recruit)):
    """Add a position to an advert, published or not.

    Allowed on a published advert on purpose, and this is the point of the
    whole feature: the link already in people's phones starts accepting the
    new position immediately. The apply token is not touched, because every
    link in this module is shown once and reissuing destroys the copy the
    candidate is holding.
    """
    try:
        return await svc.add_opening_category(
            session, opening_id=opening_id, data=body.model_dump(),
            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.patch("/openings/{opening_id}/categories/{staff_category}")
async def update_opening_category(opening_id: UUID, staff_category: str,
                                  body: OpeningCategoryPatch, request: Request,
                                  session: AsyncSession = Depends(get_session),
                                  user: User = Depends(may_recruit)):
    """Change a position's title, number of openings or thresholds.

    Allowed on the position the advert leads with as well, and that writes
    the advert row too -- the pair mirror each other, and two sources for
    one fact is a bug waiting for the day somebody writes only one.

    It does NOT re-score anybody already screened. The answer carries
    `already_screened` so the screen can say so plainly rather than imply a
    silent recalculation.
    """
    try:
        return await svc.update_opening_category(
            session, opening_id=opening_id, staff_category=staff_category,
            data=body.model_dump(exclude_unset=True), user=user,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.delete("/openings/{opening_id}/categories/{staff_category}")
async def remove_opening_category(opening_id: UUID, staff_category: str,
                                  request: Request,
                                  session: AsyncSession = Depends(get_session),
                                  user: User = Depends(may_recruit)):
    """Take a position off an advert.

    Refused for the primary position, and for one somebody has already
    applied for -- removing that would leave their application attached to
    a position the advert no longer offers.
    """
    try:
        return await svc.remove_opening_category(
            session, opening_id=opening_id, staff_category=staff_category,
            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/openings/{opening_id}")
async def opening_detail(opening_id: UUID,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await svc.opening_detail(session, opening_id=opening_id)
    except Exception as exc:
        raise _bad(exc)


@router.patch("/openings/{opening_id}")
async def update_opening(opening_id: UUID, body: OpeningPatch,
                         request: Request,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await svc.update_opening(
            session, opening_id=opening_id,
            data=body.model_dump(exclude_unset=True), user=user,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/openings/{opening_id}/publish")
async def publish_opening(opening_id: UUID, request: Request,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    """Open the vacancy and mint its application link.

    THE LINK IS RETURNED ONCE. Only its fingerprint is stored, so nothing
    can recover it afterwards -- copy it now. If it is lost, reissue, which
    kills the old one.
    """
    try:
        return await svc.publish_opening(session, opening_id=opening_id,
                                         user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/openings/{opening_id}/reissue-link")
async def reissue_link(opening_id: UUID, request: Request,
                       session: AsyncSession = Depends(get_session),
                       user: User = Depends(may_recruit)):
    """A new application link. The previous one stops working immediately,
    including copies already pasted into groups."""
    try:
        return await svc.reissue_apply_link(session, opening_id=opening_id,
                                            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/openings/{opening_id}/close")
async def close_opening(opening_id: UUID, body: ReasonIn, request: Request,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    try:
        return await svc.close_opening(session, opening_id=opening_id,
                                       user=user, reason=body.reason,
                                       where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/openings/{opening_id}/pipeline")
async def pipeline(opening_id: UUID,
                   session: AsyncSession = Depends(get_session),
                   user: User = Depends(may_recruit)):
    return await svc.pipeline(session, opening_id=opening_id)


@router.get("/pipeline")
async def pipeline_all(session: AsyncSession = Depends(get_session),
                       user: User = Depends(may_recruit)):
    return await svc.pipeline(session)


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

@router.get("/applications")
async def list_applications(opening_id: Optional[UUID] = None,
                            status: Optional[str] = None,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    return await svc.list_applications(session, opening_id=opening_id,
                                       status=status)


@router.get("/applications/{application_id}")
async def application_detail(application_id: UUID,
                             session: AsyncSession = Depends(get_session),
                             user: User = Depends(may_recruit)):
    try:
        return await svc.application_detail(session,
                                            application_id=application_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/screen")
async def screen_application(application_id: UUID, request: Request,
                             session: AsyncSession = Depends(get_session),
                             user: User = Depends(may_recruit)):
    """Score the application against the opening's stated criteria.

    Screening never rejects anybody. It computes a number and the reason for
    each component, and leaves the decision to a person.
    """
    try:
        return await svc.screen_application(session,
                                             application_id=application_id,
                                             user=user,
                                             where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/openings/{opening_id}/screen")
async def screen_opening(opening_id: UUID, request: Request,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await svc.screen_opening(session, opening_id=opening_id,
                                        user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/status")
async def set_status(application_id: UUID, body: StatusIn, request: Request,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    try:
        return await svc.set_status(session, application_id=application_id,
                                    status=body.status, user=user,
                                    reason=body.reason,
                                    where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# Question banks
# ---------------------------------------------------------------------------

@router.get("/library")
async def library(user: User = Depends(may_recruit)):
    """What the written question library holds, per staff category."""
    return hiring.library_coverage()


@router.get("/banks")
async def list_banks(opening_id: Optional[UUID] = None,
                     stage: Optional[str] = None,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    return await hiring.list_banks(session, opening_id=opening_id,
                                   stage=stage)


@router.post("/openings/{opening_id}/banks/generate")
async def generate_bank(opening_id: UUID, body: GenerateBankIn,
                        request: Request,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    """Build a DRAFT bank for this vacancy from the written library.

    "Generate" means select and shuffle from questions written for this
    company -- no model is involved. Read the draft, delete what does not
    apply, then publish.
    """
    try:
        return await hiring.generate_bank(
            session, opening_id=opening_id, stage=body.stage, user=user,
            title=body.title, serve_count=body.serve_count,
            duration_minutes=body.duration_minutes,
            pass_mark=body.pass_mark, staff_category=body.staff_category,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/banks/{bank_id}")
async def bank_detail(bank_id: UUID, answers: bool = False,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    """A bank and its questions.

    `answers=true` includes the correct option, the model answer and the
    marking guide. It is confidential: do not put it on a screen a candidate
    can see. There is no equivalent anywhere in the public router.
    """
    try:
        return await hiring.bank_detail(session, bank_id=bank_id,
                                        with_answers=answers)
    except Exception as exc:
        raise _bad(exc)


@router.patch("/banks/{bank_id}")
async def update_bank(bank_id: UUID, body: BankPatch, request: Request,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    try:
        return await hiring.update_bank(
            session, bank_id=bank_id,
            data=body.model_dump(exclude_unset=True), user=user,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/banks/{bank_id}/publish")
async def publish_bank(bank_id: UUID, request: Request,
                       session: AsyncSession = Depends(get_session),
                       user: User = Depends(may_recruit)):
    try:
        return await hiring.publish_bank(session, bank_id=bank_id, user=user,
                                         where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/banks/{bank_id}/retire")
async def retire_bank(bank_id: UUID, body: ReasonIn, request: Request,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    try:
        return await hiring.retire_bank(session, bank_id=bank_id, user=user,
                                        reason=body.reason,
                                        where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/banks/{bank_id}/questions")
async def add_question(bank_id: UUID, body: QuestionIn, request: Request,
                       session: AsyncSession = Depends(get_session),
                       user: User = Depends(may_recruit)):
    data = body.model_dump(exclude_unset=True)
    if body.options is not None:
        data["options"] = [o.model_dump() for o in body.options]
    try:
        return await hiring.add_question(session, bank_id=bank_id, data=data,
                                         user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/banks/{bank_id}/questions/import")
async def import_questions(bank_id: UUID, body: ImportQuestionsIn,
                           request: Request,
                           session: AsyncSession = Depends(get_session),
                           user: User = Depends(may_recruit)):
    """Write a whole paper at once, or refuse the whole paste.

    All or nothing: a paste of forty questions where one block is malformed
    leaves nothing behind, because half a paper looks like a paper and
    somebody would publish it without noticing the missing half.
    """
    payload = []
    for q in body.questions:
        item = q.model_dump(exclude_unset=True)
        if q.options is not None:
            item["options"] = [o.model_dump() for o in q.options]
        payload.append(item)
    try:
        return await hiring.import_questions(
            session, bank_id=bank_id, questions=payload, mode=body.mode,
            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/applications/{application_id}/acceptance")
async def acceptance_detail(application_id: UUID,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    """Everything recorded about one offer acceptance.

    Including the check nothing else performs: whether the letter on file
    is still the letter that was signed. If somebody has edited
    letter_body since, the signed text is gone and only its fingerprint
    remains -- which is how you find out.
    """
    try:
        return await offers.acceptance_detail(
            session, application_id=application_id)
    except Exception as exc:
        raise _bad(exc)


@router.get("/acceptances/{acceptance_id}/signed-copy")
async def signed_copy(acceptance_id: UUID,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    """The uploaded photograph or scan, for the office to open."""
    try:
        found = await offers.signed_copy_path(
            session, acceptance_id=acceptance_id)
    except Exception as exc:
        raise _bad(exc)
    return FileResponse(
        found["path"],
        media_type=found["content_type"] or "application/octet-stream",
        filename=found["filename"] or "signed-letter")


@router.get("/marking")
async def attempts_awaiting_marking(opening_id: Optional[UUID] = None,
                                    session: AsyncSession = Depends(get_session),
                                    user: User = Depends(may_recruit)):
    """Submitted papers with essay marks still to award."""
    return await hiring.attempts_awaiting_marking(
        session, opening_id=opening_id)


@router.get("/marking/{attempt_id}")
async def attempt_for_marking(attempt_id: UUID,
                              session: AsyncSession = Depends(get_session),
                              user: User = Depends(may_recruit)):
    """One paper laid out for the marker: prompt, scheme, what was written.

    Names `marking_guide` and `model_answer`, so it is behind the manager
    guard and is never reachable from a candidate route.
    """
    try:
        return await hiring.attempt_for_marking(session, attempt_id=attempt_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/marking/{attempt_id}/questions/{question_id}")
async def mark_essay_answer(attempt_id: UUID, question_id: UUID,
                            body: MarkEssayIn, request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    """Award marks for one essay answer and re-total the paper.

    The paper gets no percentage until nothing is left pending -- a partial
    percentage would read as a mark out of a hundred and would flow into
    the composite and the ranking as one.
    """
    try:
        return await hiring.mark_essay_answer(
            session, attempt_id=attempt_id, question_id=question_id,
            marks=body.marks, note=body.note, user=user,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.patch("/questions/{question_id}")
async def update_question(question_id: UUID, body: QuestionPatch,
                          request: Request,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    data = body.model_dump(exclude_unset=True)
    if "options" in data and body.options is not None:
        data["options"] = [o.model_dump() for o in body.options]
    try:
        return await hiring.update_question(session, question_id=question_id,
                                             data=data, user=user,
                                             where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.delete("/questions/{question_id}")
async def delete_question(question_id: UUID, request: Request,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    try:
        return await hiring.delete_question(session, question_id=question_id,
                                             user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

@router.get("/invitations")
async def list_invitations(application_id: Optional[UUID] = None,
                           opening_id: Optional[UUID] = None,
                           session: AsyncSession = Depends(get_session),
                           user: User = Depends(may_recruit)):
    return await hiring.list_invitations(session,
                                         application_id=application_id,
                                         opening_id=opening_id)


@router.post("/applications/{application_id}/invitations")
async def create_invitation(application_id: UUID, body: InvitationIn,
                            request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    """Draft an invitation and its message. Drafting does not send it."""
    try:
        return await hiring.create_invitation(
            session, application_id=application_id,
            data=body.model_dump(), user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/invitations/{invitation_id}/sent")
async def mark_sent(invitation_id: UUID, body: SentIn, request: Request,
                    session: AsyncSession = Depends(get_session),
                    user: User = Depends(may_recruit)):
    """Record that YOU sent it, and through what. The app sends nothing."""
    try:
        return await hiring.mark_invitation_sent(
            session, invitation_id=invitation_id, user=user, via=body.via,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/invitations/{invitation_id}/attendance")
async def set_attendance(invitation_id: UUID, body: AttendanceIn,
                         request: Request,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await hiring.set_attendance(
            session, invitation_id=invitation_id, attended=body.attended,
            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/invitations/{invitation_id}/cancel")
async def cancel_invitation(invitation_id: UUID, body: ReasonIn,
                            request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    try:
        return await hiring.cancel_invitation(
            session, invitation_id=invitation_id, user=user,
            reason=body.reason, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# The written test, from the panel's side
# ---------------------------------------------------------------------------

@router.get("/attempts/{attempt_id}")
async def attempt_result(attempt_id: UUID,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    """A marked paper: every question, what they chose, what was right, and
    the marks by competency. The competency breakdown is what the training
    memorandum is later built from."""
    try:
        return await hiring.attempt_result(session, attempt_id=attempt_id)
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# The oral interview
# ---------------------------------------------------------------------------

@router.get("/applications/{application_id}/interview")
async def interviewer_paper(application_id: UUID, bank_id: Optional[UUID] = None,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    """CONFIDENTIAL. The oral questions with model answers and the marking
    guide, plus what the rest of the panel has recorded so far.

    Do not show this screen to the candidate. There is no route in the
    public router that serves these columns.
    """
    try:
        return await hiring.interviewer_paper(session,
                                               application_id=application_id,
                                               bank_id=bank_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/assessment")
async def open_assessment(application_id: UUID, request: Request,
                          bank_id: Optional[UUID] = None,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    """Your own assessment row for this candidate. One per panellist."""
    try:
        return await hiring.open_assessment(session,
                                             application_id=application_id,
                                             user=user, bank_id=bank_id,
                                             where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/assessments/{assessment_id}/score")
async def score_question(assessment_id: UUID, body: ScoreIn, request: Request,
                         session: AsyncSession = Depends(get_session),
                         user: User = Depends(may_recruit)):
    try:
        return await hiring.score_question(
            session, assessment_id=assessment_id,
            question_id=body.question_id, marks=body.marks, user=user,
            remark=body.remark, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/assessments/{assessment_id}/submit")
async def submit_assessment(assessment_id: UUID, body: AssessmentSubmitIn,
                            request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    try:
        return await hiring.submit_assessment(
            session, assessment_id=assessment_id, data=body.model_dump(),
            user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/assessments/{assessment_id}/reopen")
async def reopen_assessment(assessment_id: UUID, body: ReasonIn,
                            request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    try:
        return await hiring.reopen_assessment(
            session, assessment_id=assessment_id, user=user,
            reason=body.reason, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/applications/{application_id}/panel")
async def panel_summary(application_id: UUID,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    """Every panellist side by side. No average of the recommendations --
    'yes, yes, strong no' is not 'maybe'."""
    return await hiring.panel_summary(session, application_id=application_id)


# ---------------------------------------------------------------------------
# Scores, ranking, decision
# ---------------------------------------------------------------------------

@router.get("/applications/{application_id}/scorecard")
async def scorecard(application_id: UUID,
                    session: AsyncSession = Depends(get_session),
                    user: User = Depends(may_recruit)):
    """The three stages, the composite, and the basis it rests on.

    A stage that did not happen is None, not zero, and the weights of the
    stages that did happen are rescaled. `complete` says whether all three
    counted; show it, because a composite over two stages is not comparable
    with one over three.
    """
    try:
        return await hiring.candidate_scorecard(session,
                                                 application_id=application_id)
    except Exception as exc:
        raise _bad(exc)


@router.get("/openings/{opening_id}/rank")
async def rank(opening_id: UUID,
               session: AsyncSession = Depends(get_session),
               user: User = Depends(may_recruit)):
    try:
        return await hiring.rank(session, opening_id=opening_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/openings/{opening_id}/rank")
async def persist_rank(opening_id: UUID, request: Request,
                       session: AsyncSession = Depends(get_session),
                       user: User = Depends(may_recruit)):
    """Freeze today's standings onto each candidate's outcome row, so a
    decision records the table it was taken on."""
    try:
        return await hiring.persist_ranks(session, opening_id=opening_id,
                                           user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/decision")
async def decide(application_id: UUID, body: DecisionIn, request: Request,
                 session: AsyncSession = Depends(get_session),
                 user: User = Depends(may_recruit)):
    """Record the decision. Does NOT tell the candidate -- that is
    /letter then /publish, in that order, so somebody reads the words
    before they leave the building."""
    try:
        return await hiring.decide(session, application_id=application_id,
                                    data=body.model_dump(), user=user,
                                    where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/letter")
async def generate_letter(application_id: UUID, body: LetterIn,
                          request: Request,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    """Write the letter: performance, then the decision. Stored, not sent."""
    try:
        return await hiring.generate_letter(
            session, application_id=application_id, user=user,
            settings=body.model_dump(exclude_none=True),
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/applications/{application_id}/publish")
async def publish_outcome(application_id: UUID, request: Request,
                          session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    """Make the letter visible on the candidate's own link. One way."""
    try:
        return await hiring.publish_outcome(session,
                                             application_id=application_id,
                                             user=user, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# Training memorandum
# ---------------------------------------------------------------------------

@router.get("/memos")
async def list_memos(application_id: Optional[UUID] = None,
                     opening_id: Optional[UUID] = None,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    return await hiring.list_memos(session, application_id=application_id,
                                   opening_id=opening_id)


@router.post("/applications/{application_id}/memo")
async def generate_memo(application_id: UUID, body: MemoIn, request: Request,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    """The pre-resumption training memorandum.

    Induction, plus what the role needs, plus the competencies THIS person
    scored below 60% on during selection. The third part is why this is
    generated after the interview rather than written once per role.
    """
    try:
        return await hiring.generate_memo(
            session, application_id=application_id, user=user,
            start_on=body.start_on,
            extra_items=[i.model_dump() for i in (body.extra_items or [])],
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/memos/{memo_id}")
async def memo_detail(memo_id: UUID,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    try:
        return await hiring.memo_detail(session, memo_id=memo_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/memos/{memo_id}/issue")
async def issue_memo(memo_id: UUID, request: Request,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    try:
        return await hiring.issue_memo(session, memo_id=memo_id, user=user,
                                        where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# The staff handbook
#
# Seeding writes DRAFT sections. Activation is the gate -- nothing can be
# issued to a new employee until a named person activates the text, because
# the handbook somebody signs is the document the company will be held to.
# ---------------------------------------------------------------------------

class PolicyPatch(BaseModel):
    title: Optional[str] = None
    category: Optional[str] = None
    seq: Optional[int] = None
    body: Optional[str] = None
    summary: Optional[str] = None
    required_reading: Optional[bool] = None
    effective_from: Optional[date] = None


class ActivateIn(BaseModel):
    codes: Optional[List[str]] = Field(
        None, description="Leave empty to activate every draft section.")
    version: Optional[str] = None
    effective_from: Optional[date] = None


class ReviseIn(BaseModel):
    version: str = Field(..., min_length=1, max_length=20)
    body: str = Field(..., min_length=50)
    summary: Optional[str] = None


class ExamIn(BaseModel):
    pass_mark: Optional[float] = Field(None, ge=0, le=100)
    serve_count: Optional[int] = Field(None, ge=1, le=200)
    duration_minutes: Optional[int] = Field(None, ge=5, le=240)


class PackIn(BaseModel):
    application_id: Optional[UUID] = None
    staff_id: Optional[UUID] = None
    person_name: Optional[str] = Field(None, max_length=200)
    person_phone: Optional[str] = Field(None, max_length=40)
    person_email: Optional[str] = Field(None, max_length=200)
    due_on: Optional[date] = None
    training_memo_id: Optional[UUID] = None


@router.get("/handbook/status")
async def handbook_status(session: AsyncSession = Depends(get_session),
                          user: User = Depends(may_recruit)):
    """Is the handbook ready to be issued, and if not, exactly what is
    missing."""
    return await handbook.status(session)


@router.post("/handbook/seed")
async def seed_handbook(request: Request,
                        session: AsyncSession = Depends(get_session),
                        user: User = Depends(may_recruit)):
    """Write the handbook into the database as DRAFT sections.

    Safe to call twice. It will not touch a section that is already active.
    """
    try:
        return await handbook.seed(session, user=user)
    except Exception as exc:
        raise _bad(exc)


@router.get("/handbook/sections")
async def handbook_sections(status: Optional[str] = None, body: bool = False,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    return await handbook.list_policies(session, status=status,
                                        with_body=body)


@router.get("/handbook/sections/{policy_id}")
async def handbook_section(policy_id: UUID,
                           session: AsyncSession = Depends(get_session),
                           user: User = Depends(may_recruit)):
    try:
        return await handbook.policy_detail(session, policy_id=policy_id)
    except Exception as exc:
        raise _bad(exc)


@router.patch("/handbook/sections/{policy_id}")
async def edit_handbook_section(policy_id: UUID, body: PolicyPatch,
                                request: Request,
                                session: AsyncSession = Depends(get_session),
                                user: User = Depends(may_recruit)):
    """Edit a DRAFT section. An active section must be revised, not edited:
    changing words in place would alter what somebody already signed for."""
    try:
        return await handbook.update_policy(
            session, policy_id=policy_id,
            data=body.model_dump(exclude_unset=True), user=user,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/handbook/activate")
async def activate_handbook(body: ActivateIn, request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    """Adopt the draft text as company policy. Recorded against you by name.

    Read HB-18 first: it lists every figure management must decide, and it
    says plainly that no lawyer has reviewed this text.
    """
    try:
        return await handbook.activate(
            session, user=user, codes=body.codes, version=body.version,
            effective_from=body.effective_from, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/handbook/sections/{policy_id}/revise")
async def revise_handbook_section(policy_id: UUID, body: ReviseIn,
                                  request: Request,
                                  session: AsyncSession = Depends(get_session),
                                  user: User = Depends(may_recruit)):
    """A new version. The old one is superseded, never rewritten."""
    try:
        return await handbook.revise(
            session, policy_id=policy_id, body=body.body,
            version=body.version, user=user, summary=body.summary,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/handbook/exam")
async def generate_handbook_exam(body: ExamIn, request: Request,
                                 session: AsyncSession = Depends(get_session),
                                 user: User = Depends(may_recruit)):
    """Build the handbook assessment from the ACTIVE sections only, as a
    draft bank. Publish it with /banks/{id}/publish once you have read it."""
    try:
        return await handbook.generate_exam(
            session, user=user, pass_mark=body.pass_mark,
            serve_count=body.serve_count,
            duration_minutes=body.duration_minutes, where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# Onboarding packs
# ---------------------------------------------------------------------------

@router.get("/packs")
async def list_packs(status: Optional[str] = None,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    return await handbook.list_packs(session, status_filter=status)


@router.post("/packs")
async def issue_pack(body: PackIn, request: Request,
                     session: AsyncSession = Depends(get_session),
                     user: User = Depends(may_recruit)):
    """Issue the handbook, the assessment and the memo on one link.

    THE LINK IS RETURNED ONCE and only its fingerprint is stored. Treat it
    as a password: whoever holds it can sign in this person's name.
    """
    try:
        return await handbook.issue_pack(
            session, user=user, application_id=body.application_id,
            staff_id=body.staff_id, person_name=body.person_name,
            person_phone=body.person_phone, person_email=body.person_email,
            due_on=body.due_on, training_memo_id=body.training_memo_id,
            where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.get("/packs/{pack_id}")
async def pack_detail(pack_id: UUID,
                      session: AsyncSession = Depends(get_session),
                      user: User = Depends(may_recruit)):
    try:
        return await handbook.pack_detail(session, pack_id=pack_id)
    except Exception as exc:
        raise _bad(exc)


@router.post("/packs/{pack_id}/reissue-link")
async def reissue_pack_link(pack_id: UUID, request: Request,
                            session: AsyncSession = Depends(get_session),
                            user: User = Depends(may_recruit)):
    try:
        return await handbook.reissue_pack_link(session, pack_id=pack_id,
                                                 user=user,
                                                 where=_where(request))
    except Exception as exc:
        raise _bad(exc)


@router.post("/packs/{pack_id}/void")
async def void_pack(pack_id: UUID, body: ReasonIn, request: Request,
                    session: AsyncSession = Depends(get_session),
                    user: User = Depends(may_recruit)):
    try:
        return await handbook.void_pack(session, pack_id=pack_id, user=user,
                                         reason=body.reason,
                                         where=_where(request))
    except Exception as exc:
        raise _bad(exc)


# ---------------------------------------------------------------------------
# The signature register
# ---------------------------------------------------------------------------

@router.get("/acknowledgements")
async def acknowledgements(application_id: Optional[UUID] = None,
                           staff_id: Optional[UUID] = None,
                           session: AsyncSession = Depends(get_session),
                           user: User = Depends(may_recruit)):
    """Who has signed for which version of the handbook. Append-only by
    database trigger, so nothing here can have been edited after the fact."""
    return await handbook.acknowledgements(session,
                                           application_id=application_id,
                                           staff_id=staff_id)


@router.get("/acknowledgements/{acknowledgement_id}/verify")
async def verify_acknowledgement(acknowledgement_id: UUID,
                                 session: AsyncSession = Depends(get_session),
                                 user: User = Depends(may_recruit)):
    """Does the text on file still produce the digest that was signed?

    A mismatch is not automatically wrong -- the handbook may have moved on
    -- but it tells you that what this person signed is not what a new
    employee would be given today.
    """
    try:
        return await handbook.verify_acknowledgement(
            session, acknowledgement_id=acknowledgement_id)
    except Exception as exc:
        raise _bad(exc)
