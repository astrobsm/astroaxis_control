"""QMS readiness: what must exist, what does, and what is missing.

READINESS IS A COUNT, NOT AN OPINION
====================================
Every requirement is either satisfied by a controlled document, satisfied by
one of the executable SOPs, explicitly marked not applicable with a reason, or
open. Those four states are exhaustive and mutually exclusive, so the figure
on the dashboard is arithmetic rather than somebody's sense of how prepared
the company is.

AN EFFECTIVE DOCUMENT IS NOT THE SAME AS A DRAFT
================================================
A requirement pointing at a document still in DRAFT is reported separately
from one pointing at an EFFECTIVE document. Both are progress; only the second
is an answer to an inspector. Collapsing them would make the dashboard read
green on the day before an audit and fail on the day of it.

THE ELEVEN EXISTING SOPs ARE MATCHED, NOT DUPLICATED
====================================================
`suggest_links` proposes where an already-written SOP satisfies a requirement.
It proposes; a person accepts. Automatic matching on title similarity would
quietly close gaps with documents that nearly fit, which is the failure this
whole module exists to prevent.
"""
from __future__ import annotations

import json as _json
from datetime import date
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.qms_catalogue import (
    CATALOGUE, RETENTION_NOTE, SECTIONS)

# Where an existing SOP clearly answers a requirement. Kept explicit rather
# than inferred: a mapping somebody can read and disagree with is worth more
# than a similarity score nobody can audit.
KNOWN_LINKS = {
    "SOP-PREM-001": "SOP-CLN-001",   # Cleaning of production surfaces
    "SOP-PROD-001": "SOP-LCL-008",   # Line clearance / line cleaning
    "SOP-WH-001": "SOP-RRM-006",     # Receipt of raw materials
    "SOP-PROD-004": "SOP-PKG-003",   # Packaging with QA controls
    "SOP-ENG-003": "SOP-MNT-009",    # Maintenance reporting
}

SATISFIED_STATUSES = ("EFFECTIVE",)
IN_PROGRESS_STATUSES = ("DRAFT", "IN_REVIEW", "APPROVED")


async def seed(session: AsyncSession) -> dict:
    """Put the required set in place. Safe to run repeatedly.

    Existing rows are left alone: a requirement somebody has assigned an owner
    or linked a document to must not be reset by a redeploy.
    """
    added = 0
    for code, section, doc_type, title, why in CATALOGUE:
        result = await session.execute(
            text("""INSERT INTO qms_requirements
                        (code, section, doc_type, title, why)
                    VALUES (:c, :s, :d, :t, :w)
                    ON CONFLICT (code) DO NOTHING"""),
            {"c": code, "s": section, "d": doc_type, "t": title, "w": why})
        added += result.rowcount or 0
    return {"requirements": len(CATALOGUE), "added": added}


async def overview(session: AsyncSession) -> dict:
    """Readiness by section, and every open requirement named."""
    rows = (await session.execute(text("""
        SELECT r.code, r.section, r.doc_type, r.title, r.why,
               r.document_id, r.sop_code, r.not_applicable,
               r.not_applicable_reason, r.owner, r.target_date, r.notes,
               d.doc_number, d.title AS doc_title, d.status AS doc_status,
               d.version AS doc_version, d.review_date,
               s.title AS sop_title, s.version AS sop_version
          FROM qms_requirements r
     LEFT JOIN reg_documents d ON d.id = r.document_id
     LEFT JOIN sop_templates s ON s.sop_code = r.sop_code
      ORDER BY r.section, r.code
    """))).mappings().all()

    sections: dict = {}
    totals = {"required": 0, "satisfied": 0, "in_progress": 0,
              "not_applicable": 0, "open": 0}

    for r in rows:
        if r["not_applicable"]:
            state = "NOT_APPLICABLE"
        elif r["sop_code"]:
            # An executable SOP that exists and is active is in force by the
            # fact of being used on the floor.
            state = "SATISFIED"
        elif r["document_id"]:
            state = ("SATISFIED" if r["doc_status"] in SATISFIED_STATUSES
                     else "IN_PROGRESS")
        else:
            state = "OPEN"

        bucket = sections.setdefault(r["section"], {
            "section": r["section"],
            "label": SECTIONS.get(r["section"], r["section"]),
            "required": 0, "satisfied": 0, "in_progress": 0,
            "not_applicable": 0, "open": 0, "items": [],
        })

        bucket["required"] += 1
        totals["required"] += 1
        key = {"SATISFIED": "satisfied", "IN_PROGRESS": "in_progress",
               "NOT_APPLICABLE": "not_applicable", "OPEN": "open"}[state]
        bucket[key] += 1
        totals[key] += 1

        bucket["items"].append({
            "code": r["code"],
            "doc_type": r["doc_type"],
            "title": r["title"],
            "why": r["why"],
            "state": state,
            "document_id": r["document_id"],
            "doc_number": r["doc_number"],
            "doc_status": r["doc_status"],
            "doc_version": r["doc_version"],
            "review_date": str(r["review_date"]) if r["review_date"] else None,
            "sop_code": r["sop_code"],
            "sop_title": r["sop_title"],
            "owner": r["owner"],
            "target_date": (str(r["target_date"]) if r["target_date"] else None),
            "notes": r["notes"],
            "not_applicable_reason": r["not_applicable_reason"],
        })

    # The denominator excludes what genuinely does not apply, otherwise a
    # plant with no HVAC can never reach 100% however complete it is.
    applicable = totals["required"] - totals["not_applicable"]
    readiness = round(100 * totals["satisfied"] / applicable, 1) if applicable else 0.0

    overdue = (await session.execute(text("""
        SELECT COUNT(*) FROM reg_documents
         WHERE review_date IS NOT NULL AND review_date < CURRENT_DATE
           AND obsoleted_at IS NULL
    """))).scalar() or 0

    return {
        "readiness_percent": readiness,
        "totals": totals,
        "applicable": applicable,
        "sections": [sections[k] for k in SECTIONS if k in sections],
        "documents_overdue_review": overdue,
        "retention_note": RETENTION_NOTE,
        "note": (
            f"{totals['satisfied']} of {applicable} applicable requirements "
            f"have a document in force. {totals['in_progress']} are written "
            f"but not yet effective, and {totals['open']} have not been "
            f"started."
            if applicable else "No requirements are in place yet."),
    }


