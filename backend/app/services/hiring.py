"""Question banks, invitations, tests, oral scoring, outcomes and letters.

This is the middle of the recruitment module: everything between "we have
applications" and "this person has an offer and a training plan".

THE THREE CONFIDENTIAL COLUMNS
------------------------------
`interview_questions.correct_option`, `.model_answer` and `.marking_guide`
exist so that a panel can mark consistently. A candidate who can see them
has not been assessed at all.

So every query in this module that can be reached by a candidate selects
`CANDIDATE_COLUMNS`, and only functions whose name says "interviewer" or
that sit behind a manager guard select `INTERVIEWER_COLUMNS`. The two
constants are at the top of the file, used by name, and never spelled out
inline -- so a reviewer can check the rule by searching for one word, and
tests/test_recruitment.py::test_no_candidate_route_leaks fails the build if
a candidate-facing path ever names one of the three.

A SCORE IS NOT A DECISION
-------------------------
Nothing here decides anything. `composite()` combines marks a person
awarded; `rank()` orders candidates by that number; `decide()` writes down
the decision a HUMAN made and requires a note for anything other than a
plain offer. No function in this module sets a status to hired, and none
sends a letter -- `publish_outcome` marks a letter as issued and the letter
goes out through whatever channel a person chooses.

WHY A MISSING STAGE IS RENORMALISED RATHER THAN SCORED ZERO
-----------------------------------------------------------
An opening weights screening, the written test and the oral interview --
20/30/50 by default. Candidates do not all sit all three: a driver may have
no written paper at all, and somebody invited late may be interviewed before
their test is marked.

Scoring a stage that did not happen as zero would rank a strong candidate
below a weak one for an administrative reason. Dropping the stage and
renormalising the remaining weights ranks them on what was actually
measured. The cost is that two candidates measured on different stages are
not strictly comparable, so every composite carries the `basis` it was
computed from, and `rank()` reports whether the whole list shares one basis.
The screen says so rather than hiding it behind a single number.
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import hiring_questions as qlib
from .recruitment import (
    STAFF_CATEGORIES,
    fingerprint,
    log_event,
    _next_ref,
)

# ---------------------------------------------------------------------------
# The column lists that keep the answers away from the candidate.
# Used by name everywhere. Never inline the three confidential names.
# ---------------------------------------------------------------------------

CANDIDATE_COLUMNS = (
    "id, seq, kind, competency, prompt, options, max_marks")

INTERVIEWER_COLUMNS = (
    CANDIDATE_COLUMNS + ", correct_option, model_answer, marking_guide")

# Imported by tests/test_recruitment.py, which fails the build if any of
# these appears in a candidate-reachable code path.
CONFIDENTIAL_COLUMNS = ("correct_option", "model_answer", "marking_guide")

INVITE_STAGES = ("written", "oral", "panel", "practical")
INVITE_MODES = ("in_person", "video", "phone")
RECOMMENDATIONS = ("strong_yes", "yes", "maybe", "no", "strong_no")
DECISIONS = ("offer", "reject", "waitlist", "hold")

# How long a candidate's test link stays usable once they begin. A paper
# with no clock can be taken home, researched and brought back.
DEFAULT_DURATION_MINUTES = 30


def _num(value) -> Optional[float]:
    """Decimals out of asyncpg are fine in Python and useless in JSON."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Question banks
# ---------------------------------------------------------------------------

async def generate_bank(session: AsyncSession, *, opening_id, stage: str,
                        user, title: Optional[str] = None,
                        serve_count: Optional[int] = None,
                        duration_minutes: Optional[int] = None,
                        pass_mark: Optional[float] = None,
                        staff_category: Optional[str] = None,
                        where: Optional[dict] = None) -> dict:
    """Build a draft bank for an opening from the written library.

    "Generate" means select and shuffle, not invent -- see
    hiring_questions.py. The bank arrives as a DRAFT so that the panel reads
    it before a candidate does.

    `staff_category` names the position the bank is for. An advert may now
    offer several, and each needs its own paper: serving a marketing
    applicant the driver's written test would produce a mark that looks
    valid and measures nothing. Omitted, it is the advert's primary
    category, which is what every bank made before today was.
    """
    if stage not in ("written_mcq", "oral"):
        raise ValueError(
            "Generate a written_mcq or an oral bank. The policy exam is "
            "generated from the handbook, not from a vacancy.")

    opening = (await session.execute(text(
        "SELECT id, ref, title, staff_category FROM job_openings"
        " WHERE id = :i"), {"i": str(opening_id)})).mappings().first()
    if not opening:
        raise LookupError("No such opening.")

    category = (staff_category or "").strip() or opening["staff_category"]
    if staff_category:
        on_advert = (await session.execute(text(
            "SELECT 1 FROM job_opening_categories"
            " WHERE opening_id = :o AND staff_category = :c"),
            {"o": str(opening_id), "c": category})).first()
        if not on_advert and category != opening["staff_category"]:
            raise ValueError(
                f"{category!r} is not a position on {opening['ref']}. Add it "
                "to the advert first.")
    pool = (qlib.mcq_for(category) if stage == "written_mcq"
            else qlib.oral_for(category))
    if not pool:
        raise ValueError(
            f"The question library has nothing for {category!r}. Add "
            "questions by hand, or add them to hiring_questions.py.")

    label = STAFF_CATEGORIES.get(category, category)
    if stage == "written_mcq":
        default_title = f"Written test -- {label} ({opening['ref']})"
        default_serve = min(len(pool), 15)
        default_duration = duration_minutes or DEFAULT_DURATION_MINUTES
        default_pass = 50 if pass_mark is None else pass_mark
    else:
        default_title = f"Oral interview -- {label} ({opening['ref']})"
        default_serve = min(len(pool), 8)
        default_duration = duration_minutes or 45
        default_pass = 50 if pass_mark is None else pass_mark

    bank = (await session.execute(text("""
        INSERT INTO question_banks
            (opening_id, stage, staff_category, title, instructions,
             duration_minutes, pass_mark, origin, status, serve_count,
             shuffle, created_by)
        VALUES (:o, :s, :cat, :t, :ins, :dur, :pm, 'generated', 'draft',
                :serve, :shuf, :u)
        RETURNING id, title, stage, status, serve_count, duration_minutes,
                  pass_mark
    """), {
        "o": str(opening["id"]),
        "s": stage,
        "cat": category,
        "t": (title or default_title)[:300],
        "ins": (
            "Answer every question. There is only one correct option for "
            "each. Your answers are saved as you go."
            if stage == "written_mcq" else
            "For the panel. Ask each question as written, score it against "
            "the guide before moving on, and write a remark where your mark "
            "needs explaining."),
        "dur": default_duration,
        "pm": default_pass,
        "serve": serve_count if serve_count is not None else default_serve,
        "shuf": stage == "written_mcq",
        "u": str(getattr(user, "id", None)) if user else None,
    })).mappings().first()

    kind = "mcq" if stage == "written_mcq" else "oral"
    for seq, item in enumerate(pool, start=1):
        await session.execute(text("""
            INSERT INTO interview_questions
                (bank_id, seq, kind, competency, prompt, options,
                 correct_option, model_answer, marking_guide, max_marks)
            VALUES (:b, :seq, :k, :comp, :p, CAST(:opts AS JSONB),
                    :correct, :model, :guide, :mm)
        """), {
            "b": str(bank["id"]), "seq": seq, "k": kind,
            "comp": item.get("competency"),
            "p": item["prompt"],
            "opts": json.dumps(item.get("options")) if item.get("options")
                    else None,
            "correct": item.get("correct_option"),
            "model": item.get("model_answer"),
            "guide": item.get("marking_guide"),
            "mm": item.get("max_marks") or 1,
        })

    await log_event(session, event_type="bank_generated", actor=user,
                    opening_id=opening["id"], where=where,
                    detail={"stage": stage, "questions": len(pool),
                            "bank_id": str(bank["id"])})
    await session.commit()
    out = dict(bank)
    out["id"] = str(out["id"])
    out["question_count"] = len(pool)
    out["pass_mark"] = _num(out["pass_mark"])
    out["note"] = (
        "Draft. Read it, delete what does not apply to this vacancy, fix "
        "the wording, then publish it. Nothing is served to a candidate "
        "until you publish.")
    return out


