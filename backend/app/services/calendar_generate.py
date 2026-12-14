"""Company calendar, stage 5c: assembling a year nobody has written down.

WHAT THIS DOES
==============
Everything built in stages 5a and 5b meets here. The holiday engine says which
days a year cannot use; the template rules say what recurs and when; this
places one against the other, numbers the result, and hands it to the conflict
checker. Nothing is written to the database and nothing is published -- the
output is a draft and a list of what a person has to decide about it.

    calendar_holidays   which days are unavailable        (stage 5b)
    calendar_rules      what a recurrence means           (stage 5a)
    calendar_templates  the 48 rules, derived from 2027   (stage 5a)
    calendar_conflicts  what makes the result wrong       (stage 5c)
    this module         puts them together

THE GATE, AND WHAT IT CANNOT BE
===============================
Generating 2027 reproduces the seed's 565 events: the same dates and the same
titles, every one of them. That is the test worth having and it is in
`test_calendar_generate.py`.

It is NOT the same event ids, and that is worth being precise about rather
than quietly working around. The seed numbers its events sequentially by date
and start time, and 34 of its slots hold two events at the same time on the
same day -- 69 events in all. Their order inside those slots is whatever order
the brief's author happened to write them in: it does not follow the title,
the cadence, the department or the lead. Nothing can recover it, so a
generated 2027 differs from the seed on 67 of 565 ids while agreeing on every
date and title.

That matters once and only once: output records reference events by id ("see
BSM27-0123"), so re-generating a year that has already been published would
leave those references pointing at a different event. `generate()` therefore
refuses a published year unless explicitly told to supersede it.

WHAT THE OPERATING WINDOW IS ACTUALLY FOR
=========================================
Worth writing down, because it looks like it does more than it does. The
window runs from the first working day of January to the day before the
Christmas closure -- which is exactly the complement of the two closures, and
the closures are already blocked days. So inside a year the window refuses
nothing that `is_blocked` has not already refused: generating 2027 with the
window widened to the whole of January and December produces the same 565
events.

Its one load-bearing effect is at the boundary. An event on the last working
day before Christmas, moved forward by `next_working_day`, finds no free day
until January of the FOLLOWING year -- 2027's would land on 2028-01-04. The
window is what keeps a year's events inside the year, and
`test_no_event_is_ever_pushed_into_the_next_year` is the test that holds it.
A mutation replacing the window with the whole calendar year is therefore an
equivalent one, and is recorded as such rather than papered over with a test
that would only be asserting the obvious.

WHAT IT REWRITES AND WHAT IT REFUSES TO
=======================================
Six of the seed's titles carry a year -- "New year resumption and launch of
FY2027 plan", "approve FY2028 plan", "audited FY2026 accounts". In a 2028
calendar every one of those is wrong by exactly one year, and shifting a
four-digit year by the gap between the template's year and the target is
unambiguous, so it is done and every rewrite is reported.

Thirteen carry a DATE -- "Q1 performance check-ins (22-24 Mar)", "Customer
satisfaction survey opens (closes 12 Mar)". Those cannot be shifted: the
window they describe is three working days somewhere in late March, and which
three depends on the year in a way the title does not say. They are left
exactly as they are and reported against the event id, so whoever reviews the
draft can correct the wording of thirteen rows rather than hunt for them.
"""

from __future__ import annotations

import re
from datetime import date, time, timedelta
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import text

from app.services import calendar as cal
from app.services.calendar import _is_major as cal_is_major
from app.services import calendar_conflicts as conflicts
from app.services import calendar_holidays as holidays
from app.services import calendar_rules as rules
from app.services import calendar_templates as templates_mod

# A four-digit year anywhere in a title, with or without an "FY" in front.
# The same pattern stage 5a uses to REPORT these; here it rewrites them.
_YEAR = re.compile(r"(?:19|20)\d{2}")

# "22-24 Mar", "12 Mar", "10 Sep" -- a date a generated year cannot move.
_DATE_IN_TITLE = re.compile(
    r"\b(\d{1,2}\s*[-–]\s*\d{1,2}\s+"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"|\d{1,2}\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"(\s+\d{4})?)\b", re.IGNORECASE)


class GenerateError(RuntimeError):
    """A year could not be generated, with the reason in the message."""


def _event_ref(year: int, number: int) -> str:
    """BSM27-0001. Two digits of year, four of sequence."""
    return f"BSM{year % 100:02d}-{number:04d}"