async def suggest_links(session: AsyncSession) -> list[dict]:
    """Where an SOP that already exists appears to answer a requirement.

    Proposed, never applied. An automatic match closes a gap with a document
    that nearly fits, and nearly fitting is what an inspector finds.
    """
    out = []
    for req_code, sop_code in KNOWN_LINKS.items():
        row = (await session.execute(
            text("""SELECT r.title AS req_title, r.document_id, r.sop_code,
                           s.title AS sop_title, s.sop_code AS found
                      FROM qms_requirements r
                 LEFT JOIN sop_templates s ON s.sop_code = :s
                     WHERE r.code = :r"""),
            {"r": req_code, "s": sop_code})).mappings().first()
        if row is None or row["found"] is None:
            continue
        if row["document_id"] or row["sop_code"]:
            continue
        out.append({
            "requirement_code": req_code,
            "requirement_title": row["req_title"],
            "sop_code": sop_code,
            "sop_title": row["sop_title"],
        })
    return out


async def link(session: AsyncSession, *, code: str,
               document_id: Optional[str] = None,
               sop_code: Optional[str] = None, actor=None) -> dict:
    """Record that a document satisfies a requirement."""
    if bool(document_id) == bool(sop_code):
        raise HTTPException(
            status_code=400,
            detail="Point the requirement at exactly one document or one SOP.")

    req = (await session.execute(
        text("SELECT code, title, not_applicable FROM qms_requirements "
             "WHERE code = :c"), {"c": code})).mappings().first()
    if req is None:
        raise HTTPException(status_code=404, detail="Requirement not found.")
    if req["not_applicable"]:
        raise HTTPException(
            status_code=409,
            detail=("This requirement is marked not applicable. Clear that "
                    "first if it does in fact apply."))

    if sop_code:
        exists = (await session.execute(
            text("SELECT 1 FROM sop_templates WHERE sop_code = :s"),
            {"s": sop_code})).first()
        if not exists:
            raise HTTPException(status_code=404, detail="SOP not found.")
    else:
        exists = (await session.execute(
            text("SELECT 1 FROM reg_documents WHERE id = :d"),
            {"d": document_id})).first()
        if not exists:
            raise HTTPException(status_code=404, detail="Document not found.")

    await session.execute(
        text("""UPDATE qms_requirements
                   SET document_id = :d, sop_code = :s, updated_at = NOW()
                 WHERE code = :c"""),
        {"d": document_id, "s": sop_code, "c": code})
    await _event(session, code=code, event="LINKED",
                 detail=f"Satisfied by {document_id or sop_code}", actor=actor)
    return {"code": code, "document_id": document_id, "sop_code": sop_code}