async def list_banks(session: AsyncSession, *, opening_id=None,
                     stage: Optional[str] = None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT b.id, b.opening_id, b.stage, b.staff_category, b.title,
               b.status, b.origin,
               b.duration_minutes, b.pass_mark, b.serve_count, b.shuffle,
               b.created_at, b.published_at,
               o.ref AS opening_ref, o.title AS opening_title,
               (SELECT count(*) FROM interview_questions q
                 WHERE q.bank_id = b.id) AS question_count,
               (SELECT count(*) FROM test_attempts t
                 WHERE t.bank_id = b.id) AS attempt_count
        FROM question_banks b
        LEFT JOIN job_openings o ON o.id = b.opening_id
        WHERE (CAST(:o AS uuid) IS NULL OR b.opening_id = CAST(:o AS uuid))
          AND (CAST(:s AS text) IS NULL OR b.stage = CAST(:s AS text))
        ORDER BY b.created_at DESC
    """), {"o": str(opening_id) if opening_id else None,
           "s": stage})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["opening_id"] = str(d["opening_id"]) if d["opening_id"] else None
        d["pass_mark"] = _num(d["pass_mark"])
        out.append(d)
    return out


async def bank_detail(session: AsyncSession, *, bank_id,
                      with_answers: bool = False) -> dict:
    """A bank and its questions.

    `with_answers` must only ever be True on a route behind the manager
    guard. The caller decides; this function does not guess.
    """
    bank = (await session.execute(text("""
        SELECT b.id, b.opening_id, b.stage, b.title, b.instructions,
               b.duration_minutes, b.pass_mark, b.serve_count, b.shuffle,
               b.status, b.origin, b.created_at, b.published_at,
               o.ref AS opening_ref, o.title AS opening_title,
               o.staff_category
        FROM question_banks b
        LEFT JOIN job_openings o ON o.id = b.opening_id
        WHERE b.id = :i
    """), {"i": str(bank_id)})).mappings().first()
    if not bank:
        raise LookupError("No such question bank.")

    columns = INTERVIEWER_COLUMNS if with_answers else CANDIDATE_COLUMNS
    rows = (await session.execute(text(
        f"SELECT {columns} FROM interview_questions"
        " WHERE bank_id = :b ORDER BY seq, id"),
        {"b": str(bank_id)})).mappings().all()

    out = dict(bank)
    out["id"] = str(out["id"])
    out["opening_id"] = str(out["opening_id"]) if out["opening_id"] else None
    out["pass_mark"] = _num(out["pass_mark"])
    out["questions"] = []
    for r in rows:
        q = dict(r)
        q["id"] = str(q["id"])
        q["max_marks"] = _num(q["max_marks"])
        out["questions"].append(q)
    out["answers_included"] = bool(with_answers)
    out["max_score"] = sum(q["max_marks"] or 0 for q in out["questions"])
    return out


async def add_question(session: AsyncSession, *, bank_id, data: dict, user,
                       where: Optional[dict] = None) -> dict:
    bank = (await session.execute(text(
        "SELECT id, stage, status FROM question_banks WHERE id = :i"),
        {"i": str(bank_id)})).mappings().first()
    if not bank:
        raise LookupError("No such question bank.")

    kind = (data.get("kind")
            or ("mcq" if bank["stage"] in ("written_mcq", "policy_mcq")
                else "oral"))
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("A question needs a prompt.")

    options = data.get("options")
    correct = (data.get("correct_option") or "").strip() or None
    if kind == "mcq":
        if not options or len(options) < 2:
            raise ValueError("A multiple-choice question needs at least two "
                             "options.")
        keys = [str(o.get("key") or "").strip() for o in options]
        if len(set(keys)) != len(keys) or "" in keys:
            raise ValueError("Every option needs its own key (A, B, C...).")
        if correct not in keys:
            raise ValueError(
                "Mark which option is correct, using one of its keys. A "
                "multiple-choice question with no correct answer cannot be "
                "scored.")
    else:
        if not (data.get("marking_guide") or "").strip():
            raise ValueError(
                "An oral question needs a marking guide. Without one, two "
                "interviewers will score the same answer differently and "
                "neither will be wrong.")

    seq = data.get("seq")
    if seq is None:
        seq = ((await session.execute(text(
            "SELECT coalesce(max(seq), 0) + 1 FROM interview_questions"
            " WHERE bank_id = :b"), {"b": str(bank_id)})).scalar() or 1)

    row = (await session.execute(text("""
        INSERT INTO interview_questions
            (bank_id, seq, kind, competency, prompt, options,
             correct_option, model_answer, marking_guide, max_marks)
        VALUES (:b, :seq, :k, :comp, :p, CAST(:opts AS JSONB),
                :correct, :model, :guide, :mm)
        RETURNING id, seq
    """), {
        "b": str(bank_id), "seq": seq, "k": kind,
        "comp": data.get("competency"), "p": prompt,
        "opts": json.dumps(options) if options else None,
        "correct": correct,
        "model": data.get("model_answer"),
        "guide": data.get("marking_guide"),
        "mm": data.get("max_marks") or (1 if kind == "mcq" else 5),
    })).mappings().first()

    await log_event(session, event_type="question_added", actor=user,
                    where=where,
                    detail={"bank_id": str(bank_id), "kind": kind})
    await session.commit()
    return {"ok": True, "id": str(row["id"]), "seq": row["seq"]}


async def update_question(session: AsyncSession, *, question_id, data: dict,
                          user, where: Optional[dict] = None) -> dict:
    """Edit a question. Refused once anybody has been served the bank.

    A paper edited after it was sat is a different paper from the one the
    candidate answered, and their score would no longer mean anything.
    """
    q = (await session.execute(text("""
        SELECT q.id, q.bank_id, q.kind,
               (SELECT count(*) FROM test_attempts t
                 WHERE t.bank_id = q.bank_id) AS attempts
        FROM interview_questions q WHERE q.id = :i
    """), {"i": str(question_id)})).mappings().first()
    if not q:
        raise LookupError("No such question.")
    if q["attempts"]:
        raise PermissionError(
            "Somebody has already sat this bank. Retire it and generate a "
            "new one rather than editing a paper that has been answered.")

    fields = {
        "competency": "competency", "prompt": "prompt",
        "correct_option": "correct_option", "model_answer": "model_answer",
        "marking_guide": "marking_guide", "max_marks": "max_marks",
        "seq": "seq",
    }
    sets, params = [], {"i": str(question_id)}
    for key, col in fields.items():
        if key in data:
            sets.append(f"{col} = :{key}")
            params[key] = data[key]
    if "options" in data:
        sets.append("options = CAST(:options AS JSONB)")
        params["options"] = (json.dumps(data["options"])
                             if data["options"] else None)
    if not sets:
        return {"ok": True, "changed": False}

    await session.execute(text(
        f"UPDATE interview_questions SET {', '.join(sets)} WHERE id = :i"),
        params)
    await log_event(session, event_type="question_updated", actor=user,
                    where=where, detail={"question_id": str(question_id),
                                         "fields": sorted(data.keys())})
    await session.commit()
    return {"ok": True, "changed": True}


async def delete_question(session: AsyncSession, *, question_id, user,
                          where: Optional[dict] = None) -> dict:
    q = (await session.execute(text("""
        SELECT q.id, q.bank_id,
               (SELECT count(*) FROM test_attempts t
                 WHERE t.bank_id = q.bank_id) AS attempts
        FROM interview_questions q WHERE q.id = :i
    """), {"i": str(question_id)})).mappings().first()
    if not q:
        raise LookupError("No such question.")
    if q["attempts"]:
        raise PermissionError(
            "Somebody has already sat this bank. Retire it instead of "
            "removing a question from a paper that has been answered.")
    await session.execute(text(
        "DELETE FROM interview_questions WHERE id = :i"),
        {"i": str(question_id)})
    await log_event(session, event_type="question_deleted", actor=user,
                    where=where, detail={"question_id": str(question_id)})
    await session.commit()
    return {"ok": True}


async def update_bank(session: AsyncSession, *, bank_id, data: dict, user,
                      where: Optional[dict] = None) -> dict:
    fields = {"title": "title", "instructions": "instructions",
              "duration_minutes": "duration_minutes",
              "pass_mark": "pass_mark", "serve_count": "serve_count",
              "shuffle": "shuffle"}
    sets, params = [], {"i": str(bank_id)}
    for key, col in fields.items():
        if key in data:
            sets.append(f"{col} = :{key}")
            params[key] = data[key]
    if not sets:
        return {"ok": True, "changed": False}
    res = await session.execute(text(
        f"UPDATE question_banks SET {', '.join(sets)} WHERE id = :i"), params)
    if res.rowcount == 0:
        raise LookupError("No such question bank.")
    await log_event(session, event_type="bank_updated", actor=user,
                    where=where, detail={"bank_id": str(bank_id),
                                         "fields": sorted(data.keys())})
    await session.commit()
    return {"ok": True, "changed": True}


async def publish_bank(session: AsyncSession, *, bank_id, user,
                       where: Optional[dict] = None) -> dict:
    """Make a bank usable. Refuses a bank that cannot be scored."""
    bank = (await session.execute(text("""
        SELECT id, stage, status, serve_count FROM question_banks
        WHERE id = :i
    """), {"i": str(bank_id)})).mappings().first()
    if not bank:
        raise LookupError("No such question bank.")

    rows = (await session.execute(text("""
        SELECT id, kind, correct_option, marking_guide, options
        FROM interview_questions WHERE bank_id = :b
    """), {"b": str(bank_id)})).mappings().all()
    if not rows:
        raise ValueError("An empty bank cannot be published.")

    problems = []
    for r in rows:
        if r["kind"] == "mcq":
            keys = [str(o.get("key")) for o in (r["options"] or [])]
            if not keys:
                problems.append("a multiple-choice question has no options")
            elif r["correct_option"] not in keys:
                problems.append(
                    "a multiple-choice question has no correct option marked")
        elif not (r["marking_guide"] or "").strip():
            problems.append("an oral question has no marking guide")
    if problems:
        raise ValueError(
            "Cannot publish: " + "; ".join(sorted(set(problems)))
            + ". A question that cannot be scored consistently should not be "
              "asked.")

    serve = bank["serve_count"]
    if serve and serve > len(rows):
        raise ValueError(
            f"The bank is set to serve {serve} questions but holds "
            f"{len(rows)}. Lower the number served or add questions.")

    await session.execute(text(
        "UPDATE question_banks SET status = 'published', published_at = now()"
        " WHERE id = :i"), {"i": str(bank_id)})
    await log_event(session, event_type="bank_published", actor=user,
                    where=where, detail={"bank_id": str(bank_id),
                                         "questions": len(rows)})
    await session.commit()
    return {"ok": True, "status": "published", "questions": len(rows)}


async def retire_bank(session: AsyncSession, *, bank_id, user,
                      reason: Optional[str] = None,
                      where: Optional[dict] = None) -> dict:
    """Take a bank out of use. Attempts already sat are kept and still
    scored against the questions they were served."""
    res = await session.execute(text(
        "UPDATE question_banks SET status = 'retired' WHERE id = :i"),
        {"i": str(bank_id)})
    if res.rowcount == 0:
        raise LookupError("No such question bank.")
    await log_event(session, event_type="bank_retired", actor=user,
                    where=where, detail={"bank_id": str(bank_id),
                                         "reason": reason})
    await session.commit()
    return {"ok": True, "status": "retired"}


def library_coverage() -> dict:
    """What the written library holds, per category, with labels."""
    cov = qlib.coverage()
    return {
        "categories": [
            {"key": k, "label": STAFF_CATEGORIES.get(k, k), **cov.get(k, {})}
            for k in sorted(STAFF_CATEGORIES)
        ],
        "core_mcq": len(qlib.CORE_MCQ),
        "core_oral": len(qlib.CORE_ORAL),
        "note": (
            "These questions were written for this company, not produced on "
            "demand by a model. Every generated bank is a draft for the "
            "panel to review."),
    }


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------

async def _application_row(session: AsyncSession, application_id) -> dict:
    row = (await session.execute(text("""
        SELECT a.id, a.ref, a.full_name, a.email, a.phone, a.status,
               a.opening_id, a.screen_score,
               o.ref AS opening_ref, o.title AS opening_title,
               -- The position APPLIED FOR, not the advert's primary one.
               -- An advert may offer several; the training memorandum
               -- picks its induction items from this, so a driver hired
               -- through a marketing advert would otherwise be given the
               -- marketing officer's training plan.
               COALESCE(a.staff_category, o.staff_category)
                   AS staff_category,
               o.location, o.department,
               o.screen_weight, o.written_weight, o.oral_weight,
               o.pass_mark
        FROM job_applications a
        JOIN job_openings o ON o.id = a.opening_id
        WHERE a.id = :i
    """), {"i": str(application_id)})).mappings().first()
    if not row:
        raise LookupError("No such application.")
    return dict(row)


def build_invitation_message(*, application: dict, invitation: dict,
                             link: Optional[str] = None) -> str:
    """The message sent to a candidate. Plain, complete, and it never
    promises a job."""
    when = invitation.get("scheduled_for")
    if isinstance(when, datetime):
        when_text = when.strftime("%A %d %B %Y at %I:%M %p").replace(
            " 0", " ")
    else:
        when_text = str(when) if when else "a date to be confirmed"

    stage = (invitation.get("stage") or "oral").replace("_", " ")
    mode = (invitation.get("mode") or "in_person").replace("_", " ")

    lines = [
        f"Dear {application.get('full_name')},",
        "",
        f"Further to your application for {application.get('opening_title')} "
        f"(reference {application.get('ref')}), Bonnesante Medicals invites "
        f"you to a {stage} assessment.",
        "",
        f"Date and time: {when_text}",
        f"Format: {mode}",
    ]
    if invitation.get("duration_minutes"):
        lines.append(f"Expected duration: "
                     f"{invitation['duration_minutes']} minutes")
    if invitation.get("venue"):
        lines.append(f"Venue: {invitation['venue']}")
    if invitation.get("instructions"):
        lines += ["", invitation["instructions"].strip()]
    if link:
        lines += [
            "",
            "Use your candidate link to confirm attendance and, where "
            "applicable, to sit the written test:",
            link,
        ]
    lines += [
        "",
        "Please bring a valid means of identification and the originals of "
        "the qualifications stated in your application.",
        "",
        "An invitation to assessment is not an offer of employment.",
        "Bonnesante Medicals does not charge any fee at any stage of "
        "recruitment. If anybody asks you for money in connection with this "
        "process, please report it to us.",
        "",
        "Human Resources",
        "Bonnesante Medicals, Enugu",
    ]
    return "\n".join(lines)


async def create_invitation(session: AsyncSession, *, application_id,
                            data: dict, user,
                            where: Optional[dict] = None) -> dict:
    """Draft an invitation. Drafting does not send it."""
    application = await _application_row(session, application_id)
    stage = (data.get("stage") or "oral").lower()
    if stage not in INVITE_STAGES:
        raise ValueError(f"{stage!r} is not an interview stage.")
    mode = (data.get("mode") or "in_person").lower()
    if mode not in INVITE_MODES:
        raise ValueError(f"{mode!r} is not an interview mode.")
    if mode == "in_person" and not (data.get("venue") or "").strip():
        raise ValueError(
            "An in-person assessment needs a venue. A candidate travelling "
            "to Enugu should not have to ask where to go.")

    panel = data.get("panel") or []
    row = (await session.execute(text("""
        INSERT INTO interview_invitations
            (application_id, stage, scheduled_for, duration_minutes, mode,
             venue, instructions, panel, status, created_by, created_by_name)
        VALUES (:a, :s, :when, :dur, :mode, :venue, :ins,
                CAST(:panel AS JSONB), 'draft', :u, :uname)
        RETURNING id, stage, scheduled_for, duration_minutes, mode, venue,
                  instructions, status
    """), {
        "a": str(application_id), "s": stage,
        "when": data.get("scheduled_for") or None,
        "dur": data.get("duration_minutes") or None,
        "mode": mode, "venue": data.get("venue"),
        "ins": data.get("instructions"),
        "panel": json.dumps(panel),
        "u": str(getattr(user, "id", None)) if user else None,
        "uname": (getattr(user, "full_name", None)
                  or getattr(user, "username", None)) if user else None,
    })).mappings().first()

    invitation = dict(row)
    # No candidate link is built here, and none can be: the token is shown
    # once at submission and only its fingerprint is stored, so there is
    # nothing to regenerate from. The message refers the candidate to the
    # link they already have.
    message = build_invitation_message(application=application,
                                       invitation=invitation)
    await session.execute(text(
        "UPDATE interview_invitations SET message_body = :m WHERE id = :i"),
        {"m": message, "i": str(invitation["id"])})

    await log_event(session, event_type="invitation_drafted", actor=user,
                    application_id=application_id,
                    opening_id=application["opening_id"], where=where,
                    detail={"stage": stage, "mode": mode})
    await session.commit()
    invitation["id"] = str(invitation["id"])
    invitation["message"] = message
    invitation["note"] = (
        "Drafted, not sent. Read the message, then mark it sent once you "
        "have actually sent it -- this app does not send it for you.")
    return invitation


async def mark_invitation_sent(session: AsyncSession, *, invitation_id, user,
                               via: str = "whatsapp",
                               where: Optional[dict] = None) -> dict:
    """Record that a person sent the invitation, through what channel.

    The app does not send it. Recording 'sent' when nothing left the
    building would be worse than recording nothing, so this is a human
    assertion and it is logged as one.
    """
    row = (await session.execute(text("""
        UPDATE interview_invitations
           SET status = 'sent', sent_at = now(), sent_via = :v
         WHERE id = :i AND status IN ('draft', 'sent')
        RETURNING id, application_id
    """), {"v": via, "i": str(invitation_id)})).mappings().first()
    if not row:
        raise LookupError(
            "No such invitation, or it has already been cancelled.")
    await session.execute(text("""
        UPDATE job_applications SET status = 'invited', updated_at = now()
         WHERE id = :a AND status IN ('received', 'screened', 'shortlisted')
    """), {"a": str(row["application_id"])})
    await log_event(session, event_type="invitation_sent", actor=user,
                    application_id=row["application_id"], where=where,
                    detail={"via": via, "asserted_by_person": True})
    await session.commit()
    return {"ok": True, "status": "sent", "via": via}


async def set_attendance(session: AsyncSession, *, invitation_id,
                         attended: bool, user,
                         where: Optional[dict] = None) -> dict:
    status = "attended" if attended else "absent"
    row = (await session.execute(text("""
        UPDATE interview_invitations
           SET status = :s,
               attended_at = CASE WHEN :s = 'attended' THEN now() END
         WHERE id = :i
        RETURNING id, application_id
    """), {"s": status, "i": str(invitation_id)})).mappings().first()
    if not row:
        raise LookupError("No such invitation.")
    await log_event(session, event_type=f"invitation_{status}", actor=user,
                    application_id=row["application_id"], where=where)
    await session.commit()
    return {"ok": True, "status": status}


async def cancel_invitation(session: AsyncSession, *, invitation_id, user,
                            reason: str,
                            where: Optional[dict] = None) -> dict:
    if not (reason or "").strip():
        raise ValueError(
            "Give the reason for cancelling. A candidate who rearranged "
            "their day is owed one.")
    row = (await session.execute(text("""
        UPDATE interview_invitations SET status = 'cancelled'
         WHERE id = :i RETURNING id, application_id
    """), {"i": str(invitation_id)})).mappings().first()
    if not row:
        raise LookupError("No such invitation.")
    await log_event(session, event_type="invitation_cancelled", actor=user,
                    application_id=row["application_id"], where=where,
                    detail={"reason": reason})
    await session.commit()
    return {"ok": True, "status": "cancelled"}


async def list_invitations(session: AsyncSession, *, application_id=None,
                           opening_id=None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT i.id, i.application_id, i.stage, i.scheduled_for,
               i.duration_minutes, i.mode, i.venue, i.instructions, i.panel,
               i.status, i.sent_at, i.sent_via, i.confirmed_at,
               i.attended_at, i.created_at, i.created_by_name,
               a.ref AS application_ref, a.full_name, a.phone, a.email,
               a.opening_id, o.ref AS opening_ref, o.title AS opening_title
        FROM interview_invitations i
        JOIN job_applications a ON a.id = i.application_id
        JOIN job_openings o ON o.id = a.opening_id
        WHERE (CAST(:a AS uuid) IS NULL OR i.application_id = CAST(:a AS uuid))
          AND (CAST(:o AS uuid) IS NULL OR a.opening_id = CAST(:o AS uuid))
        ORDER BY coalesce(i.scheduled_for, i.created_at) DESC
    """), {"a": str(application_id) if application_id else None,
           "o": str(opening_id) if opening_id else None})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        for key in ("id", "application_id", "opening_id"):
            d[key] = str(d[key]) if d[key] else None
        out.append(d)
    return out


