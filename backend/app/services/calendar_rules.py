"""Company calendar, stage 5a: the recurrence vocabulary.

WHAT A RULE IS
==============
A template says what an event IS -- its title, lead, category, times -- and a
recurrence rule says WHEN. This module is only the second half: given a rule
and a year, which dates does it mean. It touches no database and knows nothing
about holidays; `place()` takes the nominal dates this produces and moves them,
and that is deliberately a separate step so each can be tested on its own.

THE VOCABULARY IS SMALL ON PURPOSE
==================================
Five forms, no more:

    weekly:THU                      every Thursday
    monthly:nth:3:WED               the third Wednesday of every month
    monthly:last:FRI                the last Friday of every month
    monthly:day:1                   the 1st of every month
    monthly:last_day                the final day of every month
    explicit                        placements stored per occurrence
    annual:fixed:12-20              the 20th of December
    annual:nth:3:THU:MAR            the third Thursday of March
    annual:last:FRI:OCT             the last Friday of October
    annual:year_opens               the first working day of January

`monthly:last_day` is how "the last working day of the month" is written: the
rule gives the last day and `previous_working_day` walks back off a Sunday.
Keeping the two apart is what makes the stock count reproduce -- 31 March 2027
is a working Wednesday and 31 January is a Sunday, and one rule that tried to
say both would have to know the calendar it is being applied to.

Another form was considered and refused: an RFC 5545 RRULE. It would express
all of this and a great deal more, and nothing in this company's calendar
needs the more. What it would cost is that nobody reading
`FREQ=MONTHLY;BYDAY=-1FR` in an admin screen could say what it does, and the
generator's output has to be reviewed by a person before it is published.

WHY `explicit` EXISTS
=====================
The 2027 seed places the quarterly academic seminar on the 3rd, 4th, 4th and
3rd Thursday, and the quarterly outreach on the 2nd, 3rd, 3rd and 1st
Saturday. Those are not a pattern -- they are four decisions. Four data points
cannot establish a rule, and the two candidate rules ("third Thursday", "last
Thursday") each contradict half the evidence.

So those templates carry their placements one per occurrence, seeded from what
2027 actually did, and an administrator can move them. The generator then
produces a date somebody chose rather than a date this module inferred from
too little, and the review step flags them. The alternative -- picking the
likelier-looking rule -- would move next year's seminar by a week and the
first anybody would know of it is that the hall was booked for the wrong day.
"""
from __future__ import annotations

import calendar as _stdlib_calendar
from datetime import date, timedelta
from typing import Iterable, Optional, Sequence

# Monday is 1, matching date.isoweekday() and the seed's own weekday column.
WEEKDAYS = {"MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6,
            "SUN": 7}
WEEKDAY_NAME = {v: k for k, v in WEEKDAYS.items()}

CADENCES = ("daily", "weekly", "monthly", "quarterly", "annual")

MOVE_POLICIES = ("next_working_day", "previous_working_day",
                 "same_week_forward_then_back", "none")


class RuleError(ValueError):
    """A rule that cannot be read, phrased for whoever typed it."""


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def parse_rule(rule: str) -> dict:
    """Read a rule string into its parts, or say what is wrong with it.

    Returns a dict with a `kind` and whatever that kind needs. Raising here
    rather than returning None is the point: a rule nobody can read must stop
    a generation run, not quietly produce an empty year.
    """
    text = (rule or "").strip()
    if not text:
        raise RuleError("A template needs a recurrence rule.")

    parts = text.split(":")
    head = parts[0].lower()

    if head == "weekly":
        if len(parts) != 2:
            raise RuleError(
                f"{text!r} is not a weekly rule. It looks like 'weekly:THU'.")
        return {"kind": "weekly", "weekday": _weekday(parts[1], text)}

    if head == "monthly":
        if len(parts) == 4 and parts[1].lower() == "nth":
            return {"kind": "monthly_nth", "nth": _nth(parts[2], text),
                    "weekday": _weekday(parts[3], text)}
        if len(parts) == 3 and parts[1].lower() == "last":
            return {"kind": "monthly_last", "weekday": _weekday(parts[2], text)}
        if len(parts) == 2 and parts[1].lower() == "last_day":
            return {"kind": "monthly_last_day"}
        if len(parts) == 3 and parts[1].lower() == "day":
            try:
                day = int(parts[2])
            except ValueError:
                raise RuleError(f"{parts[2]!r} in {text!r} is not a day.")
            if not 1 <= day <= 31:
                raise RuleError(
                    f"{text!r} asks for day {day} of a month. For the final "
                    f"day use 'monthly:last_day', which is right in every "
                    f"month.")
            return {"kind": "monthly_day", "day": day}
        raise RuleError(
            f"{text!r} is not a monthly rule. It looks like "
            f"'monthly:nth:3:WED', 'monthly:last:FRI', "
            f"'monthly:day:1' or 'monthly:last_day'.")

    if head == "explicit":
        if len(parts) != 1:
            raise RuleError(
                f"{text!r} carries more than 'explicit'. An explicit rule's "
                f"dates live in its occurrence rows, not in the rule string.")
        return {"kind": "explicit"}

    if head == "annual":
        if len(parts) == 3 and parts[1].lower() == "fixed":
            month, day = _month_day(parts[2], text)
            return {"kind": "annual_fixed", "month": month, "day": day}
        if len(parts) == 5 and parts[1].lower() == "nth":
            return {"kind": "annual_nth", "nth": _nth(parts[2], text),
                    "weekday": _weekday(parts[3], text),
                    "month": _month(parts[4], text)}
        if len(parts) == 4 and parts[1].lower() == "last":
            return {"kind": "annual_last", "weekday": _weekday(parts[2], text),
                    "month": _month(parts[3], text)}
        if len(parts) == 2 and parts[1].lower() == "year_opens":
            return {"kind": "annual_year_opens"}
        raise RuleError(
            f"{text!r} is not an annual rule. It looks like "
            f"'annual:fixed:12-20', 'annual:nth:3:THU:MAR', "
            f"'annual:last:FRI:OCT' or 'annual:year_opens'.")

    raise RuleError(
        f"{text!r} starts with {head!r}, which is not one of: weekly, "
        f"monthly, explicit, annual.")


