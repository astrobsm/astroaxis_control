"""The staff handbook, the handbook exam, and the electronic signature.

This is the last stage of recruitment and the first of employment: a person
who has accepted an offer reads the handbook, is examined on it, and signs
for it -- all on one link, before they resume.

THE HANDBOOK ARRIVES AS A DRAFT, ON PURPOSE
===========================================
`seed()` writes every section with status 'draft'. A pack cannot be issued
until somebody with authority activates them, and the activation records
who did it. The handbook an employee signs is the document the company will
be held to in a dispute; it should not reach them because a migration ran.
HB-18 lists every figure management must decide first, and warns that no
lawyer has read the text.

A VERSION IS NEVER EDITED ONCE IT HAS BEEN SIGNED FOR
=====================================================
`revise()` creates a NEW version and marks the old one superseded. It never
rewrites a body. A person who signed version 1.0 signed those words, and
rewriting them would silently change what their signature means.

WHAT A SIGNATURE HAS TO CARRY TO BE WORTH ANYTHING
==================================================
`sign()` stores, in one append-only row: the typed name, the exact
declaration shown above the box, the list of document codes AND versions
signed for, a SHA-256 digest of the actual text, the exam attempt and
score, the time, the IP, the device position and the user agent.

A signature without the words it was given under proves nothing, and a
signature against "the handbook" proves nothing once the handbook changes.
The table is append-only by database trigger -- not by convention -- so a
signature cannot be edited or deleted after the fact.

THE EXAM IS THE SAME MACHINERY AS AN INTERVIEW TEST
===================================================
A policy exam is a question_bank with stage 'policy_mcq' and attempts in
test_attempts, marked by hiring._mark_attempt. One scoring path, not two:
a second implementation would eventually disagree with the first about
somebody's pass mark.
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import handbook_content as content
from . import hiring
from .recruitment import fingerprint, log_event, new_token, _public_base

# The words above the signature box. Stored on every acknowledgement row,
# because a signature given under different words is a different signature.
DECLARATION = (
    "I confirm that I have been given the Bonnesante Medicals staff "
    "handbook listed above, that I have read it, and that I have had the "
    "opportunity to ask questions about anything in it that I did not "
    "understand.\n\n"
    "I understand that it sets out how the company expects me to work, "
    "including its rules on records and product quality, health and safety, "
    "confidentiality and data protection, conflict of interest and bribery, "
    "respect at work, and discipline. I understand that serious breaches of "
    "those rules may lead to dismissal.\n\n"
    "I understand that this handbook is not my contract of employment, that "
    "my contract and Nigerian law prevail where they differ from it, and "
    "that the company may revise the handbook and will ask me to "
    "acknowledge any revision.\n\n"
    "By typing my full name below I am signing this acknowledgement "
    "electronically, and I intend it to have the same effect as my "
    "handwritten signature."
)

EXAM_PASS_MARK = 80.0          # A handbook exam is not a competition.
EXAM_DURATION_MINUTES = 40
EXAM_SERVE_COUNT = 25
PACK_DUE_DAYS = 7              # Default, when no resumption date is known.


def _num(value):
    return hiring._num(value)


# ---------------------------------------------------------------------------
# Seeding, versions and activation
# ---------------------------------------------------------------------------

async def seed(session: AsyncSession, *, user=None,
               version: Optional[str] = None) -> dict:
    """Write the handbook into policy_documents as DRAFT sections.

    Idempotent: (code, version) is unique, so running this twice changes
    nothing. It never touches a section that is already active -- use
    `revise` for that.
    """
    v = version or content.HANDBOOK_VERSION
    created, existing = [], []
    for section in content.sections():
        row = (await session.execute(text("""
            INSERT INTO policy_documents
                (code, title, category, seq, version, body, summary,
                 status, required_reading, created_by)
            VALUES (:code, :title, :cat, :seq, :v, :body, :summary,
                    'draft', :req, :u)
            ON CONFLICT (code, version) DO NOTHING
            RETURNING id, code
        """), {
            "code": section["code"], "title": section["title"],
            "cat": section["category"], "seq": section["seq"], "v": v,
            "body": section["body"], "summary": section["summary"],
            "req": bool(section["required_reading"]),
            "u": str(getattr(user, "id", None)) if user else None,
        })).mappings().first()
        (created if row else existing).append(section["code"])

    if created:
        await log_event(session, event_type="handbook_seeded", actor=user,
                        detail={"version": v, "sections": created})
    await session.commit()
    return {
        "version": v,
        "created": created,
        "already_present": existing,
        "status": "draft",
        "next": (
            "Read every section, complete HB-18 (the schedule of figures), "
            "then activate. Nothing can be issued to a new employee while "
            "the handbook is a draft."
            if created or existing else "Nothing to do."),
        "warning": (
            "This handbook was drafted by this application, not by a "
            "lawyer. Have the discipline, grievance, separation and data "
            "protection sections reviewed by somebody qualified in Nigerian "
            "employment law before anybody signs it."),
    }


async def list_policies(session: AsyncSession, *,
                        status: Optional[str] = None,
                        with_body: bool = False) -> list[dict]:
    columns = ("id, code, title, category, seq, version, summary, status, "
               "required_reading, effective_from, created_at, updated_at")
    if with_body:
        columns += ", body"
    rows = (await session.execute(text(f"""
        SELECT {columns} FROM policy_documents
        WHERE (CAST(:s AS text) IS NULL OR status = CAST(:s AS text))
        ORDER BY seq, code, version
    """), {"s": status})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        if not with_body:
            d["words"] = None
        out.append(d)
    return out


async def policy_detail(session: AsyncSession, *, policy_id) -> dict:
    row = (await session.execute(text(
        "SELECT * FROM policy_documents WHERE id = :i"),
        {"i": str(policy_id)})).mappings().first()
    if not row:
        raise LookupError("No such handbook section.")
    d = dict(row)
    d["id"] = str(d["id"])
    d["supersedes_id"] = (str(d["supersedes_id"])
                          if d["supersedes_id"] else None)
    d.pop("created_by", None)
    return d


async def update_policy(session: AsyncSession, *, policy_id, data: dict,
                        user, where: Optional[dict] = None) -> dict:
    """Edit a DRAFT section. Refused once it is active.

    An active section has been issued to somebody. Changing its words in
    place would change what their signature covered without anyone knowing.
    """
    row = (await session.execute(text(
        "SELECT id, code, version, status FROM policy_documents"
        " WHERE id = :i"), {"i": str(policy_id)})).mappings().first()
    if not row:
        raise LookupError("No such handbook section.")
    if row["status"] != "draft":
        raise PermissionError(
            f"{row['code']} version {row['version']} is {row['status']}, not "
            "a draft. Create a new version with `revise` instead of editing "
            "words somebody may already have signed for.")

    fields = {"title": "title", "category": "category", "seq": "seq",
              "body": "body", "summary": "summary",
              "required_reading": "required_reading",
              "effective_from": "effective_from"}
    sets, params = [], {"i": str(policy_id)}
    for key, col in fields.items():
        if key in data:
            sets.append(f"{col} = :{key}")
            params[key] = data[key]
    if not sets:
        return {"ok": True, "changed": False}
    sets.append("updated_at = now()")
    await session.execute(text(
        f"UPDATE policy_documents SET {', '.join(sets)} WHERE id = :i"),
        params)
    await log_event(session, event_type="handbook_section_edited", actor=user,
                    where=where,
                    detail={"code": row["code"], "version": row["version"],
                            "fields": sorted(data.keys())})
    await session.commit()
    return {"ok": True, "changed": True}


async def activate(session: AsyncSession, *, user, codes: Optional[list] = None,
                   version: Optional[str] = None,
                   effective_from: Optional[date] = None,
                   where: Optional[dict] = None) -> dict:
    """Make draft sections active. This is the gate before anything issues.

    Recorded against a named person, because activating the handbook is the
    moment the company adopts these words as its own.
    """
    if not getattr(user, "id", None):
        raise PermissionError(
            "Activating the handbook must be recorded against a named "
            "person.")
    v = version or content.HANDBOOK_VERSION
    params: dict[str, Any] = {"v": v,
                              "eff": effective_from or date.today()}
    clause = "version = :v AND status = 'draft'"
    if codes:
        clause += " AND code = ANY(string_to_array(:codes, ','))"
        params["codes"] = ",".join(codes)

    rows = (await session.execute(text(f"""
        UPDATE policy_documents
           SET status = 'active',
               effective_from = coalesce(effective_from, :eff),
               updated_at = now()
         WHERE {clause}
        RETURNING code, version
    """), params)).mappings().all()

    await log_event(session, event_type="handbook_activated", actor=user,
                    where=where,
                    detail={"version": v,
                            "codes": [r["code"] for r in rows]})
    await session.commit()
    return {
        "ok": True,
        "activated": [r["code"] for r in rows],
        "version": v,
        "next": ("Generate the handbook exam, then you can issue onboarding "
                 "packs." if rows else
                 "Nothing was in draft for that version."),
    }


async def revise(session: AsyncSession, *, policy_id, body: str, version: str,
                 user, summary: Optional[str] = None,
                 where: Optional[dict] = None) -> dict:
    """A new version of one section. The old version is superseded, not
    rewritten."""
    old = (await session.execute(text(
        "SELECT id, code, title, category, seq, version, required_reading"
        " FROM policy_documents WHERE id = :i"),
        {"i": str(policy_id)})).mappings().first()
    if not old:
        raise LookupError("No such handbook section.")
    if not (body or "").strip():
        raise ValueError("A revision needs the new text.")
    if (version or "").strip() == old["version"]:
        raise ValueError(
            f"{old['code']} is already at version {old['version']}. Give the "
            "new version a different number.")

    row = (await session.execute(text("""
        INSERT INTO policy_documents
            (code, title, category, seq, version, body, summary,
             status, supersedes_id, required_reading, created_by)
        VALUES (:code, :title, :cat, :seq, :v, :body, :summary,
                'draft', :old, :req, :u)
        ON CONFLICT (code, version) DO NOTHING
        RETURNING id
    """), {
        "code": old["code"], "title": old["title"], "cat": old["category"],
        "seq": old["seq"], "v": version.strip(), "body": body,
        "summary": summary, "old": str(old["id"]),
        "req": old["required_reading"],
        "u": str(getattr(user, "id", None)) if user else None,
    })).mappings().first()
    if not row:
        raise ValueError(
            f"{old['code']} version {version} already exists.")

    await log_event(session, event_type="handbook_revised", actor=user,
                    where=where,
                    detail={"code": old["code"], "from": old["version"],
                            "to": version.strip()})
    await session.commit()
    return {
        "ok": True, "id": str(row["id"]), "code": old["code"],
        "version": version.strip(), "status": "draft",
        "note": ("Created as a draft. Activating it supersedes the previous "
                 "version; people who signed that version keep their "
                 "acknowledgement of the words they actually saw, and will "
                 "be asked to acknowledge the change."),
    }


async def _active_sections(session: AsyncSession, *,
                           required_only: bool = True) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT id, code, title, category, seq, version, body, summary,
               required_reading, effective_from
        FROM policy_documents
        WHERE status = 'active'
          AND (:req = FALSE OR required_reading = TRUE)
        ORDER BY seq, code
    """), {"req": required_only})).mappings().all()
    return [dict(r) for r in rows]


