"""Company calendar, stage 5c: what makes a generated year wrong.

WHAT THIS DOES
==============
A list of dated events and a year's unavailable days go in; a list of findings
comes out. Nothing here writes anything, and nothing here MOVES anything --
the rule engine places events and this says whether the result is publishable.
Keeping the two apart is what lets the generator show a person the problems
instead of silently shuffling dates until the checks pass.

WHERE THE RULES COME FROM, AND WHICH ARE GUESSES
================================================
Three are the brief's, recorded in stage 1's migration beside `is_major`: a
major event may not land in Holy Week, nor within two working days after an
election, nor on the same day as another major event with the same lead.

Three more are derived from the 2027 calendar the company approved, by
measuring what that year actually satisfies rather than by deciding what a
calendar ought to look like:

    no event on an unavailable day    0 violations in 2027
    a board pack is exactly 7 days
      before its board meeting        all 5 exact
    a planning meeting is 14 to 28
      days before what it plans       all 8 within 16 to 23

A rule the approved year breaks is a rule that fires on every generated year
and gets switched off, so each was checked against the seed before it was
written down. One of the brief's own three turned out to be broken by the
brief's own year -- see ELECTION_WORKING_DAYS below -- and it is reported as a
warning for that reason, not as an error.

ERRORS AND WARNINGS ARE NOT THE SAME DECISION
=============================================
An ERROR means the year must not be published: an event on a public holiday is
not a judgement call. A WARNING means a person should look: two major events on
one day might be a crowded week or might be a mistake, and only somebody who
knows what else is happening can say. The generator refuses to publish a year
with errors and publishes one with warnings once a person has seen them.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable, Iterable, Optional, Sequence

# The brief says "within two working days after an election". It does not say
# whether the polling day itself counts, and the difference matters: Nigeria's
# 2027 elections are both Saturdays, so counting working days puts the window
# on the Monday and Tuesday after.
#
# Read that way, the company's own approved 2027 calendar breaks this rule
# once -- the internal GMP audit on Tuesday 9 February, two working days after
# the 6 February governorship election. Which means it cannot be an error. It
# may well be deliberate (an internal audit is not a public event and the
# restriction is on movement), or it may be an oversight nobody caught. Either
# way the generator reports it and a person decides.
ELECTION_WORKING_DAYS = 2

# Measured, not chosen. All five board packs in 2027 are exactly seven days
# before their meeting, and stage 5a proved that holds in every year: a pack
# stored as the (n-1)th Thursday is always exactly a week before the nth.
BOARD_PACK_DAYS = 7

# Also measured. The eight planning meetings run from 16 to 23 days before
# what they plan -- not a fixed offset, because the planning meeting is on a
# weekday and the outreach it plans is on a Saturday, so the gap breathes with
# the weekday alignment. The band is wide enough that 2027 sits inside it with
# room, and narrow enough to catch a planning meeting that lands after its own
# seminar or three days before it.
PLANNING_MIN_DAYS = 14
PLANNING_MAX_DAYS = 28

# 2027's busiest lead has three events in a day, twice in the year. Four is
# therefore a thing that has never happened, and worth a look rather than a
# refusal: a generated year can legitimately be busier than a seeded one.
LEAD_EVENTS_PER_DAY = 3

SEVERITIES = ("error", "warning")


class Finding(dict):
    """One problem, as a plain dict so it serialises without a converter.

    Keys: rule, severity, on_date, event_id, title, detail, and whatever else
    the rule that raised it wants to say.
    """


def _finding(rule: str, severity: str, *, event: Optional[dict] = None,
             detail: str = "", **extra) -> Finding:
    if severity not in SEVERITIES:
        raise ValueError(f"{severity!r} is not a severity")
    found = Finding({
        "rule": rule,
        "severity": severity,
        "on_date": (event or {}).get("on_date"),
        "event_id": (event or {}).get("event_id"),
        "title": (event or {}).get("title"),
        "detail": detail,
    })
    found.update(extra)
    return found


def _as_date(value) -> date:
    return date.fromisoformat(value) if isinstance(value, str) else value


def _normalise(events: Iterable[dict]) -> list[dict]:
    """One shape for a seeded event, a generated one and a database row.

    The seed calls the date `date` and the lead `lead`; the table calls them
    `on_date` and `lead_role`. The checker is run against all three -- that is
    the point of it -- so it accepts either rather than making each caller
    translate and get it subtly wrong.
    """
    out = []
    for event in events:
        day = event.get("on_date", event.get("date"))
        out.append({
            **event,
            "on_date": _as_date(day),
            "lead_role": event.get("lead_role") or event.get("lead"),
            "title": event.get("title") or "",
            "event_id": event.get("event_id"),
            "is_major": event.get("is_major"),
            "allow_weekend": bool(event.get("allow_weekend")),
        })
    return out


def _working_days_after(start: date, count: int, is_blocked) -> list[date]:
    """The next `count` days after `start` that are not blocked."""
    out: list[date] = []
    day = start
    while len(out) < count:
        day += timedelta(days=1)
        if not is_blocked(day):
            out.append(day)
        if (day - start).days > 60:          # cannot happen; not a silent loop
            break
    return out


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------

def _rule_unavailable_day(events, *, is_blocked, allow_weekend_blocked,
                          **_) -> list[Finding]:
    """No event on a holiday, an election day or a closure day.

    Saturday is the one exception and only for an event that says so: the four
    community outreaches. A Saturday event without `allow_weekend` is a
    finding, because nothing else in the calendar is supposed to be there.
    """
    found = []
    for event in events:
        day = event["on_date"]
        reason = (allow_weekend_blocked(day) if event["allow_weekend"]
                  else is_blocked(day))
        if reason:
            found.append(_finding(
                "unavailable_day", "error", event=event,
                detail=f"{day.isoformat()} is not available: {reason}",
                reason=reason))
    return found


def _rule_major_in_holy_week(events, *, blackouts, **_) -> list[Finding]:
    """No major event inside a span that refuses major events.

    Holy Week in practice, but the rule reads `blocks_major` rather than the
    name, so a span an admin adds behaves the same way. Ordinary events are
    fine there -- 2027 has ten inside Holy Week -- and only major ones are
    findings.
    """
    spans = [b for b in blackouts if b.get("blocks_major")
             and not b.get("blocks_all")]
    found = []
    for event in events:
        if not event["is_major"]:
            continue
        for span in spans:
            if _as_date(span["start"]) <= event["on_date"] <= _as_date(
                    span["end"]):
                found.append(_finding(
                    "major_in_blackout", "error", event=event,
                    detail=(f"a major event inside \"{span['name']}\""),
                    blackout=span["name"]))
                break
    return found


def _rule_major_after_election(events, *, elections, is_blocked,
                               **_) -> list[Finding]:
    """No major event in the working days just after an election.

    A WARNING and not an error: the approved 2027 calendar breaks it once. See
    ELECTION_WORKING_DAYS at the top of this module.
    """
    windows = []
    for poll in elections:
        day = _as_date(poll["date"] if "date" in poll else poll["on_date"])
        windows.append((day, poll.get("name") or "election",
                        _working_days_after(day, ELECTION_WORKING_DAYS,
                                            is_blocked)))
    found = []
    for event in events:
        if not event["is_major"]:
            continue
        for day, name, window in windows:
            if event["on_date"] in window:
                found.append(_finding(
                    "major_after_election", "warning", event=event,
                    detail=(f"within {ELECTION_WORKING_DAYS} working days of "
                            f"{name} on {day.isoformat()}"),
                    election=name, election_date=day.isoformat()))
                break
    return found


def _rule_two_majors_one_lead(events, **_) -> list[Finding]:
    """One person cannot run two major events on one day.

    The brief's rule. 2027 has no instance of it, and in fact no day in 2027
    carries two major events at all whoever leads them -- which is reported
    separately as a warning, because being stricter than the brief is a
    suggestion and not a refusal.
    """
    by_day_lead: dict[tuple, list[dict]] = defaultdict(list)
    for event in events:
        if event["is_major"]:
            by_day_lead[(event["on_date"], event["lead_role"])].append(event)

    found = []
    for (day, lead), items in sorted(by_day_lead.items(),
                                     key=lambda kv: (kv[0][0], str(kv[0][1]))):
        if len(items) < 2:
            continue
        titles = [i["title"] for i in items]
        for event in items:
            found.append(_finding(
                "two_majors_one_lead", "error", event=event,
                detail=(f"{lead} leads {len(items)} major events on "
                        f"{day.isoformat()}"),
                lead_role=lead, others=[t for t in titles
                                        if t != event["title"]]))
    return found


def _rule_two_majors_one_day(events, **_) -> list[Finding]:
    """Two major events on one day, whoever leads them. Advisory.

    Never happens in 2027. Stated as a warning because a generated year may
    legitimately be busier than a seeded one, and the person reviewing it is
    the one who knows whether the company can carry both.
    """
    by_day: dict[date, list[dict]] = defaultdict(list)
    for event in events:
        if event["is_major"]:
            by_day[event["on_date"]].append(event)

    found = []
    for day, items in sorted(by_day.items()):
        if len(items) < 2:
            continue
        leads = {i["lead_role"] for i in items}
        if len(leads) == 1:
            continue                  # already an error, above
        found.append(_finding(
            "two_majors_one_day", "warning", event=items[0],
            detail=(f"{len(items)} major events on {day.isoformat()}: "
                    + "; ".join(i["title"] for i in items)),
            titles=[i["title"] for i in items]))
    return found


def _rule_lead_overloaded(events, **_) -> list[Finding]:
    """More events for one lead in one day than has ever happened. Advisory."""
    by_day_lead: dict[tuple, list[dict]] = defaultdict(list)
    for event in events:
        by_day_lead[(event["on_date"], event["lead_role"])].append(event)

    found = []
    for (day, lead), items in sorted(by_day_lead.items(),
                                     key=lambda kv: (kv[0][0], str(kv[0][1]))):
        if len(items) <= LEAD_EVENTS_PER_DAY:
            continue
        found.append(_finding(
            "lead_overloaded", "warning", event=items[0],
            detail=(f"{lead} has {len(items)} events on {day.isoformat()}, "
                    f"where the most in 2027 was {LEAD_EVENTS_PER_DAY}"),
            lead_role=lead, count=len(items)))
    return found


def _parent_of(event: dict, events: Sequence[dict]) -> Optional[dict]:
    """The event a preparation task prepares for.

    Resolved the same way `calendar._link_prep_events` resolves it, and for
    the same reason: the relationship is written in the title and nowhere else.
    An unresolvable parent is reported rather than guessed at, because a wrong
    link is worse than a missing one -- the first is believed.
    """
    title = event["title"]
    if title.startswith("Planning meeting:"):
        target = title.split(":", 1)[1].strip()
        later = [e for e in events
                 if e["title"] == target and e["on_date"] > event["on_date"]]
        return min(later, key=lambda e: e["on_date"]) if later else None

    if "(" in title and ")" in title:
        token = title[title.index("(") + 1:title.rindex(")")].strip()
        token = token.replace(" meeting", "").replace(" Board", "").strip()
        if token:
            later = [e for e in events
                     if e["on_date"] > event["on_date"] and e["is_major"]
                     and e["title"].lower().startswith(
                         f"{token.lower()} board")]
            return min(later, key=lambda e: e["on_date"]) if later else None
    return None


def _rule_prep_gap(events, *, prep_prefixes, **_) -> list[Finding]:
    """A preparation task keeps a sensible distance from what it prepares.

    Two bands, because the data has two: a board pack is exactly a week before
    its meeting, and a planning meeting is between two and four weeks before
    what it plans. A single fixed offset would flag the approved 2027 calendar,
    where the eight planning meetings run from 16 to 23 days out.
    """
    found = []
    for event in events:
        title = event["title"]
        if not title.startswith(tuple(prep_prefixes)):
            continue
        parent = _parent_of(event, events)
        if parent is None:
            found.append(_finding(
                "prep_without_parent", "error", event=event,
                detail=("nothing after this event matches what it prepares "
                        "for, so the two would not be linked")))
            continue

        gap = (parent["on_date"] - event["on_date"]).days
        if title.startswith("Board pack circulated"):
            if gap != BOARD_PACK_DAYS:
                found.append(_finding(
                    "prep_gap", "error", event=event,
                    detail=(f"{gap} days before \"{parent['title']}\", "
                            f"where a board pack goes out exactly "
                            f"{BOARD_PACK_DAYS}"),
                    gap=gap, parent=parent["title"],
                    parent_date=parent["on_date"].isoformat()))
        elif not PLANNING_MIN_DAYS <= gap <= PLANNING_MAX_DAYS:
            found.append(_finding(
                "prep_gap", "error", event=event,
                detail=(f"{gap} days before \"{parent['title']}\", outside "
                        f"the {PLANNING_MIN_DAYS} to {PLANNING_MAX_DAYS} days "
                        "every planning meeting in 2027 keeps"),
                gap=gap, parent=parent["title"],
                parent_date=parent["on_date"].isoformat()))
    return found


def _rule_adjacent_pairs(events, *, adjacent, is_blocked,
                         **_) -> list[Finding]:
    """An event that continues another must be on the next working day.

    The year-end stock count is the pair this exists for. Day one is Thursday
    16 December 2027 and the count that finishes it is the Friday, and nothing
    in the rules ties them together: they come from two different templates
    with two different recurrences. In 2027 they happen to be consecutive.

    In 2028 they are not. Day one is placed in the week before Christmas and
    the month-end count that finishes it is derived as the third Friday, which
    that year falls SIX DAYS EARLIER -- the count would finish before it
    started. This is the single most fragile row stage 5a produces, and it is
    the reason this rule exists rather than being left to whoever reads the
    draft.
    """
    found = []
    for first_title, second_title in adjacent:
        firsts = [e for e in events if e["title"].startswith(first_title)]
        seconds = [e for e in events if e["title"].startswith(second_title)]
        for one in firsts:
            after = [e for e in seconds if e["on_date"] > one["on_date"]]
            if not after:
                earlier = [e for e in seconds
                           if e["on_date"] < one["on_date"]]
                found.append(_finding(
                    "out_of_order", "error", event=one,
                    detail=(f"\"{second_title}\" continues this event but "
                            + (f"falls {(one['on_date'] - earlier[-1]['on_date']).days} "
                               f"days BEFORE it" if earlier
                               else "is not in the year at all")),
                    continues=second_title))
                continue
            nxt = min(after, key=lambda e: e["on_date"])
            expected = _working_days_after(one["on_date"], 1, is_blocked)
            if expected and nxt["on_date"] != expected[0]:
                found.append(_finding(
                    "not_adjacent", "warning", event=one,
                    detail=(f"\"{nxt['title']}\" continues this event but is "
                            f"on {nxt['on_date'].isoformat()}, where the next "
                            f"working day is {expected[0].isoformat()}"),
                    continues=nxt["title"],
                    expected=expected[0].isoformat()))
    return found


RULES: tuple[Callable, ...] = (
    _rule_unavailable_day,
    _rule_major_in_holy_week,
    _rule_major_after_election,
    _rule_two_majors_one_lead,
    _rule_two_majors_one_day,
    _rule_lead_overloaded,
    _rule_prep_gap,
    _rule_adjacent_pairs,
)

# Events that continue one another, as (first title, continuing title). Stated
# as data because there is exactly one pair and inferring it from the wording
# "day 1 (finishes 17 Dec)" would be a parser nobody could trust.
ADJACENT_PAIRS: tuple[tuple[str, str], ...] = (
    ("Year-end stock count, day 1",
     "Full physical stock count and reconciliation against inventory "
     "software (year-end)"),
)


def check(events: Iterable[dict], *, holidays: Sequence[dict],
          blackouts: Sequence[dict], is_major=None,
          prep_prefixes: Sequence[str] = (),
          adjacent: Sequence[tuple[str, str]] = ADJACENT_PAIRS,
          ) -> dict[str, Any]:
    """Run every rule and report what a person has to decide.

    `is_major` is passed in rather than imported so this module stays free of
    the title vocabulary -- `calendar.MAJOR_TITLES` is the one place that
    lives, and a second copy here would drift from it.
    """
    from app.services.calendar import (MAJOR_TITLES, PREP_PREFIXES,
                                       _is_major as default_is_major)
    is_major = is_major or default_is_major
    prep_prefixes = tuple(prep_prefixes) or PREP_PREFIXES

    rows = _normalise(events)
    for row in rows:
        if row["is_major"] is None:
            row["is_major"] = is_major(row["title"], row.get("category") or "")

    from app.services.calendar_holidays import blocked_factory
    factory = blocked_factory(holidays, blackouts)
    is_blocked = factory(False)
    allow_weekend_blocked = factory(True)

    elections = [h for h in holidays if h.get("kind") == "election"]

    findings: list[Finding] = []
    for rule in RULES:
        findings.extend(rule(
            rows, is_blocked=is_blocked,
            allow_weekend_blocked=allow_weekend_blocked,
            blackouts=blackouts, elections=elections,
            prep_prefixes=prep_prefixes, adjacent=adjacent))

    findings.sort(key=lambda f: (f["severity"] != "error",
                                 f["on_date"] or date.min, f["rule"],
                                 f["title"] or ""))
    errors = [f for f in findings if f["severity"] == "error"]
    warnings = [f for f in findings if f["severity"] == "warning"]
    return {
        "events": len(rows),
        "majors": sum(1 for r in rows if r["is_major"]),
        "findings": findings,
        "errors": errors,
        "warnings": warnings,
        "publishable": not errors,
        "by_rule": {rule: sum(1 for f in findings if f["rule"] == rule)
                    for rule in sorted({f["rule"] for f in findings})},
        "rules_run": [rule.__name__.removeprefix("_rule_") for rule in RULES],
        "major_titles": list(MAJOR_TITLES),
    }
