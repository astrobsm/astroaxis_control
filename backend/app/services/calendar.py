"""The company calendar: importing a year, and reading it back.

THE IMPORT IS IDEMPOTENT BY DATABASE CONSTRAINT
===============================================
`calendar_events.event_id` is UNIQUE and every insert is an
`ON CONFLICT (event_id) DO UPDATE`. Re-importing the 2027 seed changes
nothing and creates nothing; correcting the source file and re-importing
applies exactly the corrections. The idempotence is the constraint, not a
"does it already exist" check in Python that two concurrent imports would
both pass.

That matters here more than usual. These rows are referenced by minutes and
by output records -- "see BSM27-0123" -- so a re-import that allocated new
ids would break references in documents this application cannot see.

WHAT IS IMPORTED, AND WHAT IS NOT
=================================
From bonnesante_2027_calendar.json: the year, 21 holidays, 2 closures, 3
observances, 9 daily-routine TEMPLATES and 565 dated events. The JSON is a
superset of the two CSVs, so it is the single source and the CSVs are
alternates for anybody who wants to read them in a spreadsheet.

The .ics is NOT imported. It is offered as a download, because an .ics is a
rendering of the calendar for somebody's phone, not a record of it: it has no
event ids, no leads, no output records, and importing from it would silently
discard most of what each event means.

ROLES ARE RESOLVED, PARTICIPANTS ARE NOT
========================================
The seed names 13 lead roles -- "Managing Director" leads 120 events,
"Production Supervisor" 119, "Store Keeper" 76 -- and NONE of them is a user
account or a staff position in this application. So the import creates a
`calendar_roles` row for each, and an admin maps named users to them.
`unassigned_roles()` reports which are still empty and how many events hang
off each, because a calendar that notifies nobody must say so.

Participant strings are stored as the seed wrote them and never resolved.
There are 38 variants of them, inconsistent ones ("Sales lead", "sales reps",
"Sales reps", "sales team") and several that are not staff at all:
"Pest-control contractor", "Shareholders", "key customers", "students".
Normalising those into roles would be inventing an org chart nobody approved.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.calendar_holidays import blocks_major_for

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "calendar"
SEED_JSON = DATA_DIR / "bonnesante_2027_calendar.json"
SEED_ICS = DATA_DIR / "bonnesante_2027.ics"

# Africa/Lagos is WAT, UTC+1, and has no daylight saving. Every date in this
# module is a plain date in that zone; nothing here is stored as an instant,
# so there is no conversion to get wrong.
TIMEZONE = "Africa/Lagos"

CATEGORIES = (
    "Governance", "Quality", "Inventory", "Training", "Sales", "Marketing",
    "Logistics", "Finance", "People", "Safety", "Customers", "Facility",
    "Academic", "Outreach", "Planning",
)

CADENCES = ("daily", "weekly", "monthly", "quarterly", "annual")

EVENT_STATUSES = ("scheduled", "moved", "held", "cancelled", "overdue_log")

OUTCOMES = ("held_as_planned", "held_with_changes", "postponed", "cancelled")

HOLIDAY_KINDS = ("public_holiday", "election", "observance")

# A PREP event prepares for another one: the board pack goes out 7 days
# before the board meeting, the seminar planning meeting 3 weeks before the
# seminar. It is never major, however important the thing it prepares for --
# circulating a document does not stop a company.
#
# This exclusion is load-bearing. The first version of this module matched
# "board meeting" as a substring, which caught "Board pack circulated (Q1
# Board meeting)" and MISSED "Q1 Board of Directors meeting" -- exactly
# backwards. Four document-circulation tasks were treated as unmovable and
# the four actual board meetings were not protected by any conflict rule.
PREP_PREFIXES = ("Board pack circulated", "Planning meeting:")

# A major event carries a weight the conflict rules respect: it may not land
# in Holy Week, within two working days of an election, or on a day another
# major event with the same lead already occupies. The seed has no is_major
# column, so it is derived from the title.
#
# These phrases are the brief's own vocabulary, and they were checked against
# all 565 rows rather than guessed: they mark 37 events -- 4 Board of
# Directors meetings, 1 year-end board meeting, 1 AGM, 4 academic seminars,
# 4 community outreaches, 4 internal GMP audits, 1 GMP self-inspection,
# 4 mock recalls, 13 stock counts and the financial year end. A test pins
# every one of those counts, so a phrase that stops matching is a failure
# rather than a quietly unprotected board meeting.
#
# Deliberately NOT major: "Supplier evaluation", "Customer satisfaction
# survey opens", monthly training. They are real work, but they do not take a
# day off a company, and treating them as major would make the same-day
# conflict rule fire constantly and be switched off.
MAJOR_TITLES = (
    "board of directors meeting", "year-end board meeting",
    "annual general meeting", "academic seminar", "outreach",
    "gmp audit", "gmp self-inspection", "mock recall", "stock count",
    "financial year end",
)

# Roles the calendar names that can never be a user of this application.
EXTERNAL_ROLES = (
    "Pest-control contractor", "External auditor", "Auditor from another "
    "department", "Accredited calibration provider", "Shareholders",
    "key customers", "students", "external consultant if available",
)


class SeedMissing(RuntimeError):
    """The seed file is not on disk -- a deploy left it behind."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