def _routine_ref(year: int, number: int) -> str:
    """BSM27-DAILY-01.

    Year-scoped, like the dated events, which is the brief's scheme. It also
    means a generated 2028 creates nine NEW routine templates rather than
    editing 2027's, which is right: the 2027 ones belong to a published year
    and changing them would rewrite history.
    """
    return f"BSM{year % 100:02d}-DAILY-{number:02d}"


def _shift_years(title: str, delta: int) -> tuple[str, bool]:
    """Move every four-digit year in a title by `delta`.

    Returns the new title and whether anything changed. Unambiguous because
    the delta is the gap between the year the template was derived from and
    the year being generated: a title that said FY2027 in the 2027 calendar
    says FY2028 in the 2028 one, whatever role the year plays in the sentence.
    """
    if not delta:
        return title, False
    moved = False

    def replace(match):
        nonlocal moved
        moved = True
        return str(int(match.group(0)) + delta)

    return _YEAR.sub(replace, title), moved


def _titles_for(template: dict, count: int) -> list[str]:
    """One title per occurrence, from the rotation if there is one.

    The monthly training has twelve different subjects, the internal GMP audit
    four, the planning meeting alternates between the seminar and the
    outreach. A template with no rotation repeats its own title.
    """
    rotation = template.get("title_rotation") or []
    if not rotation:
        return [template["title"]] * count
    if len(rotation) == count:
        return list(rotation)
    # A year that produces a different number of occurrences than the one the
    # rotation was taken from cycles it rather than running out. Reported by
    # the caller, because a twelve-subject training course that silently
    # repeats March's subject in December is a thing to look at.
    return [rotation[n % len(rotation)] for n in range(count)]


def _as_time(value) -> Optional[time]:
    return templates_mod._as_time(value)


def _reseat_board_packs(rows: list[dict], *, factory, window,
                        report: dict) -> list[dict]:
    """Put each board pack exactly a week before the meeting it is for.

    WHY THIS PASS EXISTS
    ====================
    A board pack and its meeting are two separate templates with two separate
    rules. Stage 5a proved the NOMINAL dates are always exactly seven days
    apart -- consecutive occurrences of the same weekday are a week apart in
    every year, by construction -- and that proof is sound. What it does not
    cover is what happens next: each date is then moved off any day it cannot
    use, and the two ends move INDEPENDENTLY.

    So in 2032 the Q1 pack came out nine days before its meeting, because one
    of the two was pushed and the other was not. Nobody reading 571 rows would
    find that, and a pack that goes out nine days early is a pack that goes
    out before the figures it contains are closed.

    This pass re-seats the pack relative to where its meeting actually ended
    up. It changes nothing about 2027 -- all five packs there are already
    exactly seven days out -- so the gate still holds, and from 2028 onwards
    the relationship is true by construction rather than by luck.

    The planning meetings are deliberately NOT re-seated this way. Their 2027
    gaps are 16, 21, 21, 21 days to a seminar and 22, 22, 22, 23 to an
    outreach, so there is no single offset that reproduces the year the owner
    approved, and inventing one would move dates that calendar already fixed.
    Where they drift outside the band the conflict rules report it and a
    person adjusts the two or three affected -- see the admin guide.
    """
    packs = [r for r in rows if r["title"].startswith("Board pack circulated")]
    if not packs:
        return rows

    by_id = {id(r): r for r in rows}
    for pack in packs:
        parent = conflicts._parent_of(
            {**pack, "is_major": pack["is_major"]}, rows)
        if parent is None:
            report.setdefault("packs_unseated", []).append(
                {"title": pack["title"], "reason": "no meeting found"})
            continue
        wanted = parent["on_date"] - timedelta(
            days=conflicts.BOARD_PACK_DAYS)
        if wanted == pack["on_date"]:
            continue

        placed = rules.place(
            wanted, is_blocked=factory(pack["allow_weekend"]),
            policy=pack.get("move_policy") or "previous_working_day",
            allow_weekend=pack["allow_weekend"])
        if placed is None or not window[0] <= placed <= window[1]:
            report.setdefault("packs_unseated", []).append(
                {"title": pack["title"],
                 "reason": f"{wanted.isoformat()} could not be used"})
            continue
        if placed != wanted:
            # The day a week before the meeting is itself unavailable, so the
            # pack cannot keep its distance however it is placed -- in 2032 the
            # two Eid days fall there. Moving it anyway and calling it reseated
            # would read as a fix; it is a problem, and the conflict rules
            # report it as one.
            report["packs_unseated"].append(
                {"title": pack["title"],
                 "meeting": parent["on_date"].isoformat(),
                 "wanted": wanted.isoformat(),
                 "reason": f"{wanted.isoformat()} is not available, so the "
                           f"pack cannot be exactly "
                           f"{conflicts.BOARD_PACK_DAYS} days ahead"})
            continue
        report.setdefault("packs_reseated", []).append(
            {"title": pack["title"], "was": pack["on_date"].isoformat(),
             "now": placed.isoformat(),
             "meeting": parent["on_date"].isoformat()})
        by_id[id(pack)]["on_date"] = placed
    return rows


