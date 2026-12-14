"""The recurrence vocabulary, and whether it can reproduce 2027.

WHY THESE TESTS NEED NO DATABASE
================================
`calendar_rules` is deliberately pure: a rule and a year in, dates out. It is
the one part of the generator that can be tested exhaustively and quickly, and
keeping holidays, closures and storage out of it is what makes that possible.

THE REPLAY TEST IS THE REAL ONE
===============================
`test_the_weekly_rules_reproduce_2027_exactly` and the monthly ones read the
actual 2027 seed off disk and check that rule plus move policy lands on the
565 dates a person signed off. A generator that cannot reproduce the year we
already have has no business producing the one we do not, and every other test
in this file is a detail next to that.
"""
import datetime as dt
import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from app.services import calendar_rules as R

SEED = (Path(__file__).resolve().parents[1]
        / "app" / "data" / "calendar" / "bonnesante_2027_calendar.json")


# ---------------------------------------------------------------------------
# The seed, and what it says is unavailable
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def seed():
    return json.loads(SEED.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def unavailable(seed):
    """`is_blocked` built from the seed's own holidays and closures.

    An observance (Easter Sunday) is not blocking: the office is not closed
    for it, and the calendar shades it rather than claiming otherwise.
    """
    holidays = {h["date"]: h for h in seed["holidays"]}
    closures = [(dt.date.fromisoformat(c["start"]),
                 dt.date.fromisoformat(c["end"])) for c in seed["closures"]]

    def factory(allow_weekend=False):
        def is_blocked(day):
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


@pytest.fixture(scope="module")
def operating_window(seed):
    """From the day the year opens to the last working day before Christmas.

    An event placed outside this is dropped, which is why each weekly event
    appears 51 times and not 52: the closure takes one week out, and the seed
    does not restart them in the gap.
    """
    opens = dt.date.fromisoformat("2027-01-04")
    december_closure = min(dt.date.fromisoformat(c["start"])
                           for c in seed["closures"]
                           if dt.date.fromisoformat(c["start"]).month == 12)
    return opens, december_closure - dt.timedelta(days=1)


@pytest.fixture(scope="module")
def by_stem(seed):
    """The seed's events grouped by title stem and cadence.

    The stem is the title with any ': topic' or ' (Q1)' removed, because one
    template with a title rotation produces all twelve monthly trainings.
    """
    groups = defaultdict(list)
    for event in seed["events"]:
        stem = event["title"].split(": ")[0].split(" (")[0]
        groups[(stem, event["cadence"])].append(
            dt.date.fromisoformat(event["date"]))
    for dates in groups.values():
        dates.sort()
    return groups


def replay(rule, *, is_blocked, window, policy, months=None,
           allow_weekend=False):
    """Every date a rule produces for 2027, placed and windowed."""
    out = []
    for nominal in R.occurrences(rule, year=2027, months=months):
        placed = R.place(nominal, is_blocked=is_blocked, policy=policy,
                         allow_weekend=allow_weekend)
        if placed is not None and window[0] <= placed <= window[1]:
            out.append(placed)
    return sorted(set(out))


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_every_form_of_rule_parses():
    assert R.parse_rule("weekly:THU") == {"kind": "weekly", "weekday": 4}
    assert R.parse_rule("monthly:nth:3:WED") == {
        "kind": "monthly_nth", "nth": 3, "weekday": 3}
    assert R.parse_rule("monthly:last:FRI") == {
        "kind": "monthly_last", "weekday": 5}
    assert R.parse_rule("monthly:last_day") == {"kind": "monthly_last_day"}
    assert R.parse_rule("explicit") == {"kind": "explicit"}
    assert R.parse_rule("annual:fixed:12-20") == {
        "kind": "annual_fixed", "month": 12, "day": 20}
    assert R.parse_rule("annual:nth:3:THU:MAR") == {
        "kind": "annual_nth", "nth": 3, "weekday": 4, "month": 3}
    assert R.parse_rule("annual:last:FRI:OCT") == {
        "kind": "annual_last", "weekday": 5, "month": 10}
    assert R.parse_rule("annual:year_opens") == {"kind": "annual_year_opens"}


def test_a_rule_nobody_can_read_stops_the_run():
    """Every one of these must raise rather than produce an empty year.

    A generator that quietly skips a template it could not parse produces a
    calendar that is missing twelve trainings, and nothing on the screen says
    so -- the year simply looks thinner than last year's.
    """
    for bad in ("", "   ", "weekly", "weekly:FUNDAY", "weekly:THU:extra",
                "monthly", "monthly:nth:THU", "monthly:nth:0:THU",
                "monthly:nth:6:THU", "monthly:middle:THU",
                "explicit:JAN", "annual", "annual:fixed", "annual:fixed:13-01",
                "annual:fixed:01-99", "annual:fixed:January",
                "annual:nth:3:THU", "annual:nth:3:THU:SMARCH",
                "fortnightly:THU", "FREQ=MONTHLY;BYDAY=-1FR"):
        with pytest.raises(R.RuleError):
            R.parse_rule(bad)


def test_the_fifth_weekday_is_allowed_but_skips_the_months_without_one():
    """`nth:5` is expressible, and a month with only four is skipped.

    Skipped rather than quietly served the fourth. Nothing in this company's
    calendar uses it today, so what matters is that it cannot become a way for
    an event to move a week earlier in the one year in three that is short.
    """
    assert R.parse_rule("monthly:nth:5:THU") == {
        "kind": "monthly_nth", "nth": 5, "weekday": 4}
    # 2027: January, April, July, September and December have five Thursdays.
    fifths = R.occurrences("monthly:nth:5:THU", year=2027)
    assert [d.month for d in fifths] == [4, 7, 9, 12]
    assert all((d + dt.timedelta(days=7)).month != d.month for d in fifths)


# ---------------------------------------------------------------------------
# Finding a weekday in a month
# ---------------------------------------------------------------------------

def test_the_nth_weekday_of_a_month():
    # January 2027: Fridays are 1, 8, 15, 22, 29.
    assert R.nth_weekday(2027, 1, 5, 1) == dt.date(2027, 1, 1)
    assert R.nth_weekday(2027, 1, 5, 5) == dt.date(2027, 1, 29)
    # February 2027 has four Fridays, so there is no fifth.
    assert R.nth_weekday(2027, 2, 5, 5) is None


def test_a_missing_fifth_weekday_is_none_and_not_the_fourth():
    """The alternative silently moves an event a week earlier.

    Returning the fourth Thursday when the fifth was asked for is how an
    annual event lands on the wrong day in the one year in three that is
    short, and the calendar looks entirely normal.
    """
    assert R.nth_weekday(2027, 2, 4, 5) is None
    assert R.nth_weekday(2027, 2, 4, 4) == dt.date(2027, 2, 25)


def test_the_last_weekday_of_a_month_always_exists():
    for month in range(1, 13):
        for weekday in range(1, 8):
            found = R.last_weekday(2027, month, weekday)
            assert found.month == month
            assert found.isoweekday() == weekday
            # Nothing of that weekday after it.
            assert (found + dt.timedelta(days=7)).month != month


def test_the_last_day_of_february_in_a_leap_year():
    assert R.occurrences("monthly:last_day", year=2028, months=[2]) == [
        dt.date(2028, 2, 29)]
    assert R.occurrences("monthly:last_day", year=2027, months=[2]) == [
        dt.date(2027, 2, 28)]


def test_the_twenty_ninth_of_february_resolves_in_a_common_year():
    assert R.occurrences("annual:fixed:02-29", year=2028) == [
        dt.date(2028, 2, 29)]
    assert R.occurrences("annual:fixed:02-29", year=2027) == [
        dt.date(2027, 2, 28)]


# ---------------------------------------------------------------------------
# Placing a date that cannot stand
# ---------------------------------------------------------------------------

def test_a_day_that_is_free_is_not_moved():
    assert R.place(dt.date(2027, 1, 7), is_blocked=lambda d: None) == \
        dt.date(2027, 1, 7)


def test_the_move_policies_go_where_they_say():
    # 1 January 2027 is a Friday and a public holiday; the 2nd and 3rd are
    # the weekend.
    blocked = {dt.date(2027, 1, 1), dt.date(2027, 1, 2), dt.date(2027, 1, 3)}

    def is_blocked(d):
        return "closed" if d in blocked else None

    assert R.place(dt.date(2027, 1, 1), is_blocked=is_blocked,
                   policy="next_working_day") == dt.date(2027, 1, 4)
    assert R.place(dt.date(2027, 1, 1), is_blocked=is_blocked,
                   policy="previous_working_day") == dt.date(2026, 12, 31)
    assert R.place(dt.date(2027, 1, 1), is_blocked=is_blocked,
                   policy="none") is None


def test_staying_in_the_same_week_prefers_forward_then_back():
    """A weekly event that slides into the next week leaves a week empty.

    Two in one week and none in the next is worse than holding it on another
    day of its own week, which is why the weekly templates use this policy.
    """
    # Wednesday 13 January 2027 is blocked; the rest of that week is free.
    def is_blocked(d):
        return "blocked" if d == dt.date(2027, 1, 13) else None

    assert R.place(dt.date(2027, 1, 13), is_blocked=is_blocked,
                   policy="same_week_forward_then_back") == dt.date(2027, 1, 14)

    # Now Thursday and Friday are blocked too, so it goes back to Tuesday
    # rather than forward into the following week.
    def is_blocked_more(d):
        return "blocked" if d in (dt.date(2027, 1, 13), dt.date(2027, 1, 14),
                                  dt.date(2027, 1, 15)) else None

    assert R.place(dt.date(2027, 1, 13), is_blocked=is_blocked_more,
                   policy="same_week_forward_then_back") == dt.date(2027, 1, 12)


def test_a_week_with_nowhere_to_go_is_reported_and_not_forced():
    """None, rather than a date somebody will not expect.

    An event whose whole fortnight is inside the Christmas closure belongs in
    the generator's report, not pushed into January where it collides with the
    resumption week and nobody is looking for it.
    """
    assert R.place(dt.date(2027, 12, 27), is_blocked=lambda d: "closure",
                   policy="next_working_day", limit=14) is None


def test_an_unknown_move_policy_is_refused():
    with pytest.raises(R.RuleError):
        R.place(dt.date(2027, 1, 7), is_blocked=lambda d: "x",
                policy="whenever_suits")


# ---------------------------------------------------------------------------
# Placements carry a weekday, never a date
# ---------------------------------------------------------------------------

def test_a_placement_taken_from_2027_still_means_the_same_week_in_2028():
    """This is the whole reason a placement is (month, nth, weekday).

    The Q1 academic seminar was Thursday 21 January 2027, the third Thursday.
    In 2028 the third Thursday is the 20th; 21 January 2028 is a Friday. Had
    the placement been stored as a date, the generator would either put a
    seminar on a Friday or move it to the Thursday of the wrong week.
    """
    rows = [{"month": 1, "nth": 3, "weekday": "THU"}]
    assert R.occurrences("explicit", year=2027, placements=rows) == [
        dt.date(2027, 1, 21)]
    assert R.occurrences("explicit", year=2028, placements=rows) == [
        dt.date(2028, 1, 20)]
    assert dt.date(2028, 1, 21).isoweekday() == 5     # a Friday


def test_a_placement_with_no_nth_means_the_last_one():
    rows = [{"month": 3, "nth": None, "weekday": "WED"}]
    assert R.occurrences("explicit", year=2027, placements=rows) == [
        dt.date(2027, 3, 31)]


def test_a_placement_missing_its_month_or_weekday_is_refused():
    for row in ({"nth": 3, "weekday": "THU"}, {"month": 1, "nth": 3}):
        with pytest.raises(R.RuleError):
            R.occurrences("explicit", year=2027, placements=[row])


# ---------------------------------------------------------------------------
# THE REPLAY TESTS
# ---------------------------------------------------------------------------

# Derived by replaying 2027 and keeping only what reproduced it exactly.
# `same_week_forward_then_back` is the weekly default; the two that read
# `next_working_day` do so because their nominal day is a Monday or a Tuesday,
# where going back inside the week would cross the weekend.
WEEKLY_RULES = {
    "Delivery performance review": ("weekly:FRI", "same_week_forward_then_back"),
    "Management meeting": ("weekly:MON", "next_working_day"),
    "Marketing content and customer-education plan":
        ("weekly:THU", "same_week_forward_then_back"),
    "Production and quality review": ("weekly:TUE", "next_working_day"),
    "SOP refresher": ("weekly:WED", "same_week_forward_then_back"),
    "Sales pipeline and key-account review":
        ("weekly:WED", "same_week_forward_then_back"),
    "Stock spot count": ("weekly:THU", "same_week_forward_then_back"),
    "Week close": ("weekly:FRI", "same_week_forward_then_back"),
}


def test_the_weekly_rules_reproduce_2027_exactly(by_stem, unavailable,
                                                 operating_window):
    """All eight weekly templates, all 408 events, to the day.

    This is the result that justifies the whole approach: the weekly events
    are not a list of dates somebody kept, they are a weekday and a rule for
    what to do when that weekday is unavailable.
    """
    is_blocked = unavailable()
    checked = 0
    for stem, (rule, policy) in WEEKLY_RULES.items():
        actual = by_stem[(stem, "weekly")]
        assert actual, f"{stem} is not in the seed under that stem"
        produced = replay(rule, is_blocked=is_blocked,
                          window=operating_window, policy=policy)
        assert produced == actual, (
            f"{stem}: {len(produced)} produced vs {len(actual)} in the seed; "
            f"missing {[str(d) for d in actual if d not in produced][:5]}, "
            f"extra {[str(d) for d in produced if d not in actual][:5]}")
        checked += len(actual)
    assert checked == 408, f"expected 408 weekly events, compared {checked}"


def test_every_weekly_event_lands_in_fifty_one_weeks(by_stem):
    """51, not 52: the Christmas closure takes one week out and it is not
    made up afterwards."""
    for stem in WEEKLY_RULES:
        dates = by_stem[(stem, "weekly")]
        assert len(dates) == 51
        assert len({d.isocalendar()[1] for d in dates}) == 51


# The three January deviations are NOT here. They are stored as override rows
# by the loader, with the reason, because the date is a fact and the intent
# behind it is a guess. See the stage 5a migration's docstring.
MONTHLY_RULES = {
    "Equipment maintenance check and pest-control visit":
        ("monthly:nth:3:THU", "next_working_day", None),
    "Monthly training": ("monthly:nth:3:WED", "next_working_day", None),
    "Supplier and purchasing review":
        ("monthly:nth:2:THU", "next_working_day", None),
    "Staff meeting and recognition":
        ("monthly:last:FRI", "same_week_forward_then_back", None),
    "Full physical stock count and reconciliation against inventory software":
        ("monthly:last_day", "previous_working_day", list(range(1, 12))),
}


def test_the_monthly_rules_reproduce_2027(by_stem, unavailable,
                                          operating_window):
    is_blocked = unavailable()
    for stem, (rule, policy, months) in MONTHLY_RULES.items():
        actual = by_stem[(stem, "monthly")]
        assert actual, f"{stem} is not in the seed under that stem"
        if months:
            # The twelfth stock count is the year-end one, which is a separate
            # annual event with its own title and its own form.
            actual = [d for d in actual if d.month in months]
        produced = replay(rule, is_blocked=is_blocked,
                          window=operating_window, policy=policy,
                          months=months)
        assert produced == actual, (
            f"{stem}: missing "
            f"{[str(d) for d in actual if d not in produced][:5]}, extra "
            f"{[str(d) for d in produced if d not in actual][:5]}")


def test_the_stock_count_is_the_last_working_day_not_the_last_friday(
        by_stem, unavailable, operating_window):
    """31 March 2027 is a working Wednesday, and the seed uses it.

    'The last Friday' would give 26 March and be wrong in five months of the
    year. This is why `monthly:last_day` exists as a form and why the move
    policy is kept separate from the rule.
    """
    stem = ("Full physical stock count and reconciliation against inventory "
            "software")
    actual = [d for d in by_stem[(stem, "monthly")] if d.month < 12]
    assert dt.date(2027, 3, 31) in actual
    assert dt.date(2027, 3, 31).isoweekday() == 3

    last_fridays = replay("monthly:last:FRI", is_blocked=unavailable(),
                          window=operating_window,
                          policy="previous_working_day",
                          months=list(range(1, 12)))
    assert last_fridays != actual


def test_a_board_pack_is_exactly_a_week_before_its_meeting(seed):
    """All five, with no exception, which is what makes it a prep offset.

    The packs are generated by their meeting rather than being templates of
    their own, so this is the number that has to be right.
    """
    packs, meetings = {}, {}
    for event in seed["events"]:
        title = event["title"]
        if title.startswith("Board pack circulated ("):
            key = title.split("(", 1)[1].rstrip(")").replace(" Board meeting", "")
            packs[key.lower()] = dt.date.fromisoformat(event["date"])
        elif "Board of Directors meeting" in title:
            meetings[title.split()[0].lower()] = dt.date.fromisoformat(
                event["date"])
        elif title.startswith("Year-end Board meeting"):
            meetings["year-end"] = dt.date.fromisoformat(event["date"])

    assert len(packs) == 5, sorted(packs)
    for key, pack_date in packs.items():
        assert key in meetings, f"no meeting found for pack {key!r}"
        assert (meetings[key] - pack_date).days == 7, (
            f"{key}: pack {pack_date}, meeting {meetings[key]}")


def test_the_irregular_quarterlies_are_not_a_pattern(seed):
    """Why those four templates store placements instead of a rule.

    If a single nth-weekday rule fitted the academic seminar or the outreach,
    this test would fail and the template should be changed to use it. It is
    written as an assertion rather than a comment so that it keeps being true.
    """
    for category, expected in (("Academic", 4), ("Outreach", 4)):
        dates = sorted(dt.date.fromisoformat(e["date"]) for e in seed["events"]
                       if e["category"] == category)
        assert len(dates) == expected
        nths = {(d.day - 1) // 7 + 1 for d in dates}
        lasts = [(d + dt.timedelta(days=7)).month != d.month for d in dates]
        # No single nth-weekday rule fits...
        assert len(nths) > 1, (
            f"{category} is on the same nth weekday every quarter "
            f"({nths}) -- it should use a rule, not placements")
        # ...and neither does monthly:last, which needs every one to be the
        # final such weekday of its month.
        assert not all(lasts), (
            f"{category} is 'the last' every quarter -- it should use "
            f"monthly:last rather than placements")


def test_the_q4_board_meeting_really_is_the_odd_one_out(seed):
    """The discrepancy the admin guide asks the owner to settle.

    Q1, Q2 and Q3 are on the fourth Thursday and Q4 is on the third. Pinned as
    a test so that whichever way it is settled, somebody has to come here and
    change it deliberately.
    """
    nth = {}
    for event in seed["events"]:
        if "Board of Directors meeting" in event["title"]:
            day = dt.date.fromisoformat(event["date"])
            nth[event["title"].split()[0]] = (day.day - 1) // 7 + 1
    assert nth == {"Q1": 4, "Q2": 4, "Q3": 4, "Q4": 3}