# Africa/Lagos is UTC+1 all year and has never observed DST, so the offset is
# written out rather than read from the system zone database: the container
# runs in UTC, and "today" meaning the wrong day for the first hour after
# midnight is exactly the kind of bug nobody notices until a log is late.
WAT = timezone(timedelta(hours=1))


def _today() -> date:
    return datetime.now(WAT).date()


def _as_date(value) -> Optional[date]:
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(str(value).strip()[:10])


def _as_time(value) -> Optional[time]:
    if not value:
        return None
    if isinstance(value, time):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    parts = raw.split(":")
    return time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)


def _is_prep(title: str) -> bool:
    return (title or "").startswith(PREP_PREFIXES)


def _is_major(title: str, category: str) -> bool:
    if _is_prep(title):
        return False
    return any(word in (title or "").lower() for word in MAJOR_TITLES)


def _split_roles(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        items = value
    else:
        items = str(value).replace(";", ",").split(",")
    return [p.strip() for p in items if p and p.strip()]


def load_seed() -> dict:
    """Read the 2027 seed off disk."""
    if not SEED_JSON.exists():
        raise SeedMissing(
            f"{SEED_JSON.name} is not in app/data/calendar/. It travels in "
            "deploy.ps1's file manifest -- if a deploy dropped it, the "
            "calendar cannot be imported until it is back.")
    with SEED_JSON.open(encoding="utf-8") as handle:
        return json.load(handle)


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------

async def import_seed(session: AsyncSession, *, user=None,
                      publish: bool = False) -> dict:
    """Import (or re-import) the 2027 calendar. Safe to run repeatedly.

    Returns what it found and what it changed, counted separately: a second
    run should report the same totals with zero created, and a test asserts
    exactly that.
    """
    seed = load_seed()
    year = int(seed["calendar_year"])
    fy = seed.get("financial_year") or {}

    # FY2027 is given as a label plus a start; the seed states 21 Dec - 20 Dec.
    fy_label = fy.get(f"FY{year}") or ""
    fy_start, fy_end = _financial_year(year, fy_label)

    closures = seed.get("closures") or []
    closure = next((c for c in closures if "closure" in (c.get("name") or "").lower()),
                   closures[0] if closures else None)

    events = seed.get("events") or []
    routines = seed.get("daily_routines") or []
    holidays = seed.get("holidays") or []
    observances = seed.get("observances") or []

    year_row = (await session.execute(text("""
        INSERT INTO calendar_years
            (year, fy_start, fy_end, year_opens_on, closure_start,
             closure_end, resumes_on, status, source, notes)
        VALUES (:y, :fs, :fe, :opens, :cs, :ce, :res, :status, 'seed_2027',
                :notes)
        ON CONFLICT (year) DO UPDATE SET
            fy_start = :fs, fy_end = :fe, year_opens_on = :opens,
            closure_start = :cs, closure_end = :ce, resumes_on = :res,
            notes = :notes, updated_at = now()
        RETURNING id, (xmax = 0) AS inserted
    """), {
        "y": year, "fs": fy_start, "fe": fy_end,
        "opens": _first_working_day(date(year, 1, 1), holidays),
        "cs": _as_date(closure.get("start")) if closure else None,
        "ce": _as_date(closure.get("end")) if closure else None,
        "res": _resumes_on(closure),
        "status": "published" if publish else "draft",
        "notes": seed.get("notes"),
    })).mappings().first()
    year_id = str(year_row["id"])

    counts = {
        "year": year,
        "holidays": {"seen": 0, "created": 0},
        "blackouts": {"seen": 0, "created": 0},
        "templates": {"seen": 0, "created": 0},
        "events": {"seen": 0, "created": 0},
        "roles": {"seen": 0, "created": 0},
    }

    # --- holidays, elections and observances -------------------------------
    for item in holidays:
        created = await _upsert_holiday(session, year_id=year_id, item=item)
        counts["holidays"]["seen"] += 1
        counts["holidays"]["created"] += int(created)
    for item in observances:
        # An observance given as a span (Holy Week) is a blackout, not a day.
        created = await _upsert_blackout(
            session, year_id=year_id, item=item, kind="observance",
            blocks_major=blocks_major_for(item.get("name") or "",
                                          "observance"))
        counts["blackouts"]["seen"] += 1
        counts["blackouts"]["created"] += int(created)
    for item in closures:
        created = await _upsert_blackout(
            session, year_id=year_id, item=item, kind="closure")
        counts["blackouts"]["seen"] += 1
        counts["blackouts"]["created"] += int(created)

    # --- roles -------------------------------------------------------------
    role_names: set[str] = set()
    for item in events:
        if item.get("lead"):
            role_names.add(str(item["lead"]).strip())
    for item in routines:
        if item.get("lead"):
            role_names.add(str(item["lead"]).strip())
    for name in sorted(role_names):
        created = await _upsert_role(session, name=name)
        counts["roles"]["seen"] += 1
        counts["roles"]["created"] += int(created)

    # --- the 9 daily routines, as templates only ---------------------------
    # They are templates and NOT 2,340 dated rows. A routine that happens
    # every working day is a rule; writing it out as rows would bury the 565
    # real events under it and make every month view unreadable.
    for index, item in enumerate(routines, start=1):
        created = await _upsert_template(session, item=item, seq=index,
                                         year=year)
        counts["templates"]["seen"] += 1
        counts["templates"]["created"] += int(created)

    # --- the dated events --------------------------------------------------
    for item in events:
        created = await _upsert_event(session, year_id=year_id, item=item)
        counts["events"]["seen"] += 1
        counts["events"]["created"] += int(created)

    # --- preparation links -------------------------------------------------
    # Done after the events, because a board pack can only be joined to its
    # meeting once the meeting is a row.
    counts["prep_links"] = await _link_prep_events(session, year_id=year_id)

    await _audit(session, action="seed_imported", user=user, reason=None,
                 after={"year": year, **{k: v for k, v in counts.items()
                                         if isinstance(v, dict)}})
    await session.commit()

    counts["unassigned_roles"] = await unassigned_roles(session)
    counts["note"] = (
        f"{counts['events']['seen']} dated events and "
        f"{counts['templates']['seen']} daily routine templates. "
        "Re-running this changes nothing: events are matched on event_id.")
    return counts


async def _link_prep_events(session: AsyncSession, *, year_id: str) -> dict:
    """Join each preparation task to the event it prepares for.

    The seed states the relationship only in the title -- "Board pack
    circulated (Q1 Board meeting)", "Planning meeting: Quarterly academic
    seminar on wound care (Q1)" -- so it is resolved once, here, into a
    foreign key. After that the drawer, the conflict rules and next year's
    generator all read the same link, and renaming either event keeps it.

    A prep task whose parent cannot be identified is left UNLINKED and
    reported. Guessing would attach a board pack to the wrong meeting, and a
    wrong link is worse than a missing one: the first is believed.
    """
    rows = (await session.execute(text("""
        SELECT id, event_id, title, on_date
        FROM calendar_events
        WHERE calendar_year_id = CAST(:y AS uuid)
        ORDER BY on_date
    """), {"y": year_id})).mappings().all()

    linked, unlinked = 0, []
    for prep in rows:
        title = prep["title"] or ""
        if not _is_prep(title):
            continue

        parent = None
        if title.startswith("Planning meeting:"):
            # The parent's title is written out in full after the colon, so
            # this is an equality match and not a guess.
            target = title.split(":", 1)[1].strip()
            parent = (await session.execute(text("""
                SELECT id FROM calendar_events
                WHERE calendar_year_id = CAST(:y AS uuid)
                  AND title = :t AND on_date > :d
                ORDER BY on_date LIMIT 1
            """), {"y": year_id, "t": target,
                   "d": prep["on_date"]})).scalar()
        else:
            # "Board pack circulated (Q1 Board meeting)" -> the next
            # event after it whose title begins with that quarter's own
            # name: "Q1 Board of Directors meeting". What keeps this off
            # the other packs is that a pack's title begins "Board pack
            # circulated", so the pattern cannot match one. is_major and
            # the 60-day limit narrow it further; neither is load-bearing
            # today, and both would be if a pack were ever renamed.
            token = ""
            if "(" in title and ")" in title:
                token = title[title.index("(") + 1:title.rindex(")")].strip()
            token = token.replace(" meeting", "").replace(" Board", "").strip()
            pattern = f"{token} Board%" if token else None
            if pattern:
                parent = (await session.execute(text("""
                    SELECT id FROM calendar_events
                    WHERE calendar_year_id = CAST(:y AS uuid)
                      AND is_major
                      AND title ILIKE :pat
                      AND on_date > :d
                      AND on_date <= :limit
                    ORDER BY on_date LIMIT 1
                """), {"y": year_id, "pat": pattern, "d": prep["on_date"],
                       "limit": prep["on_date"] + timedelta(days=60)})).scalar()

        if parent:
            await session.execute(text(
                "UPDATE calendar_events SET prepares_for_id = CAST(:p AS uuid)"
                " WHERE id = :i AND prepares_for_id IS DISTINCT FROM"
                "       CAST(:p AS uuid)"),
                {"p": str(parent), "i": prep["id"]})
            linked += 1
        else:
            unlinked.append({"event_id": prep["event_id"],
                             "title": title})

    return {"seen": linked + len(unlinked), "linked": linked,
            "unlinked": unlinked}


def _financial_year(year: int, label: str) -> tuple[date, date]:
    """21 December to 20 December. FY2027 began 21 Dec 2026."""
    # Parsed from the label when it is given in the seed, so a company that
    # changes its year end does not need a code change -- but the fallback is
    # the stated rule rather than a guess.
    for sep in (" - ", " to ", "-"):
        if sep in (label or ""):
            left, _, right = label.partition(sep)
            try:
                return _as_date(left), _as_date(right)
            except (ValueError, TypeError):
                break
    return date(year - 1, 12, 21), date(year, 12, 20)


def _resumes_on(closure) -> Optional[date]:
    if not closure:
        return None
    end = _as_date(closure.get("end"))
    if not end:
        return None
    # The closure ends on the last closed day; work resumes the day after,
    # and the seed's closure already runs to the last non-working day.
    return end + timedelta(days=1)


def _first_working_day(from_date: date, holidays: list) -> date:
    blocked = {_as_date(h.get("date")) for h in holidays
               if (h.get("type") or "") != "observance"}
    day = from_date
    while day.weekday() >= 5 or day in blocked:
        day += timedelta(days=1)
    return day


async def _upsert_holiday(session: AsyncSession, *, year_id: str,
                          item: dict, source: str = "seed_2027") -> bool:
    kind = (item.get("type") or "public_holiday").strip()
    if kind not in HOLIDAY_KINDS:
        kind = "public_holiday"
    # "estimated" in the seed means the Federal Government has not declared
    # it. Every Islamic date and every weekend substitute arrives this way,
    # and the calendar must show them as unconfirmed rather than as fact.
    confirmed = str(item.get("confirmed", "yes")).strip().lower() in (
        "yes", "true", "1")
    row = (await session.execute(text("""
        INSERT INTO calendar_holidays
            (calendar_year_id, on_date, name, kind, confirmed, source)
        VALUES (:y, :d, :n, :k, :c, :src)
        ON CONFLICT (calendar_year_id, on_date, name) DO UPDATE SET
            kind = :k, confirmed = :c, source = :src
        RETURNING (xmax = 0) AS inserted
    """), {"y": year_id, "d": _as_date(item.get("date")),
           "n": item.get("name"), "k": kind, "src": source,
           "c": confirmed})).mappings().first()
    return bool(row["inserted"])


async def _upsert_blackout(session: AsyncSession, *, year_id: str,
                           item: dict, kind: str,
                           blocks_major: Optional[bool] = None) -> bool:
    row = (await session.execute(text("""
        INSERT INTO calendar_blackouts
            (calendar_year_id, starts_on, ends_on, name, kind,
             blocks_major, blocks_all)
        VALUES (:y, :s, :e, :n, :k, :major, :all)
        ON CONFLICT (calendar_year_id, starts_on, name) DO UPDATE SET
            ends_on = :e, kind = :k, blocks_all = :all,
            blocks_major = :major
        RETURNING (xmax = 0) AS inserted
    """), {"y": year_id, "s": _as_date(item.get("start")),
           "e": _as_date(item.get("end")), "n": item.get("name"),
           "k": kind, "all": kind == "closure",
           "major": True if blocks_major is None else bool(blocks_major),
           })).mappings().first()
    return bool(row["inserted"])


async def _upsert_role(session: AsyncSession, *, name: str) -> bool:
    row = (await session.execute(text("""
        INSERT INTO calendar_roles (name, is_external)
        VALUES (:n, :ext)
        ON CONFLICT (name) DO UPDATE SET is_external = :ext
        RETURNING (xmax = 0) AS inserted
    """), {"n": name,
           "ext": name in EXTERNAL_ROLES})).mappings().first()
    return bool(row["inserted"])


async def _upsert_template(session: AsyncSession, *, item: dict, seq: int,
                           year: int) -> bool:
    title = item.get("title") or f"Daily routine {seq}"
    code = f"BSM{str(year)[2:]}-DAILY-{seq:02d}"
    row = (await session.execute(text("""
        INSERT INTO calendar_event_templates
            (code, title, category, department, cadence, recurrence_rule,
             start_time, end_time, lead_role, participant_roles,
             output_record, is_major, allow_weekend, move_policy,
             skip_dates)
        VALUES (:code, :title, :cat, :dept, 'daily', :rule, :st, :et,
                :lead, :parts, :out, FALSE, FALSE, 'none',
                CAST(:skip AS JSONB))
        ON CONFLICT (code) DO UPDATE SET
            title = :title, category = :cat, department = :dept,
            recurrence_rule = :rule, start_time = :st, end_time = :et,
            lead_role = :lead, participant_roles = :parts,
            output_record = :out, skip_dates = CAST(:skip AS JSONB),
            updated_at = now()
        RETURNING (xmax = 0) AS inserted
    """), {
        "code": code, "title": title,
        "cat": item.get("category") or "Quality",
        "dept": item.get("department"),
        "rule": item.get("recurrence"),
        "st": _as_time(item.get("start_time")),
        "et": _as_time(item.get("end_time")),
        "lead": item.get("lead"),
        "parts": ", ".join(_split_roles(item.get("participants"))) or None,
        "out": item.get("output_record"),
        "skip": json.dumps(item.get("skip_dates") or []),
    })).mappings().first()
    return bool(row["inserted"])


async def _upsert_event(session: AsyncSession, *, year_id: str,
                        item: dict) -> bool:
    category = (item.get("category") or "").strip()
    title = item.get("title") or ""
    status = (item.get("status") or "scheduled").strip()
    if status not in EVENT_STATUSES:
        status = "scheduled"
    on_date = _as_date(item.get("date"))
    allow_weekend = bool(on_date and on_date.weekday() >= 5)

    row = (await session.execute(text("""
        INSERT INTO calendar_events
            (event_id, calendar_year_id, on_date, start_time, end_time,
             title, category, department, cadence, lead_role,
             participant_roles, output_record, notes, status, is_major,
             allow_weekend)
        VALUES (:eid, :y, :d, :st, :et, :title, :cat, :dept, :cad, :lead,
                :parts, :out, :notes, :status, :major, :weekend)
        ON CONFLICT (event_id) DO UPDATE SET
            calendar_year_id = :y, on_date = :d, start_time = :st,
            end_time = :et, title = :title, category = :cat,
            department = :dept, cadence = :cad, lead_role = :lead,
            participant_roles = :parts, output_record = :out,
            notes = :notes, is_major = :major, allow_weekend = :weekend,
            updated_at = now()
        RETURNING (xmax = 0) AS inserted
    """), {
        "eid": item.get("event_id"), "y": year_id, "d": on_date,
        "st": _as_time(item.get("start_time")),
        "et": _as_time(item.get("end_time")),
        "title": title, "cat": category or "Governance",
        "dept": item.get("department"),
        "cad": (item.get("cadence") or "").strip() or None,
        "lead": item.get("lead"),
        "parts": ", ".join(_split_roles(item.get("participants"))) or None,
        "out": item.get("output_record"),
        "notes": item.get("notes"),
        "status": status,
        "major": _is_major(title, category),
        "weekend": allow_weekend,
    })).mappings().first()
    return bool(row["inserted"])


# ---------------------------------------------------------------------------
# Reading it back
# ---------------------------------------------------------------------------

async def unassigned_roles(session: AsyncSession) -> list[dict]:
    """Roles with no live member, and how many events hang off each.

    This is the number that decides whether the calendar reaches anybody.
    It is returned by the import and shown at the top of the module, because
    "the QC Officer will be reminded" is false until somebody is the QC
    Officer, and nothing else on screen would reveal that.
    """
    rows = (await session.execute(text("""
        SELECT r.name, r.is_external,
               (SELECT count(*) FROM calendar_events e
                 WHERE e.lead_role = r.name) AS leads_events
        FROM calendar_roles r
        WHERE r.active
          -- An outside party is not a vacancy. "Pest-control
          -- contractor" has no login to be given and never will, so
          -- listing it among the real gaps would make the warning at
          -- the top of the module something people learn to ignore.
          AND NOT r.is_external
          AND NOT EXISTS (
              SELECT 1 FROM calendar_role_members m
               WHERE m.role_id = r.id AND m.ended_at IS NULL)
        ORDER BY 3 DESC, r.name
    """))).mappings().all()
    return [dict(r) for r in rows]


async def year_summary(session: AsyncSession, *, year: int) -> Optional[dict]:
    row = (await session.execute(text("""
        SELECT y.id, y.year, y.fy_start, y.fy_end, y.year_opens_on,
               y.closure_start, y.closure_end, y.resumes_on, y.status,
               y.source, y.notes,
               (SELECT count(*) FROM calendar_events e
                 WHERE e.calendar_year_id = y.id) AS events,
               (SELECT count(*) FROM calendar_holidays h
                 WHERE h.calendar_year_id = y.id) AS holidays,
               (SELECT count(*) FROM calendar_holidays h
                 WHERE h.calendar_year_id = y.id AND NOT h.confirmed)
                 AS unconfirmed_holidays,
               (SELECT count(*) FROM calendar_blackouts b
                 WHERE b.calendar_year_id = y.id) AS blackouts
        FROM calendar_years y WHERE y.year = :y
    """), {"y": year})).mappings().first()
    if not row:
        return None
    out = dict(row)
    out["id"] = str(out["id"])
    out["timezone"] = TIMEZONE
    out["templates"] = (await session.execute(text(
        "SELECT count(*) FROM calendar_event_templates"
        " WHERE cadence = 'daily' AND active"))).scalar() or 0
    if out["unconfirmed_holidays"]:
        out["holiday_note"] = (
            f"{out['unconfirmed_holidays']} of {out['holidays']} dates are "
            "NOT confirmed -- Islamic holidays and weekend substitutes are "
            "estimates until the Federal Government declares them. Events "
            "placed around them may still move.")
    return out


async def events_between(session: AsyncSession, *, start: date, end: date,
                         category: Optional[str] = None,
                         department: Optional[str] = None,
                         status: Optional[str] = None) -> list[dict]:
    """Dated events in a window. Daily routines are NOT included.

    Every filter is CAST: a bare `:p IS NULL` cannot be typed by asyncpg and
    fails with "could not determine data type of parameter $1" for every
    type, with a value or without.
    """
    rows = (await session.execute(text("""
        SELECT e.id, e.event_id, e.on_date, e.start_time, e.end_time,
               e.title, e.category, e.department, e.cadence, e.lead_role,
               e.lead_user_id, e.participant_roles, e.output_record,
               e.venue, e.notes, e.status, e.original_date, e.move_reason,
               e.is_major, e.allow_weekend, e.prepares_for_id,
               u.full_name AS lead_user_name,
               EXISTS (SELECT 1 FROM calendar_event_logs l
                        WHERE l.event_id = e.id) AS logged
        FROM calendar_events e
        LEFT JOIN users u ON u.id = e.lead_user_id
        WHERE e.on_date BETWEEN :start AND :end
          AND (CAST(:cat AS text) IS NULL
               OR e.category = CAST(:cat AS text))
          AND (CAST(:dept AS text) IS NULL
               OR e.department = CAST(:dept AS text))
          AND (CAST(:status AS text) IS NULL
               OR e.status = CAST(:status AS text))
        ORDER BY e.on_date, e.start_time NULLS LAST, e.event_id
    """), {"start": start, "end": end, "cat": category,
           "dept": department, "status": status})).mappings().all()
    out = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        item["lead_user_id"] = (str(item["lead_user_id"])
                                if item["lead_user_id"] else None)
        item["prepares_for_id"] = (str(item["prepares_for_id"])
                                   if item["prepares_for_id"] else None)
        out.append(item)
    return out


async def daily_routines(session: AsyncSession) -> list[dict]:
    """The 9 routines, as the rules they are.

    Kept out of `events_between` on purpose: nine things that happen every
    working day would be 2,340 rows a year and would bury the 565 events
    that are actually scheduled. The week view shows them as one collapsible
    block.
    """
    rows = (await session.execute(text("""
        SELECT code, title, category, department, start_time, end_time,
               lead_role, participant_roles, output_record,
               recurrence_rule, skip_dates
        FROM calendar_event_templates
        WHERE cadence = 'daily' AND active
        ORDER BY start_time NULLS LAST, code
    """))).mappings().all()
    return [dict(r) for r in rows]


async def holidays_between(session: AsyncSession, *, start: date,
                           end: date) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT on_date, name, kind, confirmed
        FROM calendar_holidays
        WHERE on_date BETWEEN :start AND :end
        ORDER BY on_date
    """), {"start": start, "end": end})).mappings().all()
    return [dict(r) for r in rows]


async def blackouts_between(session: AsyncSession, *, start: date,
                            end: date) -> list[dict]:
    rows = (await session.execute(text("""
        SELECT starts_on, ends_on, name, kind, blocks_major, blocks_all
        FROM calendar_blackouts
        WHERE starts_on <= :end AND ends_on >= :start
        ORDER BY starts_on
    """), {"start": start, "end": end})).mappings().all()
    return [dict(r) for r in rows]


def ics_path() -> Optional[Path]:
    """The .ics offered as a download, never imported from."""
    return SEED_ICS if SEED_ICS.exists() else None


async def _audit(session: AsyncSession, *, action: str, user=None,
                 event_id=None, event_ref: Optional[str] = None,
                 before: Optional[dict] = None, after: Optional[dict] = None,
                 reason: Optional[str] = None) -> None:
    """Record a change. Never raises: an audit failure must not be the thing
    that loses the work it was recording."""
    try:
        await session.execute(text("""
            INSERT INTO calendar_events_audit
                (event_id, event_ref, action, before_state, after_state,
                 reason, actor_id, actor_label)
            VALUES (:e, :ref, :a, CAST(:before AS JSONB),
                    CAST(:after AS JSONB), :reason, :uid, :ulabel)
        """), {
            "e": str(event_id) if event_id else None,
            "ref": event_ref, "a": action,
            "before": json.dumps(before, default=str) if before else None,
            "after": json.dumps(after, default=str) if after else None,
            "reason": reason,
            "uid": str(getattr(user, "id", None)) if user else None,
            "ulabel": (getattr(user, "full_name", None)
                       or getattr(user, "email", None)) if user else None,
        })
    except Exception:
        pass


# ===========================================================================
# STAGE 2: what the screens read
# ===========================================================================
# The year, month, week and list views are four readings of the same 565
# rows, so they are served by ONE fetch of the year rather than four
# endpoints that would each have to agree about holidays, blackouts and the
# financial-year boundary. A year is ~565 events; fetching it once and
# slicing it in the browser is both less code and less to get wrong than
# four server-side windows.


async def year_bundle(session: AsyncSession, *, year: int) -> Optional[dict]:
    """Everything the calendar screens need for one year, in one answer."""
    summary = await year_summary(session, year=year)
    if not summary:
        return None
    start, end = date(year, 1, 1), date(year, 12, 31)
    # The financial year runs 21 Dec - 20 Dec, so FY2027 opens in the
    # PREVIOUS calendar year. The window is widened to cover it rather than
    # leaving the first fortnight of the FY off the screen that marks the
    # boundary.
    fy_start = summary.get("fy_start")
    if isinstance(fy_start, date) and fy_start < start:
        start = fy_start
    return {
        "year": summary,
        "events": await events_between(session, start=start, end=end),
        "holidays": await holidays_between(session, start=start, end=end),
        "blackouts": await blackouts_between(session, start=start, end=end),
        "routines": await daily_routines(session),
        "unassigned_roles": await unassigned_roles(session),
        "categories": list(CATEGORIES),
        "departments": await departments(session),
        "statuses": list(EVENT_STATUSES),
        "timezone": TIMEZONE,
        "window": {"start": start, "end": end},
    }


async def departments(session: AsyncSession) -> list[str]:
    rows = (await session.execute(text(
        "SELECT DISTINCT department FROM calendar_events"
        " WHERE department IS NOT NULL AND department <> ''"
        " ORDER BY 1"))).scalars().all()
    return [r for r in rows]


async def available_years(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(text(
        "SELECT year, status FROM calendar_years ORDER BY year"
    ))).mappings().all()
    return [dict(r) for r in rows]


async def event_detail(session: AsyncSession, event_uuid: str) -> Optional[dict]:
    """One event, with what prepares for it and everything done to it.

    The prep events are fetched as a relation rather than guessed from the
    title: "Board pack circulated (Q1 Board meeting)" is linked to the Q1
    board meeting by prepares_for_id, and a renamed event keeps its link.
    """
    row = (await session.execute(text("""
        SELECT e.*, u.full_name AS lead_user_name,
               p.event_id AS prepares_for_ref, p.title AS prepares_for_title,
               p.on_date AS prepares_for_date
        FROM calendar_events e
        LEFT JOIN users u ON u.id = e.lead_user_id
        LEFT JOIN calendar_events p ON p.id = e.prepares_for_id
        WHERE e.id = CAST(:id AS uuid)
    """), {"id": event_uuid})).mappings().first()
    if not row:
        return None
    out = {k: (str(v) if k.endswith("_id") and v is not None else v)
           for k, v in dict(row).items()}

    out["prep_events"] = [dict(r) for r in (await session.execute(text("""
        SELECT id, event_id, title, on_date, start_time, status, category
        FROM calendar_events
        WHERE prepares_for_id = CAST(:id AS uuid)
        ORDER BY on_date
    """), {"id": event_uuid})).mappings().all()]
    for item in out["prep_events"]:
        item["id"] = str(item["id"])

    out["history"] = [dict(r) for r in (await session.execute(text("""
        SELECT action, reason, actor_label, created_at,
               before_state, after_state
        FROM calendar_events_audit
        WHERE event_id = CAST(:id AS uuid)
        ORDER BY created_at DESC
        LIMIT 50
    """), {"id": event_uuid})).mappings().all()]

    # Who actually holds the lead role today. The event stores a role name,
    # so this is the only place that turns it into a person -- and it is
    # allowed to come back empty, which is the honest answer when nobody has
    # been assigned.
    out["lead_role_holders"] = [dict(r) for r in (await session.execute(text("""
        SELECT u.id, u.full_name, u.email, m.is_primary
        FROM calendar_roles r
        JOIN calendar_role_members m
             ON m.role_id = r.id AND m.ended_at IS NULL
        JOIN users u ON u.id = m.user_id
        WHERE r.name = CAST(:role AS text)
        ORDER BY m.is_primary DESC, u.full_name
    """), {"role": out.get("lead_role")})).mappings().all()]
    for item in out["lead_role_holders"]:
        item["id"] = str(item["id"])

    out["log"] = (await session.execute(text("""
        SELECT held_on, outcome, attendance_count, summary, logged_by_name,
               logged_at, approved_at, approved_by_name
        FROM calendar_event_logs
        WHERE event_id = CAST(:id AS uuid)
        ORDER BY logged_at DESC LIMIT 1
    """), {"id": event_uuid})).mappings().first()
    if out["log"]:
        out["log"] = dict(out["log"])
    return out


async def upcoming_events(session: AsyncSession, *, days: int = 14,
                          limit: int = 8, department: Optional[str] = None,
                          today: Optional[date] = None) -> dict:
    """The dashboard widget.

    `today` is a parameter so the widget can be tested without waiting for a
    date to arrive. Cancelled events are left out; a moved one is shown at
    its new date, which is what the row holds.
    """
    today = today or _today()
    rows = (await session.execute(text("""
        SELECT e.id, e.event_id, e.on_date, e.start_time, e.end_time,
               e.title, e.category, e.department, e.lead_role, e.is_major,
               e.status, e.venue,
               u.full_name AS lead_user_name
        FROM calendar_events e
        LEFT JOIN users u ON u.id = e.lead_user_id
        WHERE e.on_date BETWEEN :today AND :until
          AND e.status <> 'cancelled'
          AND (CAST(:dept AS text) IS NULL
               OR e.department = CAST(:dept AS text))
        ORDER BY e.on_date, e.start_time NULLS LAST, e.is_major DESC
        LIMIT :lim
    """), {"today": today, "until": today + timedelta(days=days),
           "dept": department, "lim": limit})).mappings().all()
    items = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        item["days_away"] = (item["on_date"] - today).days
        items.append(item)

    total = (await session.execute(text("""
        SELECT count(*) FROM calendar_events
        WHERE on_date BETWEEN :today AND :until AND status <> 'cancelled'
          AND (CAST(:dept AS text) IS NULL
               OR department = CAST(:dept AS text))
    """), {"today": today, "until": today + timedelta(days=days),
           "dept": department})).scalar() or 0

    # An event whose day has passed with nothing logged. Computed here rather
    # than stored, so nothing has to run on a schedule to keep it true --
    # which matters, because this app has no scheduler.
    unlogged = (await session.execute(text("""
        SELECT count(*) FROM calendar_events e
        WHERE e.on_date < :today
          AND e.status NOT IN ('cancelled', 'held')
          AND NOT EXISTS (SELECT 1 FROM calendar_event_logs l
                           WHERE l.event_id = e.id)
          AND (CAST(:dept AS text) IS NULL
               OR e.department = CAST(:dept AS text))
    """), {"today": today, "dept": department})).scalar() or 0

    return {"today": today, "window_days": days, "items": items,
            "total_in_window": total, "unlogged_past_events": unlogged,
            "timezone": TIMEZONE}


async def roles_with_members(session: AsyncSession) -> list[dict]:
    """Every role, who holds it, and how much of the year depends on it."""
    rows = (await session.execute(text("""
        SELECT r.id, r.name, r.description, r.is_external, r.active,
               (SELECT count(*) FROM calendar_events e
                 WHERE e.lead_role = r.name) AS leads_events,
               (SELECT count(*) FROM calendar_events e
                 WHERE e.participant_roles ILIKE '%' || r.name || '%')
                 AS participates_events
        FROM calendar_roles r
        ORDER BY r.is_external, 6 DESC, r.name
    """))).mappings().all()
    out = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        item["members"] = [dict(m) for m in (await session.execute(text("""
            SELECT m.id, m.user_id, m.is_primary, m.assigned_at,
                   m.assigned_by_name, u.full_name, u.email, u.role
            FROM calendar_role_members m
            JOIN users u ON u.id = m.user_id
            WHERE m.role_id = CAST(:r AS uuid) AND m.ended_at IS NULL
            ORDER BY m.is_primary DESC, u.full_name
        """), {"r": item["id"]})).mappings().all()]
        for member in item["members"]:
            member["id"] = str(member["id"])
            member["user_id"] = str(member["user_id"])
        out.append(item)
    return out


async def assign_role(session: AsyncSession, *, role_id: str, user_id: str,
                      is_primary: bool = False, actor=None) -> dict:
    role = (await session.execute(text(
        "SELECT id, name, is_external FROM calendar_roles"
        " WHERE id = CAST(:r AS uuid)"), {"r": role_id})).mappings().first()
    if not role:
        raise ValueError("No such calendar role.")
    if role["is_external"]:
        raise ValueError(
            f"{role['name']} is an outside party, not a position in the "
            "company. It cannot be given to a user account.")

    person = (await session.execute(text(
        "SELECT id, full_name, email FROM users WHERE id = CAST(:u AS uuid)"
    ), {"u": user_id})).mappings().first()
    if not person:
        raise ValueError("No such user.")

    existing = (await session.execute(text(
        "SELECT id FROM calendar_role_members"
        " WHERE role_id = CAST(:r AS uuid) AND user_id = CAST(:u AS uuid)"
        "   AND ended_at IS NULL"), {"r": role_id, "u": user_id}
    )).mappings().first()
    if existing:
        raise ValueError(
            f"{person['full_name'] or person['email']} already holds "
            f"{role['name']}.")

    if is_primary:
        await session.execute(text(
            "UPDATE calendar_role_members SET is_primary = FALSE"
            " WHERE role_id = CAST(:r AS uuid) AND ended_at IS NULL"),
            {"r": role_id})

    row = (await session.execute(text("""
        INSERT INTO calendar_role_members
            (role_id, user_id, is_primary, assigned_by, assigned_by_name)
        VALUES (CAST(:r AS uuid), CAST(:u AS uuid), :p, :aid, :alabel)
        RETURNING id
    """), {"r": role_id, "u": user_id, "p": bool(is_primary),
           "aid": str(getattr(actor, "id", None)) if actor else None,
           "alabel": (getattr(actor, "full_name", None)
                      or getattr(actor, "email", None)) if actor else None,
           })).mappings().first()

    await _audit(session, action="role_assigned", user=actor,
                 after={"role": role["name"],
                        "user": person["full_name"] or person["email"],
                        "is_primary": bool(is_primary)})
    return {"id": str(row["id"]), "role": role["name"],
            "user": person["full_name"] or person["email"]}


async def end_role_assignment(session: AsyncSession, *, member_id: str,
                              reason: Optional[str] = None,
                              actor=None) -> dict:
    """Close an assignment. It is never deleted: a log from June must still
    show who the QC Officer was in June."""
    row = (await session.execute(text("""
        SELECT m.id, m.ended_at, r.name AS role_name,
               u.full_name, u.email
        FROM calendar_role_members m
        JOIN calendar_roles r ON r.id = m.role_id
        JOIN users u ON u.id = m.user_id
        WHERE m.id = CAST(:m AS uuid)
    """), {"m": member_id})).mappings().first()
    if not row:
        raise ValueError("No such assignment.")
    if row["ended_at"]:
        raise ValueError("That assignment has already ended.")

    await session.execute(text(
        "UPDATE calendar_role_members"
        "   SET ended_at = now(), ended_reason = :why"
        " WHERE id = CAST(:m AS uuid)"), {"m": member_id, "why": reason})
    await _audit(session, action="role_assignment_ended", user=actor,
                 reason=reason,
                 before={"role": row["role_name"],
                         "user": row["full_name"] or row["email"]})
    return {"role": row["role_name"],
            "user": row["full_name"] or row["email"]}


# The first fourteen are bonnesante_2027_events.csv's own header, in its
# own order and under its own names -- `date` and not `on_date`, `lead`
# and not `lead_role`. An export that cannot be read back as a seed is a
# dead end, and renaming the columns on the way out is how that happens.
# Everything this application knows and the seed did not is appended after
# them, where it does not disturb the shape.
SEED_CSV_COLUMNS = ("event_id", "date", "weekday", "start_time",
                    "end_time", "title", "category", "department",
                    "cadence", "lead", "participants", "output_record",
                    "notes", "status")
EXTRA_CSV_COLUMNS = ("lead_user_name", "venue", "original_date",
                     "move_reason")
CSV_COLUMNS = SEED_CSV_COLUMNS + EXTRA_CSV_COLUMNS

# Export column -> the key events_between actually returns.
_CSV_SOURCE = {"date": "on_date", "lead": "lead_role",
               "participants": "participant_roles"}


def events_csv(events: list[dict]) -> str:
    """The list view's export, in the seed's own columns."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for event in events:
        on_date = event.get("on_date")
        row = []
        for column in CSV_COLUMNS:
            if column == "weekday":
                row.append(on_date.strftime("%A") if on_date else "")
                continue
            value = event.get(_CSV_SOURCE.get(column, column))
            row.append("" if value is None else str(value))
        writer.writerow(row)
    return buf.getvalue()