def _digest(sections: list[dict]) -> str:
    """A fingerprint of the exact text issued.

    Over code, version and body of every section, in order. If any word of
    the handbook differs, the digest differs -- so an acknowledgement row can
    be checked against the handbook as it stands years later.
    """
    h = hashlib.sha256()
    for s in sorted(sections, key=lambda x: (x["seq"], x["code"])):
        h.update(f"{s['code']}@{s['version']}\n".encode())
        h.update((s["body"] or "").encode())
        h.update(b"\x00")
    return h.hexdigest()


async def status(session: AsyncSession) -> dict:
    """Is the handbook ready to be issued, and if not, what is missing."""
    counts = (await session.execute(text("""
        SELECT status, count(*) AS n FROM policy_documents GROUP BY status
    """))).mappings().all()
    by_status = {r["status"]: r["n"] for r in counts}
    active = await _active_sections(session, required_only=True)
    bank = (await session.execute(text("""
        SELECT id, title, status, pass_mark, serve_count,
               (SELECT count(*) FROM interview_questions q
                 WHERE q.bank_id = b.id) AS questions
        FROM question_banks b
        WHERE b.stage = 'policy_mcq' AND b.status = 'published'
        ORDER BY b.published_at DESC LIMIT 1
    """))).mappings().first()

    blockers = []
    if not by_status:
        blockers.append("The handbook has not been seeded.")
    if not active:
        blockers.append(
            "No section is active. Read the handbook, complete HB-18, then "
            "activate it.")
    if not bank:
        blockers.append(
            "There is no published handbook exam. Generate it and publish "
            "it.")

    return {
        "sections": by_status,
        "active_required": [{"code": s["code"], "title": s["title"],
                             "version": s["version"]} for s in active],
        "digest": _digest(active) if active else None,
        "exam": ({"id": str(bank["id"]), "title": bank["title"],
                  "pass_mark": _num(bank["pass_mark"]),
                  "questions": bank["questions"],
                  "serve_count": bank["serve_count"]} if bank else None),
        "ready_to_issue": not blockers,
        "blockers": blockers,
        "library": content.coverage(),
    }