def generate(year: int, *, templates: Sequence[dict],
             routines: Sequence[dict] = (),
             elections: Sequence[dict] = (),
             announced: Optional[dict] = None,
             derived_from_year: Optional[int] = None) -> dict[str, Any]:
    """Build one year's events from the templates, and check them.

    Returns the year plan, the dated events, the daily routines, a report of
    everything a person needs to decide, and the conflict checker's verdict.
    Writes nothing.
    """
    plan = holidays.year_plan(year, elections=elections, announced=announced)
    factory = holidays.blocked_factory(plan["holidays"], plan["closures"])
    window = holidays.operating_window(year, holidays=plan["holidays"])

    report: dict[str, Any] = {
        "year": year, "templates": len(templates), "events": 0,
        "routines": 0, "years_rewritten": [], "dates_in_titles": [],
        "rotation_cycled": [], "produced_nothing": [], "unconfirmed": [],
        "packs_reseated": [], "packs_unseated": [],
        "warnings": list(plan["report"]["warnings"]),
    }

    rows: list[dict] = []
    for template in templates:
        if (template.get("cadence") or "") == "daily":
            continue
        source_year = (derived_from_year
                       or template.get("derived_from_year") or year)
        delta = year - int(source_year)

        dates = templates_mod.expand(
            template, year=year, blocked_factory=factory, window=window,
            year_opens=window[0])
        if not dates:
            report["produced_nothing"].append(
                {"code": template["code"], "title": template["title"],
                 "rule": template.get("recurrence_rule")})
            continue

        titles = _titles_for(template, len(dates))
        rotation = template.get("title_rotation") or []
        if rotation and len(rotation) != len(dates):
            report["rotation_cycled"].append(
                {"code": template["code"], "title": template["title"],
                 "rotation": len(rotation), "occurrences": len(dates)})

        for day, raw_title in zip(dates, titles):
            title, moved = _shift_years(raw_title, delta)
            if moved:
                report["years_rewritten"].append(
                    {"on_date": day.isoformat(), "was": raw_title,
                     "now": title})
            if _DATE_IN_TITLE.search(title):
                report["dates_in_titles"].append(
                    {"on_date": day.isoformat(), "title": title,
                     "code": template["code"]})

            rows.append({
                "on_date": day,
                "start_time": _as_time(template.get("start_time")),
                "end_time": _as_time(template.get("end_time")),
                "title": title,
                "category": template.get("category"),
                "department": template.get("department"),
                "cadence": template.get("cadence"),
                "lead_role": template.get("lead_role"),
                "participant_roles": template.get("participant_roles"),
                "output_record": template.get("output_record"),
                "notes": template.get("notes"),
                "outcome_form": template.get("outcome_form"),
                # From the event's own title, not the template's. A title
                # rotation can hold entries that differ -- and the single
                # definition of "major" reads a title, so asking it per event
                # is both more correct and one fewer place to disagree.
                "is_major": cal_is_major(title,
                                         template.get("category") or ""),
                "allow_weekend": bool(template.get("allow_weekend")),
                "template_code": template["code"],
                "sort_order": template.get("sort_order") or 0,
                "status": "scheduled",
            })

    rows = _reseat_board_packs(rows, factory=factory, window=window,
                               report=report)

    # Numbering. Deterministic to the last tie: two events at the same time on
    # the same day are ordered by the template's sort order and then by title,
    # so re-generating the same year gives byte-identical ids. The seed's own
    # order inside such a slot is not recoverable -- see the module docstring.
    rows.sort(key=lambda r: (r["on_date"], r["start_time"] or time.min,
                             r["sort_order"], r["title"]))
    for number, row in enumerate(rows, start=1):
        row["event_id"] = _event_ref(year, number)
    report["events"] = len(rows)

    routine_rows = []
    for number, routine in enumerate(sorted(
            routines, key=lambda r: (str(r.get("start_time") or ""),
                                     r.get("title") or "")), start=1):
        title, moved = _shift_years(
            routine.get("title") or "",
            year - int(derived_from_year or year))
        routine_rows.append({
            "event_id": _routine_ref(year, number),
            "title": title,
            "start_time": _as_time(routine.get("start_time")),
            "end_time": _as_time(routine.get("end_time")),
            "department": routine.get("department"),
            "lead_role": routine.get("lead") or routine.get("lead_role"),
            "output_record": routine.get("output_record"),
            "cadence": "daily",
            "recurrence_rule": routine.get("recurrence"),
            "skip_dates": routine.get("skip_dates"),
        })
    report["routines"] = len(routine_rows)

    report["unconfirmed"] = list(plan["report"]["unconfirmed"])
    if report["dates_in_titles"]:
        report["warnings"].append(
            f"{len(report['dates_in_titles'])} titles contain a date that "
            "cannot be moved automatically. Each one has to be reworded "
            "before this year is published.")
    if report["produced_nothing"]:
        report["warnings"].append(
            f"{len(report['produced_nothing'])} templates produced no dates "
            "at all. A rule that cannot be placed in this year is more likely "
            "to be a broken rule than an event that genuinely does not occur.")

    verdict = conflicts.check(
        rows, holidays=plan["holidays"],
        blackouts=plan["closures"] + plan["observances"])

    return {
        "year": year,
        "plan": plan,
        "events": rows,
        "routines": routine_rows,
        "report": report,
        "conflicts": verdict,
        "publishable": verdict["publishable"],
    }


