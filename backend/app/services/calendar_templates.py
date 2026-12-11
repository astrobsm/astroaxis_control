"""Company calendar, stage 5a: deriving the rules from the year we have.

WHAT THIS DOES
==============
Reads the 2027 seed and writes one template row per recurring thing, so that
stage 5c has something to generate 2028 from. The 2027 events were imported as
565 dates with no rules behind them, and dates cannot produce another year.

ONLY THE RULES ARE WRITTEN DOWN HERE
====================================
`RULES` holds, per group, the recurrence rule and the move policy -- the part
that had to be worked out and verified. Everything else on a template (title,
category, department, times, lead role, participants, output record) is read
out of the seed, because the seed is already the authority on it and a second
copy typed into this file would be a second thing to keep in step.

THE OVERRIDES ARE DERIVED, NOT TYPED
====================================
For every template whose rule produces dates, the loader replays the rule over
2027 and compares against what the seed actually says. Any month where they
disagree becomes an override row carrying the real date's placement.

That inverts the usual risk. A hand-typed override list is a claim that has to
be checked; a derived one makes "these rules reproduce 2027 exactly" true by
construction, and what needs checking instead is the SIZE of the diff -- which
the report states per template. A rule needing one override in January is a
good rule with a known exception. A rule needing six is a bad guess, and
`derive()` says so rather than burying it in rows.

PREP EVENTS ARE TEMPLATES, NOT A RELATIONSHIP
=============================================
A board pack goes out exactly seven days before its board meeting, and a
planning meeting roughly three weeks before its seminar. The first is worth
noticing: a pack placed on the (n-1)th Thursday of a month is ALWAYS seven
days before the nth Thursday, in every year, because consecutive occurrences
of the same weekday are a week apart. So storing the pack as its own placement
is not an approximation of "minus seven days" -- it is the same thing, and
`test_a_pack_placement_is_always_exactly_a_week_earlier` proves it.

The planning meetings are not so tidy: they sit 16 to 23 days before their
seminar, because three weeks back from the Q1 seminar lands inside the
Christmas closure. There is no offset that reproduces all eight, so their 2027
placements are kept and stage 5c's conflict rules check the gap is still
sensible rather than pretending a single number generated it.

WHAT IT REFUSES TO GUESS
========================
Four groups are stored verbatim: the academic seminar, the community outreach,
the safety drill and the supplier evaluation. Their 2027 dates are decisions,
not patterns -- see the stage 5a migration docstring. They are loaded with
`confidence = 'verbatim'` so that whoever reviews a generated year knows which
dates came from a rule and which came from somebody's judgement in 2026.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import calendar_rules as rules
from app.services.calendar import DATA_DIR, SEED_JSON, _as_time, _audit
from app.services.calendar import _is_major as cal_is_major

SEED_YEAR = 2027

# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------
# Keyed by (title stem, cadence) exactly as the seed groups them: the stem is
# the title with any ': topic' or ' (Q1)' suffix removed, so one entry covers
# all twelve monthly trainings.
#
# `months` makes a monthly rule quarterly. `placements` is for a rule of
# 'explicit', as (month, nth, weekday) where nth of None means the last one.
# `weekend` is the only way an event legitimately lands on a Saturday.

W = "same_week_forward_then_back"
N = "next_working_day"
P = "previous_working_day"

RULES: dict[tuple[str, str], dict] = {
    # -- weekly: all eight reproduce 2027 to the day -------------------
    ("Management meeting", "weekly"): {"rule": "weekly:MON", "policy": N},
    ("Production and quality review", "weekly"): {
        "rule": "weekly:TUE", "policy": N},
    ("SOP refresher", "weekly"): {"rule": "weekly:WED", "policy": W},
    ("Sales pipeline and key-account review", "weekly"): {
        "rule": "weekly:WED", "policy": W},
    ("Marketing content and customer-education plan", "weekly"): {
        "rule": "weekly:THU", "policy": W},
    ("Stock spot count", "weekly"): {"rule": "weekly:THU", "policy": W},
    ("Delivery performance review", "weekly"): {
        "rule": "weekly:FRI", "policy": W},
    ("Week close", "weekly"): {"rule": "weekly:FRI", "policy": W},

    # -- monthly -------------------------------------------------------
    ("Complaints, returns and adverse-event review", "monthly"): {
        "rule": "monthly:nth:1:TUE", "policy": N},
    ("Monthly quality review", "monthly"): {
        "rule": "monthly:nth:1:TUE", "policy": N},
    ("Financial and sales report", "monthly"): {
        "rule": "monthly:nth:2:TUE", "policy": N},
    ("Supplier and purchasing review", "monthly"): {
        "rule": "monthly:nth:2:THU", "policy": N},
    ("Equipment maintenance check and pest-control visit", "monthly"): {
        "rule": "monthly:nth:3:THU", "policy": N},
    ("Monthly training", "monthly"): {
        "rule": "monthly:nth:3:WED", "policy": N},
    ("Staff meeting and recognition", "monthly"): {
        "rule": "monthly:last:FRI", "policy": W, "months": list(range(1, 12))},
    # The last working day of the month, which is NOT the last Friday: 31
    # March 2027 is a working Wednesday and the seed uses it.
    #
    # December is included and picks up an override. The last day of December
    # is inside the Christmas closure, so the rule walks back to the 23rd,
    # while the 2027 calendar holds this count on the 17th as day two of the
    # year-end count. The override records the 17th.
    #
    # That override is the most fragile row the loader produces, and it is
    # called out here rather than discovered later: it says "the third Friday
    # of December", which in 2027 is the day after the year-end count's day
    # one and in 2028 is six days BEFORE it. Stage 5c checks that a day-two
    # event still follows its day one, and the review step shows this note.
    ("Full physical stock count and reconciliation against inventory "
     "software", "monthly"): {
        "rule": "monthly:last_day", "policy": P,
        "note": "December is day two of the year-end stock count, not a "
                "month-end count. Check it still falls the working day after "
                "the year-end count's day one before publishing."},

    # -- quarterly: a monthly rule over four months --------------------
    ("Internal GMP audit", "quarterly"): {
        "rule": "monthly:nth:2:TUE", "policy": N, "months": [2, 5, 8, 11]},
    ("Mock recall of one batch", "quarterly"): {
        "rule": "monthly:last:WED", "policy": N, "months": [2, 5, 8, 11]},
    ("Customer satisfaction survey opens", "quarterly"): {
        "rule": "monthly:day:1", "policy": N, "months": [3, 6, 9, 12]},

    # -- quarterly: decisions, kept verbatim ---------------------------
    ("Quarterly academic seminar on wound care", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "placements": [(1, 3, "THU"), (5, 4, "THU"), (8, 4, "THU"),
                       (11, 3, "THU")],
        "note": "The 3rd, 4th, 4th and 3rd Thursday. Four decisions, not a "
                "pattern -- no single rule fits them."},
    ("Quarterly community wound care outreach", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "weekend": True,
        "placements": [(3, 2, "SAT"), (6, 3, "SAT"), (9, 3, "SAT"),
                       (12, 1, "SAT")],
        "note": "The only Saturday events in the calendar. The 2nd, 3rd, 3rd "
                "and 1st Saturday -- no single rule fits them."},
    ("Health and safety drill", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "placements": [(3, None, "WED"), (6, 4, "THU"), (9, 4, "THU"),
                       (12, 2, "WED")],
        "note": "Varies in weekday as well as week."},
    ("Supplier evaluation", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "placements": [(6, 2, "TUE"), (9, 2, "TUE"), (12, 1, "TUE")],
        "note": "Three of the four quarters. The March one has a different "
                "title and is a template of its own."},
    ("Supplier evaluation and approved-supplier list update", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "placements": [(3, 3, "MON")],
        "note": "Q1's supplier evaluation, under its own title."},

    # -- the board, and the quarter's people events --------------------
    ("Q1 Board of Directors meeting", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(1, 4, "THU")]},
    ("Q2 Board of Directors meeting", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(4, 4, "THU")]},
    ("Q3 Board of Directors meeting", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(7, 4, "THU")]},
    # The fourth Thursday everywhere else, the THIRD here. This is the
    # discrepancy the admin guide asks the owner to settle; it is recorded as
    # the date the seed actually has rather than corrected to the rule.
    ("Q4 Board of Directors meeting", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "placements": [(10, 3, "THU")],
        "note": "The THIRD Thursday, where Q1 to Q3 are the fourth and the "
                "written rules say the fourth. Awaiting the owner's "
                "decision; see docs/company-calendar-admin-guide.md."},
    ("Q1 performance check-ins", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(3, 4, "MON")]},
    ("Q2 performance check-ins", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(6, 3, "MON")]},
    ("Q3 performance check-ins", "quarterly"): {
        "rule": "explicit", "policy": N, "placements": [(9, 3, "MON")]},

    # -- prep events: their own templates, see the docstring -----------
    ("Board pack circulated", "quarterly"): {
        "rule": "explicit", "policy": P, "prep_for": "Board of Directors "
                                                     "meeting",
        "placements": [(1, 3, "THU"), (4, 3, "THU"), (7, 3, "THU"),
                       (10, 2, "THU")],
        "note": "One nth earlier than its board meeting, which is exactly "
                "seven days in every year."},
    ("Planning meeting", "quarterly"): {
        "rule": "explicit", "policy": N, "confidence": "verbatim",
        "prep_for": "the seminar or outreach it names",
        "placements": [(1, 1, "TUE"), (2, 3, "FRI"), (5, 1, "THU"),
                       (5, 4, "FRI"), (8, 1, "THU"), (8, 4, "FRI"),
                       (10, 4, "THU"), (11, 2, "THU")],
        "note": "16 to 23 days before what it plans -- three weeks back from "
                "the Q1 seminar falls inside the Christmas closure, so no "
                "single offset reproduces all eight."},

    # -- annual --------------------------------------------------------
    ("New year resumption and launch of FY2027 plan", "annual"): {
        "rule": "annual:year_opens", "policy": N},
    ("Annual General Meeting of shareholders", "annual"): {
        "rule": "annual:nth:3:THU:MAR", "policy": N},
    ("Annual equipment calibration and validation", "annual"): {
        "rule": "annual:nth:2:TUE:APR", "policy": N},
    ("Full GMP self-inspection of the facility", "annual"): {
        "rule": "annual:nth:3:TUE:JUN", "policy": N},
    ("Mid-year review of plan, budget and KPIs", "annual"): {
        "rule": "annual:nth:1:TUE:JUL", "policy": N},
    ("Annual SOP review begins", "annual"): {
        "rule": "annual:nth:1:MON:SEP", "policy": N},
    ("Company anniversary and customer appreciation event", "annual"): {
        "rule": "annual:last:FRI:OCT", "policy": P,
        "note": "The seed's own note says to move this to the actual "
                "founding date if it differs."},
    ("Strategy and budget retreat for FY2028", "annual"): {
        "rule": "annual:nth:2:FRI:NOV", "policy": N},
    ("Annual staff appraisals and SOP/GMP recertification", "annual"): {
        "rule": "annual:nth:3:MON:NOV", "policy": N},
    ("Board pack circulated", "annual"): {
        "rule": "annual:nth:1:THU:DEC", "policy": P,
        "prep_for": "Year-end Board meeting",
        "note": "One Thursday before the year-end board meeting, which is "
                "exactly seven days in every year."},
    ("Year-end Board meeting", "annual"): {
        "rule": "annual:nth:2:THU:DEC", "policy": N},
    ("Year-end stock count, day 1", "annual"): {
        "rule": "annual:nth:3:THU:DEC", "policy": P},
    ("Financial year end", "annual"): {
        "rule": "annual:fixed:12-20", "policy": P,
        "note": "The financial year runs 21 December to 20 December, so this "
                "is a fixed date and not a weekday."},
    ("FY2028 begins", "annual"): {
        "rule": "annual:fixed:12-21", "policy": N,
        "note": "The first day of the new financial year. Fixed."},
    ("End-of-year awards and staff appreciation", "annual"): {
        "rule": "annual:fixed:12-22", "policy": P,
        "note": "The last major event before the closure begins on 24 "
                "December."},
}

# Titles carrying a year, and titles carrying a date. The generator cannot
# rewrite prose, so a 2028 calendar would otherwise hold an event called
# "launch of FY2027 plan", or one called "(22-24 Mar)" sitting in a
# different week than its own title names. Both are reported and neither is
# ever silently changed: these are somebody's words.
_YEAR_IN_TITLE = re.compile(r"\b(?:FY\s*)?(?:19|20)\d{2}\b",
                            re.IGNORECASE)

_DATE_IN_TITLE = re.compile(
    r"\b(\d{1,2}\s*[-–]\s*\d{1,2}\s+"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"|\d{1,2}\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"(\s+\d{4})?)\b", re.IGNORECASE)


def _stem(title: str) -> str:
    """The title with a ': topic' or ' (Q1)' suffix removed.

    The same split the seed's own groups fall along, and the reason one
    template can carry twelve monthly trainings.
    """
    return title.split(": ")[0].split(" (")[0]


def _code(stem: str, cadence: str) -> str:
    """A stable, year-free code.

    Year-free on purpose. The daily routines imported in stage 1 are coded
    BSM27-DAILY-01, which is right for a routine recorded against one year and
    wrong for a rule meant to generate any year: a 2028 run would make a
    second copy of all nine under BSM28.
    """
    # Any four-digit year is stripped out of the slug. Several titles carry
    # one -- "launch of FY2027 plan", "Strategy and budget retreat for FY2028"
    # -- and a code containing 2027 would make a 2028 run insert a second
    # template beside the first instead of reusing it. The TITLE keeps its
    # year, because changing somebody's words is not this loader's job; the
    # report names every title that carries one.
    #
    # No word boundary before the digits: "FY2027" has none between the
    # letters and the numbers, and that is the form most of these titles use.
    stripped = re.sub(r"(?:19|20)\d{2}", "", stem)
    slug = re.sub(r"[^a-z0-9]+", "-", stripped.lower()).strip("-")[:48]
    return f"TPL-{cadence.upper()[:4]}-{slug}"


def load_seed(path: Optional[Path] = None) -> dict:
    source = path or SEED_JSON
    return json.loads(Path(source).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Deriving
# ---------------------------------------------------------------------------

def _blocked_from_seed(seed: dict):
    """`is_blocked` built from the seed's holidays and closures.

    An observance -- Easter Sunday -- is not blocking. The office is not
    closed for it, and the calendar shades it rather than claiming otherwise.
    """
    holidays = {h["date"]: h for h in seed["holidays"]}
    closures = [(date.fromisoformat(c["start"]), date.fromisoformat(c["end"]))
                for c in seed["closures"]]

    def factory(allow_weekend: bool = False):
        def is_blocked(day: date):
            found = holidays.get(day.isoformat())
            if found and found["type"] != "observance":
                return found["name"]
            for start, end in closures:
                if start <= day <= end:
                    return "Christmas closure"
            if day.isoweekday() == 7:
                return "Sunday"
            if day.isoweekday() == 6 and not allow_weekend:
                return "Saturday"
            return None
        return is_blocked
    return factory


def _operating_window(seed: dict) -> tuple[date, date]:
    """The days an event may be placed on: from the opening to the closure.

    An event that moves out of this is dropped, which is why each weekly event
    appears 51 times and not 52.
    """
    opens = min(date.fromisoformat(e["date"]) for e in seed["events"])
    december = [date.fromisoformat(c["start"]) for c in seed["closures"]
                if date.fromisoformat(c["start"]).month == 12]
    if not december:
        raise ValueError(
            "The seed has no closure starting in December, so there is no "
            "end to the operating year. Check the closures block.")
    return opens, min(december) - timedelta(days=1)


def _placement_of(day: date) -> tuple[int, Optional[int], str]:
    """A date as (month, nth, weekday), preferring 'last' where it is one.

    'Last' rather than the number, wherever the date IS the final such weekday
    of its month. The last Friday is the last Friday in every year; the fifth
    Friday exists in only some, and a placement that said 5 would vanish in
    the months that have four.
    """
    nth = (day.day - 1) // 7 + 1
    if (day + timedelta(days=7)).month != day.month:
        return day.month, None, rules.WEEKDAY_NAME[day.isoweekday()]
    return day.month, nth, rules.WEEKDAY_NAME[day.isoweekday()]


def derive(seed: Optional[dict] = None) -> tuple[list[dict], dict]:
    """Templates ready to load, and a report on how well each rule fits.

    The report is the point of this function as much as the templates are. It
    names every group the seed has that `RULES` does not cover, every rule that
    needed more than one override, and every title carrying a date that the
    generator cannot rewrite.
    """
    seed = seed or load_seed()
    year = seed.get("calendar_year", SEED_YEAR)
    blocked_factory = _blocked_from_seed(seed)
    window = _operating_window(seed)

    groups: dict[tuple[str, str], list[dict]] = {}
    for event in seed["events"]:
        groups.setdefault((_stem(event["title"]), event["cadence"]),
                          []).append(event)
    for items in groups.values():
        items.sort(key=lambda e: e["date"])

    templates: list[dict] = []
    report: dict[str, Any] = {
        "year": year, "groups": len(groups), "templates": 0,
        "events_covered": 0, "events_total": len(seed["events"]),
        "not_covered": [], "overrides": {}, "poor_fit": [],
        "dates_in_titles": [], "years_in_titles": [], "verbatim": [],
        "unused_rules": [], "mismatches": [],
    }

    for (stem, cadence), items in sorted(groups.items()):
        spec = RULES.get((stem, cadence))
        if spec is None:
            report["not_covered"].append(
                {"stem": stem, "cadence": cadence, "events": len(items),
                 "dates": [e["date"] for e in items]})
            continue

        first = items[0]
        actual = [date.fromisoformat(e["date"]) for e in items]
        titles = [e["title"] for e in items]

        placements = [
            {"month": m, "nth": n, "weekday": w, "is_override": False,
             "ordinal": i, "note": None}
            for i, (m, n, w) in enumerate(spec.get("placements") or [])]

        months = spec.get("months")
        policy = spec.get("policy", N)
        weekend = bool(spec.get("weekend"))

        produced = _replay(spec["rule"], year=year, months=months,
                           policy=policy, weekend=weekend,
                           placements=placements, window=window,
                           blocked_factory=blocked_factory)

        overrides = _overrides_for(produced, actual)
        placements += overrides
        if overrides:
            report["overrides"][stem] = [
                {"month": o["month"], "nth": o["nth"],
                 "weekday": o["weekday"]} for o in overrides]
        # One exception to a rule is a rule with an exception. Several means
        # the rule is a bad guess, and that is worth saying out loud rather
        # than storing six rows that quietly reproduce a list of dates.
        if len(overrides) > 1 and spec["rule"] != "explicit":
            report["poor_fit"].append(
                {"stem": stem, "rule": spec["rule"],
                 "overrides": len(overrides),
                 "of_months": len(actual)})

        for title in sorted(set(titles)):
            if _DATE_IN_TITLE.search(title):
                report["dates_in_titles"].append(title)
            if _YEAR_IN_TITLE.search(title):
                report["years_in_titles"].append(title)

        confidence = spec.get("confidence", "derived")
        if confidence == "verbatim":
            report["verbatim"].append(stem)

        rotation = titles if len(set(titles)) > 1 else []

        template = {
            "code": _code(stem, cadence),
            "title": first["title"] if not rotation else stem,
            "title_rotation": rotation,
            "category": first["category"],
            "department": first.get("department"),
            "cadence": cadence,
            "recurrence_rule": spec["rule"],
            "months": months or [],
            "start_time": first.get("start_time"),
            "end_time": first.get("end_time"),
            "lead_role": first.get("lead"),
            "participant_roles": first.get("participants"),
            "output_record": first.get("output_record"),
            "is_major": _is_major(first, items),
            "allow_weekend": weekend,
            "move_policy": policy,
            "placements": placements,
            "confidence": confidence,
            "derived_from_year": year,
            "notes": _notes_for(spec, first),
            "sort_order": _SORT.get(cadence, 99),
            "outcome_form": None,
            "prep_offset_days": None,
            "prep_title": None,
        }

        # The derivation checks its own work.
        #
        # Overrides are built from the diff against these same dates, so for
        # the current rule set this is expected to agree -- and that is exactly
        # why it has to be asserted here rather than only in a test. An
        # override can only express a month holding ONE occurrence, so a weekly
        # rule that went wrong in some month cannot be patched by one and would
        # otherwise leave a template that quietly fails to reproduce the year
        # it was derived from. Nothing else in `derive` would notice.
        final = expand(template, year=year, blocked_factory=blocked_factory,
                       window=window, year_opens=window[0])
        if final != sorted(actual):
            report["mismatches"].append({
                "stem": stem, "rule": spec["rule"],
                "missing": [d.isoformat() for d in actual if d not in final],
                "extra": [d.isoformat() for d in final if d not in actual],
            })

        templates.append(template)
        report["events_covered"] += len(items)

    report["templates"] = len(templates)
    # A rule for a group the seed does not have is dead weight at best, and a
    # mistyped stem at worst -- in which case the real group is sitting in
    # `not_covered` while this entry looks like it is doing its job.
    report["unused_rules"] = sorted(
        f"{stem} [{cadence}]" for (stem, cadence) in RULES
        if (stem, cadence) not in groups)
    return templates, report


_SORT = {"annual": 10, "quarterly": 20, "monthly": 30, "weekly": 40,
         "daily": 50}


def _notes_for(spec: dict, first: dict) -> Optional[str]:
    parts = []
    if spec.get("note"):
        parts.append(spec["note"])
    if spec.get("prep_for"):
        parts.append(f"Prepares for {spec['prep_for']}.")
    if first.get("notes"):
        parts.append(f"From the 2027 seed: {first['notes']}")
    return " ".join(parts) or None


def _is_major(first: dict, items: list[dict]) -> bool:
    """Major means the conflict rules protect it.

    Asks `calendar._is_major`, which is the one definition: the title phrases
    in `calendar.MAJOR_TITLES`, minus anything that is a preparation task.

    This used to decide it from the cadence -- quarterly or annual -- on the
    stated grounds that the stage-1 import did the same. It does not, and the
    two answers were wrong in both directions. Cadence marked the thirteen
    board packs and planning meetings major, which stage 1 deliberately
    excludes because circulating a document does not stop a company, and it
    missed all twelve monthly stock counts, which stage 1 protects. A
    generated year would have shielded the paperwork from Holy Week and left
    the stock counts exposed.
    """
    return any(cal_is_major(item["title"], item.get("category") or "")
               for item in items)


def _replay(rule: str, *, year: int, months, policy: str, weekend: bool,
            placements: list[dict], window: tuple[date, date],
            blocked_factory) -> list[date]:
    """Every date a rule and its placements produce, placed and windowed."""
    is_blocked = blocked_factory(weekend)
    rows = [p for p in placements if not p["is_override"]]
    out = []
    for nominal in rules.occurrences(rule, year=year, months=months,
                                     placements=rows):
        placed = rules.place(nominal, is_blocked=is_blocked, policy=policy,
                             allow_weekend=weekend)
        if placed is not None and window[0] <= placed <= window[1]:
            out.append(placed)
    return sorted(set(out))


def _overrides_for(produced: list[date],
                   actual: list[date]) -> list[dict]:
    """An override row for every month where the rule and the seed disagree.

    Compared per month rather than per date, because an override replaces the
    rule for one month and the unique index enforces one per month. A month the
    rule produced nothing for is left alone: that is a missing event, which the
    report counts, and inventing an override for it would hide it.
    """
    by_month_produced: dict[int, list[date]] = {}
    by_month_actual: dict[int, list[date]] = {}
    for day in produced:
        by_month_produced.setdefault(day.month, []).append(day)
    for day in actual:
        by_month_actual.setdefault(day.month, []).append(day)

    out = []
    for month in sorted(by_month_actual):
        want = sorted(by_month_actual[month])
        got = sorted(by_month_produced.get(month, []))
        if want == got or not got:
            continue
        # One override per month, so a month with two differing occurrences
        # cannot be expressed and is reported as a poor fit instead.
        if len(want) != 1:
            continue
        month_no, nth, weekday = _placement_of(want[0])
        out.append({"month": month_no, "nth": nth, "weekday": weekday,
                    "is_override": True, "ordinal": None,
                    "note": (f"The rule gives {got[0]}; the {want[0].year} "
                             f"calendar has {want[0]}.")})
    return out


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

async def load(session: AsyncSession, *, templates: Optional[list] = None,
               actor=None) -> dict:
    """Write the templates. Idempotent on `code`.

    The same shape as the seed import, which is idempotent on
    `calendar_events.event_id`: running it twice reports nothing created and
    changes nothing, so it is safe to re-run after editing a rule.

    A template's placements are REPLACED rather than merged. Merging would
    make a removed placement impossible to remove, and the rows carry no
    identity a caller could address.
    """
    templates = templates if templates is not None else derive()[0]
    created = updated = 0
    placements_written = 0

    for template in templates:
        row = (await session.execute(text("""
            INSERT INTO calendar_event_templates
                (code, title, category, department, cadence, recurrence_rule,
                 months, title_rotation, start_time, end_time, lead_role,
                 participant_roles, output_record, is_major, allow_weekend,
                 move_policy, confidence, derived_from_year, notes,
                 sort_order, active)
            VALUES (:code, :title, :cat, :dept, :cadence, :rule,
                    CAST(:months AS jsonb), CAST(:rotation AS jsonb), :st, :et,
                    :lead, :parts, :output, :major, :weekend,
                    :policy, :confidence, :from_year, :notes,
                    :sort_order, TRUE)
            ON CONFLICT (code) DO UPDATE SET
                title = EXCLUDED.title,
                category = EXCLUDED.category,
                department = EXCLUDED.department,
                cadence = EXCLUDED.cadence,
                recurrence_rule = EXCLUDED.recurrence_rule,
                months = EXCLUDED.months,
                title_rotation = EXCLUDED.title_rotation,
                start_time = EXCLUDED.start_time,
                end_time = EXCLUDED.end_time,
                lead_role = EXCLUDED.lead_role,
                participant_roles = EXCLUDED.participant_roles,
                output_record = EXCLUDED.output_record,
                is_major = EXCLUDED.is_major,
                allow_weekend = EXCLUDED.allow_weekend,
                move_policy = EXCLUDED.move_policy,
                confidence = EXCLUDED.confidence,
                derived_from_year = EXCLUDED.derived_from_year,
                notes = EXCLUDED.notes,
                sort_order = EXCLUDED.sort_order,
                updated_at = now()
            RETURNING id, (created_at = updated_at) AS is_new
        """), {
            "code": template["code"], "title": template["title"],
            "cat": template["category"], "dept": template["department"],
            "cadence": template["cadence"], "rule": template["recurrence_rule"],
            "months": json.dumps(template["months"]),
            "rotation": json.dumps(template["title_rotation"]),
            "st": _as_time(template["start_time"]),
            "et": _as_time(template["end_time"]),
            "lead": template["lead_role"],
            "parts": template["participant_roles"],
            "output": template["output_record"],
            "major": template["is_major"], "weekend": template["allow_weekend"],
            "policy": template["move_policy"],
            "confidence": template["confidence"],
            "from_year": template["derived_from_year"],
            "notes": template["notes"], "sort_order": template["sort_order"],
        })).mappings().first()

        template_id = str(row["id"])
        if row["is_new"]:
            created += 1
        else:
            updated += 1

        await session.execute(text(
            "DELETE FROM calendar_template_placements"
            " WHERE template_id = CAST(:t AS uuid)"), {"t": template_id})
        for place in template["placements"]:
            await session.execute(text("""
                INSERT INTO calendar_template_placements
                    (template_id, month, nth, weekday, is_override, note,
                     ordinal)
                VALUES (CAST(:t AS uuid), :month, :nth, :weekday, :override,
                        :note, :ordinal)
            """), {
                "t": template_id, "month": place["month"],
                "nth": place["nth"],
                "weekday": (rules.WEEKDAYS[place["weekday"]]
                            if isinstance(place["weekday"], str)
                            else place["weekday"]),
                "override": place["is_override"], "note": place.get("note"),
                "ordinal": place.get("ordinal"),
            })
            placements_written += 1

    await _audit(session, action="templates_loaded", user=actor,
                 after={"created": created, "updated": updated,
                        "placements": placements_written})

    return {"created": created, "updated": updated,
            "placements": placements_written,
            "templates": len(templates)}


async def templates_with_placements(session: AsyncSession) -> list[dict]:
    """Every rule template and its placements, for a screen or a generator."""
    rows = (await session.execute(text("""
        SELECT id, code, title, title_rotation, category, department, cadence,
               recurrence_rule, months, start_time, end_time, lead_role,
               participant_roles, output_record, is_major, allow_weekend,
               move_policy, confidence, derived_from_year, notes, sort_order,
               active
        FROM calendar_event_templates
        WHERE cadence <> 'daily'
        ORDER BY sort_order, code
    """))).mappings().all()

    out = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        item["placements"] = [dict(p) for p in (await session.execute(text("""
            SELECT month, nth, weekday, is_override, note, ordinal
            FROM calendar_template_placements
            WHERE template_id = CAST(:t AS uuid)
            ORDER BY is_override, ordinal NULLS LAST, month
        """), {"t": item["id"]})).mappings().all()]
        for place in item["placements"]:
            place["weekday_name"] = rules.WEEKDAY_NAME.get(place["weekday"])
        out.append(item)
    return out


def expand(template: dict, *, year: int, blocked_factory,
           window: tuple[date, date],
           year_opens: Optional[date] = None) -> list[date]:
    """Every date one template means in a year: the generator's core step.

    Overrides are applied by MONTH: a month with an override takes its date
    from the override row and ignores what the rule would have said for that
    month. The rule still governs every other month, which is the whole point
    of an override being a row rather than an edit to the rule.
    """
    placements = template.get("placements") or []
    base_rows = [p for p in placements if not p.get("is_override")]
    overrides = {p["month"]: p for p in placements if p.get("is_override")}

    rule = template["recurrence_rule"]
    if rule == "annual:year_opens":
        # The only rule this module cannot resolve on its own: when the year
        # opens depends on the closure, which depends on the holidays.
        nominal = [year_opens] if year_opens else []
    else:
        nominal = rules.occurrences(
            rule, year=year, months=template.get("months") or None,
            placements=base_rows)

    if overrides:
        nominal = [d for d in nominal if d.month not in overrides]
        for month in sorted(overrides):
            found = rules._from_placement(overrides[month], year)
            if found is not None:
                nominal.append(found)
        nominal.sort()

    weekend = bool(template.get("allow_weekend"))
    is_blocked = blocked_factory(weekend)
    policy = template.get("move_policy") or "next_working_day"

    out = []
    for day in nominal:
        placed = rules.place(day, is_blocked=is_blocked, policy=policy,
                             allow_weekend=weekend)
        if placed is not None and window[0] <= placed <= window[1]:
            out.append(placed)
    return sorted(set(out))