# ---------------------------------------------------------------------------
# The candidate's own workspace, reached by their link
# ---------------------------------------------------------------------------

async def resolve_candidate_token(session: AsyncSession, token: str) -> dict:
    """The one place a candidate token becomes an application.

    Returns the application id for internal use plus only what the candidate
    may see. Callers must not pass anything from here back as an input.
    """
    row = (await session.execute(text("""
        SELECT a.id, a.ref, a.full_name, a.status, a.opening_id,
               o.ref AS opening_ref, o.title AS opening_title,
               -- What this candidate applied FOR, which is what their own
               -- page should name back to them.
               COALESCE(a.staff_category, o.staff_category)
                   AS staff_category,
               o.location, o.status AS opening_status
        FROM job_applications a
        JOIN job_openings o ON o.id = a.opening_id
        WHERE a.candidate_token_lookup = :fp
    """), {"fp": fingerprint(token, purpose="candidate")})
          ).mappings().first()
    if not row:
        raise LookupError(
            "That link is not valid. Check it was copied in full.")
    return dict(row)


async def candidate_home(session: AsyncSession, token: str) -> dict:
    """Everything a candidate sees at /candidate/<token>.

    Deliberately absent: any other candidate, any score belonging to anybody
    else, their own screening notes, and every one of the confidential
    answer columns.
    """
    app = await resolve_candidate_token(session, token)
    app_id = str(app["id"])

    invites = (await session.execute(text("""
        SELECT id, stage, scheduled_for, duration_minutes, mode, venue,
               instructions, status, confirmed_at
        FROM interview_invitations
        WHERE application_id = :a AND status <> 'draft'
        ORDER BY coalesce(scheduled_for, created_at)
    """), {"a": app_id})).mappings().all()

    # A test is available when a published written bank exists for the
    # opening and this candidate has not already submitted it.
    banks = (await session.execute(text("""
        SELECT b.id, b.title, b.instructions, b.duration_minutes,
               b.serve_count,
               (SELECT count(*) FROM interview_questions q
                 WHERE q.bank_id = b.id) AS question_count,
               (SELECT t.id FROM test_attempts t
                 WHERE t.bank_id = b.id AND t.application_id = :a
                 LIMIT 1) AS attempt_id,
               (SELECT t.submitted_at FROM test_attempts t
                 WHERE t.bank_id = b.id AND t.application_id = :a
                 LIMIT 1) AS submitted_at
        FROM question_banks b
        WHERE b.opening_id = :o AND b.stage = 'written_mcq'
          AND b.status = 'published'
          -- Only the paper for the position this candidate applied for. A
          -- bank with no category predates multi-position adverts and
          -- belongs to the whole opening, so it still counts.
          AND (b.staff_category IS NULL
               OR CAST(:cat AS text) IS NULL
               OR b.staff_category = CAST(:cat AS text))
        ORDER BY b.published_at DESC
    """), {"a": app_id, "o": str(app["opening_id"]),
           "cat": app.get("staff_category")})).mappings().all()

    tests = []
    for b in banks:
        tests.append({
            "bank_id": str(b["id"]),
            "title": b["title"],
            "instructions": b["instructions"],
            "duration_minutes": b["duration_minutes"],
            "question_count": min(b["serve_count"] or b["question_count"],
                                  b["question_count"]),
            "attempt_id": str(b["attempt_id"]) if b["attempt_id"] else None,
            "submitted": b["submitted_at"] is not None,
        })

    outcome = (await session.execute(text("""
        SELECT decision, letter_body, letter_ref, published_at,
               offer_position, offer_salary, offer_currency,
               resumption_date, probation_months, offer_expires_on,
               candidate_response, responded_at
        FROM hiring_outcomes
        WHERE application_id = :a AND published_at IS NOT NULL
    """), {"a": app_id})).mappings().first()

    published = None
    if outcome:
        published = {
            "decision": outcome["decision"],
            "letter_ref": outcome["letter_ref"],
            "letter": outcome["letter_body"],
            "published_at": outcome["published_at"],
            "response": outcome["candidate_response"],
            "responded_at": outcome["responded_at"],
        }
        if outcome["decision"] == "offer":
            published.update({
                "position": outcome["offer_position"],
                "salary": _num(outcome["offer_salary"]),
                "currency": outcome["offer_currency"],
                "resumption_date": outcome["resumption_date"],
                "probation_months": outcome["probation_months"],
                "respond_by": outcome["offer_expires_on"],
            })

    return {
        "ref": app["ref"],
        "full_name": app["full_name"],
        "status": app["status"],
        "position": app["opening_title"],
        "opening_ref": app["opening_ref"],
        "location": app["location"],
        "invitations": [{**dict(i), "id": str(i["id"])} for i in invites],
        "tests": tests,
        "outcome": published,
        "notice": (
            "Bonnesante Medicals does not charge any fee at any stage of "
            "recruitment."),
    }


async def confirm_invitation(session: AsyncSession, *, token: str,
                             invitation_id,
                             where: Optional[dict] = None) -> dict:
    """The candidate confirms they will attend. Their token is the proof."""
    app = await resolve_candidate_token(session, token)
    row = (await session.execute(text("""
        UPDATE interview_invitations
           SET status = 'confirmed', confirmed_at = now()
         WHERE id = :i AND application_id = :a AND status = 'sent'
        RETURNING id
    """), {"i": str(invitation_id), "a": str(app["id"])})).mappings().first()
    if not row:
        raise LookupError(
            "That invitation cannot be confirmed. It may have been "
            "cancelled or already confirmed.")
    await log_event(session, event_type="invitation_confirmed",
                    application_id=app["id"],
                    actor_label=app["full_name"], where=where)
    await session.commit()
    return {"ok": True, "status": "confirmed"}


# ---------------------------------------------------------------------------
# The written test
# ---------------------------------------------------------------------------

async def start_attempt(session: AsyncSession, *, token: str, bank_id,
                        where: Optional[dict] = None) -> dict:
    """Begin or resume a written test.

    The questions served are chosen once and recorded in `served_ids`, so a
    disputed paper can be reconstructed exactly even after the bank has been
    retired or edited. Resuming returns the same questions, in the same
    order -- a refresh must not deal a new hand.
    """
    app = await resolve_candidate_token(session, token)
    app_id = str(app["id"])

    bank = (await session.execute(text("""
        SELECT id, title, instructions, duration_minutes, serve_count,
               shuffle, status, opening_id, pass_mark
        FROM question_banks WHERE id = :i
    """), {"i": str(bank_id)})).mappings().first()
    if not bank:
        raise LookupError("No such test.")
    if bank["status"] != "published":
        raise LookupError("That test is not open.")
    if str(bank["opening_id"]) != str(app["opening_id"]):
        raise PermissionError("That test does not belong to your application.")

    existing = (await session.execute(text("""
        SELECT id, served_ids, started_at, expires_at, submitted_at
        FROM test_attempts
        WHERE bank_id = :b AND application_id = :a
    """), {"b": str(bank_id), "a": app_id})).mappings().first()

    if existing and existing["submitted_at"]:
        raise PermissionError(
            "You have already submitted this test. It cannot be taken twice.")

    if existing:
        attempt_id = str(existing["id"])
        served = [str(x) for x in (existing["served_ids"] or [])]
        expires_at = existing["expires_at"]
        started_at = existing["started_at"]
    else:
        pool = (await session.execute(text(
            "SELECT id FROM interview_questions WHERE bank_id = :b"
            " ORDER BY seq, id"), {"b": str(bank_id)})).mappings().all()
        ids = [str(r["id"]) for r in pool]
        if not ids:
            raise LookupError("That test has no questions.")
        n = min(bank["serve_count"] or len(ids), len(ids))
        if bank["shuffle"]:
            # secrets, not random.seed: the order of a paper should not be
            # predictable from anything a candidate can see.
            rng = random.SystemRandom()
            served = rng.sample(ids, n)
        else:
            served = ids[:n]
        minutes = bank["duration_minutes"] or DEFAULT_DURATION_MINUTES
        row = (await session.execute(text("""
            INSERT INTO test_attempts
                (bank_id, application_id, served_ids, expires_at)
            VALUES (:b, :a, CAST(:served AS JSONB), now() + :iv)
            RETURNING id, started_at, expires_at
        """), {"b": str(bank_id), "a": app_id,
               "served": json.dumps(served),
               "iv": timedelta(minutes=minutes)})).mappings().first()
        attempt_id = str(row["id"])
        started_at = row["started_at"]
        expires_at = row["expires_at"]
        await log_event(session, event_type="test_started",
                        application_id=app["id"],
                        opening_id=app["opening_id"],
                        actor_label=app["full_name"], where=where,
                        detail={"bank_id": str(bank_id), "served": len(served)})
        await session.commit()

    questions = await _served_questions(session, served)
    answered = {str(r["question_id"]): r["chosen_option"] for r in
                (await session.execute(text(
                    "SELECT question_id, chosen_option FROM test_answers"
                    " WHERE attempt_id = :t"),
                    {"t": attempt_id})).mappings().all()}
    for q in questions:
        q["chosen_option"] = answered.get(q["id"])

    return {
        "attempt_id": attempt_id,
        "title": bank["title"],
        "instructions": bank["instructions"],
        "started_at": started_at,
        "expires_at": expires_at,
        "duration_minutes": bank["duration_minutes"],
        "questions": questions,
        "answered": len(answered),
    }