def summary(result: dict) -> dict[str, Any]:
    """The few numbers a review screen leads with."""
    report, verdict = result["report"], result["conflicts"]
    return {
        "year": result["year"],
        "events": report["events"],
        "routines": report["routines"],
        "majors": verdict["majors"],
        "errors": len(verdict["errors"]),
        "warnings": len(verdict["warnings"]),
        "publishable": result["publishable"],
        "titles_to_reword": len(report["dates_in_titles"]),
        "titles_rewritten": len(report["years_rewritten"]),
        "dates_awaiting_declaration": len(report["unconfirmed"]),
        "first_event": (report["events"]
                        and result["events"][0]["on_date"].isoformat()),
        "last_event": (report["events"]
                       and result["events"][-1]["on_date"].isoformat()),
    }


# ---------------------------------------------------------------------------
# Saving a draft, and publishing it
#
# WHY PUBLISH RE-CHECKS INSTEAD OF TRUSTING THE DRAFT
# ===================================================
# `generate()` already ran the conflict rules and said whether the year was
# publishable. Publishing runs them AGAIN, against the rows in the database.
#
# That is not belt and braces. Between generating and publishing, the whole
# point of the review step is that a person moves events, cancels some and
# rewords the thirteen titles that carry a date. Any of those edits can
# introduce a conflict the draft did not have -- moving a board meeting is
# exactly how you end up with two major events on one day -- and trusting a
# verdict computed before the edits would publish a year nobody checked.
# ---------------------------------------------------------------------------

async def _year_row(session, year: int):
    return (await session.execute(text("""
        SELECT id, year, status, published_at, source
        FROM calendar_years WHERE year = :y
    """), {"y": year})).mappings().first()


def _seed_shaped(event: dict) -> dict:
    """A generated row in the shape `calendar._upsert_event` already takes.

    The import's writer is the only thing that writes `calendar_events`, and
    it stays that way: a second INSERT with its own column list is how two
    writers drift until one forgets a column.
    """
    return {
        "event_id": event["event_id"],
        "date": event["on_date"],
        "start_time": event["start_time"],
        "end_time": event["end_time"],
        "title": event["title"],
        "category": event["category"],
        "department": event["department"],
        "cadence": event["cadence"],
        "lead": event["lead_role"],
        "participants": event["participant_roles"],
        "output_record": event["output_record"],
        "notes": event["notes"],
        "status": event.get("status") or "scheduled",
    }