# ---------------------------------------------------------------------------
# The exam
# ---------------------------------------------------------------------------

async def generate_exam(session: AsyncSession, *, user,
                        pass_mark: Optional[float] = None,
                        serve_count: Optional[int] = None,
                        duration_minutes: Optional[int] = None,
                        where: Optional[dict] = None) -> dict:
    """Build the handbook exam from the ACTIVE sections only.

    Only active sections, so a question can never be asked about text the
    company has not adopted or has since replaced.
    """
    active = await _active_sections(session, required_only=True)
    if not active:
        raise ValueError(
            "Activate the handbook before generating its exam. There is "
            "nothing to examine on.")

    codes = {s["code"] for s in active}
    pool = content.exam_pool(codes)
    if not pool:
        raise ValueError(
            "The active sections carry no exam questions. Add questions to "
            "handbook_content.py, or add them by hand after generating an "
            "empty bank.")

    serve = min(serve_count or EXAM_SERVE_COUNT, len(pool))
    bank = (await session.execute(text("""
        INSERT INTO question_banks
            (opening_id, stage, title, instructions, duration_minutes,
             pass_mark, origin, status, serve_count, shuffle, created_by)
        VALUES (NULL, 'policy_mcq', :t, :ins, :dur, :pm, 'generated',
                'draft', :serve, TRUE, :u)
        RETURNING id, title, pass_mark, serve_count, duration_minutes
    """), {
        "t": f"Staff handbook assessment (v{content.HANDBOOK_VERSION})",
        "ins": (
            "This assessment is on the staff handbook you have just read. "
            "It is not a competition and it is not timed tightly -- it is "
            "here so that both of us know you have read the parts that "
            "matter. You may look back at the handbook while you answer. "
            "There is one correct option for each question."),
        "dur": duration_minutes or EXAM_DURATION_MINUTES,
        "pm": EXAM_PASS_MARK if pass_mark is None else pass_mark,
        "serve": serve,
        "u": str(getattr(user, "id", None)) if user else None,
    })).mappings().first()

    for seq, item in enumerate(pool, start=1):
        await session.execute(text("""
            INSERT INTO interview_questions
                (bank_id, seq, kind, competency, prompt, options,
                 correct_option, max_marks)
            VALUES (:b, :seq, 'mcq', :comp, :p, CAST(:opts AS JSONB),
                    :correct, :mm)
        """), {
            "b": str(bank["id"]), "seq": seq,
            "comp": f"{item['code']} {item.get('competency') or ''}".strip(),
            "p": item["prompt"], "opts": json.dumps(item["options"]),
            "correct": item["correct_option"],
            "mm": item.get("max_marks") or 1,
        })

    await log_event(session, event_type="handbook_exam_generated", actor=user,
                    where=where,
                    detail={"bank_id": str(bank["id"]),
                            "questions": len(pool), "serve": serve,
                            "sections": sorted(codes)})
    await session.commit()
    return {
        "ok": True, "bank_id": str(bank["id"]), "title": bank["title"],
        "questions": len(pool), "serve_count": serve,
        "pass_mark": _num(bank["pass_mark"]),
        "duration_minutes": bank["duration_minutes"],
        "sections_covered": sorted(codes),
        "status": "draft",
        "note": ("Draft. Read the questions, then publish the bank. It "
                 "cannot be served to anybody until it is published."),
    }


async def _published_exam(session: AsyncSession) -> Optional[dict]:
    row = (await session.execute(text("""
        SELECT id, title, instructions, duration_minutes, pass_mark,
               serve_count, shuffle
        FROM question_banks
        WHERE stage = 'policy_mcq' AND status = 'published'
        ORDER BY published_at DESC LIMIT 1
    """))).mappings().first()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Issuing a pack
# ---------------------------------------------------------------------------