async def _served_questions(session: AsyncSession,
                            served: list[str]) -> list[dict]:
    """The paper, in the order it was dealt, WITHOUT the answers.

    Selects CANDIDATE_COLUMNS. Nothing in this function may ever name a
    confidential column -- it is reached by anyone holding a link.
    """
    if not served:
        return []
    rows = (await session.execute(text(
        f"SELECT {CANDIDATE_COLUMNS} FROM interview_questions"
        " WHERE id = ANY(string_to_array(:ids, ',')::uuid[])"),
        {"ids": ",".join(served)})).mappings().all()
    by_id = {}
    for r in rows:
        q = dict(r)
        q["id"] = str(q["id"])
        q["max_marks"] = _num(q["max_marks"])
        by_id[q["id"]] = q
    # The dealt order, not the database's order.
    return [by_id[i] for i in served if i in by_id]


async def save_answer(session: AsyncSession, *, token: str, attempt_id,
                      question_id, chosen_option: Optional[str],
                      where: Optional[dict] = None) -> dict:
    """Record one answer. Saved as the candidate goes, so a dropped
    connection on Enugu mobile data does not lose the paper.

    `is_correct` and `marks` are deliberately NOT computed here. Writing
    them on save would mean the row the candidate's own device just caused
    to be written contains the answer, and a response that differs by
    correctness is a response that leaks it.
    """
    app = await resolve_candidate_token(session, token)
    attempt = (await session.execute(text("""
        SELECT id, served_ids, expires_at, submitted_at
        FROM test_attempts WHERE id = :i AND application_id = :a
    """), {"i": str(attempt_id), "a": str(app["id"])})).mappings().first()
    if not attempt:
        raise LookupError("No such attempt.")
    if attempt["submitted_at"]:
        raise PermissionError("This test has been submitted already.")
    if attempt["expires_at"] and attempt["expires_at"] < _now():
        raise PermissionError(
            "The time for this test has run out. Submit what you have.")
    served = [str(x) for x in (attempt["served_ids"] or [])]
    if str(question_id) not in served:
        raise PermissionError("That question was not part of your paper.")

    await session.execute(text("""
        INSERT INTO test_answers (attempt_id, question_id, chosen_option)
        VALUES (:t, :q, :c)
        ON CONFLICT (attempt_id, question_id)
        DO UPDATE SET chosen_option = :c, answered_at = now()
    """), {"t": str(attempt_id), "q": str(question_id), "c": chosen_option})
    await session.commit()
    answered = (await session.execute(text(
        "SELECT count(*) FROM test_answers WHERE attempt_id = :t"
        " AND chosen_option IS NOT NULL"),
        {"t": str(attempt_id)})).scalar() or 0
    return {"ok": True, "answered": answered, "of": len(served)}


async def submit_attempt(session: AsyncSession, *, token: str, attempt_id,
                         where: Optional[dict] = None) -> dict:
    """Mark the paper. This is where correctness is computed, once, on the
    server, after the candidate can no longer change an answer.

    What comes back to the candidate is whether they have finished -- not
    their score and not which questions they got wrong. The score belongs to
    the panel first; releasing it here would also hand out the answer key
    one submission at a time.
    """
    app = await resolve_candidate_token(session, token)
    attempt = (await session.execute(text("""
        SELECT t.id, t.bank_id, t.served_ids, t.submitted_at, t.expires_at,
               b.pass_mark
        FROM test_attempts t
        JOIN question_banks b ON b.id = t.bank_id
        WHERE t.id = :i AND t.application_id = :a
    """), {"i": str(attempt_id), "a": str(app["id"])})).mappings().first()
    if not attempt:
        raise LookupError("No such attempt.")
    if attempt["submitted_at"]:
        return {"ok": True, "already_submitted": True,
                "message": "This test was already submitted."}

    served = [str(x) for x in (attempt["served_ids"] or [])]
    result = await _mark_attempt(session, attempt_id=attempt_id,
                                 served=served,
                                 pass_mark=_num(attempt["pass_mark"]) or 50)

    await log_event(session, event_type="test_submitted",
                    application_id=app["id"], opening_id=app["opening_id"],
                    actor_label=app["full_name"], where=where,
                    detail={"attempt_id": str(attempt_id),
                            "answered": result["answered"],
                            "of": len(served)})
    await session.execute(text("""
        UPDATE job_applications SET status = 'tested', updated_at = now()
         WHERE id = :a AND status IN ('invited', 'shortlisted', 'screened',
                                      'received')
    """), {"a": str(app["id"])})
    await session.commit()
    return {
        "ok": True,
        "submitted": True,
        "answered": result["answered"],
        "of": len(served),
        "message": (
            "Your test has been submitted. We will contact you about the "
            "outcome -- results are not shown here."),
    }


async def _mark_attempt(session: AsyncSession, *, attempt_id,
                        served: list[str], pass_mark: float) -> dict:
    """Score a submitted paper against the questions actually served.

    Runs behind the submit call and behind a manager re-mark. This is the
    only place `correct_option` is read, and nothing it returns reaches a
    candidate-facing response.
    """
    rows = (await session.execute(text("""
        SELECT q.id, q.correct_option, q.max_marks, a.chosen_option
        FROM interview_questions q
        LEFT JOIN test_answers a
               ON a.question_id = q.id AND a.attempt_id = :t
        WHERE q.id = ANY(string_to_array(:ids, ',')::uuid[])
    """), {"t": str(attempt_id), "ids": ",".join(served)})).mappings().all()

    score = 0.0
    max_score = 0.0
    answered = 0
    for r in rows:
        mm = _num(r["max_marks"]) or 1.0
        max_score += mm
        chosen = (r["chosen_option"] or "").strip()
        if chosen:
            answered += 1
        correct = chosen != "" and chosen == (r["correct_option"] or "")
        marks = mm if correct else 0.0
        score += marks
        await session.execute(text("""
            UPDATE test_answers SET is_correct = :c, marks = :m
             WHERE attempt_id = :t AND question_id = :q
        """), {"c": bool(correct), "m": marks, "t": str(attempt_id),
               "q": str(r["id"])})

    percent = round(score / max_score * 100, 2) if max_score else None
    passed = (percent is not None and percent >= pass_mark)
    await session.execute(text("""
        UPDATE test_attempts
           SET submitted_at = coalesce(submitted_at, now()),
               score = :s, max_score = :ms, percent = :p, passed = :pass
         WHERE id = :i
    """), {"s": score, "ms": max_score, "p": percent, "pass": passed,
           "i": str(attempt_id)})
    return {"score": score, "max_score": max_score, "percent": percent,
            "passed": passed, "answered": answered}


async def attempt_result(session: AsyncSession, *, attempt_id) -> dict:
    """The marked paper, for the panel. Behind the manager guard."""
    attempt = (await session.execute(text("""
        SELECT t.id, t.bank_id, t.application_id, t.staff_id, t.served_ids,
               t.started_at, t.submitted_at, t.expires_at, t.score,
               t.max_score, t.percent, t.passed,
               b.title, b.pass_mark, b.stage,
               a.ref AS application_ref, a.full_name
        FROM test_attempts t
        JOIN question_banks b ON b.id = t.bank_id
        LEFT JOIN job_applications a ON a.id = t.application_id
        WHERE t.id = :i
    """), {"i": str(attempt_id)})).mappings().first()
    if not attempt:
        raise LookupError("No such attempt.")

    rows = (await session.execute(text(f"""
        SELECT {', '.join('q.' + c.strip() for c in INTERVIEWER_COLUMNS.split(','))},
               a.chosen_option, a.is_correct, a.marks
        FROM interview_questions q
        LEFT JOIN test_answers a
               ON a.question_id = q.id AND a.attempt_id = :t
        WHERE q.id = ANY(string_to_array(:ids, ',')::uuid[])
    """), {"t": str(attempt_id),
           "ids": ",".join(str(x) for x in (attempt["served_ids"] or []))}
          )).mappings().all()

    order = [str(x) for x in (attempt["served_ids"] or [])]
    by_id = {}
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["max_marks"] = _num(d["max_marks"])
        d["marks"] = _num(d["marks"])
        by_id[d["id"]] = d

    out = dict(attempt)
    out["id"] = str(out["id"])
    out["bank_id"] = str(out["bank_id"])
    out["application_id"] = (str(out["application_id"])
                             if out["application_id"] else None)
    out["staff_id"] = str(out["staff_id"]) if out["staff_id"] else None
    for key in ("score", "max_score", "percent", "pass_mark"):
        out[key] = _num(out[key])
    out["questions"] = [by_id[i] for i in order if i in by_id]
    out["competencies"] = _competency_breakdown(out["questions"])
    return out


def _competency_breakdown(questions: list[dict]) -> list[dict]:
    """Marks grouped by competency. This is what the training memo is built
    from, so a memo names what the candidate actually struggled with rather
    than a generic induction list."""
    buckets: dict[str, dict] = {}
    for q in questions:
        key = q.get("competency") or "General"
        b = buckets.setdefault(key, {"competency": key, "scored": 0.0,
                                     "available": 0.0, "questions": 0})
        b["available"] += q.get("max_marks") or 0
        b["scored"] += q.get("marks") or 0
        b["questions"] += 1
    out = []
    for b in buckets.values():
        b["percent"] = (round(b["scored"] / b["available"] * 100, 1)
                        if b["available"] else None)
        out.append(b)
    return sorted(out, key=lambda b: (b["percent"] is None, b["percent"]))


# ---------------------------------------------------------------------------
# The oral interview
# ---------------------------------------------------------------------------

async def interviewer_paper(session: AsyncSession, *, application_id,
                            bank_id=None) -> dict:
    """The oral questions WITH model answers and marking guide.

    Interviewer-only by the route that calls it. This is the function the
    module docstring is about: it names INTERVIEWER_COLUMNS, and nothing
    reachable by a candidate calls it.
    """
    application = await _application_row(session, application_id)

    if bank_id is None:
        bank = (await session.execute(text("""
            SELECT id FROM question_banks
            WHERE opening_id = :o AND stage = 'oral' AND status = 'published'
              AND (staff_category IS NULL
                   OR CAST(:cat AS text) IS NULL
                   OR staff_category = CAST(:cat AS text))
            -- The paper written for this candidate's position first; a
            -- bank belonging to the whole advert only if there is none.
            ORDER BY (staff_category IS NOT NULL) DESC, published_at DESC
            LIMIT 1
        """), {"o": str(application["opening_id"]),
               "cat": application.get("staff_category")})).mappings().first()
        if not bank:
            raise LookupError(
                "No published oral bank for this vacancy. Generate one and "
                "publish it first.")
        bank_id = bank["id"]

    detail = await bank_detail(session, bank_id=bank_id, with_answers=True)

    existing = (await session.execute(text("""
        SELECT id, interviewer_id, interviewer_name, total, max_total,
               percent, recommendation, strengths, concerns, comments,
               submitted_at
        FROM interview_assessments WHERE application_id = :a
    """), {"a": str(application_id)})).mappings().all()

    panel = []
    for r in existing:
        d = dict(r)
        d["id"] = str(d["id"])
        d["interviewer_id"] = str(d["interviewer_id"])
        for key in ("total", "max_total", "percent"):
            d[key] = _num(d[key])
        panel.append(d)

    return {
        "application": {
            "id": str(application["id"]),
            "ref": application["ref"],
            "full_name": application["full_name"],
            "position": application["opening_title"],
            "opening_ref": application["opening_ref"],
            "screen_score": _num(application["screen_score"]),
        },
        "bank": {k: v for k, v in detail.items() if k != "questions"},
        "questions": detail["questions"],
        "panel": panel,
        "confidential": (
            "This page contains model answers and the marking guide. Do not "
            "show it to the candidate or leave it on screen in the "
            "interview room."),
    }


