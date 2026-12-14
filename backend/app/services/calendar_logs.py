"""Company calendar, stage 3: what actually happened.

A separate module from `calendar.py` because that one is about what is
scheduled and this one is about what came of it. They share the constants and
the audit writer; nothing here changes an event's place in the year except
the two operations that are explicitly about that -- moving and cancelling.

DRAFT, THEN SUBMIT, THEN APPROVE
================================
A draft is the author's own working copy. It is mutable, there is one per
person per event, and it is never shown to anybody else: two people writing
up the same meeting should not overwrite one another, and the one who gets
there second should not find half a record and assume it is theirs.

Submitting moves it into `calendar_event_logs`, which is append-only by
database trigger: DELETE is refused, and so is any UPDATE touching anything
but the approval columns. One submitted log per event, enforced by a unique
index rather than by a check here -- a check in this file is one new caller
away from being skipped.

Approval is the only thing that may be added afterwards, and only once.

WHY `overdue_log` IS NEVER WRITTEN
==================================
The event status column accepts it. Nothing sets it. Whether a log is overdue
is a function of the event's own end time and the absence of a log, so it is
computed when a screen asks. There is no scheduler in this application, so a
stored flag would say whatever was true the last time something happened to
write it -- and a stale "not overdue" is worse than no flag, because somebody
would rely on it.

THE KPI FORMS ARE A CATALOGUE, NOT A FREE-TEXT BLOB
===================================================
`kpi_values` is JSONB, which means anything could go in it. The forms below
are the only keys accepted, every value is checked against the field's type
and range, and an unknown key is REFUSED rather than stored.

That is not tidiness. The community-outreach form is the reason: under the
Nigeria Data Protection Act 2023 this company should not be holding
identifiable patient records in a calendar, and the surest way to stop one
arriving is that there is no field it fits in. The outreach form takes counts,
a community name, products used and a cost. It takes no patient name, no
phone number, no date of birth, and a value posted under a key it does not
define is rejected with that reason given.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.calendar import (OUTCOMES, TIMEZONE, _audit, _today,
                                   events_between)

# ---------------------------------------------------------------------------
# Field types
# ---------------------------------------------------------------------------
# Deliberately few. Every one of these can be checked, and a type that cannot
# be checked is a free-text field wearing a label.

INT = "integer"
DEC = "decimal"
PCT = "percent"          # 0-100, stored as given
MONEY = "naira"
TEXT = "text"            # one line
LONGTEXT = "textarea"
BOOL = "boolean"
CHOICE = "select"
RATING = "rating"        # 1-5


def _f(key, label, kind, **kw) -> dict:
    field = {"key": key, "label": label, "type": kind}
    field.update(kw)
    return field


# ---------------------------------------------------------------------------
# The forms
# ---------------------------------------------------------------------------
# Each entry is (form_key, title, intro, fields, requires_attachment).
#
# `requires_attachment` is honoured on submit. It is set only where the
# company's own rules already say a document exists -- board minutes, an audit
# report -- and never as a way of nagging somebody into uploading something.

FORMS: dict[str, dict] = {
    "board_meeting": {
        "title": "Board meeting",
        "intro": "The minutes are the record. This form is the summary that "
                 "makes them findable.",
        "requires_attachment": True,
        "attachment_label": "Signed or draft minutes",
        "fields": [
            _f("directors_expected", "Directors expected", INT, min=0),
            _f("directors_present", "Directors present", INT, min=0),
            _f("quorum_met", "Quorum met", BOOL, required=True),
            _f("resolutions_passed", "Resolutions passed", INT, min=0),
            _f("resolutions", "The resolutions, in full", LONGTEXT,
               help="One per line. These are what the company is bound by."),
            _f("matters_deferred", "Matters deferred", LONGTEXT),
        ],
    },
    "agm": {
        "title": "Annual General Meeting",
        "intro": "Shareholders' meeting. The audited accounts and the minutes "
                 "are both filed documents.",
        "requires_attachment": True,
        "attachment_label": "Minutes, or the audited accounts laid",
        "fields": [
            _f("shareholders_present", "Shareholders present", INT, min=0),
            _f("shares_represented_pct", "Shares represented", PCT),
            _f("quorum_met", "Quorum met", BOOL, required=True),
            _f("accounts_adopted", "Audited accounts adopted", BOOL,
               required=True),
            _f("auditor_reappointed", "Auditor re-appointed", BOOL),
            _f("resolutions", "Resolutions passed", LONGTEXT),
        ],
    },
    "quality_review": {
        "title": "Monthly quality review",
        "intro": "Batches, deviations, CAPA and environment for the month.",
        "fields": [
            _f("batches_made", "Batches made", INT, min=0, required=True),
            _f("batches_released", "Batches released", INT, min=0,
               required=True),
            _f("batches_rejected", "Batches rejected", INT, min=0,
               required=True),
            _f("batches_on_hold", "Batches still on hold", INT, min=0),
            _f("deviations_raised", "Deviations raised", INT, min=0),
            _f("deviations_closed", "Deviations closed", INT, min=0),
            _f("capas_open", "CAPAs open", INT, min=0),
            _f("capas_overdue", "CAPAs overdue", INT, min=0, required=True,
               help="Overdue CAPAs are the figure the board asks for."),
            _f("environmental_excursions", "Environmental excursions", INT,
               min=0),
            _f("notes", "Anything the numbers do not say", LONGTEXT),
        ],
    },
    "gmp_audit": {
        "title": "Internal GMP audit",
        "intro": "Findings by grade. A critical finding is not closed by this "
                 "form -- it raises an action item.",
        "requires_attachment": True,
        "attachment_label": "Audit report",
        "fields": [
            _f("area_audited", "Area audited", TEXT, required=True),
            _f("findings_critical", "Critical findings", INT, min=0,
               required=True),
            _f("findings_major", "Major findings", INT, min=0, required=True),
            _f("findings_minor", "Minor findings", INT, min=0, required=True),
            _f("observations", "Observations", INT, min=0),
            _f("findings_detail", "The findings", LONGTEXT, required=True),
            _f("auditor", "Auditor", TEXT),
        ],
    },
    "mock_recall": {
        "title": "Mock recall",
        "intro": "A mock recall is a test of traceability. The two numbers "
                 "that matter are how much was traced and how long it took.",
        "fields": [
            _f("batch_traced", "Batch number traced", TEXT, required=True),
            _f("units_distributed", "Units distributed", INT, min=0),
            _f("units_accounted_for", "Units accounted for", INT, min=0),
            _f("traced_pct", "Traced", PCT, required=True),
            _f("hours_to_trace", "Hours to trace", DEC, min=0, required=True),
            _f("target_hours", "Target hours", DEC, min=0,
               help="24 hours is the company's own standard."),
            _f("gaps_found", "Gaps found", LONGTEXT),
        ],
    },
    "stock_count": {
        "title": "Stock count",
        "intro": "Variance against the inventory software.",
        "fields": [
            _f("lines_counted", "Lines counted", INT, min=0, required=True),
            _f("lines_with_variance", "Lines with a variance", INT, min=0,
               required=True),
            _f("variance_value", "Value of the variance", MONEY),
            _f("accuracy_pct", "Accuracy", PCT, required=True),
            _f("counted_by", "Counted by", TEXT),
            _f("reconciled", "Reconciled in the software", BOOL),
            _f("notes", "What the variances were", LONGTEXT),
        ],
    },
    "training": {
        "title": "Training",
        "intro": "Who attended, who passed, and what was issued.",
        "fields": [
            _f("topic", "Topic", TEXT, required=True),
            _f("trainer", "Trainer", TEXT),
            _f("invited", "Invited", INT, min=0),
            _f("attended", "Attended", INT, min=0, required=True),
            _f("assessed", "Assessed", INT, min=0),
            _f("passed", "Passed", INT, min=0),
            _f("pass_rate_pct", "Pass rate", PCT),
            _f("certificates_issued", "Certificates issued", INT, min=0),
            _f("retraining_needed", "Who needs retraining", LONGTEXT),
        ],
    },
    "academic_seminar": {
        "title": "Academic seminar",
        "intro": "Attendance by cadre, CPD and what came of it commercially. "
                 "Attendee names are not collected here.",
        "fields": [
            _f("venue", "Venue", TEXT),
            _f("doctors", "Doctors", INT, min=0),
            _f("nurses", "Nurses", INT, min=0),
            _f("pharmacists", "Pharmacists", INT, min=0),
            _f("students", "Students", INT, min=0),
            _f("other_attendees", "Others", INT, min=0),
            _f("total_attendees", "Total attendees", INT, min=0,
               required=True),
            _f("cpd_points", "CPD points awarded", DEC, min=0),
            _f("cpd_accredited_by", "Accredited by", TEXT),
            _f("feedback_score", "Feedback (1 to 5)", RATING),
            _f("leads_generated", "Leads generated", INT, min=0),
            _f("speakers", "Speakers and topics", LONGTEXT),
        ],
    },
    "outreach": {
        "title": "Community outreach",
        "intro": "Counts only. Do not enter any patient's name, phone number "
                 "or date of birth on this form -- there is no field for one, "
                 "and the server refuses anything it does not recognise. "
                 "Under the Nigeria Data Protection Act 2023, identifiable "
                 "patient records belong in a clinical record with a lawful "
                 "basis and restricted access, not in the company calendar.",
        "fields": [
            _f("community", "Community", TEXT, required=True),
            _f("venue", "Venue", TEXT),
            _f("lga", "Local government area", TEXT),
            _f("staff_attending", "Staff attending", INT, min=0),
            _f("patients_screened", "Patients screened", INT, min=0,
               required=True),
            _f("wounds_dressed", "Wounds dressed", INT, min=0, required=True),
            _f("referrals_made", "Referrals made", INT, min=0),
            _f("products_used", "Products used, by batch", LONGTEXT,
               help="One per line, for example: Hera Gel 30g x 24 "
                    "(batch HG-2027-03)."),
            _f("cost", "Cost of the outreach", MONEY),
            _f("photo_consent_obtained", "Written consent obtained for any "
                                         "photograph taken", BOOL,
               help="Leave this unticked unless consent was actually given. "
                    "A photograph of an identifiable patient without it "
                    "cannot be used for anything."),
            _f("notes", "What was learnt", LONGTEXT),
        ],
    },
    "customer_survey": {
        "title": "Customer satisfaction survey",
        "intro": "The survey's results once it closes.",
        "fields": [
            _f("invited", "Customers invited", INT, min=0),
            _f("responded", "Responses received", INT, min=0, required=True),
            _f("response_rate_pct", "Response rate", PCT),
            _f("average_score", "Average score (1 to 5)", RATING,
               required=True),
            _f("promoters", "Would recommend us", INT, min=0),
            _f("complaints_raised", "Complaints raised through the survey",
               INT, min=0),
            _f("themes", "What customers said", LONGTEXT, required=True),
        ],
    },
    "safety_drill": {
        "title": "Health and safety drill",
        "intro": "What was drilled, how long it took, and what failed.",
        "fields": [
            _f("drill_type", "Drill", CHOICE, required=True,
               options=["Fire evacuation", "Chemical spillage", "First aid",
                        "Power failure", "Combined", "Other"]),
            _f("participants", "Participants", INT, min=0, required=True),
            _f("evacuation_seconds", "Evacuation time (seconds)", INT, min=0),
            _f("equipment_checked", "Safety equipment checked", BOOL),
            _f("equipment_faults", "Faults found", LONGTEXT),
            _f("injuries", "Injuries during the drill", INT, min=0),
            _f("lessons", "What failed and what will change", LONGTEXT,
               required=True),
        ],
    },
    "supplier_evaluation": {
        "title": "Supplier evaluation",
        "intro": "The approved-supplier list is the output. This records how "
                 "it was decided.",
        "fields": [
            _f("suppliers_reviewed", "Suppliers reviewed", INT, min=0,
               required=True),
            _f("suppliers_approved", "Approved", INT, min=0),
            _f("suppliers_conditional", "Approved with conditions", INT,
               min=0),
            _f("suppliers_removed", "Removed from the list", INT, min=0),
            _f("on_time_delivery_pct", "On-time delivery across suppliers",
               PCT),
            _f("quality_rejections", "Deliveries rejected on quality", INT,
               min=0),
            _f("list_updated", "Approved-supplier list updated", BOOL),
            _f("detail", "Who, and why", LONGTEXT, required=True),
        ],
    },
    "financial_report": {
        "title": "Financial and sales report",
        "intro": "The figures reported, as reported. This does not post "
                 "anything to the accounts.",
        "fields": [
            _f("period", "Period reported", TEXT, required=True),
            _f("revenue", "Revenue", MONEY),
            _f("cost_of_sales", "Cost of sales", MONEY),
            _f("gross_profit", "Gross profit", MONEY),
            _f("expenses", "Operating expenses", MONEY),
            _f("receivables_outstanding", "Receivables outstanding", MONEY),
            _f("cash_position", "Cash position", MONEY),
            _f("variance_to_budget_pct", "Variance to budget", PCT),
            _f("commentary", "Commentary", LONGTEXT, required=True),
        ],
    },
    "generic": {
        "title": "Meeting or activity",
        "intro": "Attendance, what was decided, and what anybody has to do "
                 "next.",
        "fields": [],
    },
}

# Title phrase -> form. Order matters: the FIRST match wins, so the more
# specific phrase is listed above the general one. Matched on a lowercased
# title with `in`, which is why each phrase is long enough to be unambiguous
# -- "board" alone would catch "Board pack circulated", which is a
# document-circulation task and not a meeting anybody logs an outcome for.
FORM_BY_TITLE: tuple[tuple[str, str], ...] = (
    ("board pack circulated", "generic"),
    ("board of directors meeting", "board_meeting"),
    ("year-end board meeting", "board_meeting"),
    ("annual general meeting", "agm"),
    ("monthly quality review", "quality_review"),
    ("internal gmp audit", "gmp_audit"),
    ("gmp self-inspection", "gmp_audit"),
    ("mock recall", "mock_recall"),
    ("stock count", "stock_count"),
    ("stock spot count", "stock_count"),
    ("monthly training", "training"),
    ("sop refresher", "training"),
    ("academic seminar", "academic_seminar"),
    ("community wound care outreach", "outreach"),
    ("customer satisfaction survey", "customer_survey"),
    ("health and safety drill", "safety_drill"),
    ("supplier evaluation", "supplier_evaluation"),
    ("financial and sales report", "financial_report"),
)

# A planning meeting ABOUT one of these is a planning meeting, not the thing
# itself. Checked before FORM_BY_TITLE, because "Planning meeting: Quarterly
# community wound care outreach (Q1)" contains the outreach phrase and would
# otherwise be asked how many patients it screened.
PREP_PREFIXES_HERE = ("planning meeting:", "board pack circulated")


def form_key_for(title: str, category: str = "") -> str:
    """Which KPI form an event uses. Never raises; defaults to generic."""
    low = (title or "").strip().lower()
    if low.startswith(PREP_PREFIXES_HERE):
        return "generic"
    for phrase, key in FORM_BY_TITLE:
        if phrase in low:
            return key
    return "generic"


def form_for(title: str, category: str = "") -> dict:
    """The form itself, ready for a screen to render."""
    key = form_key_for(title, category)
    form = FORMS[key]
    return {
        "key": key,
        "title": form["title"],
        "intro": form["intro"],
        "fields": form["fields"],
        "requires_attachment": form.get("requires_attachment", False),
        "attachment_label": form.get("attachment_label"),
        "outcomes": list(OUTCOMES),
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class LogError(ValueError):
    """Something the person can fix, phrased for them."""


def _check_kpis(form: dict, values: Any, *, strict: bool) -> dict:
    """Return the cleaned values, or raise with what is wrong.

    `strict` is False for a draft -- somebody halfway through typing has not
    done anything wrong -- and True on submit, where a required field missing
    is the whole point of having one.

    An unknown key is refused in BOTH modes. A draft is not a safe place to
    park a patient's name until somebody notices.
    """
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise LogError("The figures must be sent as a set of named values.")

    fields = {f["key"]: f for f in form["fields"]}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        raise LogError(
            f"This form has no field called {unknown[0]!r}"
            + (f" (and {len(unknown) - 1} other unrecognised)"
               if len(unknown) > 1 else "")
            + ". Only the fields on the form are stored, so nothing else can "
              "be recorded against this event.")

    clean: dict[str, Any] = {}
    for key, field in fields.items():
        raw = values.get(key)
        blank = raw is None or (isinstance(raw, str) and not raw.strip())

        if blank:
            if strict and field.get("required"):
                raise LogError(f"{field['label']} is required.")
            continue

        kind = field["type"]
        label = field["label"]

        if kind == BOOL:
            if isinstance(raw, bool):
                clean[key] = raw
            elif str(raw).lower() in {"true", "yes", "1"}:
                clean[key] = True
            elif str(raw).lower() in {"false", "no", "0"}:
                clean[key] = False
            else:
                raise LogError(f"{label} must be yes or no.")

        elif kind in (INT, DEC, PCT, MONEY, RATING):
            try:
                number = float(str(raw).replace(",", "").strip())
            except (TypeError, ValueError):
                raise LogError(f"{label} must be a number.")
            if kind == INT:
                if number != int(number):
                    raise LogError(f"{label} must be a whole number.")
                number = int(number)
            if kind == PCT and not (0 <= number <= 100):
                raise LogError(f"{label} is a percentage, so it has to be "
                               f"between 0 and 100. You gave {raw}.")
            if kind == RATING and not (1 <= number <= 5):
                raise LogError(f"{label} is scored 1 to 5. You gave {raw}.")
            if "min" in field and number < field["min"]:
                raise LogError(f"{label} cannot be less than {field['min']}.")
            if "max" in field and number > field["max"]:
                raise LogError(f"{label} cannot be more than {field['max']}.")
            clean[key] = number

        elif kind == CHOICE:
            options = field.get("options") or []
            if str(raw) not in options:
                raise LogError(
                    f"{label} must be one of: {', '.join(options)}.")
            clean[key] = str(raw)

        else:   # TEXT, LONGTEXT
            value = str(raw).strip()
            limit = 200 if kind == TEXT else 8000
            if len(value) > limit:
                raise LogError(
                    f"{label} is longer than {limit} characters. Put the "
                    f"detail in an attachment and summarise it here.")
            clean[key] = value

    return clean


def _check_action_items(items: Any) -> list[dict]:
    """Action items as given, cleaned. Each needs a description; an owner and
    a due date are optional, because a decision taken without one is a real
    thing that happened and refusing to record it does not create one."""
    if items is None:
        return []
    if not isinstance(items, list):
        raise LogError("The action items must be sent as a list.")
    if len(items) > 50:
        raise LogError("That is more than 50 action items for one event. "
                       "Record the big ones and link the rest.")

    clean = []
    for index, item in enumerate(items, start=1):
        if isinstance(item, str):
            item = {"description": item}
        if not isinstance(item, dict):
            raise LogError(f"Action item {index} is not readable.")
        description = str(item.get("description") or "").strip()
        if not description:
            raise LogError(f"Action item {index} has no description.")
        if len(description) > 1000:
            raise LogError(f"Action item {index} is too long; summarise it.")

        due = item.get("due_on") or None
        if due:
            try:
                due = date.fromisoformat(str(due)[:10]).isoformat()
            except ValueError:
                raise LogError(
                    f"Action item {index} has a due date of {due!r}, which is "
                    f"not a date. Use YYYY-MM-DD.")

        clean.append({
            "description": description,
            "owner_role": (str(item.get("owner_role") or "").strip() or None),
            "owner_user_id": (str(item.get("owner_user_id") or "").strip()
                              or None),
            "due_on": due,
        })
    return clean


def _check_attendees(names: Any) -> list[str]:
    """Attendee names, for a meeting of staff.

    Kept to names and nothing else: a list of strings, each short enough to be
    a name. There is nowhere to put a phone number, an address or a diagnosis.

    An outreach may use this for the STAFF who went -- that is a legitimate
    record of who was on duty. It must not be used for the people seen, who
    are patients; the outreach form counts them instead, and says so on the
    form itself.
    """
    if names is None:
        return []
    if isinstance(names, str):
        names = [part.strip() for part in names.split("\n") if part.strip()]
    if not isinstance(names, list):
        raise LogError("The attendees must be a list of names.")
    if len(names) > 300:
        raise LogError("That is more than 300 attendees. Record the count and "
                       "attach the sign-in sheet.")
    clean = []
    for name in names:
        value = str(name).strip()
        if not value:
            continue
        if len(value) > 120:
            raise LogError(f"{value[:40]}... is too long to be a name.")
        clean.append(value)
    return clean


# ---------------------------------------------------------------------------
# Reading an event for logging
# ---------------------------------------------------------------------------

async def _event_row(session: AsyncSession, event_uuid: str) -> Optional[dict]:
    row = (await session.execute(text("""
        SELECT id, event_id, title, category, department, on_date,
               start_time, end_time, status, lead_role, lead_user_id,
               participant_roles, output_record, venue, is_major
        FROM calendar_events WHERE id = CAST(:i AS uuid)
    """), {"i": event_uuid})).mappings().first()
    return dict(row) if row else None


def _is_overdue(event: dict, *, logged: bool, now: Optional[datetime] = None,
                grace_hours: int = 24) -> bool:
    """Has this event's window passed with nothing logged?

    Computed, never stored. 24 hours after the end of the event, as the rules
    say -- measured from the END time where there is one, and from the end of
    the day where there is not, because an all-day event is not late at 00:01.
    """
    if logged or event.get("status") in ("cancelled", "held"):
        return False
    on_date = event.get("on_date")
    if not on_date:
        return False
    end = event.get("end_time") or time(23, 59)
    deadline = datetime.combine(on_date, end) + timedelta(hours=grace_hours)
    reference = now or datetime.combine(_today(), datetime.now().time())
    return reference > deadline


async def log_state(session: AsyncSession, event_uuid: str,
                    *, user=None) -> dict:
    """Everything the logging screen needs for one event.

    Returns the event, the form it uses, the caller's own draft if they have
    one, the submitted log if there is one, and whether a log is overdue.
    """
    event = await _event_row(session, event_uuid)
    if not event:
        raise LogError("No such event.")

    submitted = (await session.execute(text("""
        SELECT l.*, u.full_name AS logged_by_full_name
        FROM calendar_event_logs l
        LEFT JOIN users u ON u.id = l.logged_by
        WHERE l.event_id = CAST(:i AS uuid)
    """), {"i": event_uuid})).mappings().first()

    draft = None
    if user is not None and getattr(user, "id", None):
        draft = (await session.execute(text("""
            SELECT * FROM calendar_event_log_drafts
            WHERE event_id = CAST(:i AS uuid)
              AND logged_by = CAST(:u AS uuid)
        """), {"i": event_uuid, "u": str(user.id)})).mappings().first()

    actions = [dict(r) for r in (await session.execute(text("""
        SELECT a.id, a.description, a.owner_role, a.owner_user_id, a.due_on,
               a.status, a.closed_at, a.closed_note, u.full_name AS owner_name
        FROM calendar_action_items a
        LEFT JOIN users u ON u.id = a.owner_user_id
        WHERE a.event_id = CAST(:i AS uuid)
        ORDER BY a.due_on NULLS LAST, a.created_at
    """), {"i": event_uuid})).mappings().all()]
    for item in actions:
        item["id"] = str(item["id"])
        item["owner_user_id"] = (str(item["owner_user_id"])
                                 if item["owner_user_id"] else None)

    out = {
        "event": {**event, "id": str(event["id"]),
                  "lead_user_id": (str(event["lead_user_id"])
                                   if event["lead_user_id"] else None)},
        "form": form_for(event["title"], event["category"]),
        "draft": _clean_json_row(draft) if draft else None,
        "log": _clean_json_row(submitted) if submitted else None,
        "action_items": actions,
        "log_overdue": _is_overdue(event, logged=submitted is not None),
        "timezone": TIMEZONE,
    }
    return out


def _clean_json_row(row) -> dict:
    out = dict(row)
    for key in ("id", "event_id", "logged_by", "approved_by"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    return out


# ---------------------------------------------------------------------------
# Draft
# ---------------------------------------------------------------------------

async def save_draft(session: AsyncSession, event_uuid: str, *, payload: dict,
                     user) -> dict:
    """The author's own working copy. One per person per event.

    Not validated as strictly as a submission -- somebody halfway through
    typing has not done anything wrong -- except for the one rule that holds
    in both: a value under a field the form does not define is refused.
    """
    event = await _event_row(session, event_uuid)
    if not event:
        raise LogError("No such event.")
    if not getattr(user, "id", None):
        raise LogError("A draft belongs to somebody; this caller has no id.")

    existing = (await session.execute(text(
        "SELECT 1 FROM calendar_event_logs WHERE event_id = CAST(:i AS uuid)"
    ), {"i": event_uuid})).first()
    if existing:
        raise LogError(
            "This event has already been logged, and a submitted log cannot "
            "be rewritten. Ask an administrator if the record is wrong.")

    form = FORMS[form_key_for(event["title"], event["category"])]
    kpis = _check_kpis(form, payload.get("kpi_values"), strict=False)
    actions = _check_action_items(payload.get("action_items"))
    attendees = _check_attendees(payload.get("attendees"))
    held_on = _as_date_or_none(payload.get("held_on"))
    outcome = payload.get("outcome") or None
    if outcome and outcome not in OUTCOMES:
        raise LogError(f"{outcome!r} is not one of: {', '.join(OUTCOMES)}.")

    row = (await session.execute(text("""
        INSERT INTO calendar_event_log_drafts
            (event_id, held_on, actual_start, actual_end, outcome,
             attendance_count, attendees, summary, decisions, action_items,
             kpi_values, logged_by, logged_by_name)
        VALUES (CAST(:e AS uuid), :held, :start, :end, :outcome,
                :count, CAST(:attendees AS jsonb), :summary, :decisions,
                CAST(:actions AS jsonb), CAST(:kpis AS jsonb),
                CAST(:uid AS uuid), :uname)
        ON CONFLICT (event_id, logged_by) DO UPDATE SET
            held_on = EXCLUDED.held_on,
            actual_start = EXCLUDED.actual_start,
            actual_end = EXCLUDED.actual_end,
            outcome = EXCLUDED.outcome,
            attendance_count = EXCLUDED.attendance_count,
            attendees = EXCLUDED.attendees,
            summary = EXCLUDED.summary,
            decisions = EXCLUDED.decisions,
            action_items = EXCLUDED.action_items,
            kpi_values = EXCLUDED.kpi_values,
            updated_at = now()
        RETURNING id, updated_at
    """), {
        "e": event_uuid, "held": held_on,
        "start": _as_time_or_none(payload.get("actual_start")),
        "end": _as_time_or_none(payload.get("actual_end")),
        "outcome": outcome,
        "count": _as_int_or_none(payload.get("attendance_count"),
                                 "Attendance"),
        "attendees": json.dumps(attendees),
        "summary": (payload.get("summary") or None),
        "decisions": (payload.get("decisions") or None),
        "actions": json.dumps(actions),
        "kpis": json.dumps(kpis),
        "uid": str(user.id),
        "uname": (getattr(user, "full_name", None)
                  or getattr(user, "email", None)),
    })).mappings().first()

    return {"id": str(row["id"]), "saved_at": row["updated_at"],
            "fields_kept": len(kpis), "action_items": len(actions)}


async def discard_draft(session: AsyncSession, event_uuid: str, *,
                        user) -> dict:
    result = await session.execute(text(
        "DELETE FROM calendar_event_log_drafts"
        " WHERE event_id = CAST(:e AS uuid) AND logged_by = CAST(:u AS uuid)"),
        {"e": event_uuid, "u": str(user.id)})
    return {"discarded": result.rowcount or 0}


# ---------------------------------------------------------------------------
# Submit
# ---------------------------------------------------------------------------

async def submit_log(session: AsyncSession, event_uuid: str, *, payload: dict,
                     user, today: Optional[date] = None) -> dict:
    """Move a write-up into the append-only record.

    Everything is checked here and not at the draft stage, because this is the
    point after which it cannot be corrected.

    `today` is a parameter for the same reason `attention` has one: the whole
    2027 calendar is in the future as this is written, so a test that submits
    a log for a real seed event has to say when it is pretending to be. The
    API never passes it -- there is no route parameter for it -- so a caller
    cannot use it to backdate past the future check.
    """
    today = today or _today()
    event = await _event_row(session, event_uuid)
    if not event:
        raise LogError("No such event.")

    form_key = form_key_for(event["title"], event["category"])
    form = FORMS[form_key]

    held_on = _as_date_or_none(payload.get("held_on"))
    if not held_on:
        raise LogError("The date it was actually held is required.")
    if held_on > today:
        raise LogError(
            f"{held_on} is in the future. A log records what happened, so it "
            f"cannot be written before the event.")
    # A year's grace either side of the scheduled date. Wider than anybody
    # needs, and narrow enough to catch a mistyped year -- which is the error
    # that actually happens, and which would file this year's minutes under
    # 2026 where nobody looks.
    if abs((held_on - event["on_date"]).days) > 365:
        raise LogError(
            f"This event is scheduled for {event['on_date']} and you have "
            f"given {held_on}, which is more than a year away. Check the year.")

    outcome = payload.get("outcome")
    if outcome not in OUTCOMES:
        raise LogError(
            f"The outcome must be one of: {', '.join(OUTCOMES)}.")

    summary = (payload.get("summary") or "").strip()
    if not summary:
        raise LogError(
            "A summary is required. A log with figures and no words is not a "
            "record anybody can read later.")

    kpis = _check_kpis(form, payload.get("kpi_values"),
                       strict=outcome in ("held_as_planned",
                                          "held_with_changes"))
    actions = _check_action_items(payload.get("action_items"))
    attendees = _check_attendees(payload.get("attendees"))
    attachments = _check_attachments(payload.get("attachments"))

    # A postponed or cancelled event has nothing to measure, so the figures
    # are not demanded -- but the reason is.
    if outcome in ("postponed", "cancelled") and len(summary) < 10:
        raise LogError(
            "Say why it did not happen. That sentence is the whole value of "
            "this record.")

    if (form.get("requires_attachment") and not attachments
            and outcome in ("held_as_planned", "held_with_changes")):
        raise LogError(
            f"{form['attachment_label']} has to be attached before this can "
            f"be submitted. Upload it first, then submit.")

    row = (await session.execute(text("""
        INSERT INTO calendar_event_logs
            (event_id, held_on, actual_start, actual_end, outcome,
             attendance_count, attendees, summary, decisions, action_items,
             kpi_values, attachments, logged_by, logged_by_name)
        VALUES (CAST(:e AS uuid), :held, :start, :end, :outcome,
                :count, CAST(:attendees AS jsonb), :summary, :decisions,
                CAST(:actions AS jsonb), CAST(:kpis AS jsonb),
                CAST(:attach AS jsonb), CAST(:uid AS uuid), :uname)
        RETURNING id
    """), {
        "e": event_uuid, "held": held_on,
        "start": _as_time_or_none(payload.get("actual_start")),
        "end": _as_time_or_none(payload.get("actual_end")),
        "outcome": outcome,
        "count": _as_int_or_none(payload.get("attendance_count"),
                                 "Attendance"),
        "attendees": json.dumps(attendees),
        "summary": summary,
        "decisions": (payload.get("decisions") or None),
        "actions": json.dumps(actions),
        "kpis": json.dumps(kpis),
        "attach": json.dumps(attachments),
        "uid": str(getattr(user, "id", None)) if user else None,
        "uname": (getattr(user, "full_name", None)
                  or getattr(user, "email", None)) if user else None,
    })).mappings().first()
    log_id = str(row["id"])

    # Action items become rows of their own, so they can be found by owner
    # rather than only by reading the log they came out of.
    for item in actions:
        await session.execute(text("""
            INSERT INTO calendar_action_items
                (log_id, event_id, description, owner_role, owner_user_id,
                 due_on)
            VALUES (CAST(:l AS uuid), CAST(:e AS uuid), :d, :role,
                    CAST(:uid AS uuid), :due)
        """), {"l": log_id, "e": event_uuid, "d": item["description"],
               "role": item["owner_role"], "uid": item["owner_user_id"],
               "due": (date.fromisoformat(item["due_on"])
                       if item["due_on"] else None)})

    # The event is now held. A postponed or cancelled one keeps the status it
    # was given when it was moved or cancelled -- this log explains it, it
    # does not decide it.
    if outcome in ("held_as_planned", "held_with_changes"):
        await session.execute(text(
            "UPDATE calendar_events SET status = 'held', updated_at = now()"
            " WHERE id = CAST(:i AS uuid)"), {"i": event_uuid})

    # The author's own draft has served its purpose. Other people's drafts are
    # left alone: theirs is their note, and deleting it would take away work
    # they can still see was not used.
    if getattr(user, "id", None):
        await session.execute(text(
            "DELETE FROM calendar_event_log_drafts"
            " WHERE event_id = CAST(:e AS uuid)"
            "   AND logged_by = CAST(:u AS uuid)"),
            {"e": event_uuid, "u": str(user.id)})

    await _audit(session, action="log_submitted", user=user,
                 event_id=event_uuid, event_ref=event["event_id"],
                 after={"outcome": outcome, "held_on": held_on,
                        "form": form_key, "action_items": len(actions),
                        "figures_recorded": len(kpis)})

    return {"id": log_id, "event_id": event["event_id"], "outcome": outcome,
            "action_items_created": len(actions),
            "figures_recorded": len(kpis),
            "note": "This record cannot be edited. An approver may approve it."}


async def approve_log(session: AsyncSession, event_uuid: str, *, user,
                      note: Optional[str] = None) -> dict:
    """The only thing that may be added to a submitted log, and only once."""
    row = (await session.execute(text("""
        SELECT l.id, l.logged_by, l.approved_at, l.outcome, e.event_id
        FROM calendar_event_logs l
        JOIN calendar_events e ON e.id = l.event_id
        WHERE l.event_id = CAST(:i AS uuid)
    """), {"i": event_uuid})).mappings().first()
    if not row:
        raise LogError("There is no submitted log for this event.")
    if row["approved_at"]:
        raise LogError("That log has already been approved.")

    # Nobody approves their own write-up. The same rule the rest of this
    # application applies to a payment or a requisition.
    if (row["logged_by"] and getattr(user, "id", None)
            and str(row["logged_by"]) == str(user.id)):
        raise LogError(
            "You wrote this log, so you cannot also approve it. Somebody else "
            "has to.")

    await session.execute(text("""
        UPDATE calendar_event_logs
           SET approved_by = CAST(:u AS uuid),
               approved_by_name = :name,
               approved_at = now()
         WHERE id = :l
    """), {"u": str(user.id), "l": row["id"],
           "name": (getattr(user, "full_name", None)
                    or getattr(user, "email", None))})

    await _audit(session, action="log_approved", user=user,
                 event_id=event_uuid, event_ref=row["event_id"], reason=note)
    return {"event_id": row["event_id"], "approved": True}


# ---------------------------------------------------------------------------
# Moving and cancelling
# ---------------------------------------------------------------------------

async def move_event(session: AsyncSession, event_uuid: str, *, to: Any,
                     reason: str, user) -> dict:
    """Move an event, keeping its id and remembering where it came from."""
    event = await _event_row(session, event_uuid)
    if not event:
        raise LogError("No such event.")
    if event["status"] == "cancelled":
        raise LogError("That event is cancelled. Cancelled events are not "
                       "moved; schedule a new one.")

    new_date = _as_date_or_none(to)
    if not new_date:
        raise LogError("Give the new date as YYYY-MM-DD.")
    if new_date == event["on_date"]:
        raise LogError("That is the date it is already on.")

    reason = (reason or "").strip()
    if len(reason) < 5:
        raise LogError(
            "A move needs a reason. Somebody will ask in six months why this "
            "did not happen when it was meant to.")

    clash = (await session.execute(text("""
        SELECT name, confirmed FROM calendar_holidays WHERE on_date = :d
    """), {"d": new_date})).mappings().first()
    blocked = (await session.execute(text("""
        SELECT name FROM calendar_blackouts
        WHERE blocks_all AND :d BETWEEN starts_on AND ends_on
    """), {"d": new_date})).mappings().first()

    # A warning, not a refusal. Moving a meeting onto a public holiday is
    # almost certainly a mistake, and occasionally it is a deliberate
    # decision somebody senior has taken. Recording that they were told is
    # the useful behaviour; refusing it would get worked around.
    warnings = []
    if clash:
        warnings.append(
            f"{new_date} is {clash['name']}"
            + ("" if clash["confirmed"] else " (not yet confirmed)") + ".")
    if blocked:
        warnings.append(f"{new_date} is inside: {blocked['name']}.")
    if new_date.isoweekday() == 7:
        warnings.append("That is a Sunday.")
    elif new_date.isoweekday() == 6 and not event.get("allow_weekend"):
        warnings.append("That is a Saturday, and this event is not one of "
                        "the weekend ones.")

    await session.execute(text("""
        UPDATE calendar_events
           SET on_date = :d,
               original_date = COALESCE(original_date, :was),
               move_reason = :why,
               moved_at = now(),
               moved_by = CAST(:u AS uuid),
               status = CASE WHEN status = 'scheduled' THEN 'moved'
                             ELSE status END,
               updated_at = now()
         WHERE id = CAST(:i AS uuid)
    """), {"d": new_date, "was": event["on_date"], "why": reason,
           "u": str(getattr(user, "id", None)) if user else None,
           "i": event_uuid})

    await _audit(session, action="event_moved", user=user,
                 event_id=event_uuid, event_ref=event["event_id"],
                 reason=reason,
                 before={"on_date": event["on_date"]},
                 after={"on_date": new_date, "warnings": warnings})

    return {"event_id": event["event_id"], "from": event["on_date"],
            "to": new_date, "warnings": warnings,
            "note": "The event keeps its id and remembers the date it came "
                    "from."}


async def cancel_event(session: AsyncSession, event_uuid: str, *, reason: str,
                       user) -> dict:
    event = await _event_row(session, event_uuid)
    if not event:
        raise LogError("No such event.")
    if event["status"] == "cancelled":
        raise LogError("That event is already cancelled.")

    reason = (reason or "").strip()
    if len(reason) < 5:
        raise LogError("A cancellation needs a reason.")

    await session.execute(text("""
        UPDATE calendar_events
           SET status = 'cancelled', cancel_reason = :why, updated_at = now()
         WHERE id = CAST(:i AS uuid)
    """), {"why": reason, "i": event_uuid})

    await _audit(session, action="event_cancelled", user=user,
                 event_id=event_uuid, event_ref=event["event_id"],
                 reason=reason, before={"status": event["status"]},
                 after={"status": "cancelled"})

    # Who should be told. Returned rather than sent: there is no
    # per-person notification service in this application, so the honest
    # thing is to hand back the list and let the screen show it.
    roles = [r for r in [event.get("lead_role")] if r]
    if event.get("participant_roles"):
        roles += [part.strip() for part
                  in str(event["participant_roles"]).split(",")
                  if part.strip()]
    holders = [dict(r) for r in (await session.execute(text("""
        SELECT DISTINCT u.full_name, u.email, r.name AS role
        FROM calendar_roles r
        JOIN calendar_role_members m
             ON m.role_id = r.id AND m.ended_at IS NULL
        JOIN users u ON u.id = m.user_id
        WHERE r.name = ANY(:names)
    """), {"names": roles})).mappings().all()] if roles else []

    return {"event_id": event["event_id"], "cancelled": True,
            "tell_these_people": holders,
            "roles_named": roles,
            "note": ("Nobody has been messaged. This application has no "
                     "per-person notification service, so these are the "
                     "people to tell." if roles else
                     "This event names no roles, so there is nobody to tell.")}


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

async def action_items(session: AsyncSession, *, user=None,
                       mine_only: bool = False,
                       status: str = "open",
                       today: Optional[date] = None) -> dict:
    """What is outstanding. Mine, or everybody's."""
    if status not in ("open", "done", "dropped", "all"):
        raise LogError("Status must be open, done, dropped or all.")

    roles: list[str] = []
    if user is not None and getattr(user, "id", None):
        roles = [r[0] for r in (await session.execute(text("""
            SELECT r.name FROM calendar_roles r
            JOIN calendar_role_members m
                 ON m.role_id = r.id AND m.ended_at IS NULL
            WHERE m.user_id = CAST(:u AS uuid)
        """), {"u": str(user.id)})).all()]

    rows = (await session.execute(text("""
        SELECT a.id, a.description, a.owner_role, a.owner_user_id, a.due_on,
               a.status, a.closed_at, a.closed_note, a.created_at,
               u.full_name AS owner_name,
               a.event_id AS event_uuid,
               e.event_id, e.title AS event_title, e.on_date AS event_date,
               e.category
        FROM calendar_action_items a
        JOIN calendar_events e ON e.id = a.event_id
        LEFT JOIN users u ON u.id = a.owner_user_id
        WHERE (CAST(:status AS text) = 'all' OR a.status = CAST(:status AS text))
          AND (NOT :mine
               OR a.owner_user_id = CAST(:uid AS uuid)
               OR a.owner_role = ANY(:roles))
        ORDER BY a.due_on NULLS LAST, a.created_at
    """), {"status": status, "mine": bool(mine_only),
           "uid": str(user.id) if (user and getattr(user, "id", None))
                  else None,
           "roles": roles or [""]})).mappings().all()

    today = today or _today()
    items = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        item["event_uuid"] = str(item["event_uuid"])
        item["owner_user_id"] = (str(item["owner_user_id"])
                                 if item["owner_user_id"] else None)
        item["overdue"] = bool(item["due_on"] and item["status"] == "open"
                               and item["due_on"] < today)
        item["unassigned"] = not (item["owner_user_id"] or item["owner_role"])
        items.append(item)

    return {
        "items": items,
        "open": sum(1 for i in items if i["status"] == "open"),
        "overdue": sum(1 for i in items if i["overdue"]),
        "unassigned": sum(1 for i in items if i["unassigned"]),
        "my_roles": roles,
        "today": today,
    }