def _weekday(token: str, rule: str) -> int:
    key = (token or "").strip().upper()[:3]
    if key not in WEEKDAYS:
        raise RuleError(
            f"{token!r} in {rule!r} is not a weekday. Use one of: "
            f"{', '.join(WEEKDAYS)}.")
    return WEEKDAYS[key]


def _nth(token: str, rule: str) -> int:
    try:
        value = int(token)
    except (TypeError, ValueError):
        raise RuleError(f"{token!r} in {rule!r} is not a number.")
    if not 1 <= value <= 5:
        raise RuleError(
            f"{rule!r} asks for the {value}th weekday of a month, and a month "
            f"has between four and five of any weekday. For the final one, "
            f"'last' is right in every month -- 'nth:5' only exists in some, "
            f"and a month without one is skipped.")
    return value


MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
          "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _month(token: str, rule: str) -> int:
    key = (token or "").strip().upper()[:3]
    if key not in MONTHS:
        raise RuleError(
            f"{token!r} in {rule!r} is not a month. Use one of: "
            f"{', '.join(MONTHS)}.")
    return MONTHS.index(key) + 1


def _month_day(token: str, rule: str) -> tuple[int, int]:
    bits = (token or "").split("-")
    if len(bits) != 2:
        raise RuleError(
            f"{token!r} in {rule!r} is not a month and day. It looks like "
            f"'12-20' for the 20th of December.")
    try:
        month, day = int(bits[0]), int(bits[1])
    except ValueError:
        raise RuleError(f"{token!r} in {rule!r} is not a month and day.")
    if not 1 <= month <= 12:
        raise RuleError(f"{month} is not a month, in {rule!r}.")
    # 29 February is accepted and resolved per year: see `occurrences`.
    if not 1 <= day <= 31:
        raise RuleError(f"{day} is not a day of the month, in {rule!r}.")
    return month, day


# ---------------------------------------------------------------------------
# Expanding a rule into dates
# ---------------------------------------------------------------------------

def nth_weekday(year: int, month: int, weekday: int, nth: int) -> Optional[date]:
    """The nth given weekday of a month, or None if the month has no such day.

    None rather than the last one: a caller that wanted the last one can say
    `last`, and silently returning the fourth Thursday when the fifth was
    asked for is how an event moves a week without anybody deciding to.
    """
    first = date(year, month, 1)
    offset = (weekday - first.isoweekday()) % 7
    day = 1 + offset + (nth - 1) * 7
    if day > _stdlib_calendar.monthrange(year, month)[1]:
        return None
    return date(year, month, day)


def last_weekday(year: int, month: int, weekday: int) -> date:
    """The final given weekday of a month. Always exists."""
    last_day = _stdlib_calendar.monthrange(year, month)[1]
    cursor = date(year, month, last_day)
    return cursor - timedelta(days=(cursor.isoweekday() - weekday) % 7)