async def open_assessment(session: AsyncSession, *, application_id, user,
                          bank_id=None,
                          where: Optional[dict] = None) -> dict:
    """One assessment row per interviewer per candidate, created on first
    use. A panellist who changes their mind edits their own row; they do not
    add a second vote."""
    if not getattr(user, "id", None):
        raise PermissionError("An assessment must belong to a named person.")
    await _application_row(session, application_id)

    if bank_id is None:
        bank = (await session.execute(text("""
            SELECT b.id FROM question_banks b
            JOIN job_applications a ON a.opening_id = b.opening_id
            WHERE a.id = :a AND b.stage = 'oral' AND b.status = 'published'
              AND (b.staff_category IS NULL
                   OR a.staff_category IS NULL
                   OR b.staff_category = a.staff_category)
            ORDER BY (b.staff_category IS NOT NULL) DESC,
                     b.published_at DESC
            LIMIT 1
        """), {"a": str(application_id)})).mappings().first()
        bank_id = bank["id"] if bank else None

    row = (await session.execute(text("""
        INSERT INTO interview_assessments
            (application_id, bank_id, interviewer_id, interviewer_name)
        VALUES (:a, :b, :u, :uname)
        ON CONFLICT (application_id, interviewer_id)
        DO UPDATE SET bank_id = coalesce(interview_assessments.bank_id,
                                         EXCLUDED.bank_id)
        RETURNING id, bank_id, submitted_at
    """), {"a": str(application_id),
           "b": str(bank_id) if bank_id else None,
           "u": str(user.id),
           "uname": (getattr(user, "full_name", None)
                     or getattr(user, "username", None))})).mappings().first()
    await session.commit()
    return {"assessment_id": str(row["id"]),
            "bank_id": str(row["bank_id"]) if row["bank_id"] else None,
            "submitted": row["submitted_at"] is not None}


async def score_question(session: AsyncSession, *, assessment_id, question_id,
                         marks: float, user, remark: Optional[str] = None,
                         where: Optional[dict] = None) -> dict:
    """Award marks for one oral answer, against the guide."""
    assessment = (await session.execute(text("""
        SELECT id, application_id, interviewer_id, submitted_at
        FROM interview_assessments WHERE id = :i
    """), {"i": str(assessment_id)})).mappings().first()
    if not assessment:
        raise LookupError("No such assessment.")
    if str(assessment["interviewer_id"]) != str(getattr(user, "id", "")):
        raise PermissionError(
            "You can only score on your own assessment. Each panellist "
            "scores separately.")
    if assessment["submitted_at"]:
        raise PermissionError(
            "You have submitted this assessment. Ask an administrator to "
            "reopen it if it is wrong.")

    q = (await session.execute(text(
        "SELECT id, max_marks FROM interview_questions WHERE id = :i"),
        {"i": str(question_id)})).mappings().first()
    if not q:
        raise LookupError("No such question.")
    mm = _num(q["max_marks"]) or 1.0
    try:
        value = float(marks)
    except (TypeError, ValueError):
        raise ValueError("Marks must be a number.")
    if value < 0 or value > mm:
        raise ValueError(f"Marks for this question must be between 0 and "
                         f"{mm:g}.")

    await session.execute(text("""
        INSERT INTO oral_scores
            (assessment_id, question_id, marks, max_marks, remark)
        VALUES (:a, :q, :m, :mm, :r)
        ON CONFLICT (assessment_id, question_id)
        DO UPDATE SET marks = :m, max_marks = :mm, remark = :r,
                      scored_at = now()
    """), {"a": str(assessment_id), "q": str(question_id), "m": value,
           "mm": mm, "r": remark})
    await _recalculate_assessment(session, assessment_id=assessment_id)
    await session.commit()
    return {"ok": True, "marks": value, "max_marks": mm}


async def _recalculate_assessment(session: AsyncSession, *,
                                  assessment_id) -> dict:
    row = (await session.execute(text("""
        SELECT coalesce(sum(marks), 0) AS total,
               coalesce(sum(max_marks), 0) AS max_total,
               count(*) AS n
        FROM oral_scores WHERE assessment_id = :i
    """), {"i": str(assessment_id)})).mappings().first()
    total = _num(row["total"]) or 0.0
    max_total = _num(row["max_total"]) or 0.0
    percent = round(total / max_total * 100, 2) if max_total else None
    await session.execute(text("""
        UPDATE interview_assessments
           SET total = :t, max_total = :mt, percent = :p WHERE id = :i
    """), {"t": total, "mt": max_total, "p": percent, "i": str(assessment_id)})
    return {"total": total, "max_total": max_total, "percent": percent,
            "scored": row["n"]}


async def submit_assessment(session: AsyncSession, *, assessment_id, data: dict,
                            user, where: Optional[dict] = None) -> dict:
    """Finish an assessment. A recommendation is required, and so is a
    reason when the recommendation is at either extreme."""
    assessment = (await session.execute(text("""
        SELECT a.id, a.application_id, a.interviewer_id, a.submitted_at,
               a.bank_id
        FROM interview_assessments a WHERE a.id = :i
    """), {"i": str(assessment_id)})).mappings().first()
    if not assessment:
        raise LookupError("No such assessment.")
    if str(assessment["interviewer_id"]) != str(getattr(user, "id", "")):
        raise PermissionError("That assessment belongs to another panellist.")

    rec = (data.get("recommendation") or "").strip()
    if rec not in RECOMMENDATIONS:
        raise ValueError("Give a recommendation: "
                         + ", ".join(RECOMMENDATIONS) + ".")
    notes = " ".join(filter(None, [data.get("strengths"),
                                   data.get("concerns"),
                                   data.get("comments")])).strip()
    if rec in ("strong_yes", "strong_no") and len(notes) < 10:
        raise ValueError(
            "A strong recommendation needs a written reason. Somebody will "
            "be asked to justify this decision and it should not rest on one "
            "word.")

    scored = await _recalculate_assessment(session,
                                           assessment_id=assessment_id)
    if assessment["bank_id"]:
        asked = (await session.execute(text(
            "SELECT count(*) FROM interview_questions WHERE bank_id = :b"),
            {"b": str(assessment["bank_id"])})).scalar() or 0
        if asked and scored["scored"] == 0:
            raise ValueError(
                "No question has been scored. Score the paper before "
                "submitting a recommendation.")

    await session.execute(text("""
        UPDATE interview_assessments
           SET recommendation = :r, strengths = :s, concerns = :c,
               comments = :m, submitted_at = now()
         WHERE id = :i
    """), {"r": rec, "s": data.get("strengths"), "c": data.get("concerns"),
           "m": data.get("comments"), "i": str(assessment_id)})
    await session.execute(text("""
        UPDATE job_applications SET status = 'interviewed', updated_at = now()
         WHERE id = :a AND status IN ('invited', 'tested', 'shortlisted',
                                      'screened', 'received')
    """), {"a": str(assessment["application_id"])})
    await log_event(session, event_type="assessment_submitted", actor=user,
                    application_id=assessment["application_id"], where=where,
                    detail={"recommendation": rec,
                            "percent": scored["percent"]})
    await session.commit()
    return {"ok": True, "recommendation": rec, **scored}


async def reopen_assessment(session: AsyncSession, *, assessment_id, user,
                            reason: str,
                            where: Optional[dict] = None) -> dict:
    """An administrator reopens a submitted assessment. Always logged with
    a reason -- a score that can be changed silently after the fact is not
    evidence of anything."""
    if not (reason or "").strip():
        raise ValueError("Give the reason for reopening the assessment.")
    row = (await session.execute(text("""
        UPDATE interview_assessments SET submitted_at = NULL WHERE id = :i
        RETURNING id, application_id, interviewer_name
    """), {"i": str(assessment_id)})).mappings().first()
    if not row:
        raise LookupError("No such assessment.")
    await log_event(session, event_type="assessment_reopened", actor=user,
                    application_id=row["application_id"], where=where,
                    detail={"reason": reason,
                            "interviewer": row["interviewer_name"]})
    await session.commit()
    return {"ok": True}


async def panel_summary(session: AsyncSession, *, application_id) -> dict:
    """Every panellist's score and recommendation side by side.

    No average of the recommendations: 'yes, yes, strong_no' is not 'maybe',
    and showing it as one would bury the objection.
    """
    rows = (await session.execute(text("""
        SELECT id, interviewer_id, interviewer_name, total, max_total,
               percent, recommendation, strengths, concerns, comments,
               submitted_at
        FROM interview_assessments WHERE application_id = :a
        ORDER BY submitted_at NULLS LAST, created_at
    """), {"a": str(application_id)})).mappings().all()

    panel = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["interviewer_id"] = str(d["interviewer_id"])
        for key in ("total", "max_total", "percent"):
            d[key] = _num(d[key])
        panel.append(d)

    submitted = [p for p in panel if p["submitted_at"]]
    percents = [p["percent"] for p in submitted if p["percent"] is not None]
    recs = [p["recommendation"] for p in submitted if p["recommendation"]]
    dissent = len(set(recs)) > 1 and (
        ("strong_no" in recs or "no" in recs)
        and ("strong_yes" in recs or "yes" in recs))

    return {
        "panel": panel,
        "submitted": len(submitted),
        "outstanding": len(panel) - len(submitted),
        "mean_percent": (round(sum(percents) / len(percents), 2)
                         if percents else None),
        "recommendations": recs,
        "split": dissent,
        "note": (
            "The panel disagrees. Read the written concerns before deciding; "
            "the average hides this." if dissent else None),
    }


# ---------------------------------------------------------------------------
# Composite, ranking and the decision
# ---------------------------------------------------------------------------

async def stage_scores(session: AsyncSession, *, application_id) -> dict:
    """The three stage percentages for one candidate, or None where a stage
    did not happen. None is not zero -- see the module docstring."""
    row = (await session.execute(text("""
        SELECT a.screen_score,
               (SELECT max(t.percent) FROM test_attempts t
                 WHERE t.application_id = a.id
                   AND t.submitted_at IS NOT NULL) AS written,
               (SELECT avg(s.percent) FROM interview_assessments s
                 WHERE s.application_id = a.id
                   AND s.submitted_at IS NOT NULL) AS oral
        FROM job_applications a WHERE a.id = :i
    """), {"i": str(application_id)})).mappings().first()
    if not row:
        raise LookupError("No such application.")
    return {
        "screen": _num(row["screen_score"]),
        "written": _num(row["written"]),
        "oral": round(_num(row["oral"]), 2) if row["oral"] is not None
                else None,
    }


def composite(*, scores: dict, weights: dict) -> dict:
    """Combine the stages that happened, renormalising their weights.

    Returns the number AND the basis it rests on. A caller that shows the
    number without the basis is misreporting it.
    """
    parts = []
    total_weight = 0.0
    for stage in ("screen", "written", "oral"):
        value = scores.get(stage)
        weight = float(weights.get(stage) or 0)
        if value is None or weight <= 0:
            continue
        parts.append({"stage": stage, "percent": round(float(value), 2),
                      "weight": weight})
        total_weight += weight

    if not parts:
        return {"composite": None, "basis": [], "weights_used": {},
                "complete": False,
                "note": "Nothing has been scored for this candidate yet."}

    value = sum(p["percent"] * p["weight"] for p in parts) / total_weight
    used = {p["stage"]: round(p["weight"] / total_weight * 100, 2)
            for p in parts}
    complete = len(parts) == 3
    return {
        "composite": round(value, 2),
        "basis": [p["stage"] for p in parts],
        "parts": parts,
        "weights_used": used,
        "complete": complete,
        "note": None if complete else (
            "Computed from "
            + ", ".join(p["stage"] for p in parts)
            + " only; the remaining stage has not been scored. The weights "
              "were rescaled rather than scoring the missing stage zero, so "
              "this number is not directly comparable with a candidate "
              "measured on all three."),
    }


async def candidate_scorecard(session: AsyncSession, *,
                              application_id) -> dict:
    application = await _application_row(session, application_id)
    scores = await stage_scores(session, application_id=application_id)
    weights = {"screen": _num(application["screen_weight"]),
               "written": _num(application["written_weight"]),
               "oral": _num(application["oral_weight"])}
    comp = composite(scores=scores, weights=weights)
    panel = await panel_summary(session, application_id=application_id)
    return {
        "application": {
            "id": str(application["id"]),
            "ref": application["ref"],
            "full_name": application["full_name"],
            "status": application["status"],
            "position": application["opening_title"],
        },
        "scores": scores,
        "weights": weights,
        "pass_mark": _num(application["pass_mark"]),
        **comp,
        "panel": panel,
    }


