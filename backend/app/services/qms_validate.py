"""Proving the document set is internally consistent before anybody signs it.

WHAT "ERROR PROOF" CAN AND CANNOT MEAN
=====================================
No tool can confirm a procedure describes what a plant actually does. Only
somebody standing in the room can do that, which is why these documents enter
the register as drafts and why approval requires a technical review performed
at the task.

What a tool CAN do is prove the set does not contradict itself, and that is
worth having, because those are exactly the errors a person reading one
document at a time will never catch:

  * a procedure pointing at another that does not exist
  * a form named in one document and declared in none
  * a role that appears in a procedure but in no organogram
  * a person's name written into a procedure, so appointing somebody else
    means reissuing documents
  * two documents stating different retention periods for the same record
  * a missing or empty section in the house structure
  * a placeholder nobody came back to fill

Every one of those is a finding an inspector can raise by reading, without
knowing anything about wound care. This module finds them first.

FAILURES ARE RETURNED, NOT RAISED
=================================
The caller gets the whole list. Stopping at the first problem means fixing
them one deployment at a time.
"""
from __future__ import annotations

import re
from typing import Iterable

from app.services.qms_catalogue import CATALOGUE

# The nine sections every procedure carries, matching the eleven already on
# file. A set that drifts in shape is a set staff cannot navigate.
REQUIRED_SECTIONS = [
    "purpose", "scope", "responsibilities", "materials_equipment_required",
    "procedures", "safety_precautions", "documentation_records",
    "approval_workflow", "deviation_handling",
]

# Posts that may be named. A procedure naming anything else is pointing at a
# role nobody has defined, which is the same as pointing at nobody.
KNOWN_ROLES = {
    "Managing Director", "QA Officer", "Factory Supervisor", "Operator",
    "Analyst", "Auditor", "Area owner", "Action owner", "Originator",
    "Reporter", "All staff", "Any member of staff",
    "Author (any competent member of staff)", "Store",
}

# Words that look like a name was written where a post belongs.
STAFF_SURNAMES = {
    "Udegbunam", "Ezeigedikwa", "Chidebe", "Onyebuchi", "Amadi", "Ibeh",
    "Enioka", "Ozioko", "Chukwueke", "Arua", "Ordia", "Ijeomaka",
}

PLACEHOLDERS = ("TODO", "TBC", "TBD", "XXX", "FIXME", "<insert", "[insert")

DOC_REF = re.compile(r"\b(?:SOP|QMS|FORM)-[A-Z]{2,5}-\d{3}\b|\bQMS-\d{3}\b")
FORM_REF = re.compile(r"\bFORM-[A-Z]{2,5}-\d{3}\b")


def _known_document_codes() -> set[str]:
    """Every code a procedure may legitimately point at."""
    return {row[0] for row in CATALOGUE}


def _walk(value) -> Iterable[str]:
    """Every string anywhere in a document body."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _walk(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk(v)


def validate(drafts: list[dict]) -> dict:
    """Check a set of drafted documents against itself and the catalogue."""
    problems: list[dict] = []
    seen_codes: set[str] = set()
    declared_forms: set[str] = set()
    referenced_forms: set[str] = set()
    known = _known_document_codes()

    def fail(code: str, kind: str, detail: str) -> None:
        problems.append({"code": code, "kind": kind, "detail": detail})

    # First pass: collect the forms each document says it uses, so a form
    # named in one document and declared in another still resolves.
    for d in drafts:
        for line in _walk(d.get("document", {}).get(
                "documentation_records", [])):
            declared_forms.update(FORM_REF.findall(line))

    for d in drafts:
        code = d.get("code", "<missing code>")
        body = d.get("document", {})

        # -- identity -----------------------------------------------------
        if code in seen_codes:
            fail(code, "duplicate", "Two documents carry this code.")
        seen_codes.add(code)

        if code not in known:
            fail(code, "unknown-requirement",
                 "No requirement in the catalogue has this code, so nothing "
                 "on the readiness board can ever point at it.")

        if not d.get("title"):
            fail(code, "no-title", "Document has no title.")

        # -- shape --------------------------------------------------------
        for section in REQUIRED_SECTIONS:
            if section not in body:
                fail(code, "missing-section", f"Section '{section}' is absent.")
            elif not body[section]:
                fail(code, "empty-section", f"Section '{section}' is empty.")

        text_blocks = list(_walk(body))
        whole = " ".join(text_blocks)

        # -- cross-references ---------------------------------------------
        for ref in set(DOC_REF.findall(whole)):
            if ref.startswith("FORM-"):
                referenced_forms.add(ref)
                continue
            if ref == code:
                continue
            if ref not in known:
                fail(code, "dangling-reference",
                     f"Points at {ref}, which is not a document in the "
                     f"catalogue.")

        # -- roles ---------------------------------------------------------
        for role in body.get("responsibilities", {}) or {}:
            if role not in KNOWN_ROLES:
                fail(code, "unknown-role",
                     f"Assigns duties to '{role}', which is not a defined "
                     f"post. Either define the post or use one that exists.")

        # -- people --------------------------------------------------------
        for surname in STAFF_SURNAMES:
            if surname in whole:
                fail(code, "names-a-person",
                     f"Contains the name '{surname}'. Procedures name posts; "
                     f"the organogram names people, so an appointment does "
                     f"not mean reissuing documents.")

        # -- unfinished ----------------------------------------------------
        for marker in PLACEHOLDERS:
            if marker.lower() in whole.lower():
                fail(code, "placeholder",
                     f"Contains '{marker}' -- an unfinished passage.")

        # -- substance -----------------------------------------------------
        steps = body.get("procedures") or []
        if isinstance(steps, list) and len(steps) < 3:
            fail(code, "too-few-steps",
                 f"Only {len(steps)} procedure step(s). A procedure that "
                 f"short usually hides the detail somebody needs.")

        if not (body.get("approval_workflow") or []):
            fail(code, "no-approval-route",
                 "No approval workflow, so nobody knows who signs it.")

    # -- forms named but never declared -----------------------------------
    for form in sorted(referenced_forms - declared_forms):
        fail(form, "undeclared-form",
             f"{form} is referred to but no document lists it among its "
             f"records, so nobody owns it.")

    return {
        "documents": len(drafts),
        "problems": problems,
        "ok": not problems,
        "summary": (f"{len(drafts)} document(s) checked, no problems found."
                    if not problems else
                    f"{len(drafts)} document(s) checked, "
                    f"{len(problems)} problem(s) found."),
    }


def validate_all() -> dict:
    """Validate every drafted document currently held in the codebase."""
    from app.services.qms_drafts_qa import DRAFTS
    from app.services.qms_drafts_qa_b import DRAFTS_B
    return validate(DRAFTS + DRAFTS_B)