async def save_draft(session, result: dict, *, user=None,
                     supersede: bool = False) -> dict[str, Any]:
    """Write a generated year as a DRAFT. Never writes a published year.

    A published year is refused outright unless `supersede` is passed, and
    even then the old one is marked superseded rather than deleted: its events
    are referenced by output records and by logged outcomes, and
    re-generating would renumber them. See the module docstring.
    """
    year = int(result["year"])
    existing = await _year_row(session, year)
    if existing and existing["status"] == "published" and not supersede:
        raise GenerateError(
            f"{year} is already published. Publishing renumbers nothing, but "
            "re-generating it would: output records reference events by id. "
            "Pass supersede to replace it deliberately.")

    plan, report = result["plan"], result["report"]
    fy_start, fy_end = holidays.financial_year(year)
    closure = next((c for c in plan["closures"] if c["start"].month == 12),
                   None)

    row = (await session.execute(text("""
        INSERT INTO calendar_years
            (year, fy_start, fy_end, year_opens_on, closure_start,
             closure_end, resumes_on, status, source, notes)
        VALUES (:y, :fs, :fe, :opens, :cs, :ce, :res, 'draft', 'generated',
                :notes)
        ON CONFLICT (year) DO UPDATE SET
            fy_start = :fs, fy_end = :fe, year_opens_on = :opens,
            closure_start = :cs, closure_end = :ce, resumes_on = :res,
            status = 'draft', source = 'generated', notes = :notes,
            published_at = NULL, published_by = NULL,
            published_by_name = NULL, updated_at = now()
        RETURNING id, (xmax = 0) AS inserted
    """), {
        "y": year, "fs": fy_start, "fe": fy_end,
        "opens": plan["year_opens_on"],
        "cs": closure["start"] if closure else None,
        "ce": closure["end"] if closure else None,
        "res": plan["resumes_on"],
        "notes": "; ".join(report["warnings"]) or None,
    })).mappings().first()
    year_id = str(row["id"])

    counts = {"year": year, "year_created": bool(row["inserted"]),
              "holidays": 0, "blackouts": 0, "events": 0, "routines": 0,
              "roles": 0, "removed": 0}

    for item in plan["holidays"]:
        await cal._upsert_holiday(
            session, year_id=year_id,
            item={"date": item["date"], "name": item["name"],
                  "type": item["kind"],
                  "confirmed": "yes" if item["confirmed"] else "estimated"},
            source=f"generated:{item.get('source') or 'computed'}")
        counts["holidays"] += 1

    for span in plan["closures"] + plan["observances"]:
        await cal._upsert_blackout(
            session, year_id=year_id,
            item={"start": span["start"], "end": span["end"],
                  "name": span["name"]},
            kind=span["kind"], blocks_major=span["blocks_major"])
        counts["blackouts"] += 1

    # Roles first: an event names a lead by role, and a role the 2027 seed
    # never used would otherwise be a label pointing at nothing.
    wanted = set()
    for event in result["events"]:
        if event.get("lead_role"):
            wanted.add(event["lead_role"])
        wanted.update(cal._split_roles(event.get("participant_roles")))
    for name in sorted(wanted):
        if await cal._upsert_role(session, name=name):
            counts["roles"] += 1

    for event in result["events"]:
        await cal._upsert_event(session, year_id=year_id,
                                item=_seed_shaped(event))
        counts["events"] += 1

    for number, routine in enumerate(result["routines"], start=1):
        await cal._upsert_template(
            session, seq=number, year=year,
            item={"title": routine["title"],
                  "category": routine.get("category") or "Quality",
                  "department": routine["department"],
                  "recurrence": routine["recurrence_rule"],
                  "start_time": routine["start_time"],
                  "end_time": routine["end_time"],
                  "lead": routine["lead_role"],
                  "output_record": routine["output_record"],
                  "skip_dates": [routine.get("skip_dates")]
                  if routine.get("skip_dates") else []})
        counts["routines"] += 1

    # A re-draft after a template was removed must not leave last run's
    # events behind: they would sit in the year looking published.
    keep = [e["event_id"] for e in result["events"]]
    removed = await session.execute(text("""
        DELETE FROM calendar_events
        WHERE calendar_year_id = CAST(:y AS uuid)
          AND cadence IS DISTINCT FROM 'daily'
          AND NOT (event_id = ANY(:keep))
        RETURNING event_id
    """), {"y": year_id, "keep": keep})
    counts["removed"] = len(removed.fetchall())

    await cal._link_prep_events(session, year_id=year_id)
    await cal._audit(session, action="calendar.year.draft", user=user,
                     event_ref=f"FY{year}", after={"year": year, **counts},
                     reason="Generated from the template rules.")
    return counts


async def review(session, *, year: int) -> Optional[dict[str, Any]]:
    """The stored year, re-checked. What the review screen reads.

    The findings come from the rows as they are NOW, so an event a person
    moved an hour ago is checked where they moved it to.
    """
    row = await _year_row(session, year)
    if row is None:
        return None

    events = await cal.events_between(
        session, start=date(year, 1, 1), end=date(year, 12, 31))
    stored_holidays = await cal.holidays_between(
        session, start=date(year, 1, 1), end=date(year, 12, 31))
    stored_blackouts = await cal.blackouts_between(
        session, start=date(year - 1, 12, 1), end=date(year + 1, 1, 31))

    verdict = conflicts.check(
        events,
        holidays=[{"date": h["on_date"], "name": h["name"],
                   "kind": h["kind"], "confirmed": h["confirmed"]}
                  for h in stored_holidays],
        blackouts=[{"start": b["starts_on"], "end": b["ends_on"],
                    "name": b["name"], "kind": b["kind"],
                    "blocks_major": b["blocks_major"],
                    "blocks_all": b["blocks_all"]}
                   for b in stored_blackouts])
    return {
        "year": year,
        "status": row["status"],
        "source": row["source"],
        "published_at": row["published_at"],
        "events": len(events),
        "holidays": len(stored_holidays),
        "unconfirmed": [
            {"date": h["on_date"].isoformat(), "name": h["name"]}
            for h in stored_holidays if not h["confirmed"]],
        "conflicts": verdict,
        "publishable": verdict["publishable"] and row["status"] != "published",
    }