async def rank(session: AsyncSession, *, opening_id) -> dict:
    """Order the candidates for one vacancy, and say whether the ordering is
    a fair comparison."""
    opening = (await session.execute(text("""
        SELECT id, ref, title, positions, pass_mark,
               screen_weight, written_weight, oral_weight
        FROM job_openings WHERE id = :i
    """), {"i": str(opening_id)})).mappings().first()
    if not opening:
        raise LookupError("No such opening.")

    weights = {"screen": _num(opening["screen_weight"]),
               "written": _num(opening["written_weight"]),
               "oral": _num(opening["oral_weight"])}
    pass_mark = _num(opening["pass_mark"]) or 50

    rows = (await session.execute(text("""
        SELECT a.id, a.ref, a.full_name, a.status, a.screen_score,
               (SELECT max(t.percent) FROM test_attempts t
                 WHERE t.application_id = a.id
                   AND t.submitted_at IS NOT NULL) AS written,
               (SELECT avg(s.percent) FROM interview_assessments s
                 WHERE s.application_id = a.id
                   AND s.submitted_at IS NOT NULL) AS oral
        FROM job_applications a
        WHERE a.opening_id = :o
          AND a.status NOT IN ('withdrawn', 'rejected')
    """), {"o": str(opening_id)})).mappings().all()

    scored = []
    for r in rows:
        scores = {"screen": _num(r["screen_score"]),
                  "written": _num(r["written"]),
                  "oral": round(_num(r["oral"]), 2)
                          if r["oral"] is not None else None}
        comp = composite(scores=scores, weights=weights)
        scored.append({
            "application_id": str(r["id"]),
            "ref": r["ref"],
            "full_name": r["full_name"],
            "status": r["status"],
            "scores": scores,
            "composite": comp["composite"],
            "basis": comp["basis"],
            "complete": comp["complete"],
            "above_pass": (comp["composite"] is not None
                           and comp["composite"] >= pass_mark),
        })

    scored.sort(key=lambda c: (c["composite"] is None,
                              -(c["composite"] or 0)))
    for i, c in enumerate(scored, start=1):
        c["rank"] = i if c["composite"] is not None else None

    bases = {tuple(c["basis"]) for c in scored if c["composite"] is not None}
    comparable = len(bases) <= 1

    return {
        "opening": {"id": str(opening["id"]), "ref": opening["ref"],
                    "title": opening["title"],
                    "positions": opening["positions"]},
        "pass_mark": pass_mark,
        "weights": weights,
        "candidates": scored,
        "comparable": comparable,
        "note": None if comparable else (
            "These candidates were not all measured on the same stages, so "
            "the order is indicative rather than a like-for-like ranking. "
            "The stages counted for each are shown beside their score."),
    }


async def persist_ranks(session: AsyncSession, *, opening_id, user,
                        where: Optional[dict] = None) -> dict:
    """Write the composite and rank onto hiring_outcomes, so a decision
    taken today records the standings it was taken on rather than the
    standings as they look later."""
    table = await rank(session, opening_id=opening_id)
    for c in table["candidates"]:
        if c["composite"] is None:
            continue
        scores = c["scores"]
        await session.execute(text("""
            INSERT INTO hiring_outcomes
                (application_id, screen_percent, written_percent,
                 oral_percent, composite, rank_in_opening, decision)
            VALUES (:a, :s, :w, :o, :c, :r, 'hold')
            ON CONFLICT (application_id) DO UPDATE SET
                screen_percent = :s, written_percent = :w,
                oral_percent = :o, composite = :c, rank_in_opening = :r,
                updated_at = now()
        """), {"a": c["application_id"], "s": scores["screen"],
               "w": scores["written"], "o": scores["oral"],
               "c": c["composite"], "r": c["rank"]})
    await log_event(session, event_type="ranking_saved", actor=user,
                    opening_id=opening_id, where=where,
                    detail={"ranked": len([c for c in table["candidates"]
                                           if c["composite"] is not None]),
                            "comparable": table["comparable"]})
    await session.commit()
    return table


async def decide(session: AsyncSession, *, application_id, data: dict, user,
                 where: Optional[dict] = None) -> dict:
    """Record the decision a person took. Does not publish it.

    Writing the decision and telling the candidate are two steps on purpose:
    an outcome is normally reviewed by somebody before it leaves the
    building, and a letter that was sent cannot be unsent.
    """
    application = await _application_row(session, application_id)
    decision = (data.get("decision") or "").strip()
    if decision not in DECISIONS:
        raise ValueError("Decision must be one of: " + ", ".join(DECISIONS)
                         + ".")
    note = (data.get("decision_note") or "").strip()
    if decision in ("reject", "waitlist") and not note:
        raise ValueError(
            "Say why. A rejection or a waitlisting with no recorded reason "
            "cannot be explained to the candidate, and somebody will be "
            "asked to explain it.")

    scorecard = await candidate_scorecard(session,
                                          application_id=application_id)
    scores = scorecard["scores"]

    offer_fields: dict[str, Any] = {
        "pos": None, "sal": None, "cur": "NGN", "resume": None,
        "prob": None, "expires": None,
    }
    if decision == "offer":
        position = (data.get("offer_position")
                    or application["opening_title"])
        salary = data.get("offer_salary")
        resumption = data.get("resumption_date")
        if salary in (None, "", 0):
            raise ValueError(
                "An offer needs the salary that is being offered. A letter "
                "that does not state the pay is not an offer.")
        if not resumption:
            raise ValueError("An offer needs a resumption date.")
        offer_fields.update({
            "pos": position,
            "sal": salary,
            "cur": data.get("offer_currency") or "NGN",
            "resume": resumption,
            "prob": data.get("probation_months") or 3,
            "expires": data.get("offer_expires_on") or None,
        })

    row = (await session.execute(text("""
        INSERT INTO hiring_outcomes
            (application_id, screen_percent, written_percent, oral_percent,
             composite, decision, decision_note, offer_position,
             offer_salary, offer_currency, resumption_date,
             probation_months, offer_expires_on)
        VALUES (:a, :s, :w, :o, :c, :d, :note, :pos, :sal, :cur, :resume,
                :prob, :expires)
        ON CONFLICT (application_id) DO UPDATE SET
            screen_percent = :s, written_percent = :w, oral_percent = :o,
            composite = :c, decision = :d, decision_note = :note,
            offer_position = :pos, offer_salary = :sal,
            offer_currency = :cur, resumption_date = :resume,
            probation_months = :prob, offer_expires_on = :expires,
            updated_at = now()
        RETURNING id, decision, published_at
    """), {
        "a": str(application_id), "s": scores["screen"],
        "w": scores["written"], "o": scores["oral"],
        "c": scorecard.get("composite"), "d": decision, "note": note or None,
        **offer_fields,
    })).mappings().first()

    await log_event(session, event_type=f"decision_{decision}", actor=user,
                    application_id=application_id,
                    opening_id=application["opening_id"], where=where,
                    detail={"composite": scorecard.get("composite"),
                            "basis": scorecard.get("basis"),
                            "note": note or None})
    await session.commit()
    return {
        "ok": True,
        "outcome_id": str(row["id"]),
        "decision": row["decision"],
        "published": row["published_at"] is not None,
        "composite": scorecard.get("composite"),
        "basis": scorecard.get("basis"),
        "next": ("Generate the letter, read it, then publish it to the "
                 "candidate's link."),
    }


# ---------------------------------------------------------------------------
# The letter
# ---------------------------------------------------------------------------

async def _next_letter_ref(session: AsyncSession) -> str:
    """BSM-HR-2026-0007.

    recruitment._next_ref counts a column called `ref`; hiring_outcomes
    calls its own `letter_ref`, so this counts the right column rather than
    failing on one that does not exist.
    """
    year = datetime.now(timezone.utc).year
    n = (await session.execute(text(
        "SELECT count(*) FROM hiring_outcomes WHERE letter_ref LIKE :l"),
        {"l": f"BSM-HR-{year}-%"})).scalar() or 0
    return f"BSM-HR-{year}-{n + 1:04d}"


def _money(value, currency: str = "NGN") -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return str(value)
    symbol = "₦" if (currency or "NGN").upper() == "NGN" else currency + " "
    return f"{symbol}{amount:,.2f}"


def build_letter(*, application: dict, outcome: dict, scorecard: dict,
                 settings: Optional[dict] = None) -> str:
    """The letter the candidate receives: how they performed, then the
    decision.

    One letter, not two, because the owner asked for a letter that informs
    the candidate about their performance AND the offer. An unsuccessful
    candidate gets the same structure -- their performance, then the
    decision -- because a rejection with no information is the thing people
    complain about most.

    Written in plain English and deliberately free of any term that commits
    the company beyond what the decision recorded: no benefits, no notice
    period, no clause about termination. Those belong in the contract the
    company's adviser has approved, and this letter says so.
    """
    settings = settings or {}
    today = date.today().strftime("%d %B %Y")
    name = application.get("full_name") or "Candidate"
    position = (outcome.get("offer_position")
                or application.get("opening_title"))
    decision = outcome.get("decision")

    lines = [
        settings.get("company_name") or "BONNESANTE MEDICALS",
        settings.get("company_address") or "Enugu, Nigeria",
        "",
        f"Our reference: {outcome.get('letter_ref') or '-'}",
        f"Date: {today}",
        "",
        name,
        f"Application reference: {application.get('ref')}",
        "",
        f"Dear {name.split()[0] if name else 'Candidate'},",
        "",
    ]

    if decision == "offer":
        lines.append(f"OFFER OF EMPLOYMENT -- {str(position).upper()}")
    elif decision == "waitlist":
        lines.append(f"OUTCOME OF YOUR APPLICATION -- "
                     f"{str(position).upper()}")
    else:
        lines.append(f"OUTCOME OF YOUR APPLICATION -- "
                     f"{str(position).upper()}")
    lines.append("")

    lines.append(
        f"Thank you for attending our selection process for the position of "
        f"{position}. This letter sets out how you performed and our "
        f"decision.")
    lines += ["", "YOUR PERFORMANCE", ""]

    labels = {"screen": "Application and screening",
              "written": "Written test",
              "oral": "Interview"}
    parts = scorecard.get("parts") or []
    if parts:
        for p in parts:
            lines.append(f"  {labels.get(p['stage'], p['stage']):<28} "
                         f"{p['percent']:.1f}%")
        if scorecard.get("composite") is not None:
            lines.append("")
            lines.append(f"  {'Overall':<28} "
                         f"{scorecard['composite']:.1f}%")
        if not scorecard.get("complete"):
            lines += ["", "  (Stages you did not sit are not included and "
                          "have not been counted against you.)"]
    else:
        lines.append("  No stage of the process was scored.")

    panel = scorecard.get("panel") or {}
    strengths = [p.get("strengths") for p in (panel.get("panel") or [])
                 if p.get("submitted_at") and (p.get("strengths") or "").strip()]
    if strengths:
        lines += ["", "What the panel noted in your favour:", ""]
        for s in strengths[:3]:
            lines.append(f"  - {s.strip()}")

    lines += ["", "OUR DECISION", ""]

    if decision == "offer":
        lines += [
            f"We are pleased to offer you employment with "
            f"{settings.get('company_name') or 'Bonnesante Medicals'} as "
            f"{position}, on the following terms:",
            "",
            f"  Position          {position}",
            f"  Remuneration      "
            f"{_money(outcome.get('offer_salary'), outcome.get('offer_currency') or 'NGN')} "
            f"per month (gross)",
            f"  Resumption date   {outcome.get('resumption_date')}",
        ]
        if outcome.get("probation_months"):
            lines.append(f"  Probation         "
                         f"{outcome['probation_months']} months")
        if application.get("location"):
            lines.append(f"  Location          {application['location']}")
        if application.get("department"):
            lines.append(f"  Department        {application['department']}")
        lines += [
            "",
            "This offer is subject to:",
            "",
            "  1. Verification of the qualifications and work history stated "
            "in your application. Please bring the originals on your first "
            "day.",
            "  2. Two satisfactory references.",
            "  3. Completion of the company's pre-employment requirements.",
            "  4. Your signed acceptance of the company's staff handbook and "
            "conditions of service, and a passing score on the handbook "
            "assessment, BEFORE you resume.",
            "",
            "Your full terms and conditions of employment will be set out in "
            "the contract of employment you will sign on or before your "
            "resumption date. Where this letter and that contract differ, "
            "the contract governs.",
        ]
        if outcome.get("offer_expires_on"):
            lines += ["",
                      f"Please confirm your acceptance by "
                      f"{outcome['offer_expires_on']}. If we do not hear "
                      f"from you by that date we will assume you have "
                      f"declined and will offer the position to another "
                      f"candidate."]
        else:
            lines += ["", "Please confirm your acceptance as soon as "
                          "possible."]
        lines += [
            "",
            "You can accept or decline using the candidate link you were "
            "given when you applied. Your onboarding pack -- the staff "
            "handbook, the handbook assessment and your pre-resumption "
            "training memorandum -- will appear on the same link once you "
            "accept.",
        ]
    elif decision == "waitlist":
        lines += [
            "On this occasion we are not able to make you an offer, but your "
            "performance was strong enough that we would like to keep your "
            "application on our reserve list for this role.",
            "",
            f"Reason recorded: {outcome.get('decision_note') or '-'}",
            "",
            "If a position becomes available within the next six months we "
            "will contact you before advertising again. You do not need to "
            "do anything, and you are of course free to apply for any other "
            "vacancy we advertise.",
        ]
    else:
        lines += [
            "On this occasion we are not able to offer you the position.",
            "",
            f"Reason recorded: {outcome.get('decision_note') or '-'}",
            "",
            "This decision is about this role at this time. We keep "
            "applications on file and you are welcome to apply for future "
            "vacancies. If you would like more detail on your performance "
            "than the figures above, you may write to us and ask.",
        ]

    lines += [
        "",
        "We thank you for the time and expense you put into applying to us.",
        "",
        "Yours sincerely,",
        "",
        "",
        settings.get("signatory_name") or "",
        settings.get("signatory_title") or "Human Resources",
        settings.get("company_name") or "Bonnesante Medicals",
        "",
        "---",
        "Bonnesante Medicals does not charge any fee at any stage of "
        "recruitment. If anybody asks you for money in connection with this "
        "letter, it is not from us -- please report it.",
    ]
    return "\n".join(lines)