async def close_action_item(session: AsyncSession, item_id: str, *,
                            status: str, note: Optional[str], user) -> dict:
    if status not in ("done", "dropped"):
        raise LogError("An action item is closed as done or dropped.")

    row = (await session.execute(text(
        "SELECT id, description, status FROM calendar_action_items"
        " WHERE id = CAST(:i AS uuid)"), {"i": item_id})).mappings().first()
    if not row:
        raise LogError("No such action item.")
    if row["status"] != "open":
        raise LogError(f"That item is already {row['status']}.")
    if status == "dropped" and not (note or "").strip():
        raise LogError(
            "Say why it is being dropped. An item that quietly disappears is "
            "the reason nobody trusts an action list.")

    await session.execute(text("""
        UPDATE calendar_action_items
           SET status = :s, closed_at = now(), closed_by = CAST(:u AS uuid),
               closed_note = :note
         WHERE id = CAST(:i AS uuid)
    """), {"s": status, "u": str(getattr(user, "id", None)) if user else None,
           "note": (note or None), "i": item_id})

    await _audit(session, action=f"action_item_{status}", user=user,
                 reason=note, before={"description": row["description"]})
    return {"id": item_id, "status": status}


# ---------------------------------------------------------------------------
# What needs attention -- computed, never stored
# ---------------------------------------------------------------------------