async def issue_pack(session: AsyncSession, *, user,
                     application_id=None, staff_id=None,
                     person_name: Optional[str] = None,
                     person_phone: Optional[str] = None,
                     person_email: Optional[str] = None,
                     due_on: Optional[date] = None,
                     training_memo_id=None,
                     where: Optional[dict] = None) -> dict:
    """Issue the onboarding pack and mint its link.

    THE LINK IS RETURNED ONCE. Only its fingerprint is stored, exactly like
    the application link, so nothing can recover it afterwards. Re-issue if
    it is lost, which kills the old one.

    The pack records the EXACT document versions issued. If the handbook is
    revised tomorrow, this person still sees -- and signs for -- what they
    were actually given.
    """
    if bool(application_id) == bool(staff_id):
        raise ValueError(
            "A pack belongs either to a candidate who has accepted an offer "
            "or to a member of staff already on the payroll, not to both "
            "and not to neither.")

    active = await _active_sections(session, required_only=True)
    if not active:
        raise ValueError(
            "The handbook is not active. Read it, complete HB-18, and "
            "activate it before issuing anything to a new employee.")
    exam = await _published_exam(session)
    if not exam:
        raise ValueError(
            "There is no published handbook exam. Generate it and publish "
            "it first -- a pack with no assessment cannot be completed.")

    name = (person_name or "").strip()
    phone = person_phone
    email = person_email
    resumption = None

    if application_id:
        row = (await session.execute(text("""
            SELECT a.id, a.full_name, a.phone, a.email, a.status,
                   h.decision, h.candidate_response, h.resumption_date
            FROM job_applications a
            LEFT JOIN hiring_outcomes h ON h.application_id = a.id
            WHERE a.id = :i
        """), {"i": str(application_id)})).mappings().first()
        if not row:
            raise LookupError("No such application.")
        if row["decision"] != "offer":
            raise ValueError(
                "This candidate has not been offered a position.")
        if row["candidate_response"] != "accepted":
            raise ValueError(
                "This candidate has not accepted the offer yet. Issuing the "
                "handbook before they accept asks them to sign for a job "
                "they have not taken.")
        name = name or (row["full_name"] or "").strip()
        phone = phone or row["phone"]
        email = email or row["email"]
        resumption = row["resumption_date"]
    else:
        row = (await session.execute(text(
            "SELECT id, name FROM staff WHERE id = :i"),
            {"i": str(staff_id)})).mappings().first()
        if not row:
            raise LookupError("No such member of staff.")
        name = name or (row["name"] or "").strip()

    if not name:
        raise ValueError("A pack needs the person's name.")

    # Void any live pack for the same person, so one link is current.
    await session.execute(text("""
        UPDATE onboarding_packs SET status = 'void', token_lookup = NULL
         WHERE status <> 'signed' AND status <> 'void'
           AND ((CAST(:a AS uuid) IS NOT NULL AND application_id = CAST(:a AS uuid))
                OR (CAST(:s AS uuid) IS NOT NULL AND staff_id = CAST(:s AS uuid)))
    """), {"a": str(application_id) if application_id else None,
           "s": str(staff_id) if staff_id else None})

    token = new_token()
    versions = [{"code": s["code"], "version": s["version"],
                 "title": s["title"]} for s in active]
    ref = await _next_pack_ref(session)
    due = due_on or resumption or (date.today()
                                   + timedelta(days=PACK_DUE_DAYS))

    pack = (await session.execute(text("""
        INSERT INTO onboarding_packs
            (ref, application_id, staff_id, person_name, person_phone,
             person_email, policy_versions, exam_bank_id,
             training_memo_id, token_lookup, status, due_on,
             issued_by, issued_by_name)
        VALUES (:ref, :a, :s, :name, :phone, :email,
                CAST(:versions AS JSONB), :bank, :memo, :fp, 'issued',
                :due, :u, :uname)
        RETURNING id, ref, due_on
    """), {
        "ref": ref,
        "a": str(application_id) if application_id else None,
        "s": str(staff_id) if staff_id else None,
        "name": name, "phone": phone, "email": email,
        "versions": json.dumps(versions),
        "bank": str(exam["id"]),
        "memo": str(training_memo_id) if training_memo_id else None,
        "fp": fingerprint(token, purpose="onboarding"),
        "due": due,
        "u": str(getattr(user, "id", None)) if user else None,
        "uname": (getattr(user, "full_name", None)
                  or getattr(user, "username", None)) if user else None,
    })).mappings().first()

    await log_event(session, event_type="onboarding_pack_issued", actor=user,
                    application_id=application_id, pack_id=pack["id"],
                    where=where,
                    detail={"ref": ref, "sections": len(versions),
                            "due_on": str(due)})
    await session.commit()

    link = f"{_public_base()}/onboarding/{token}"
    return {
        "ok": True,
        "id": str(pack["id"]),
        "ref": ref,
        "person_name": name,
        "due_on": pack["due_on"],
        "sections": len(versions),
        "link": link,
        "message": build_pack_message(person_name=name, link=link, due_on=due),
        "warning": (
            "COPY THE LINK NOW. Only its fingerprint is stored, so nothing "
            "can recover it. Treat it as a password: anybody holding it can "
            "read the handbook and sign in this person's name."),
    }


async def _next_pack_ref(session: AsyncSession) -> str:
    year = datetime.now(timezone.utc).year
    n = (await session.execute(text(
        "SELECT count(*) FROM onboarding_packs WHERE ref LIKE :l"),
        {"l": f"BSM-ONB-{year}-%"})).scalar() or 0
    return f"BSM-ONB-{year}-{n + 1:04d}"


def build_pack_message(*, person_name: str, link: str,
                       due_on) -> str:
    """The message that carries the onboarding link."""
    return "\n".join([
        f"Dear {person_name.split()[0] if person_name else 'Colleague'},",
        "",
        "Welcome to Bonnesante Medicals.",
        "",
        "Before you resume, please complete three things on the link below:",
        "",
        "  1. Read the staff handbook.",
        "  2. Sit the short handbook assessment.",
        "  3. Sign your acknowledgement.",
        "",
        "Your training memorandum is on the same link.",
        "",
        link,
        "",
        f"Please complete it by {due_on}.",
        "",
        "The link is personal to you -- please do not forward it, because "
        "anybody holding it could sign in your name.",
        "",
        "If anything on the link will not work for you, or you cannot "
        "finish in time, tell us now rather than on the day. A resumption "
        "date can be moved.",
        "",
        "Human Resources",
        "Bonnesante Medicals, Enugu",
    ])


async def reissue_pack_link(session: AsyncSession, *, pack_id, user,
                            where: Optional[dict] = None) -> dict:
    """A new link for the same pack. The old one stops working at once."""
    pack = (await session.execute(text("""
        SELECT id, ref, person_name, status, due_on FROM onboarding_packs
        WHERE id = :i
    """), {"i": str(pack_id)})).mappings().first()
    if not pack:
        raise LookupError("No such onboarding pack.")
    if pack["status"] == "signed":
        raise PermissionError(
            "This pack has been signed. Issue a fresh pack if the person "
            "needs to acknowledge a revised handbook.")
    if pack["status"] == "void":
        raise PermissionError("This pack has been voided.")

    token = new_token()
    await session.execute(text(
        "UPDATE onboarding_packs SET token_lookup = :fp WHERE id = :i"),
        {"fp": fingerprint(token, purpose="onboarding"), "i": str(pack_id)})
    await log_event(session, event_type="onboarding_link_reissued",
                    actor=user, pack_id=pack_id, where=where,
                    detail={"ref": pack["ref"]})
    await session.commit()
    link = f"{_public_base()}/onboarding/{token}"
    return {
        "ok": True, "link": link,
        "message": build_pack_message(person_name=pack["person_name"],
                                      link=link, due_on=pack["due_on"]),
        "warning": ("The previous link stopped working the moment this one "
                    "was created, including any copy already sent."),
    }