async def generate_letter(session: AsyncSession, *, application_id, user,
                          settings: Optional[dict] = None,
                          where: Optional[dict] = None) -> dict:
    """Write the letter and store it. Does not send it.

    The body is stored rather than regenerated on demand, because a letter
    regenerated after the template changed is not the letter the candidate
    received.
    """
    application = await _application_row(session, application_id)
    outcome = (await session.execute(text("""
        SELECT id, decision, decision_note, offer_position, offer_salary,
               offer_currency, resumption_date, probation_months,
               offer_expires_on, letter_ref, published_at
        FROM hiring_outcomes WHERE application_id = :a
    """), {"a": str(application_id)})).mappings().first()
    if not outcome:
        raise LookupError(
            "Record the decision before generating the letter.")
    if outcome["published_at"]:
        raise PermissionError(
            "This letter has already been published to the candidate. "
            "Regenerating it would replace the words they were sent. Record "
            "a new decision if the outcome has changed.")

    ref = outcome["letter_ref"] or await _next_letter_ref(session)
    scorecard = await candidate_scorecard(session,
                                          application_id=application_id)
    body = build_letter(application=application,
                        outcome={**dict(outcome), "letter_ref": ref},
                        scorecard=scorecard, settings=settings)

    await session.execute(text("""
        UPDATE hiring_outcomes
           SET letter_ref = :ref, letter_body = :body,
               letter_generated_at = now(), updated_at = now()
         WHERE id = :i
    """), {"ref": ref, "body": body, "i": str(outcome["id"])})
    await log_event(session, event_type="letter_generated", actor=user,
                    application_id=application_id, where=where,
                    detail={"ref": ref, "decision": outcome["decision"]})
    await session.commit()
    return {
        "ok": True, "letter_ref": ref, "decision": outcome["decision"],
        "letter": body,
        "note": ("Draft. Read it before publishing -- once published the "
                 "candidate can see it and it cannot be rewritten."),
    }


async def publish_outcome(session: AsyncSession, *, application_id, user,
                          where: Optional[dict] = None) -> dict:
    """Make the letter visible on the candidate's own link."""
    outcome = (await session.execute(text("""
        SELECT id, decision, decision_note, letter_body, published_at
        FROM hiring_outcomes WHERE application_id = :a
    """), {"a": str(application_id)})).mappings().first()
    if not outcome:
        raise LookupError("There is no recorded outcome for this candidate.")
    if not (outcome["letter_body"] or "").strip():
        raise ValueError(
            "Generate and read the letter before publishing it.")
    if outcome["published_at"]:
        return {"ok": True, "already_published": True,
                "published_at": outcome["published_at"]}

    await session.execute(text("""
        UPDATE hiring_outcomes
           SET published_at = now(), published_by = :u,
               published_by_name = :uname, updated_at = now()
         WHERE id = :i
    """), {"u": str(getattr(user, "id", None)) if user else None,
           "uname": (getattr(user, "full_name", None)
                     or getattr(user, "username", None)) if user else None,
           "i": str(outcome["id"])})

    status = {"offer": "offered", "reject": "rejected",
              "waitlist": "interviewed", "hold": "interviewed"}[
        outcome["decision"]]
    # The reason travels with the status. recruitment.set_status refuses a
    # rejection without one, and the application list reads
    # rejected_reason -- leaving it NULL here would show a rejection that
    # nobody can explain.
    await session.execute(text("""
        UPDATE job_applications
           SET status = :s, updated_at = now(),
               rejected_reason = CASE WHEN :s = 'rejected'
                   THEN coalesce(:reason, rejected_reason)
                   ELSE rejected_reason END
         WHERE id = :a
    """), {"s": status, "reason": outcome["decision_note"],
           "a": str(application_id)})

    await log_event(session, event_type="outcome_published", actor=user,
                    application_id=application_id, where=where,
                    detail={"decision": outcome["decision"]})
    await session.commit()
    return {"ok": True, "published": True, "decision": outcome["decision"],
            "candidate_status": status,
            "note": ("Visible on the candidate's link now. Send them the "
                     "link, or the letter, through whatever channel you "
                     "normally use -- this app does not send it.")}


async def record_candidate_response(session: AsyncSession, *, token: str,
                                    response: str,
                                    note: Optional[str] = None,
                                    where: Optional[dict] = None) -> dict:
    """The candidate accepts or declines, on their own link."""
    app = await resolve_candidate_token(session, token)
    if response not in ("accepted", "declined"):
        raise ValueError("Respond either accepted or declined.")

    outcome = (await session.execute(text("""
        SELECT id, decision, offer_expires_on, candidate_response
        FROM hiring_outcomes
        WHERE application_id = :a AND published_at IS NOT NULL
    """), {"a": str(app["id"])})).mappings().first()
    if not outcome:
        raise LookupError("There is nothing to respond to yet.")
    if outcome["decision"] != "offer":
        raise PermissionError("There is no offer on your application.")
    if outcome["candidate_response"]:
        raise PermissionError(
            f"You have already {outcome['candidate_response']} this offer. "
            "Contact us if that was a mistake.")
    if (outcome["offer_expires_on"]
            and outcome["offer_expires_on"] < date.today()):
        raise PermissionError(
            f"This offer was open until {outcome['offer_expires_on']}. "
            "Please contact us.")

    await session.execute(text("""
        UPDATE hiring_outcomes
           SET candidate_response = :r, response_note = :n,
               responded_at = now(), updated_at = now()
         WHERE id = :i
    """), {"r": response, "n": note, "i": str(outcome["id"])})
    await session.execute(text("""
        UPDATE job_applications SET status = :s, updated_at = now()
         WHERE id = :a
    """), {"s": response, "a": str(app["id"])})
    await log_event(session, event_type=f"offer_{response}",
                    application_id=app["id"],
                    actor_label=app["full_name"], where=where,
                    detail={"note": note})
    await session.commit()
    return {
        "ok": True, "response": response,
        "message": (
            "Thank you. Your onboarding pack will appear on this link once "
            "we have prepared it. Nothing further is required from you "
            "today." if response == "accepted" else
            "Thank you for letting us know."),
    }


# ---------------------------------------------------------------------------
# The training memorandum
# ---------------------------------------------------------------------------

# What everybody does before resuming, whatever they scored. Short on
# purpose: a memo nobody can finish before their start date is a memo that
# gets signed without being done.
INDUCTION_ITEMS = [
    {"topic": "Staff handbook and conditions of service",
     "why": "Required before resumption; assessed and signed electronically.",
     "mode": "self_study", "days": 1, "owner": "Human Resources"},
    {"topic": "Site induction: layout, fire points, muster point, first aid",
     "why": "Nobody should learn the way out of a building during an "
            "emergency.",
     "mode": "on_site", "days": 0.5, "owner": "Safety Officer"},
    {"topic": "Product range: Hera Gel, Wound Clex, WoundCare Honey Gauze",
     "why": "Every member of staff is asked about the products, whatever "
            "their role.",
     "mode": "briefing", "days": 0.5, "owner": "Line Manager"},
]

# Added for the role, on top of the induction.
CATEGORY_TRAINING = {
    "production_operator": [
        {"topic": "Good manufacturing practice basics and gowning",
         "why": "Required before any unsupervised time on the floor.",
         "mode": "on_site", "days": 1, "owner": "Production Supervisor"},
        {"topic": "Batch record entries, corrections and signatures",
         "why": "A record filled in wrongly cannot be corrected later.",
         "mode": "on_the_job", "days": 1, "owner": "Production Supervisor"},
    ],
    "production_supervisor": [
        {"topic": "Deviations, change control and corrective actions",
         "why": "The supervisor is usually the first person to see a "
                "deviation.",
         "mode": "workshop", "days": 1, "owner": "Quality Manager"},
        {"topic": "Line clearance, yield reconciliation and in-process "
                  "checks",
         "why": "These are the supervisor's own signatures, not the "
                "operator's.",
         "mode": "on_the_job", "days": 2, "owner": "Production Manager"},
    ],
    "quality_control": [
        {"topic": "Sampling plans, retained samples and chain of custody",
         "why": "A sample that does not represent the batch tells us "
                "nothing.",
         "mode": "on_the_job", "days": 2, "owner": "Quality Manager"},
        {"topic": "Out-of-specification investigation procedure",
         "why": "The procedure exists precisely to stop testing into "
                "compliance.",
         "mode": "workshop", "days": 1, "owner": "Quality Manager"},
    ],
    "store_keeper": [
        {"topic": "Goods receipt, quarantine and release",
         "why": "Unreleased stock must be impossible to pick, not merely "
                "flagged.",
         "mode": "on_the_job", "days": 1, "owner": "Store Manager"},
        {"topic": "First-expiry-first-out picking, batch capture and stock "
                  "counts in the ERP",
         "why": "Traceability for a recall depends entirely on this being "
                "done right.",
         "mode": "on_the_job", "days": 2, "owner": "Store Manager"},
    ],
    "logistics_driver": [
        {"topic": "Vehicle checks, journey records and incident reporting",
         "why": "The company's exposure on the road is managed by these "
                "records.",
         "mode": "briefing", "days": 0.5, "owner": "Logistics Manager"},
        {"topic": "Delivery documentation, delivery codes and returns",
         "why": "Goods released without the proper document cannot be "
                "accounted for.",
         "mode": "on_the_job", "days": 1, "owner": "Logistics Manager"},
    ],
    "sales_representative": [
        {"topic": "What we may and may not claim about our products",
         "why": "An unsupported clinical claim is both a regulatory and a "
                "reputational risk.",
         "mode": "workshop", "days": 1, "owner": "Marketing Officer"},
        {"topic": "Order to cash: quotations, credit limits, receipts and "
                  "remittance",
         "why": "Most receivable problems begin as an informal arrangement "
                "in the field.",
         "mode": "on_the_job", "days": 1, "owner": "Accountant"},
    ],
    "marketing_officer": [
        {"topic": "Claim substantiation and advertising approval for "
                  "regulated products",
         "why": "Approval is obtained before publication, not after a "
                "challenge.",
         "mode": "workshop", "days": 1, "owner": "Quality Manager"},
        {"topic": "Nigeria Data Protection Act 2023 in field activities",
         "why": "Outreaches collect personal data and most of it we do not "
                "need.",
         "mode": "self_study", "days": 0.5, "owner": "Human Resources"},
    ],
    "accountant": [
        {"topic": "Chart of accounts, approval limits and segregation of "
                  "duties",
         "why": "The controls only work if the person operating them knows "
                "what they are for.",
         "mode": "on_the_job", "days": 2, "owner": "Finance Manager"},
        {"topic": "VAT, PAYE and statutory remittance calendar",
         "why": "Deadlines attract penalties that are entirely avoidable.",
         "mode": "self_study", "days": 1, "owner": "Finance Manager"},
    ],
    "nurse_clinical": [
        {"topic": "Scope of practice in this role, and escalation routes",
         "why": "The line between product support and clinical advice must "
                "be clear on day one.",
         "mode": "briefing", "days": 0.5, "owner": "Clinical Lead"},
        {"topic": "Wound documentation, consent and adverse event reporting",
         "why": "An adverse event reported late is the one that causes harm "
                "twice.",
         "mode": "workshop", "days": 1, "owner": "Clinical Lead"},
    ],
    "admin_officer": [
        {"topic": "Records, filing and the document control system",
         "why": "A document nobody else can find has not been filed.",
         "mode": "on_the_job", "days": 1, "owner": "Admin Manager"},
        {"topic": "Confidentiality of staff and customer records",
         "why": "Administration sees everything; discretion is the job.",
         "mode": "briefing", "days": 0.5, "owner": "Human Resources"},
    ],
    "support_services": [
        {"topic": "Cleaning procedures, zoning and chemical safety",
         "why": "Separate materials for separate areas is the whole point.",
         "mode": "on_site", "days": 1, "owner": "Facility Officer"},
        {"topic": "Waste segregation and clinical waste handling",
         "why": "Clinical waste in a general bin is a hazard to whoever "
                "empties it.",
         "mode": "briefing", "days": 0.5, "owner": "Safety Officer"},
    ],
    "it_officer": [
        {"topic": "ERP architecture, backups and restore drill",
         "why": "A backup that has never been restored is not known to work.",
         "mode": "on_the_job", "days": 2, "owner": "ICT Lead"},
        {"topic": "Access control, offboarding and the Nigeria Data "
                  "Protection Act 2023",
         "why": "Access that outlives employment is the most common finding "
                "in any review.",
         "mode": "self_study", "days": 1, "owner": "ICT Lead"},
    ],
    "intern_nysc": [
        {"topic": "Placement objectives, logbook and supervision",
         "why": "The placement is assessed on the logbook, so it starts on "
                "day one.",
         "mode": "briefing", "days": 0.5, "owner": "Line Manager"},
    ],
}