async def attention(session: AsyncSession, *, user=None, days: int = 7,
                    today: Optional[date] = None) -> dict:
    """Due, overdue and unlogged, worked out from the events each time.

    This is the whole of the reminder system, by the owner's decision: no
    notifications table and no scheduler. Everything here is a question asked
    of the events, so it cannot go stale and there is nothing to re-run after
    a deploy.
    """
    today = today or _today()
    horizon = today + timedelta(days=days)

    coming = await events_between(session, start=today, end=horizon)
    coming = [e for e in coming if e["status"] != "cancelled"]

    unlogged = [dict(r) for r in (await session.execute(text("""
        SELECT e.id, e.event_id, e.title, e.on_date, e.end_time, e.category,
               e.department, e.lead_role, e.is_major, e.status,
               (:today - e.on_date) AS days_late
        FROM calendar_events e
        WHERE e.on_date < :today
          AND e.status NOT IN ('cancelled', 'held')
          AND NOT EXISTS (SELECT 1 FROM calendar_event_logs l
                           WHERE l.event_id = e.id)
        ORDER BY e.is_major DESC, e.on_date
    """), {"today": today})).mappings().all()]
    for item in unlogged:
        item["id"] = str(item["id"])

    # Three days late and still unlogged is the point at which the rules say
    # the MD is told. Nothing sends that message; the figure is surfaced so
    # whoever opens the screen can see it.
    escalate = [u for u in unlogged if (u["days_late"] or 0) >= 3]

    awaiting = [dict(r) for r in (await session.execute(text("""
        SELECT l.id, e.event_id, e.title, l.held_on, l.outcome,
               l.logged_by_name, l.logged_at
        FROM calendar_event_logs l
        JOIN calendar_events e ON e.id = l.event_id
        WHERE l.approved_at IS NULL
        ORDER BY l.logged_at
    """))).mappings().all()]
    for item in awaiting:
        item["id"] = str(item["id"])

    actions = await action_items(session, user=user, mine_only=False,
                                 status="open", today=today)

    return {
        "today": today,
        "horizon_days": days,
        "due_soon": coming,
        "unlogged": unlogged,
        "escalate_to_md": escalate,
        "awaiting_approval": awaiting,
        "action_items_open": actions["open"],
        "action_items_overdue": actions["overdue"],
        "action_items_unassigned": actions["unassigned"],
        "counts": {
            "due_soon": len(coming),
            "unlogged": len(unlogged),
            "escalate_to_md": len(escalate),
            "awaiting_approval": len(awaiting),
        },
        "note": ("Worked out from the events every time this is asked. "
                 "Nothing is stored and nothing runs on a timetable, so "
                 "none of these figures can be out of date."),
        "timezone": TIMEZONE,
    }