async def void_pack(session: AsyncSession, *, pack_id, user, reason: str,
                    where: Optional[dict] = None) -> dict:
    if not (reason or "").strip():
        raise ValueError("Give the reason for voiding the pack.")
    row = (await session.execute(text("""
        UPDATE onboarding_packs
           SET status = 'void', token_lookup = NULL
         WHERE id = :i AND status <> 'signed'
        RETURNING id, ref
    """), {"i": str(pack_id)})).mappings().first()
    if not row:
        raise LookupError(
            "No such pack, or it has been signed and cannot be voided.")
    await log_event(session, event_type="onboarding_pack_voided", actor=user,
                    pack_id=pack_id, where=where,
                    detail={"ref": row["ref"], "reason": reason})
    await session.commit()
    return {"ok": True, "status": "void"}


async def list_packs(session: AsyncSession, *, status_filter=None) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT p.id, p.ref, p.application_id, p.staff_id, p.person_name,
               p.person_phone, p.person_email, p.status, p.due_on,
               p.opened_count, p.first_opened_at, p.exam_passed,
               p.exam_percent, p.signed_at, p.created_at, p.issued_by_name,
               p.policy_versions,
               (p.token_lookup IS NOT NULL) AS has_link,
               a.ref AS application_ref,
               o.title AS opening_title,
               m.ref AS memo_ref
        FROM onboarding_packs p
        LEFT JOIN job_applications a ON a.id = p.application_id
        LEFT JOIN job_openings o ON o.id = a.opening_id
        LEFT JOIN training_memos m ON m.id = p.training_memo_id
        WHERE (CAST(:s AS text) IS NULL OR p.status = CAST(:s AS text))
        ORDER BY p.created_at DESC
    """), {"s": status_filter})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        for key in ("id", "application_id", "staff_id"):
            d[key] = str(d[key]) if d[key] else None
        d["exam_percent"] = _num(d["exam_percent"])
        d["sections"] = len(d.get("policy_versions") or [])
        d.pop("policy_versions", None)
        d["overdue"] = bool(
            d["due_on"] and d["status"] not in ("signed", "void")
            and d["due_on"] < date.today())
        out.append(d)
    return out


async def pack_detail(session: AsyncSession, *, pack_id) -> dict:
    """The admin's view of one pack, including the signature if there is
    one. Never includes the link."""
    pack = (await session.execute(text("""
        SELECT p.*, a.ref AS application_ref, a.full_name,
               o.title AS opening_title, m.ref AS memo_ref
        FROM onboarding_packs p
        LEFT JOIN job_applications a ON a.id = p.application_id
        LEFT JOIN job_openings o ON o.id = a.opening_id
        LEFT JOIN training_memos m ON m.id = p.training_memo_id
        WHERE p.id = :i
    """), {"i": str(pack_id)})).mappings().first()
    if not pack:
        raise LookupError("No such onboarding pack.")

    d = dict(pack)
    for key in ("id", "application_id", "staff_id", "exam_bank_id",
                "training_memo_id"):
        d[key] = str(d[key]) if d.get(key) else None
    d["exam_percent"] = _num(d["exam_percent"])
    # The fingerprint is not anybody's business, and the link is gone.
    d.pop("token_lookup", None)
    d.pop("issued_by", None)

    ack = (await session.execute(text("""
        SELECT id, signer_name, typed_name, declaration, policy_versions,
               handbook_digest, exam_percent, signed_at, signed_ip,
               signed_lat, signed_lng, signed_gps_status, user_agent
        FROM policy_acknowledgements
        WHERE pack_id = :i ORDER BY signed_at DESC LIMIT 1
    """), {"i": str(pack_id)})).mappings().first()
    if ack:
        a = dict(ack)
        a["id"] = str(a["id"])
        a["exam_percent"] = _num(a["exam_percent"])
        d["acknowledgement"] = a
    else:
        d["acknowledgement"] = None

    attempts = (await session.execute(text("""
        SELECT id, started_at, submitted_at, score, max_score, percent,
               passed
        FROM test_attempts
        WHERE bank_id = :b
          AND ((CAST(:a AS uuid) IS NOT NULL AND application_id = CAST(:a AS uuid))
               OR (CAST(:s AS uuid) IS NOT NULL AND staff_id = CAST(:s AS uuid)))
        ORDER BY started_at DESC
    """), {"b": d["exam_bank_id"], "a": d["application_id"],
           "s": d["staff_id"]})).mappings().all()
    d["attempts"] = []
    for r in attempts:
        t = dict(r)
        t["id"] = str(t["id"])
        for key in ("score", "max_score", "percent"):
            t[key] = _num(t[key])
        d["attempts"].append(t)
    return d


# ---------------------------------------------------------------------------
# The new employee's own side of the link
# ---------------------------------------------------------------------------

async def resolve_pack_token(session: AsyncSession, token: str) -> dict:
    row = (await session.execute(text("""
        SELECT id, ref, application_id, staff_id, person_name,
               person_phone, person_email, status,
               policy_versions, exam_bank_id, training_memo_id, due_on,
               exam_passed, exam_percent, signed_at
        FROM onboarding_packs WHERE token_lookup = :fp
    """), {"fp": fingerprint(token, purpose="onboarding")})
          ).mappings().first()
    if not row:
        raise LookupError(
            "That link is not valid. It may have been replaced -- ask Human "
            "Resources for a new one.")
    pack = dict(row)
    if pack["status"] == "void":
        raise LookupError(
            "This link has been withdrawn. Please contact Human Resources.")
    return pack


async def pack_home(session: AsyncSession, token: str,
                    where: Optional[dict] = None) -> dict:
    """Everything the new employee sees at /onboarding/<token>.

    The handbook text as it was issued to THEM, their exam state, their
    training memorandum, and the declaration they will sign. No other
    person's anything.
    """
    pack = await resolve_pack_token(session, token)
    pack_id = str(pack["id"])

    await session.execute(text("""
        UPDATE onboarding_packs
           SET opened_count = opened_count + 1,
               first_opened_at = coalesce(first_opened_at, now()),
               status = CASE WHEN status = 'issued' THEN 'reading'
                             ELSE status END
         WHERE id = :i
    """), {"i": pack_id})
    await session.commit()

    issued = pack["policy_versions"] or []
    sections = []
    if issued:
        pairs = [f"{v['code']}@{v['version']}" for v in issued]
        rows = (await session.execute(text("""
            SELECT code, title, category, seq, version, body, summary
            FROM policy_documents
            WHERE (code || '@' || version)
                  = ANY(string_to_array(:pairs, ','))
            ORDER BY seq, code
        """), {"pairs": ",".join(pairs)})).mappings().all()
        sections = [dict(r) for r in rows]

    exam = None
    if pack["exam_bank_id"]:
        bank = (await session.execute(text("""
            SELECT id, title, instructions, duration_minutes, pass_mark,
                   serve_count, status
            FROM question_banks WHERE id = :i
        """), {"i": str(pack["exam_bank_id"])})).mappings().first()
        if bank and bank["status"] == "published":
            attempt = await _pack_attempt(session, pack=pack)
            exam = {
                "bank_id": str(bank["id"]),
                "title": bank["title"],
                "instructions": bank["instructions"],
                "duration_minutes": bank["duration_minutes"],
                "pass_mark": _num(bank["pass_mark"]),
                "attempt_id": (str(attempt["id"]) if attempt else None),
                "submitted": bool(attempt and attempt["submitted_at"]),
                "passed": bool(attempt and attempt["passed"]),
                "percent": _num(attempt["percent"]) if attempt else None,
            }

    memo = None
    if pack["training_memo_id"]:
        row = (await session.execute(text("""
            SELECT ref, body, total_days, start_on, complete_by
            FROM training_memos WHERE id = :i
        """), {"i": str(pack["training_memo_id"])})).mappings().first()
        if row:
            memo = dict(row)
            memo["total_days"] = _num(memo["total_days"])

    return {
        "ref": pack["ref"],
        "person_name": pack["person_name"],
        "status": pack["status"],
        "due_on": pack["due_on"],
        "sections": sections,
        "handbook_digest": _digest(sections) if sections else None,
        "exam": exam,
        "memo": memo,
        "declaration": DECLARATION,
        "signed_at": pack["signed_at"],
        "steps": [
            {"key": "read", "label": "Read the staff handbook",
             "done": pack["status"] in ("reading", "examined", "signed")},
            {"key": "exam", "label": "Pass the handbook assessment",
             "done": bool(pack["exam_passed"])},
            {"key": "sign", "label": "Sign your acknowledgement",
             "done": pack["signed_at"] is not None},
        ],
        "notice": (
            "This link is personal to you. Anybody holding it could sign in "
            "your name, so please do not forward it."),
    }


async def _pack_attempt(session: AsyncSession, *, pack) -> Optional[dict]:
    row = (await session.execute(text("""
        SELECT id, served_ids, started_at, submitted_at, expires_at,
               percent, passed
        FROM test_attempts
        WHERE bank_id = :b
          AND ((CAST(:a AS uuid) IS NOT NULL AND application_id = CAST(:a AS uuid))
               OR (CAST(:s AS uuid) IS NOT NULL AND staff_id = CAST(:s AS uuid)))
        ORDER BY started_at DESC LIMIT 1
    """), {"b": str(pack["exam_bank_id"]),
           "a": str(pack["application_id"]) if pack["application_id"] else None,
           "s": str(pack["staff_id"]) if pack["staff_id"] else None}
          )).mappings().first()
    return dict(row) if row else None


async def start_exam(session: AsyncSession, *, token: str,
                    where: Optional[dict] = None) -> dict:
    """Begin or resume the handbook assessment.

    Unlike an interview test this one MAY be retaken: the purpose is for the
    person to know the handbook before they start work, not to rank them. A
    failed attempt is kept and a fresh one is started.
    """
    pack = await resolve_pack_token(session, token)
    if pack["signed_at"]:
        raise PermissionError("You have already signed. Nothing is "
                              "outstanding.")
    if not pack["exam_bank_id"]:
        raise LookupError("No assessment is attached to this pack.")

    bank = (await session.execute(text("""
        SELECT id, title, instructions, duration_minutes, serve_count,
               shuffle, status, pass_mark
        FROM question_banks WHERE id = :i
    """), {"i": str(pack["exam_bank_id"])})).mappings().first()
    if not bank or bank["status"] != "published":
        raise LookupError("The assessment is not open. Contact Human "
                          "Resources.")

    attempt = await _pack_attempt(session, pack=pack)
    resume = attempt and not attempt["submitted_at"]

    if resume:
        attempt_id = str(attempt["id"])
        served = [str(x) for x in (attempt["served_ids"] or [])]
        expires_at = attempt["expires_at"]
    else:
        pool = (await session.execute(text(
            "SELECT id FROM interview_questions WHERE bank_id = :b"
            " ORDER BY seq, id"),
            {"b": str(bank["id"])})).mappings().all()
        ids = [str(r["id"]) for r in pool]
        if not ids:
            raise LookupError("The assessment has no questions.")
        n = min(bank["serve_count"] or len(ids), len(ids))
        served = random.SystemRandom().sample(ids, n)
        row = (await session.execute(text("""
            INSERT INTO test_attempts
                (bank_id, application_id, staff_id, served_ids, expires_at)
            VALUES (:b, :a, :s, CAST(:served AS JSONB), now() + :iv)
            RETURNING id, expires_at
        """), {
            "b": str(bank["id"]),
            "a": str(pack["application_id"]) if pack["application_id"]
                 else None,
            "s": str(pack["staff_id"]) if pack["staff_id"] else None,
            "served": json.dumps(served),
            "iv": timedelta(minutes=bank["duration_minutes"]
                            or EXAM_DURATION_MINUTES),
        })).mappings().first()
        attempt_id = str(row["id"])
        expires_at = row["expires_at"]
        await log_event(session, event_type="handbook_exam_started",
                        pack_id=pack["id"],
                        application_id=pack["application_id"],
                        actor_label=pack["person_name"], where=where,
                        detail={"attempt": attempt_id, "served": len(served)})
        await session.commit()

    # Deliberately hiring's own helper, not a copy: it is the one query
    # that serves a paper WITHOUT the answer columns, and a second
    # implementation here would be the one that eventually forgets.
    questions = await hiring._served_questions(session, served)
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
        "pass_mark": _num(bank["pass_mark"]),
        "expires_at": expires_at,
        "duration_minutes": bank["duration_minutes"],
        "questions": questions,
        "answered": len(answered),
        "resumed": bool(resume),
    }


async def save_exam_answer(session: AsyncSession, *, token: str, attempt_id,
                           question_id, chosen_option: Optional[str],
                           where: Optional[dict] = None) -> dict:
    pack = await resolve_pack_token(session, token)
    attempt = (await session.execute(text("""
        SELECT id, served_ids, expires_at, submitted_at, application_id,
               staff_id
        FROM test_attempts WHERE id = :i
    """), {"i": str(attempt_id)})).mappings().first()
    if not attempt or not _same_person(attempt, pack):
        raise LookupError("No such attempt.")
    if attempt["submitted_at"]:
        raise PermissionError("This assessment has been submitted.")
    if attempt["expires_at"] and attempt["expires_at"] < datetime.now(
            timezone.utc):
        raise PermissionError(
            "The time for this attempt has run out. Submit what you have, "
            "or start it again.")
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


def _same_person(attempt, pack) -> bool:
    """A pack's link may only touch that pack's own attempt."""
    if pack["application_id"] and attempt["application_id"]:
        return str(attempt["application_id"]) == str(pack["application_id"])
    if pack["staff_id"] and attempt["staff_id"]:
        return str(attempt["staff_id"]) == str(pack["staff_id"])
    return False


async def submit_exam(session: AsyncSession, *, token: str, attempt_id,
                      where: Optional[dict] = None) -> dict:
    """Mark the handbook assessment.

    Unlike an interview test, the result IS shown -- with the sections to go
    back to if it was not a pass. The point is for the person to learn the
    handbook, so telling them nothing would defeat it. They may retake it.
    """
    pack = await resolve_pack_token(session, token)
    attempt = (await session.execute(text("""
        SELECT t.id, t.bank_id, t.served_ids, t.submitted_at,
               t.application_id, t.staff_id, b.pass_mark
        FROM test_attempts t
        JOIN question_banks b ON b.id = t.bank_id
        WHERE t.id = :i
    """), {"i": str(attempt_id)})).mappings().first()
    if not attempt or not _same_person(attempt, pack):
        raise LookupError("No such attempt.")

    if attempt["submitted_at"]:
        result = (await session.execute(text(
            "SELECT percent, passed FROM test_attempts WHERE id = :i"),
            {"i": str(attempt_id)})).mappings().first()
        return {"ok": True, "already_submitted": True,
                "percent": _num(result["percent"]),
                "passed": bool(result["passed"])}

    served = [str(x) for x in (attempt["served_ids"] or [])]
    pass_mark = _num(attempt["pass_mark"]) or EXAM_PASS_MARK
    marked = await hiring._mark_attempt(session, attempt_id=attempt_id,
                                         served=served, pass_mark=pass_mark)

    await session.execute(text("""
        UPDATE onboarding_packs
           SET exam_passed = :p, exam_percent = :pc,
               status = CASE WHEN :p THEN 'examined' ELSE status END
         WHERE id = :i
    """), {"p": marked["passed"], "pc": marked["percent"],
           "i": str(pack["id"])})

    weak = []
    if not marked["passed"]:
        weak = await _sections_to_revisit(session, attempt_id=attempt_id)

    await log_event(session, event_type="handbook_exam_submitted",
                    pack_id=pack["id"],
                    application_id=pack["application_id"],
                    actor_label=pack["person_name"], where=where,
                    detail={"percent": marked["percent"],
                            "passed": marked["passed"]})
    await session.commit()
    return {
        "ok": True,
        "percent": marked["percent"],
        "passed": marked["passed"],
        "pass_mark": pass_mark,
        "answered": marked["answered"],
        "of": len(served),
        "revisit": weak,
        "message": (
            "You passed. You can now sign your acknowledgement."
            if marked["passed"] else
            f"You scored {marked['percent']:.0f}% and the pass mark is "
            f"{pass_mark:.0f}%. Go back over the sections listed, then take "
            f"the assessment again -- there is no limit and no penalty."),
    }


async def _sections_to_revisit(session: AsyncSession, *,
                               attempt_id) -> list[dict]:
    """Which handbook sections the wrong answers came from.

    The competency on a policy question begins with its section code, so
    this reads the code back out rather than storing a second link.
    """
    rows = (await session.execute(text("""
        SELECT q.competency, count(*) AS wrong
        FROM test_answers a
        JOIN interview_questions q ON q.id = a.question_id
        WHERE a.attempt_id = :t AND coalesce(a.is_correct, FALSE) = FALSE
        GROUP BY q.competency
    """), {"t": str(attempt_id)})).mappings().all()

    out = {}
    for r in rows:
        code = (r["competency"] or "").split(" ", 1)[0]
        if not code.startswith("HB-"):
            continue
        out[code] = out.get(code, 0) + r["wrong"]
    if not out:
        return []
    titles = {s["code"]: s["title"] for s in content.sections()}
    return [{"code": c, "title": titles.get(c, c), "missed": n}
            for c, n in sorted(out.items())]


# ---------------------------------------------------------------------------
# The signature
# ---------------------------------------------------------------------------

def _names_match(typed: str, expected: str) -> bool:
    """Typed name against the name on record, forgivingly.

    Compares the set of name parts, lower-cased, ignoring punctuation and
    order. "Chidi A. Okeke" matches "Okeke Chidi"; "C. Okeke" does not
    match "Chidi Okeke", because initials are not a signature.
    """
    def parts(value: str) -> set:
        cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " "
                          for ch in (value or "")).lower()
        return {p for p in cleaned.split() if len(p) > 1}

    typed_parts, expected_parts = parts(typed), parts(expected)
    if not typed_parts or not expected_parts:
        return False
    # Every part of the name on record must appear in what they typed.
    return expected_parts.issubset(typed_parts)


async def sign(session: AsyncSession, *, token: str, typed_name: str,
               agreed: bool, where: Optional[dict] = None,
               user_agent: Optional[str] = None) -> dict:
    """The electronic signature. One append-only row, and it is final.

    Refuses unless the exam has been passed: a signature saying "I have read
    and understood" on top of a failed assessment is a contradiction the
    company would have to explain.
    """
    pack = await resolve_pack_token(session, token)

    if pack["signed_at"]:
        raise PermissionError(
            "You have already signed this acknowledgement. Contact Human "
            "Resources if something is wrong with it.")
    if not agreed:
        raise ValueError(
            "Tick the box to confirm you agree to the declaration.")
    if not pack["exam_passed"]:
        raise PermissionError(
            "Pass the handbook assessment before signing. Signing to say "
            "you have read and understood the handbook while the "
            "assessment is unpassed would not mean anything.")
    if not _names_match(typed_name, pack["person_name"]):
        raise ValueError(
            f"Type your full name as it appears on your offer: "
            f"{pack['person_name']}. Initials are not a signature.")

    issued = pack["policy_versions"] or []
    pairs = [f"{v['code']}@{v['version']}" for v in issued]
    rows = (await session.execute(text("""
        SELECT code, title, category, seq, version, body
        FROM policy_documents
        WHERE (code || '@' || version) = ANY(string_to_array(:pairs, ','))
    """), {"pairs": ",".join(pairs)})).mappings().all()
    sections = [dict(r) for r in rows]
    if len(sections) != len(issued):
        raise LookupError(
            "The handbook issued to you cannot be fully retrieved. Please "
            "contact Human Resources -- do not sign for a document that "
            "cannot be shown.")

    attempt = await _pack_attempt(session, pack=pack)
    w = where or {}

    ack = (await session.execute(text("""
        INSERT INTO policy_acknowledgements
            (pack_id, application_id, staff_id, signer_name, signer_email,
             signer_phone, policy_versions, handbook_digest, typed_name,
             declaration, exam_attempt_id, exam_percent, signed_ip,
             signed_lat, signed_lng, signed_gps_status, signed_accuracy_m,
             user_agent)
        VALUES (:pack, :a, :s, :name, :email, :phone,
                CAST(:versions AS JSONB), :digest, :typed, :decl,
                :attempt, :percent, :ip, :lat, :lng, :gs, :acc, :ua)
        RETURNING id, signed_at
    """), {
        "pack": str(pack["id"]),
        "a": str(pack["application_id"]) if pack["application_id"] else None,
        "s": str(pack["staff_id"]) if pack["staff_id"] else None,
        "name": pack["person_name"],
        "email": pack.get("person_email"),
        "phone": pack.get("person_phone"),
        "versions": json.dumps(issued),
        "digest": _digest(sections),
        "typed": typed_name.strip(),
        "decl": DECLARATION,
        "attempt": str(attempt["id"]) if attempt else None,
        "percent": pack["exam_percent"],
        "ip": w.get("ip"), "lat": w.get("lat"), "lng": w.get("lng"),
        "gs": w.get("gps_status"), "acc": w.get("accuracy_m"),
        "ua": (user_agent or "")[:500] or None,
    })).mappings().first()

    await session.execute(text("""
        UPDATE onboarding_packs
           SET status = 'signed', signed_at = now()
         WHERE id = :i
    """), {"i": str(pack["id"])})

    await log_event(session, event_type="handbook_signed",
                    pack_id=pack["id"],
                    application_id=pack["application_id"],
                    actor_label=pack["person_name"], where=where,
                    detail={"ref": pack["ref"],
                            "digest": _digest(sections)[:16],
                            "sections": len(issued)})
    await session.commit()
    return {
        "ok": True,
        "acknowledgement_id": str(ack["id"]),
        "signed_at": ack["signed_at"],
        "sections": len(issued),
        "message": (
            "Thank you. Your acknowledgement is recorded and cannot be "
            "altered. Keep this page or take a screenshot for your own "
            "records -- you will also receive a copy from Human Resources. "
            "Nothing further is required from you before your first day "
            "beyond the items on your training memorandum."),
    }


async def acknowledgements(session: AsyncSession, *, application_id=None,
                           staff_id=None) -> list[dict]:
    """The signature register. Append-only by database trigger."""
    rows = (await session.execute(text("""
        SELECT id, pack_id, application_id, staff_id, signer_name,
               typed_name, policy_versions, handbook_digest, exam_percent,
               signed_at, signed_ip, signed_gps_status
        FROM policy_acknowledgements
        WHERE (CAST(:a AS uuid) IS NULL OR application_id = CAST(:a AS uuid))
          AND (CAST(:s AS uuid) IS NULL OR staff_id = CAST(:s AS uuid))
        ORDER BY signed_at DESC
    """), {"a": str(application_id) if application_id else None,
           "s": str(staff_id) if staff_id else None})).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        for key in ("id", "pack_id", "application_id", "staff_id"):
            d[key] = str(d[key]) if d[key] else None
        d["exam_percent"] = _num(d["exam_percent"])
        d["sections"] = len(d.get("policy_versions") or [])
        out.append(d)
    return out


async def verify_acknowledgement(session: AsyncSession, *,
                                 acknowledgement_id) -> dict:
    """Does the signed digest still match the handbook as it stands?

    A mismatch is not necessarily wrong -- the handbook may have been
    revised since -- but it tells you that what this person signed is not
    what a new employee would be given today, which is exactly what you
    need to know in a dispute.
    """
    ack = (await session.execute(text("""
        SELECT id, signer_name, typed_name, declaration, policy_versions,
               handbook_digest, exam_percent, signed_at
        FROM policy_acknowledgements WHERE id = :i
    """), {"i": str(acknowledgement_id)})).mappings().first()
    if not ack:
        raise LookupError("No such acknowledgement.")

    issued = ack["policy_versions"] or []
    pairs = [f"{v['code']}@{v['version']}" for v in issued]
    rows = (await session.execute(text("""
        SELECT code, title, seq, version, body FROM policy_documents
        WHERE (code || '@' || version) = ANY(string_to_array(:pairs, ','))
    """), {"pairs": ",".join(pairs)})).mappings().all()
    sections = [dict(r) for r in rows]

    found = len(sections) == len(issued)
    recomputed = _digest(sections) if found else None
    matches = bool(found and recomputed == ack["handbook_digest"])

    return {
        "id": str(ack["id"]),
        "signer_name": ack["signer_name"],
        "typed_name": ack["typed_name"],
        "signed_at": ack["signed_at"],
        "exam_percent": _num(ack["exam_percent"]),
        "declaration": ack["declaration"],
        "versions_signed": issued,
        "all_versions_retrievable": found,
        "digest_signed": ack["handbook_digest"],
        "digest_now": recomputed,
        "matches": matches,
        "note": (
            "The text on file is byte-for-byte what this person signed."
            if matches else
            "The handbook text for the versions signed could not be "
            "retrieved in full -- investigate before relying on this "
            "signature." if not found else
            "The stored text for those versions no longer produces the "
            "digest that was signed. Either a version row was edited after "
            "signature, which should not be possible, or the versions were "
            "replaced. Investigate."),
        "sections": [{"code": s["code"], "title": s["title"],
                      "version": s["version"]} for s in
                     sorted(sections, key=lambda x: x["seq"])],
    }