# Below this, a competency becomes a named item on the memo.
TRAINING_TRIGGER_PERCENT = 60.0


async def generate_memo(session: AsyncSession, *, application_id, user,
                        start_on=None, extra_items: Optional[list] = None,
                        where: Optional[dict] = None) -> dict:
    """The pre-resumption training memorandum.

    Built from three things: the induction everybody does, the items the
    role requires, and the competencies THIS candidate actually scored below
    TRAINING_TRIGGER_PERCENT on. The third part is why the memo is generated
    after the interview rather than written once per role -- a memo that
    ignores how the person performed is a form, not a plan.
    """
    application = await _application_row(session, application_id)
    outcome = (await session.execute(text("""
        SELECT decision, resumption_date FROM hiring_outcomes
        WHERE application_id = :a
    """), {"a": str(application_id)})).mappings().first()
    if not outcome or outcome["decision"] != "offer":
        raise ValueError(
            "A training memorandum is prepared for somebody who has been "
            "offered a position.")

    category = application["staff_category"]
    items: list[dict] = [dict(i) for i in INDUCTION_ITEMS]
    items += [dict(i) for i in (CATEGORY_TRAINING.get(category) or [])]

    # The part that depends on this person.
    weak = await _weak_competencies(session, application_id=application_id)
    for w in weak:
        items.append({
            "topic": f"{w['competency']} -- targeted coaching",
            "why": (f"Scored {w['percent']:.0f}% on {w['competency']} "
                    f"during selection."),
            "mode": "on_the_job",
            "days": 0.5,
            "owner": "Line Manager",
            "from_assessment": True,
        })

    for extra in (extra_items or []):
        if (extra.get("topic") or "").strip():
            items.append({
                "topic": extra["topic"].strip(),
                "why": extra.get("why") or "Added by the hiring manager.",
                "mode": extra.get("mode") or "on_the_job",
                "days": extra.get("days") or 0.5,
                "owner": extra.get("owner") or "Line Manager",
            })

    total_days = round(sum(float(i.get("days") or 0) for i in items), 1)
    resumption = outcome["resumption_date"]
    begin = start_on or (
        resumption - timedelta(days=int(total_days) + 3)
        if isinstance(resumption, date) else None)

    ref = await _next_ref(session, table="training_memos",
                          prefix="BSM-TRN")
    body = _memo_body(application=application, items=items,
                      total_days=total_days, start_on=begin,
                      complete_by=resumption, ref=ref, weak=weak)

    row = (await session.execute(text("""
        INSERT INTO training_memos
            (application_id, ref, items, total_days, body, start_on,
             complete_by, prepared_by, prepared_by_name)
        VALUES (:a, :ref, CAST(:items AS JSONB), :days, :body, :start,
                :by, :u, :uname)
        RETURNING id, ref
    """), {
        "a": str(application_id), "ref": ref,
        "items": json.dumps(items), "days": total_days, "body": body,
        "start": begin, "by": resumption,
        "u": str(getattr(user, "id", None)) if user else None,
        "uname": (getattr(user, "full_name", None)
                  or getattr(user, "username", None)) if user else None,
    })).mappings().first()

    await log_event(session, event_type="training_memo_prepared", actor=user,
                    application_id=application_id, where=where,
                    detail={"ref": ref, "items": len(items),
                            "days": total_days,
                            "from_assessment": len(weak)})
    await session.commit()
    return {
        "ok": True, "id": str(row["id"]), "ref": ref, "items": items,
        "total_days": total_days, "start_on": begin,
        "complete_by": resumption, "body": body,
        "targeted": len(weak),
    }


async def _weak_competencies(session: AsyncSession, *,
                             application_id) -> list[dict]:
    """Competencies this candidate scored below the trigger on, across the
    written test and the oral scores."""
    rows = (await session.execute(text("""
        SELECT q.competency,
               sum(coalesce(a.marks, 0)) AS scored,
               sum(q.max_marks) AS available
        FROM test_answers a
        JOIN interview_questions q ON q.id = a.question_id
        JOIN test_attempts t ON t.id = a.attempt_id
        WHERE t.application_id = :a AND t.submitted_at IS NOT NULL
        GROUP BY q.competency
        UNION ALL
        SELECT q.competency, sum(s.marks), sum(s.max_marks)
        FROM oral_scores s
        JOIN interview_questions q ON q.id = s.question_id
        JOIN interview_assessments ia ON ia.id = s.assessment_id
        WHERE ia.application_id = :a AND ia.submitted_at IS NOT NULL
        GROUP BY q.competency
    """), {"a": str(application_id)})).mappings().all()

    merged: dict[str, dict] = {}
    for r in rows:
        key = r["competency"] or "General"
        m = merged.setdefault(key, {"competency": key, "scored": 0.0,
                                    "available": 0.0})
        m["scored"] += _num(r["scored"]) or 0.0
        m["available"] += _num(r["available"]) or 0.0

    weak = []
    for m in merged.values():
        if m["available"] <= 0:
            continue
        percent = m["scored"] / m["available"] * 100
        if percent < TRAINING_TRIGGER_PERCENT:
            weak.append({"competency": m["competency"],
                         "percent": round(percent, 1)})
    return sorted(weak, key=lambda w: w["percent"])


def _memo_body(*, application: dict, items: list[dict], total_days: float,
               start_on, complete_by, ref: str,
               weak: list[dict]) -> str:
    today = date.today().strftime("%d %B %Y")
    lines = [
        "BONNESANTE MEDICALS",
        "INTERNAL MEMORANDUM",
        "",
        f"Reference : {ref}",
        f"Date      : {today}",
        f"To        : {application.get('full_name')}",
        f"Copy      : Line Manager, Human Resources",
        f"Subject   : Training to be completed before resumption -- "
        f"{application.get('opening_title')}",
        "",
        "-" * 68,
        "",
        "You have been offered the position above. The training below is to "
        "be completed before you resume. It is not a test of whether you "
        "are suitable -- that decision has been taken. It is what you need "
        "in order to start work safely and usefully on your first day.",
        "",
    ]
    if start_on:
        lines.append(f"Begin on       : {start_on}")
    if complete_by:
        lines.append(f"Complete by    : {complete_by} (your resumption date)")
    lines += [f"Total duration : {total_days:g} working day(s)", "",
              "-" * 68, ""]

    for n, item in enumerate(items, start=1):
        lines.append(f"{n}. {item['topic']}")
        lines.append(f"   Why    : {item['why']}")
        lines.append(f"   How    : {str(item.get('mode') or '').replace('_', ' ')}"
                     f"  |  Duration: {float(item.get('days') or 0):g} day(s)")
        lines.append(f"   Owner  : {item.get('owner') or 'Line Manager'}")
        if item.get("from_assessment"):
            lines.append("   Note   : Added because of your selection "
                         "assessment, not as a criticism -- it is the one "
                         "area we want to close before you start.")
        lines.append("")

    if weak:
        lines += [
            "-" * 68,
            "",
            "HOW THE TARGETED ITEMS WERE CHOSEN",
            "",
            "Items marked as added from your assessment come from the "
            "competencies you scored lowest on during selection:",
            "",
        ]
        for w in weak:
            lines.append(f"  - {w['competency']}: {w['percent']:.0f}%")
        lines.append("")

    lines += [
        "-" * 68,
        "",
        "WHAT HAPPENS NEXT",
        "",
        "  1. Your onboarding link carries the staff handbook. Read it.",
        "  2. Sit the handbook assessment on the same link. You must pass "
        "it before you resume.",
        "  3. Sign your acknowledgement of the handbook electronically on "
        "the link.",
        "  4. Your line manager will arrange the on-site items above and "
        "sign them off.",
        "",
        "If anything here is not possible before your resumption date, say "
        "so now rather than on the day -- a date can be moved, an untrained "
        "first shift cannot be undone.",
        "",
        "Human Resources",
        "Bonnesante Medicals, Enugu",
    ]
    return "\n".join(lines)


async def issue_memo(session: AsyncSession, *, memo_id, user,
                     where: Optional[dict] = None) -> dict:
    row = (await session.execute(text("""
        UPDATE training_memos SET issued_at = coalesce(issued_at, now())
         WHERE id = :i RETURNING id, ref, application_id, issued_at
    """), {"i": str(memo_id)})).mappings().first()
    if not row:
        raise LookupError("No such memorandum.")
    await log_event(session, event_type="training_memo_issued", actor=user,
                    application_id=row["application_id"], where=where,
                    detail={"ref": row["ref"]})
    await session.commit()
    return {"ok": True, "ref": row["ref"], "issued_at": row["issued_at"]}


async def list_memos(session: AsyncSession, *, application_id=None,
                     opening_id=None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT m.id, m.application_id, m.ref, m.items, m.total_days,
               m.start_on, m.complete_by, m.created_at, m.issued_at,
               m.prepared_by_name,
               a.full_name, a.ref AS application_ref,
               o.ref AS opening_ref, o.title AS opening_title
        FROM training_memos m
        JOIN job_applications a ON a.id = m.application_id
        JOIN job_openings o ON o.id = a.opening_id
        WHERE (CAST(:a AS uuid) IS NULL OR m.application_id = CAST(:a AS uuid))
          AND (CAST(:o AS uuid) IS NULL OR a.opening_id = CAST(:o AS uuid))
        ORDER BY m.created_at DESC
    """), {"a": str(application_id) if application_id else None,
           "o": str(opening_id) if opening_id else None})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["application_id"] = str(d["application_id"])
        d["total_days"] = _num(d["total_days"])
        out.append(d)
    return out


async def memo_detail(session: AsyncSession, *, memo_id) -> dict:
    row = (await session.execute(text("""
        SELECT m.*, a.full_name, a.ref AS application_ref,
               o.title AS opening_title
        FROM training_memos m
        JOIN job_applications a ON a.id = m.application_id
        JOIN job_openings o ON o.id = a.opening_id
        WHERE m.id = :i
    """), {"i": str(memo_id)})).mappings().first()
    if not row:
        raise LookupError("No such memorandum.")
    d = dict(row)
    d["id"] = str(d["id"])
    d["application_id"] = str(d["application_id"])
    d["total_days"] = _num(d["total_days"])
    d.pop("prepared_by", None)
    return d