def occurrences(rule: str, *, year: int,
                window: Optional[tuple[date, date]] = None,
                months: Optional[Sequence[int]] = None,
                placements: Optional[Iterable[dict]] = None) -> list[date]:
    """Every nominal date a rule means in a year, before anything is moved.

    `window` bounds the result, and is how the Christmas closure and the
    financial-year edges are respected without the rule having to know about
    them. `months` restricts a monthly rule to particular months, which is how
    a quarterly event is expressed: `monthly:nth:2:TUE` over months 1, 4, 7 and
    10. `placements` carries the rows for an `explicit` rule.

    "Nominal" is the important word. A date here may be a public holiday, a
    Sunday, or inside the closure. Deciding what to do about that is `place()`,
    one call later.
    """
    spec = parse_rule(rule)
    kind = spec["kind"]
    out: list[date] = []

    if kind == "weekly":
        cursor = date(year, 1, 1)
        cursor += timedelta(days=(spec["weekday"] - cursor.isoweekday()) % 7)
        while cursor.year == year:
            out.append(cursor)
            cursor += timedelta(days=7)

    elif kind in ("monthly_nth", "monthly_last", "monthly_last_day",
                  "monthly_day"):
        wanted = list(months) if months else list(range(1, 13))
        for month in wanted:
            if not 1 <= month <= 12:
                raise RuleError(f"{month} is not a month.")
            if kind == "monthly_last_day":
                out.append(date(year, month,
                                _stdlib_calendar.monthrange(year, month)[1]))
            elif kind == "monthly_day":
                # A month shorter than the day asked for gets its last day,
                # the same way annual:fixed resolves 29 February. The
                # alternative is a month with no occurrence at all, which
                # reads as a missing event rather than a short month.
                limit = _stdlib_calendar.monthrange(year, month)[1]
                out.append(date(year, month, min(spec["day"], limit)))
            elif kind == "monthly_nth":
                found = nth_weekday(year, month, spec["weekday"], spec["nth"])
                # A month with only four Thursdays has no fifth. The month is
                # skipped and the caller is told by the shorter list, rather
                # than being given the fourth under a fifth's name.
                if found is not None:
                    out.append(found)
            else:
                out.append(last_weekday(year, month, spec["weekday"]))

    elif kind == "explicit":
        for row in (placements or []):
            found = _from_placement(row, year)
            if found is not None:
                out.append(found)

    elif kind == "annual_fixed":
        month, day = spec["month"], spec["day"]
        limit = _stdlib_calendar.monthrange(year, month)[1]
        # 29 February in a common year becomes the 28th. The company's
        # calendar has no 29 February event today; the rule is written down so
        # that adding one does not produce a year with a missing event.
        out.append(date(year, month, min(day, limit)))

    elif kind == "annual_nth":
        found = nth_weekday(year, spec["month"], spec["weekday"], spec["nth"])
        if found is not None:
            out.append(found)

    elif kind == "annual_last":
        out.append(last_weekday(year, spec["month"], spec["weekday"]))

    elif kind == "annual_year_opens":
        # Resolved by the caller, which is the only thing that knows when the
        # year opens -- it depends on the closure, which depends on holidays.
        return []

    if window:
        start, end = window
        out = [d for d in out if start <= d <= end]
    return sorted(out)


def _from_placement(row: dict, year: int) -> Optional[date]:
    """One explicit placement: a month, a weekday and which one of them.

    Stored as (month, nth, weekday) rather than as a date, so that a placement
    seeded from 2027 still means "the third Thursday of January" in 2028 and
    not "21 January", which in 2028 is a Friday.
    """
    month = row.get("month")
    weekday = row.get("weekday")
    nth = row.get("nth")
    if not month or not weekday:
        raise RuleError(
            "An explicit placement needs a month and a weekday. "
            f"This one has {row!r}.")
    weekday = (_weekday(weekday, "placement")
               if isinstance(weekday, str) else int(weekday))
    if nth in (None, "", "last", -1):
        return last_weekday(year, int(month), weekday)
    return nth_weekday(year, int(month), weekday, int(nth))


# ---------------------------------------------------------------------------
# Moving a date that cannot stand
# ---------------------------------------------------------------------------

def place(nominal: date, *, is_blocked, policy: str = "next_working_day",
          allow_weekend: bool = False, limit: int = 14) -> Optional[date]:
    """Where an event actually goes, given what days are unavailable.

    `is_blocked(d)` returns a reason string if the day cannot be used and a
    falsy value if it can. The caller supplies it, so this function has no
    opinion about holidays, closures or Saturdays -- and the same function
    serves both the generator and the move-warning in stage 3.

    Returns None when nothing within `limit` days works, which is a real
    outcome worth reporting rather than hiding: an event whose whole fortnight
    is inside the Christmas closure should be left out of the year and named in
    the report, not pushed into January where nobody expects it.
    """
    if policy not in MOVE_POLICIES:
        raise RuleError(
            f"{policy!r} is not a move policy. One of: "
            f"{', '.join(MOVE_POLICIES)}.")

    if not is_blocked(nominal):
        return nominal
    if policy == "none":
        return None

    if policy == "next_working_day":
        steps = range(1, limit + 1)
        signs = (1,)
    elif policy == "previous_working_day":
        steps = range(1, limit + 1)
        signs = (-1,)
    else:
        # same_week_forward_then_back: stay in the working week if at all
        # possible, because a weekly event that slides into the next week
        # leaves one week with two and the next with none.
        monday = nominal - timedelta(days=nominal.isoweekday() - 1)
        week = [monday + timedelta(days=n) for n in range(6 if allow_weekend else 5)]
        forward = [d for d in week if d > nominal]
        backward = [d for d in reversed(week) if d < nominal]
        for candidate in forward + backward:
            if not is_blocked(candidate):
                return candidate
        steps = range(1, limit + 1)
        signs = (1, -1)

    for step in steps:
        for sign in signs:
            candidate = nominal + timedelta(days=step * sign)
            if not is_blocked(candidate):
                return candidate
    return None