async def publish(session, *, year: int, user=None) -> dict[str, Any]:
    """Lock a reviewed year. Refuses while anything is an error."""
    row = await _year_row(session, year)
    if row is None:
        raise GenerateError(f"there is no {year} calendar to publish")
    if row["status"] == "published":
        raise GenerateError(f"{year} is already published")

    checked = await review(session, year=year)
    if not checked["conflicts"]["publishable"]:
        errors = checked["conflicts"]["errors"]
        raise GenerateError(
            f"{year} has {len(errors)} problem(s) that must be fixed first: "
            + "; ".join(f"{e['on_date']} {e['title']}: {e['detail']}"
                        for e in errors[:3])
            + (" ..." if len(errors) > 3 else ""))

    await session.execute(text("""
        UPDATE calendar_years
        SET status = 'published', published_at = now(),
            published_by = CAST(:uid AS uuid), published_by_name = :uname,
            updated_at = now()
        WHERE year = :y
    """), {"y": year,
           "uid": str(getattr(user, "id", None)) if user else None,
           "uname": getattr(user, "full_name", None)
           or getattr(user, "email", None) if user else None})
    await cal._audit(session, action="calendar.year.publish", user=user,
                     event_ref=f"FY{year}",
                     after={"year": year, "events": checked["events"],
                            "warnings": len(
                                checked["conflicts"]["warnings"])},
                     reason="Published after review.")
    return {"year": year, "status": "published",
            "events": checked["events"],
            "warnings": checked["conflicts"]["warnings"]}


async def discard_draft(session, *, year: int, user=None) -> dict[str, Any]:
    """Throw a draft away. Refuses to touch a published year."""
    row = await _year_row(session, year)
    if row is None:
        raise GenerateError(f"there is no {year} calendar")
    if row["status"] == "published":
        raise GenerateError(
            f"{year} is published and cannot be discarded")
    await session.execute(
        text("DELETE FROM calendar_years WHERE year = :y AND "
             "status <> 'published'"), {"y": year})

    # The dated events go with the year by cascade. The nine daily routines
    # do NOT: they are templates, and `calendar_event_templates` has no
    # reference to a year -- only a year-scoped code. Left behind, they would
    # be the most recent set on the table, so the next year generated would
    # carry forward the routines of a draft somebody threw away.
    await session.execute(text("""
        DELETE FROM calendar_event_templates
        WHERE cadence = 'daily' AND code LIKE :pattern
    """), {"pattern": f"BSM{year % 100:02d}-DAILY-%"})
    await cal._audit(session, action="calendar.year.discard", user=user,
                     event_ref=f"FY{year}",
                     before={"year": year, "status": row["status"]},
                     reason="Draft discarded.")
    return {"year": year, "discarded": True}


# ---------------------------------------------------------------------------
# The three downloads
#
# The 2027 .ics was shipped as a file and is served off disk. A generated year
# has no file, so this builds one -- and builds it the same way the seed's was
# written, with a VTIMEZONE for Africa/Lagos and local times, rather than
# converting to UTC. Both are correct; matching the seed means somebody who
# has already imported 2027 into Outlook sees the same shape for 2028.
# ---------------------------------------------------------------------------

ICS_DOMAIN = "bonnesante"


def _ics_text(value) -> str:
    """Escape a TEXT value per RFC 5545: backslash, semicolon, comma, newline.

    The backslash has to go first or the escapes it introduces get escaped
    again, which is the classic way to corrupt a DESCRIPTION.
    """
    out = str(value or "")
    out = out.replace("\\", "\\\\")
    out = out.replace(";", "\\;").replace(",", "\\,")
    out = out.replace("\r\n", "\\n").replace("\n", "\\n")
    return out


