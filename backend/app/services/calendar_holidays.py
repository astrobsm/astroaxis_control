"""Company calendar, stage 5b: which days a year cannot use.

WHAT THIS PRODUCES
==================
A year and a short list of things only a person can know go in; the holidays,
the closures, the observances and the blocked weekdays come out. Stage 5a's
`expand()` needs an `is_blocked` to place its rules against, and until now the
only one in the codebase was built by reading the 2027 seed off disk. This
module computes the same answer for any year, which is the whole of what stops
the generator from producing 2028.

It touches no database and no table needed adding: stage 1 already created
`calendar_years`, `calendar_holidays` and `calendar_blackouts`, and this fills
them rather than extending them.

THREE KINDS OF DATE, AND ONLY ONE IS CERTAIN
============================================
*Fixed* holidays are in the Public Holidays Act and move only when they fall
on a weekend: New Year's Day, Workers' Day, Democracy Day, Independence Day,
Christmas and Boxing Day. These are `confirmed = True` and the calendar may
print them like fact.

*Easter* is computed, and computed exactly. The Anonymous Gregorian algorithm
(Meeus--Jones--Butcher) is not an approximation of the Western date; it is the
definition of it, so Good Friday, Easter Sunday and Easter Monday are
`confirmed = True` too.

*Islamic* holidays are an ESTIMATE and the calendar has to say so. Nigeria's
Eid dates are declared by the Federal Government a few days ahead on the
sighting of the moon, and the arithmetic conversion here can be a day or two
out either way. Every date derived from it is `confirmed = False` and carries
"(estimated)" in its printed name. When the Government does declare one, an
admin records the real date and `announced` overrides the computation -- see
`holidays_for`.

A fourth kind cannot be computed at all. Election days are not holidays, but
movement is restricted and nothing should be scheduled, and the dates are set
by INEC. They are passed in, never guessed. 2027 is a general-election year
and its two dates came from the brief; a generated 2028 has none, and that is
the right answer rather than a gap.

WHY THE TABULAR CONVERSION AND NOT A LOOKUP TABLE
=================================================
A table of announced dates is more accurate and has to be typed in by hand
every year, which means the year nobody types it is the year the calendar
silently loses Eid. The conversion always answers, is always marked unsure,
and `announced` lets a correction win. Both, in that order.

The conversion is the Kuwaiti algorithm (the arithmetic Islamic calendar,
civil epoch). It was checked against the 2027 seed before being trusted: it
puts Eid-el-Fitr on 10 March 2027, Eid-el-Kabir on 17 May and Id-el-Maulud on
15 August, which are the brief's three dates exactly. That agreement is what
`test_calendar_holidays.py` pins, and if it ever breaks the estimate is wrong
in a way worth knowing about.

SUBSTITUTE DAYS
===============
A public holiday that falls on a Saturday or a Sunday is taken on the next
weekday that is not already a holiday. That last clause is the whole of why
Boxing Day 2027 is observed on TUESDAY the 28th: Christmas fell on the
Saturday and took the Monday, so Boxing Day could not have it. Substitutes are
`confirmed = False` -- the Act's wording and the practice around Saturdays
differ, and until the Government's list is out "if declared" is the honest
label.

An observance never gets a substitute. Easter Sunday is in the list so the
calendar can shade it, not because the office was going to be open.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable, Optional, Sequence

# The arithmetic Islamic calendar's epoch, as a Julian Day Number, and the
# offset between a JDN and Python's proleptic Gregorian ordinal.
_ISLAMIC_EPOCH_JDN = 1948440 - 385
_JDN_TO_ORDINAL = 1721425

# Saturday and Sunday. The company works Mon-Fri; Saturdays carry outreaches
# only, and an outreach is placed by the rule engine's `allow_weekend`, not by
# anything here.
_WEEKEND = (6, 7)

SUBSTITUTE_SUFFIX = " (observed, if declared)"
ESTIMATE_SUFFIX = " (estimated)"

KINDS = ("public_holiday", "election", "observance")


# ---------------------------------------------------------------------------
# The definitions. Everything below is derived from these.
# ---------------------------------------------------------------------------

# `substitute_suffix` is per holiday because the seed's own list is not
# uniform, and it is not uniform for a reason worth keeping: the Christmas and
# Boxing Day substitutes are declared every year without fail, so the brief
# prints them "(observed)" flat. Workers' Day and Democracy Day falling on a
# Saturday are a good deal less reliable, and those say "if declared".
FIXED: tuple[dict, ...] = (
    {"key": "new_year", "month": 1, "day": 1, "name": "New Year's Day"},
    {"key": "workers", "month": 5, "day": 1, "name": "Workers' Day"},
    {"key": "democracy", "month": 6, "day": 12, "name": "Democracy Day"},
    {"key": "independence", "month": 10, "day": 1, "name": "Independence Day"},
    {"key": "christmas", "month": 12, "day": 25, "name": "Christmas Day",
     "substitute_suffix": " (observed)"},
    {"key": "boxing", "month": 12, "day": 26, "name": "Boxing Day",
     "substitute_suffix": " (observed)"},
)

# Offsets from Easter Sunday. Good Friday is two days before and Easter Monday
# one after, in every year, by construction -- there is nothing to get wrong
# here and nothing that needs a per-year exception.
EASTER_HOLIDAYS: tuple[dict, ...] = (
    {"key": "good_friday", "offset": -2, "name": "Good Friday"},
    {"key": "easter_sunday", "offset": 0, "name": "Easter Sunday",
     "kind": "observance"},
    {"key": "easter_monday", "offset": 1, "name": "Easter Monday"},
)

# Hijri month and day, and how many days Nigeria takes off. The second day of
# an Eid is named "<Eid> holiday", which is the brief's own wording.
ISLAMIC_HOLIDAYS: tuple[dict, ...] = (
    {"key": "eid_el_fitr", "hijri_month": 10, "hijri_day": 1, "days": 2,
     "name": "Eid-el-Fitr"},
    {"key": "eid_el_kabir", "hijri_month": 12, "hijri_day": 10, "days": 2,
     "name": "Eid-el-Kabir"},
    {"key": "id_el_maulud", "hijri_month": 3, "hijri_day": 12, "days": 1,
     "name": "Id-el-Maulud"},
)


class HolidayError(ValueError):
    """A year could not be worked out, with the reason in the message."""


# ---------------------------------------------------------------------------
# Easter
# ---------------------------------------------------------------------------

def easter(year: int) -> date:
    """Western Easter Sunday, by the Anonymous Gregorian algorithm.

    Also called Meeus--Jones--Butcher. Valid for the whole Gregorian calendar;
    no table, no range limit, no approximation.
    """
    if year < 1583:
        raise HolidayError(
            f"{year} is before the Gregorian calendar; Easter is not defined "
            "for it by this algorithm")
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return date(year, month, day + 1)


# ---------------------------------------------------------------------------
# The arithmetic Islamic calendar
# ---------------------------------------------------------------------------

def hijri_to_gregorian(hijri_year: int, hijri_month: int,
                       hijri_day: int) -> date:
    """A Hijri date as a Gregorian one, by the Kuwaiti algorithm.

    This is the ARITHMETIC Islamic calendar: months alternate 30 and 29 days
    on a fixed 30-year leap cycle rather than following the moon. The real
    month begins when the crescent is sighted, so a date from here can be a
    day or two away from the one Nigeria observes. Never present a result from
    this function as confirmed.
    """
    if not 1 <= hijri_month <= 12:
        raise HolidayError(f"there is no Hijri month {hijri_month}")
    if not 1 <= hijri_day <= 30:
        raise HolidayError(f"there is no Hijri day {hijri_day}")
    jdn = ((11 * hijri_year + 3) // 30
           + 354 * hijri_year
           + 30 * hijri_month
           - ((hijri_month - 1) // 2)
           + hijri_day
           + _ISLAMIC_EPOCH_JDN)
    return date.fromordinal(jdn - _JDN_TO_ORDINAL)


def _hijri_year_near(year: int) -> int:
    """A Hijri year whose middle is somewhere in this Gregorian year."""
    return int((year - 622) * 33 / 32) + 1


def gregorian_occurrences(hijri_month: int, hijri_day: int, *,
                          year: int) -> list[date]:
    """Every time this Hijri date lands in the given Gregorian year.

    Usually once, sometimes twice, never none. A Hijri year is about eleven
    days short of a Gregorian one, so a date drifts backwards through the
    calendar and eventually falls twice in the same Gregorian year -- early in
    January and again late in December. It cannot skip a year: the longest gap
    between two occurrences is 355 days, which is shorter than the shortest
    Gregorian year. The caller gets a list so the double year needs no special
    case.
    """
    found = []
    near = _hijri_year_near(year)
    for hijri_year in range(near - 2, near + 3):
        day = hijri_to_gregorian(hijri_year, hijri_month, hijri_day)
        if day.year == year:
            found.append(day)
    return sorted(found)


def ramadan(year: int) -> list[tuple[date, date]]:
    """Ramadan's start and end for each time it falls in this year.

    The end is the day before Eid-el-Fitr rather than the 29th or 30th of
    Ramadan, because that is what makes the two agree: whatever the month's
    computed length, fasting ends when Shawwal begins.
    """
    spans = []
    near = _hijri_year_near(year)
    for hijri_year in range(near - 2, near + 3):
        start = hijri_to_gregorian(hijri_year, 9, 1)
        end = hijri_to_gregorian(hijri_year, 10, 1) - timedelta(days=1)
        if start.year == year or end.year == year:
            spans.append((start, end))
    return sorted(spans)


# ---------------------------------------------------------------------------
# Holidays
# ---------------------------------------------------------------------------

def _row(on_date: date, name: str, *, kind: str = "public_holiday",
         confirmed: bool = True, key: Optional[str] = None,
         source: str = "computed") -> dict:
    return {"date": on_date, "name": name, "kind": kind,
            "confirmed": confirmed, "key": key, "source": source}


def _announced_dates(announced: Optional[dict], key: str) -> Optional[list]:
    """What a person recorded for this holiday, as a list of dates or None.

    `announced` is keyed the same way the definitions are, and a value may be
    one date or several -- an Eid is two days and the Government sometimes
    declares them separately.
    """
    if not announced or key not in announced:
        return None
    value = announced[key]
    if isinstance(value, (list, tuple)):
        days = list(value)
    else:
        days = [value]
    out = []
    for day in days:
        out.append(date.fromisoformat(day) if isinstance(day, str) else day)
    if not out:
        return None
    return sorted(out)


def _islamic_rows(year: int, announced: Optional[dict],
                  report: Optional[dict]) -> list[dict]:
    rows: list[dict] = []
    for spec in ISLAMIC_HOLIDAYS:
        computed = gregorian_occurrences(
            spec["hijri_month"], spec["hijri_day"], year=year)
        given = _announced_dates(announced, spec["key"])

        if given is not None:
            starts = given
            if report is not None:
                nearest = min(computed, key=lambda d: abs((d - given[0]).days),
                              default=None)
                report["announced"].append({
                    "key": spec["key"], "name": spec["name"],
                    "dates": [d.isoformat() for d in given],
                    "computed": [d.isoformat() for d in computed],
                    "days_out": (None if nearest is None
                                 else (given[0] - nearest).days),
                })
        else:
            starts = computed

        # One occurrence is one list of consecutive days. An announced list
        # that already names every day of the Eid is ONE occurrence taken at
        # its word, not several -- getting that wrong numbered every announced
        # day as day one and the list collapsed to a single row.
        if given is not None and len(given) >= spec["days"]:
            occurrences = [list(given)]
        else:
            occurrences = [[start + timedelta(days=n)
                            for n in range(spec["days"])]
                           for start in starts]

        for span in occurrences:
            for offset, day in enumerate(span):
                stem = (spec["name"] if offset == 0
                        else f"{spec['name']} holiday")
                if given is None:
                    name = stem + ESTIMATE_SUFFIX
                else:
                    name = stem
                if day.year != year:
                    # The tail of an Eid that began on 31 December belongs to
                    # the next year's calendar, which will compute it itself.
                    continue
                rows.append(_row(
                    day, name, confirmed=given is not None,
                    key=(spec["key"] if offset == 0
                         else f"{spec['key']}_day{offset + 1}"),
                    source="announced" if given is not None else "computed"))
    return rows


def _substitute_suffix(spec_by_key: dict, key: Optional[str]) -> str:
    spec = spec_by_key.get(key or "")
    if spec:
        return spec.get("substitute_suffix", SUBSTITUTE_SUFFIX)
    return SUBSTITUTE_SUFFIX


def _stem_for_substitute(name: str) -> str:
    """The name a substitute is built from.

    "Id-el-Maulud (estimated)" observed on the Monday is not "Id-el-Maulud
    (estimated) (observed, if declared)". The estimate suffix belongs to the
    day the conversion produced, and the substitute gets its own.
    """
    if name.endswith(ESTIMATE_SUFFIX):
        return name[:-len(ESTIMATE_SUFFIX)]
    return name


def holidays_for(year: int, *, elections: Sequence[dict] = (),
                 announced: Optional[dict] = None,
                 report: Optional[dict] = None) -> list[dict]:
    """Every holiday, election day and observance in one Gregorian year.

    `elections` is a list of `{"date": ..., "name": ...}` -- INEC's dates,
    which nothing can compute. `announced` maps a holiday key to the date or
    dates the Federal Government declared, and wins over the conversion.

    Sorted by date, then by name so a re-run is byte-identical.
    """
    if report is not None:
        report.setdefault("announced", [])
        report.setdefault("substitutes", [])
        report.setdefault("unconfirmed", [])
        report.setdefault("collisions", [])

    spec_by_key = {spec["key"]: spec for spec in FIXED}
    rows: list[dict] = []

    for spec in FIXED:
        rows.append(_row(date(year, spec["month"], spec["day"]),
                         spec["name"], key=spec["key"]))

    sunday = easter(year)
    for spec in EASTER_HOLIDAYS:
        rows.append(_row(sunday + timedelta(days=spec["offset"]),
                         spec["name"],
                         kind=spec.get("kind", "public_holiday"),
                         key=spec["key"]))

    rows.extend(_islamic_rows(year, announced, report))

    for item in elections:
        when = item["date"]
        when = date.fromisoformat(when) if isinstance(when, str) else when
        if when.year != year:
            raise HolidayError(
                f"election day {when.isoformat()} is not in {year}")
        rows.append(_row(when, item["name"], kind="election",
                         confirmed=bool(item.get("confirmed", True)),
                         key=item.get("key"), source="manual"))

    rows.sort(key=lambda r: (r["date"], r["name"]))

    # Substitutes, in date order, because a substitute can be displaced by one
    # already placed -- Boxing Day 2027 is observed on the Tuesday only
    # because Christmas took the Monday.
    taken = {r["date"] for r in rows if r["kind"] != "observance"}
    substitutes: list[dict] = []
    for row in rows:
        if row["kind"] != "public_holiday":
            continue
        if row["date"].isoweekday() not in _WEEKEND:
            continue
        day = row["date"] + timedelta(days=1)
        while day.isoweekday() in _WEEKEND or day in taken:
            day += timedelta(days=1)
        name = (_stem_for_substitute(row["name"])
                + _substitute_suffix(spec_by_key, row["key"]))
        taken.add(day)
        substitutes.append(_row(
            day, name, confirmed=False,
            key=f"{row['key']}_observed" if row["key"] else None,
            source="substitute"))
        if report is not None:
            report["substitutes"].append({
                "holiday": row["name"], "fell_on": row["date"].isoformat(),
                "observed_on": day.isoformat(),
                "weekday": row["date"].strftime("%a")})

    rows.extend(s for s in substitutes if s["date"].year == year)
    rows.sort(key=lambda r: (r["date"], r["name"]))

    if report is not None:
        report["unconfirmed"] = [
            {"date": r["date"].isoformat(), "name": r["name"]}
            for r in rows if not r["confirmed"]]
        # Two holidays can land on one day: a drifting Eid eventually meets a
        # fixed date. 2039 puts Eid-el-Kabir on Boxing Day and 2072 puts it on
        # New Year's Day. The days off are still right -- the substitution
        # loop never gives one date to two holidays -- but whether the company
        # grants an extra day for the overlap is a decision, not arithmetic,
        # so the year says so instead of quietly deciding.
        seen: dict[date, list[str]] = {}
        for row in rows:
            if row["kind"] == "observance":
                continue
            seen.setdefault(row["date"], []).append(row["name"])
        report["collisions"] = [
            {"date": day.isoformat(), "names": names}
            for day, names in sorted(seen.items()) if len(names) > 1]
    return rows


# ---------------------------------------------------------------------------
# The year's own shape: when it opens, when it shuts
# ---------------------------------------------------------------------------

def _blocking_dates(rows: Iterable[dict]) -> set[date]:
    """The dates that stop work. An observance does not."""
    return {r["date"] for r in rows if r["kind"] != "observance"}


def year_opens_on(year: int, *, holidays: Optional[list[dict]] = None,
                  announced: Optional[dict] = None) -> date:
    """The first working day of January.

    2027 opens on Monday 4 January: the 1st is New Year's Day and the 2nd and
    3rd are the weekend. 2028 opens on TUESDAY the 4th, because 1 January 2028
    is a Saturday and its substitute takes the Monday -- which is why this
    goes through `holidays_for` rather than counting weekdays.
    """
    rows = (holidays if holidays is not None
            else holidays_for(year, announced=announced))
    blocked = _blocking_dates(rows)
    day = date(year, 1, 1)
    while day.isoweekday() in _WEEKEND or day in blocked:
        day += timedelta(days=1)
        if day.month > 1:
            raise HolidayError(
                f"no working day found in January {year}")
    return day


def _day_month(day: date) -> str:
    return f"{day.strftime('%a')} {day.day} {day.strftime('%b')}"


def closures_for(year: int, *, announced: Optional[dict] = None,
                 next_year_holidays: Optional[list[dict]] = None,
                 holidays: Optional[list[dict]] = None) -> list[dict]:
    """The two shutdowns that touch this year.

    The Christmas closure runs from 24 December to the first working day after
    New Year, so a year is shut at both ends: the tail of the PREVIOUS year's
    closure runs into January, and its own starts on 24 December and ends in
    the year after. Both are listed against this year because both are days
    this year cannot schedule into.
    """
    opens = year_opens_on(year, holidays=holidays, announced=announced)
    resumes = year_opens_on(year + 1, holidays=next_year_holidays,
                            announced=announced)

    out = []
    if opens > date(year, 1, 1):
        out.append({
            "start": date(year, 1, 1), "end": opens - timedelta(days=1),
            "name": ("Company closed: New Year break "
                     f"(resume {_day_month(opens)})"),
            "kind": "closure", "blocks_all": True, "blocks_major": True,
        })
    out.append({
        "start": date(year, 12, 24), "end": resumes - timedelta(days=1),
        "name": ("Company closed: Christmas and New Year break "
                 f"(resume {_day_month(resumes)} {resumes.year})"),
        "kind": "closure", "blocks_all": True, "blocks_major": True,
    })
    return out


def blocks_major_for(name: str, kind: str) -> bool:
    """Whether a span refuses a MAJOR event, from its own wording.

    A closure always does -- the office is shut. An observance does only when
    it says so: the brief's Holy Week span is named "no major events Thu 25 to
    Mon 29 Mar", and that sentence is the author stating the rule. Ramadan's
    is "avoid late-evening events and meals at meetings", which is advice
    about the time of day and not a month-long ban on the board meeting.

    The seed importer and the generator both ask here, so a seeded year and a
    generated one answer the same way. Before this existed the importer set
    every observance to TRUE, and the calendar told anyone reading it that
    nothing significant could happen for the whole of Ramadan.
    """
    if kind == "closure":
        return True
    return "no major event" in (name or "").lower()


def _holy_week_label(sunday: date) -> str:
    """"Thu 25 to Mon 29 Mar", or both months when the week straddles one."""
    thursday = sunday - timedelta(days=3)
    monday = sunday + timedelta(days=1)
    if thursday.month == monday.month:
        first = f"{thursday.strftime('%a')} {thursday.day}"
    else:
        first = _day_month(thursday)
    return f"{first} to {_day_month(monday)}"


def observances_for(year: int) -> list[dict]:
    """Spans where the office is open but a major event does not belong.

    Ramadan, Ash Wednesday and Holy Week. None of these shuts anything; they
    exist so the generator does not put the annual customer forum in the
    middle of Holy Week and so nobody schedules a 6pm meeting with catering
    during Ramadan.
    """
    sunday = easter(year)
    spans: list[tuple[date, date, str]] = [
        (start, end, "Ramadan (approx.): avoid late-evening events and "
                     "meals at meetings")
        for start, end in ramadan(year)]
    spans.append((sunday - timedelta(days=46), sunday - timedelta(days=46),
                  "Ash Wednesday (Lent begins)"))
    spans.append((sunday - timedelta(days=7), sunday,
                  f"Holy Week: no major events {_holy_week_label(sunday)}"))

    out = [{"start": start, "end": end, "name": name, "kind": "observance",
            "blocks_all": False,
            "blocks_major": blocks_major_for(name, "observance")}
           for start, end, name in spans]
    out.sort(key=lambda b: (b["start"], b["name"]))
    return out


# ---------------------------------------------------------------------------
# What stage 5a asks for
# ---------------------------------------------------------------------------

def blocked_factory(holidays: Sequence[dict], closures: Sequence[dict]):
    """An `is_blocked` for `calendar_rules.place`, from computed dates.

    Deliberately the same shape as the one `calendar_templates` builds out of
    the seed file, so a computed year and the seeded year are interchangeable
    inputs to `expand()`. The test that expands the 48 templates against THIS
    and still gets the seed's 565 dates is the one that proves the engine
    agrees with the year it was checked against.
    """
    by_date = {}
    for row in holidays:
        if row["kind"] == "observance":
            continue
        by_date.setdefault(row["date"], row["name"])
    spans = [(c["start"], c["end"], c["name"]) for c in closures
             if c.get("blocks_all")]

    def factory(allow_weekend: bool = False):
        def is_blocked(day: date) -> Optional[str]:
            found = by_date.get(day)
            if found:
                return found
            for start, end, name in spans:
                if start <= day <= end:
                    return "Christmas closure"
            if day.isoweekday() == 7:
                return "Sunday"
            if day.isoweekday() == 6 and not allow_weekend:
                return "Saturday"
            return None
        return is_blocked
    return factory


def non_working_weekdays(year: int, holidays: Sequence[dict],
                         closures: Sequence[dict]) -> list[date]:
    """Mon--Fri dates in this year that cannot be worked.

    Weekends are left out: they are not news, and the seed's own list leaves
    them out too. An election day is in, because movement is restricted even
    though nobody is on holiday.
    """
    out = set()
    for row in holidays:
        if row["kind"] == "observance":
            continue
        if row["date"].year == year and row["date"].isoweekday() not in _WEEKEND:
            out.add(row["date"])
    for closure in closures:
        if not closure.get("blocks_all"):
            continue
        day = max(closure["start"], date(year, 1, 1))
        last = min(closure["end"], date(year, 12, 31))
        while day <= last:
            if day.isoweekday() not in _WEEKEND:
                out.add(day)
            day += timedelta(days=1)
    return sorted(out)


def operating_window(year: int, *, holidays=None,
                     announced: Optional[dict] = None) -> tuple[date, date]:
    """The days an event may be placed on: the opening to the closure.

    The same window `calendar_templates` reads out of the seed, computed. An
    event whose rule pushes it past either end is dropped rather than forced,
    which is why a weekly event appears 51 times in 2027 and not 52.
    """
    return (year_opens_on(year, holidays=holidays, announced=announced),
            date(year, 12, 24) - timedelta(days=1))


def financial_year(year: int) -> tuple[date, date]:
    """FY{year} runs 21 December {year-1} to 20 December {year}."""
    return date(year - 1, 12, 21), date(year, 12, 20)


def year_plan(year: int, *, elections: Sequence[dict] = (),
              announced: Optional[dict] = None) -> dict[str, Any]:
    """Everything stage 5c needs to place a year, plus what to tell a person.

    The shape mirrors the 2027 seed file's so the two can be compared directly
    rather than through a translation nobody would trust.
    """
    report: dict[str, Any] = {"year": year, "announced": [],
                              "substitutes": [], "unconfirmed": [],
                              "collisions": [], "warnings": []}
    rows = holidays_for(year, elections=elections, announced=announced,
                        report=report)
    next_rows = holidays_for(year + 1, announced=announced)
    closures = closures_for(year, announced=announced, holidays=rows,
                            next_year_holidays=next_rows)
    opens = year_opens_on(year, holidays=rows)
    resumes = year_opens_on(year + 1, holidays=next_rows)
    fy_start, fy_end = financial_year(year)

    if not elections:
        report["warnings"].append(
            "No election days were given. Nigeria holds general elections "
            "every four years and INEC publishes the dates; if any fall in "
            f"{year} they must be entered before the year is published, "
            "because nothing here can compute them.")
    if report["collisions"]:
        report["warnings"].append(
            f"{len(report['collisions'])} days carry more than one holiday. "
            "Check whether the company takes an extra day for the overlap "
            "before this year is published.")
    if report["unconfirmed"]:
        report["warnings"].append(
            f"{len(report['unconfirmed'])} dates are estimates and need the "
            "Federal Government's declaration before this year is published.")

    return {
        "calendar_year": year,
        "financial_year": {f"FY{year}": [fy_start.isoformat(),
                                         fy_end.isoformat()],
                           f"FY{year + 1}_start": (
                               fy_end + timedelta(days=1)).isoformat()},
        "timezone": "Africa/Lagos",
        "working_days": "Mon-Fri",
        "year_opens_on": opens,
        "resumes_on": resumes,
        "holidays": rows,
        "closures": closures,
        "observances": observances_for(year),
        "non_working_weekdays": non_working_weekdays(year, rows, closures),
        "report": report,
    }