# ---------------------------------------------------------------------------
# Small coercions
# ---------------------------------------------------------------------------

def _as_date_or_none(value) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise LogError(f"{value!r} is not a date. Use YYYY-MM-DD.")


def _as_time_or_none(value) -> Optional[time]:
    if value in (None, ""):
        return None
    if isinstance(value, time):
        return value
    try:
        return time.fromisoformat(str(value)[:8])
    except ValueError:
        raise LogError(f"{value!r} is not a time. Use HH:MM.")


def _as_int_or_none(value, label: str) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        number = int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        raise LogError(f"{label} must be a whole number.")
    if number < 0:
        raise LogError(f"{label} cannot be negative.")
    return number


def _check_attachments(items: Any) -> list[dict]:
    """Attachment metadata as stored on the log.

    The bytes are on disk, written by the upload route. This only carries what
    is needed to find and name them again, and it refuses anything else so a
    caller cannot invent a path.
    """
    if items is None:
        return []
    if not isinstance(items, list):
        raise LogError("The attachments must be sent as a list.")
    if len(items) > 20:
        raise LogError("That is more than 20 attachments for one event.")

    clean = []
    for item in items:
        if not isinstance(item, dict):
            raise LogError("Each attachment must name a stored file.")
        token = str(item.get("token") or "").strip()
        name = str(item.get("filename") or "").strip()
        if not token or not name:
            raise LogError(
                "An attachment has to come from the upload step, which "
                "returns a token. Upload the file first.")
        clean.append({
            "token": token,
            "filename": name[:200],
            "content_type": str(item.get("content_type") or "")[:100],
            "size": _as_int_or_none(item.get("size"), "Attachment size"),
        })
    return clean