def _ics_fold(line: str) -> list[str]:
    """Fold at 75 octets, continuing with a single leading space.

    Counted in OCTETS and not characters, because the limit is bytes and a
    title with a non-ASCII character in it would otherwise produce a line that
    strict parsers reject -- and the split must not land inside a UTF-8
    sequence.
    """
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return [line]
    out, first = [], True
    while raw:
        limit = 75 if first else 74
        chunk, raw = raw[:limit], raw[limit:]
        # Never split a multi-byte character: back off to a boundary.
        while chunk and raw and (raw[0] & 0xC0) == 0x80:
            raw = bytes([chunk[-1]]) + raw
            chunk = chunk[:-1]
        out.append(chunk.decode("utf-8") if first
                   else " " + chunk.decode("utf-8"))
        first = False
    return out


def _ics_stamp(moment) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


def events_ics(events: Sequence[dict], *, year: int,
               holiday_rows: Sequence[dict] = (),
               stamp=None) -> str:
    """One calendar file: the dated events, then the holidays as whole days.

    An event with no start time becomes an all-day VEVENT, which is what the
    holidays and the financial-year markers are. `stamp` is injectable so the
    output is reproducible in a test; left out it is now.
    """
    from datetime import datetime, timezone as _tz
    stamp = stamp or datetime.now(_tz.utc)
    dtstamp = _ics_stamp(stamp)

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//BonneSante Medicals//{year} Calendar//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:BonneSante Medicals {year}",
        "X-WR-TIMEZONE:Africa/Lagos",
        "BEGIN:VTIMEZONE",
        "TZID:Africa/Lagos",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:+0100",
        "TZOFFSETTO:+0100",
        "TZNAME:WAT",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    def add(uid: str, day: date, start, end, summary: str,
            category: str = "", description: str = "",
            transparent: bool = False):
        block = ["BEGIN:VEVENT",
                 f"UID:{uid}@{ICS_DOMAIN}",
                 f"DTSTAMP:{dtstamp}"]
        if start:
            finish = end or start
            block.append("DTSTART;TZID=Africa/Lagos:"
                         f"{day:%Y%m%d}T{start:%H%M%S}")
            block.append("DTEND;TZID=Africa/Lagos:"
                         f"{day:%Y%m%d}T{finish:%H%M%S}")
        else:
            # An all-day VEVENT's DTEND is EXCLUSIVE, so a one-day event ends
            # on the following day. Getting this wrong is why an imported
            # holiday shows as zero-length in some clients and two days in
            # others.
            block.append(f"DTSTART;VALUE=DATE:{day:%Y%m%d}")
            block.append("DTEND;VALUE=DATE:"
                         f"{day + timedelta(days=1):%Y%m%d}")
        block.append(f"SUMMARY:{_ics_text(summary)}")
        if category:
            block.append(f"CATEGORIES:{_ics_text(category)}")
        if description:
            block.append(f"DESCRIPTION:{_ics_text(description)}")
        if transparent:
            block.append("TRANSP:TRANSPARENT")
        block.append("END:VEVENT")
        for item in block:
            lines.extend(_ics_fold(item))

    for event in events:
        parts = []
        if event.get("lead_role") or event.get("lead"):
            parts.append(f"Lead: {event.get('lead_role') or event['lead']}")
        people = event.get("participant_roles") or event.get("participants")
        if people:
            parts.append(f"Participants: {people}")
        if event.get("output_record"):
            parts.append(f"Record: {event['output_record']}")
        if event.get("notes"):
            parts.append(str(event["notes"]))
        add(event.get("event_id") or "", event.get("on_date")
            or event.get("date"), event.get("start_time"),
            event.get("end_time"), event.get("title") or "",
            event.get("category") or "", "\n".join(parts))

    for number, row in enumerate(holiday_rows, start=1):
        day = row["date"] if "date" in row else row["on_date"]
        label = row["name"]
        if not row.get("confirmed", True):
            label = f"{label} - NOT YET DECLARED"
        add(f"BSM{year % 100:02d}-HOL-{number:03d}", day, None, None, label,
            category=row.get("kind") or "public_holiday",
            transparent=True)

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def year_json(result: dict) -> dict[str, Any]:
    """The generated year in the shape of the 2027 seed file.

    Deliberately the seed's own shape, not a shape of its own: the file that
    comes out can be read back in by `import_seed`, which means a generated
    year can be reviewed in a spreadsheet, corrected, and imported -- and it
    means this output is checked by every test that reads the seed.
    """
    plan, report = result["plan"], result["report"]
    year = result["year"]
    return {
        "company": "BonneSante Medicals (AstroBSM)",
        "calendar_year": year,
        "financial_year": plan["financial_year"],
        "timezone": plan["timezone"],
        "working_days": plan["working_days"],
        "generated": date.today().isoformat(),
        "notes": ("Generated from the 2027 template rules. "
                  + " ".join(report["warnings"])).strip(),
        "holidays": [{"date": h["date"].isoformat(), "name": h["name"],
                      "type": h["kind"], "confirmed": h["confirmed"]}
                     for h in plan["holidays"]],
        "closures": [{"start": c["start"].isoformat(),
                      "end": c["end"].isoformat(), "name": c["name"]}
                     for c in plan["closures"]],
        "observances": [{"start": o["start"].isoformat(),
                         "end": o["end"].isoformat(), "name": o["name"]}
                        for o in plan["observances"]],
        "non_working_weekdays": [d.isoformat()
                                 for d in plan["non_working_weekdays"]],
        "daily_routines": [
            {"start_time": (r["start_time"].strftime("%H:%M")
                            if r["start_time"] else None),
             "end_time": (r["end_time"].strftime("%H:%M")
                          if r["end_time"] else None),
             "title": r["title"], "department": r["department"],
             "lead": r["lead_role"], "output_record": r["output_record"],
             "recurrence": r["recurrence_rule"],
             "skip_dates": r["skip_dates"]}
            for r in result["routines"]],
        "events": [
            {"event_id": e["event_id"], "date": e["on_date"].isoformat(),
             "weekday": e["on_date"].strftime("%a"),
             "start_time": (e["start_time"].strftime("%H:%M")
                            if e["start_time"] else None),
             "end_time": (e["end_time"].strftime("%H:%M")
                          if e["end_time"] else None),
             "title": e["title"], "category": e["category"],
             "department": e["department"], "cadence": e["cadence"],
             "lead": e["lead_role"],
             "participants": e["participant_roles"],
             "output_record": e["output_record"],
             "notes": e["notes"] or "", "status": e["status"]}
            for e in result["events"]],
        "review": {
            "publishable": result["publishable"],
            "errors": [dict(f, on_date=str(f["on_date"]))
                       for f in result["conflicts"]["errors"]],
            "warnings": [dict(f, on_date=str(f["on_date"]))
                         for f in result["conflicts"]["warnings"]],
            "titles_to_reword": report["dates_in_titles"],
            "titles_rewritten": report["years_rewritten"],
        },
    }