async def set_not_applicable(session: AsyncSession, *, code: str,
                             reason: str, actor=None) -> dict:
    """Mark a requirement as not applying here, with a reason.

    The reason is required because "not applicable" is the easiest way to make
    a gap disappear without closing it.
    """
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=400,
            detail=("Say why this does not apply, in a sentence. An inspector "
                    "will ask, and 'N/A' is not an answer."))
    result = await session.execute(
        text("""UPDATE qms_requirements
                   SET not_applicable = TRUE, not_applicable_reason = :w,
                       document_id = NULL, sop_code = NULL, updated_at = NOW()
                 WHERE code = :c
             RETURNING title"""), {"w": reason, "c": code})
    row = result.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Requirement not found.")
    await _event(session, code=code, event="NOT_APPLICABLE",
                 detail=reason, actor=actor)
    return {"code": code, "title": row.title, "not_applicable": True}


async def assign(session: AsyncSession, *, code: str,
                 owner: Optional[str] = None, target_date=None,
                 notes: Optional[str] = None, actor=None) -> dict:
    """Give an open requirement somebody's name and a date."""
    result = await session.execute(
        text("""UPDATE qms_requirements
                   SET owner = COALESCE(:o, owner),
                       target_date = COALESCE(:t, target_date),
                       notes = COALESCE(:n, notes), updated_at = NOW()
                 WHERE code = :c
             RETURNING title, owner, target_date"""),
        {"o": owner, "t": target_date, "n": notes, "c": code})
    row = result.first()
    if row is None:
        raise HTTPException(status_code=404, detail="Requirement not found.")
    await _event(session, code=code, event="ASSIGNED",
                 detail=f"{row.owner or 'unassigned'}"
                        f"{f' by {row.target_date}' if row.target_date else ''}",
                 actor=actor)
    return {"code": code, "owner": row.owner,
            "target_date": str(row.target_date) if row.target_date else None}


async def _event(session: AsyncSession, *, code: str, event: str,
                 detail: str, actor=None) -> None:
    who = (getattr(actor, "full_name", None)
           or getattr(actor, "email", None) if actor else None)
    await session.execute(
        text("""INSERT INTO qms_requirement_events (code, event, detail, actor)
                VALUES (:c, :e, :d, :a)"""),
        {"c": code, "e": event, "d": detail, "a": who})


async def load_drafts(session: AsyncSession, *, area: str, actor=None) -> dict:
    """Put drafted procedures into the register and link them to requirements.

    They land as DRAFT, never as effective. A procedure becomes effective
    when somebody has read it against what the plant actually does and taken
    it through review and approval -- which is the whole reason the lifecycle
    exists. Loading a draft is the start of that, not a substitute for it.

    Re-running is safe: a requirement already satisfied is left alone, so a
    procedure somebody has since approved is never pushed back to draft.
    """
    import uuid as _uuid

    if area.upper() != "QA":
        raise HTTPException(
            status_code=400,
            detail=f"No drafts are prepared for '{area}' yet.")

    from app.services.qms_drafts_qa import DRAFTS
    from app.services.qms_drafts_qa_b import DRAFTS_B
    DRAFTS = DRAFTS + DRAFTS_B

    loaded, skipped = [], []
    for d in DRAFTS:
        req = (await session.execute(
            text("""SELECT code, document_id, sop_code, not_applicable
                      FROM qms_requirements WHERE code = :c"""),
            {"c": d["code"]})).mappings().first()
        if req is None:
            skipped.append({"code": d["code"], "why": "no such requirement"})
            continue
        if req["document_id"] or req["sop_code"] or req["not_applicable"]:
            skipped.append({"code": d["code"],
                            "why": "already answered -- left alone"})
            continue

        doc_id = str(_uuid.uuid4())
        await session.execute(
            text("""INSERT INTO reg_documents
                        (id, doc_number, doc_type, category, title, version,
                         status, content_json, author, owner)
                    VALUES (:i, :n, :t, :c, :ti, '1.0', 'DRAFT',
                            CAST(:body AS jsonb), :a, 'QA Officer')"""),
            {"i": doc_id, "n": d["code"], "t": d["doc_type"],
             "c": d["category"], "ti": d["title"],
             "body": _json.dumps(d["document"]),
             "a": (getattr(actor, "full_name", None) if actor else None)})

        await session.execute(
            text("""UPDATE qms_requirements
                       SET document_id = :d, updated_at = NOW()
                     WHERE code = :c"""),
            {"d": doc_id, "c": d["code"]})
        await _event(session, code=d["code"], event="DRAFTED",
                     detail=f"Draft {d['code']} v1.0 created", actor=actor)
        loaded.append({"code": d["code"], "title": d["title"],
                       "document_id": doc_id})

    return {
        "area": area.upper(),
        "loaded": loaded,
        "skipped": skipped,
        "note": ("These are drafts. Each one has to be read against what the "
                 "plant actually does, then taken through review and approval "
                 "before it is in force. Nothing here is effective."),
    }