# ---------------------------------------------------------------------------
# Reading the rules back out of the database
#
# The tests derive templates from the seed file, which is right for a test:
# it checks the derivation and the generator in one pass. The API cannot,
# because an admin can edit a rule -- change the stock count's December
# override, correct the Q4 board meeting -- and a generator that re-derived
# from the seed would silently ignore every edit they made.
# ---------------------------------------------------------------------------

async def templates_for_generation(session) -> list[dict]:
    """The active rule templates, as `expand` wants them.

    `templates_with_placements` already excludes the daily routines and
    returns a placement's weekday as an integer, which `_from_placement`
    accepts alongside the name form the derivation produces.
    """
    rows = await templates_mod.templates_with_placements(session)
    return [row for row in rows if row.get("active", True)]


async def routines_for_generation(session) -> list[dict]:
    """The daily routines to carry forward, from the most recent year only.

    Their codes are year-scoped -- BSM27-DAILY-01 -- so once 2028 is drafted
    the table holds two sets and a naive read would carry eighteen routines
    into 2029. The latest year's set is the one that reflects any edit, so
    that is the one that moves forward.
    """
    rows = (await session.execute(text("""
        SELECT code, title, category, department, start_time, end_time,
               lead_role, participant_roles, output_record,
               recurrence_rule, skip_dates
        FROM calendar_event_templates
        WHERE cadence = 'daily' AND active
        ORDER BY code, start_time
    """))).mappings().all()
    if not rows:
        return []

    # BSM27-DAILY-01 -> "27". Anything that does not parse is kept rather
    # than dropped: a routine with a hand-made code is still a routine.
    def year_key(code: str) -> str:
        head = (code or "").split("-")[0]
        return head[3:] if head.startswith("BSM") and len(head) > 3 else ""

    latest = max((year_key(r["code"]) for r in rows), default="")
    chosen = [r for r in rows if year_key(r["code"]) == latest] or list(rows)
    return [{
        "title": r["title"], "category": r["category"],
        "department": r["department"], "start_time": r["start_time"],
        "end_time": r["end_time"], "lead": r["lead_role"],
        "output_record": r["output_record"],
        "recurrence": r["recurrence_rule"],
        "skip_dates": (r["skip_dates"] or [None])[0]
        if isinstance(r["skip_dates"], list) else r["skip_dates"],
    } for r in sorted(chosen, key=lambda r: (str(r["start_time"] or ""),
                                             r["title"] or ""))]
