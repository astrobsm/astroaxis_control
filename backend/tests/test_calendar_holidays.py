"""Stage 5b: the holiday engine, checked against the year we already have.

WHY THESE TESTS NEED NO DATABASE
================================
`calendar_holidays` is a year in and dates out. Nothing it does depends on a
connection, so nothing here opens one, and the whole file runs in under a
second.

THE REAL TEST IS THE 2027 SEED
==============================
The brief came with a finished 2027: twenty-one holiday rows, two closures,
three observances and the seventeen weekdays the company cannot work. That
list is the specification, so the engine is not asked whether it looks
plausible -- it is asked to produce those exact rows, names and confirmation
flags, and anything it gets right by a different route than the brief's author
took would show up as a difference in the text.

The last test in the file is the one that matters most. It takes stage 5a's
forty-eight templates, drives them with the holidays this module COMPUTES
rather than the ones in the seed file, and requires the same 565 dates. If
those two inputs are interchangeable then the generator can run on a year
nobody has written down.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.services import calendar_holidays as H
from app.services import calendar_templates as T


# ---------------------------------------------------------------------------
# What the brief says 2027 is
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def seed():
    return T.load_seed()


@pytest.fixture(scope="module")
def elections(seed):
    """INEC's two 2027 dates. Nothing computes these -- see the module."""
    return [{"date": h["date"], "name": h["name"]}
            for h in seed["holidays"] if h["type"] == "election"]


@pytest.fixture(scope="module")
def plan_2027(elections):
    return H.year_plan(2027, elections=elections)


# ---------------------------------------------------------------------------
# Easter
# ---------------------------------------------------------------------------

def test_easter_2028_is_sunday_the_sixteenth_of_april():
    """The stage gate. FY2028 is the year this engine exists to generate."""
    assert H.easter(2028) == date(2028, 4, 16)
    assert H.easter(2028).strftime("%a") == "Sun"


def test_easter_matches_the_published_dates():
    # Western Easter, from the Church of England's own table. 2027 is in here
    # because the seed gives it and the rest are the years either side, so a
    # transcription slip in one does not go unnoticed.
    known = {
        2024: date(2024, 3, 31), 2025: date(2025, 4, 20),
        2026: date(2026, 4, 5), 2027: date(2027, 3, 28),
        2028: date(2028, 4, 16), 2029: date(2029, 4, 1),
        2030: date(2030, 4, 21), 2031: date(2031, 4, 13),
        2032: date(2032, 3, 28), 2033: date(2033, 4, 17),
        2034: date(2034, 4, 9), 2035: date(2035, 3, 25),
        2038: date(2038, 4, 25),
    }
    assert {y: H.easter(y) for y in known} == known


def test_easter_is_always_a_sunday_and_always_in_its_window():
    # Easter cannot fall before 22 March or after 25 April. 2035 and 2038 are
    # the two extremes in this span, and both are in the table above.
    for year in range(1700, 2300):
        day = H.easter(year)
        assert day.isoweekday() == 7, year
        assert date(year, 3, 22) <= day <= date(year, 4, 25), year


def test_easter_before_the_gregorian_calendar_is_refused():
    with pytest.raises(H.HolidayError) as caught:
        H.easter(1500)
    assert "Gregorian" in str(caught.value)


def test_good_friday_and_easter_monday_never_drift():
    for year in range(2025, 2076):
        rows = {r["key"]: r for r in H.holidays_for(year)}
        assert rows["good_friday"]["date"].strftime("%a") == "Fri", year
        assert rows["easter_monday"]["date"].strftime("%a") == "Mon", year
        assert (rows["easter_monday"]["date"]
                - rows["good_friday"]["date"]).days == 3, year


# ---------------------------------------------------------------------------
# The Islamic dates
# ---------------------------------------------------------------------------

def test_the_hijri_conversion_agrees_with_the_brief():
    """The one check that says the estimate is the right estimate.

    These three dates are the brief's, and the conversion reaches them with no
    offset and no fudge factor, which is strong evidence the seed's author used
    the same arithmetic calendar. If this ever fails, the Eid dates the
    generator prints have moved away from the ones the company was given, and
    that is worth knowing before a year is published rather than after.
    """
    assert H.gregorian_occurrences(10, 1, year=2027) == [date(2027, 3, 10)]
    assert H.gregorian_occurrences(12, 10, year=2027) == [date(2027, 5, 17)]
    assert H.gregorian_occurrences(3, 12, year=2027) == [date(2027, 8, 15)]


def test_a_hijri_date_that_falls_twice_in_one_year_returns_both():
    # A Hijri year is about eleven days shorter, so a date drifts backwards
    # and eventually appears in January and again in December. 2033 is the
    # first year this happens to Eid-el-Fitr.
    assert H.gregorian_occurrences(10, 1, year=2033) == [
        date(2033, 1, 3), date(2033, 12, 23)]
    # It cannot ever be none, which this test originally claimed: 355 days is
    # shorter than the shortest Gregorian year, so every year gets at least
    # one. The year after a double has only the December one.
    assert H.gregorian_occurrences(10, 1, year=2034) == [date(2034, 12, 12)]
    for year in range(2025, 2100):
        for spec in H.ISLAMIC_HOLIDAYS:
            found = H.gregorian_occurrences(
                spec["hijri_month"], spec["hijri_day"], year=year)
            assert 1 <= len(found) <= 2, (year, spec["key"], found)


def test_both_occurrences_reach_the_holiday_list():
    names = [r["name"] for r in H.holidays_for(2033)
             if r["name"].startswith("Eid-el-Fitr")]
    # Two days each, twice in the year.
    assert names.count("Eid-el-Fitr (estimated)") == 2
    assert names.count("Eid-el-Fitr holiday (estimated)") == 2


def test_a_hijri_month_or_day_that_does_not_exist_is_refused():
    for month, day in ((0, 1), (13, 1), (-1, 1)):
        with pytest.raises(H.HolidayError):
            H.hijri_to_gregorian(1448, month, day)
    for bad_day in (0, 31, -3):
        with pytest.raises(H.HolidayError):
            H.hijri_to_gregorian(1448, 10, bad_day)


def test_ramadan_ends_the_day_before_eid():
    """Whatever the computed month length, fasting ends when Shawwal starts."""
    for year in range(2026, 2050):
        spans = H.ramadan(year)
        for start, end in spans:
            assert end + timedelta(days=1) == H.hijri_to_gregorian(
                _hijri_year_of(start) , 10, 1), (year, start)


def _hijri_year_of(ramadan_start: date) -> int:
    near = H._hijri_year_near(ramadan_start.year)
    for candidate in range(near - 3, near + 4):
        if H.hijri_to_gregorian(candidate, 9, 1) == ramadan_start:
            return candidate
    raise AssertionError(f"no Hijri year starts Ramadan on {ramadan_start}")


def test_every_islamic_date_is_unconfirmed_and_says_estimated():
    islamic = {spec["key"] for spec in H.ISLAMIC_HOLIDAYS}
    for year in (2027, 2028, 2029, 2030):
        for row in H.holidays_for(year):
            if row["key"] and row["key"].split("_day")[0] in islamic:
                if row["source"] == "substitute":
                    continue
                assert row["confirmed"] is False, row
                assert row["name"].endswith(" (estimated)"), row


# ---------------------------------------------------------------------------
# Substitute days
# ---------------------------------------------------------------------------

def test_boxing_day_2027_is_observed_on_the_tuesday():
    """The clause that matters: the next weekday that is not already taken.

    Christmas 2027 falls on the Saturday and takes the Monday, so Boxing Day
    on the Sunday cannot have it. A substitution rule that only said "the
    following Monday" would put two holidays on the 27th and lose a day off.
    """
    rows = {r["name"]: r["date"] for r in H.holidays_for(2027)}
    assert rows["Christmas Day"] == date(2027, 12, 25)
    assert rows["Boxing Day"] == date(2027, 12, 26)
    assert rows["Christmas Day (observed)"] == date(2027, 12, 27)
    assert rows["Boxing Day (observed)"] == date(2027, 12, 28)


def test_a_weekday_holiday_gets_no_substitute():
    # Independence Day 2027 is a Friday; nothing is observed for it.
    names = [r["name"] for r in H.holidays_for(2027)]
    assert "Independence Day" in names
    assert not [n for n in names if n.startswith("Independence Day (")]


def test_an_observance_never_gets_a_substitute():
    """Easter Sunday is in the list to be shaded, not to be taken off."""
    for year in range(2025, 2060):
        names = [r["name"] for r in H.holidays_for(year)]
        assert "Easter Sunday" in names, year
        assert not [n for n in names if n.startswith("Easter Sunday (")], year


def test_an_election_day_is_never_given_a_substitute(elections):
    # Both 2027 election dates are Saturdays, and nobody is owed a day for
    # them -- an election is a restriction on movement, not a holiday.
    rows = H.holidays_for(2027, elections=elections)
    for row in rows:
        assert row["source"] != "substitute" or row["kind"] == "public_holiday"
    assert len([r for r in rows if r["kind"] == "election"]) == 2


def test_every_substitute_is_a_weekday_and_unconfirmed():
    for year in range(2025, 2076):
        for row in H.holidays_for(year):
            if row["source"] != "substitute":
                continue
            assert row["date"].isoweekday() <= 5, (year, row)
            assert row["confirmed"] is False, (year, row)


def test_no_two_holidays_are_ever_given_the_same_substitute_day():
    """Over fifty years, including the ones where three cascade.

    2061 is the hard case: Workers' Day and the second day of Eid-el-Kabir
    both fall on Sunday 1 May, so three substitutes have to find three
    different weekdays.
    """
    for year in range(2025, 2076):
        taken = [r["date"] for r in H.holidays_for(year)
                 if r["source"] == "substitute"]
        assert len(taken) == len(set(taken)), year
    rows = {r["name"]: r["date"] for r in H.holidays_for(2061)}
    assert rows["Eid-el-Kabir (observed, if declared)"] == date(2061, 5, 2)
    assert rows["Eid-el-Kabir holiday (observed, if declared)"] == date(
        2061, 5, 3)
    assert rows["Workers' Day (observed, if declared)"] == date(2061, 5, 4)


def test_a_substitute_can_land_on_a_leap_day():
    # Eid-el-Fitr 2028 falls on Sunday 27 February and is observed on the
    # 29th, because the Monday is the second day of the Eid itself.
    rows = {r["name"]: r["date"] for r in H.holidays_for(2028)}
    assert rows["Eid-el-Fitr (estimated)"] == date(2028, 2, 27)
    assert rows["Eid-el-Fitr holiday (estimated)"] == date(2028, 2, 28)
    assert rows["Eid-el-Fitr (observed, if declared)"] == date(2028, 2, 29)


def test_the_substitute_name_drops_the_estimate_and_takes_its_own_suffix():
    rows = {r["name"]: r["date"] for r in H.holidays_for(2027)}
    assert "Id-el-Maulud (observed, if declared)" in rows
    assert "Id-el-Maulud (estimated) (observed, if declared)" not in rows


def test_christmas_is_observed_flat_and_workers_day_if_declared():
    """The brief's two different suffixes, which are not a typo.

    Christmas and Boxing Day substitutes are declared in Nigeria without fail;
    a Saturday Workers' Day is a good deal less certain. Both are stored
    unconfirmed either way -- it is the printed wording that differs.
    """
    rows = {r["name"]: r for r in H.holidays_for(2027)}
    assert rows["Christmas Day (observed)"]["confirmed"] is False
    assert rows["Workers' Day (observed, if declared)"]["confirmed"] is False


# ---------------------------------------------------------------------------
# Elections, which are never guessed
# ---------------------------------------------------------------------------

def test_a_year_with_no_elections_given_has_none_and_says_so():
    plan = H.year_plan(2028)
    assert not [r for r in plan["holidays"] if r["kind"] == "election"]
    assert any("election" in w for w in plan["report"]["warnings"])


def test_an_election_day_outside_the_year_is_refused():
    with pytest.raises(H.HolidayError) as caught:
        H.holidays_for(2028, elections=[
            {"date": "2027-01-16", "name": "Presidential"}])
    assert "not in 2028" in str(caught.value)


# ---------------------------------------------------------------------------
# An announced date beats the conversion
# ---------------------------------------------------------------------------

def test_an_announced_date_wins_and_becomes_confirmed():
    report: dict = {}
    rows = H.holidays_for(
        2028, announced={"eid_el_fitr": ["2028-02-26", "2028-02-27"]},
        report=report)
    by_name = {r["name"]: r for r in rows}
    assert by_name["Eid-el-Fitr"]["date"] == date(2028, 2, 26)
    assert by_name["Eid-el-Fitr"]["confirmed"] is True
    assert by_name["Eid-el-Fitr"]["source"] == "announced"
    # The estimate is gone, not sitting beside the real one.
    assert "Eid-el-Fitr (estimated)" not in by_name
    assert report["announced"][0]["days_out"] == -1


def test_a_single_announced_date_still_gets_its_second_day():
    rows = H.holidays_for(2028, announced={"eid_el_kabir": "2028-05-04"})
    by_name = {r["name"]: r["date"] for r in rows}
    assert by_name["Eid-el-Kabir"] == date(2028, 5, 4)
    assert by_name["Eid-el-Kabir holiday"] == date(2028, 5, 5)


def test_announcing_one_holiday_leaves_the_others_estimated():
    rows = H.holidays_for(2028, announced={"eid_el_fitr": "2028-02-26"})
    names = [r["name"] for r in rows]
    assert "Eid-el-Kabir (estimated)" in names
    assert "Id-el-Maulud (estimated)" in names


# ---------------------------------------------------------------------------
# When the year opens and shuts
# ---------------------------------------------------------------------------

def test_2027_opens_on_monday_the_fourth(plan_2027):
    assert plan_2027["year_opens_on"] == date(2027, 1, 4)


def test_2028_opens_on_the_tuesday_because_of_a_substitute():
    """Counting weekdays alone would get this wrong.

    1 January 2028 is a Saturday, so the Monday the 3rd is New Year's Day
    observed and the first day anyone is at work is Tuesday the 4th. This is
    why `year_opens_on` goes through the holiday list rather than skipping
    weekends.
    """
    assert date(2028, 1, 3).isoweekday() == 1
    assert H.year_opens_on(2028) == date(2028, 1, 4)


def test_the_opening_day_is_always_a_working_weekday():
    for year in range(2025, 2076):
        rows = H.holidays_for(year)
        opens = H.year_opens_on(year, holidays=rows)
        assert opens.month == 1 and opens.isoweekday() <= 5, year
        blocked = {r["date"] for r in rows if r["kind"] != "observance"}
        assert opens not in blocked, year


def test_the_financial_year_runs_21_december_to_20_december():
    assert H.financial_year(2027) == (date(2026, 12, 21), date(2027, 12, 20))
    assert H.financial_year(2028) == (date(2027, 12, 21), date(2028, 12, 20))


def test_the_operating_window_stops_before_the_closure():
    assert H.operating_window(2027) == (date(2027, 1, 4), date(2027, 12, 23))


# ---------------------------------------------------------------------------
# blocks_major, which the generator's conflict rules will read
# ---------------------------------------------------------------------------

def test_only_a_span_that_says_no_major_events_blocks_them():
    assert H.blocks_major_for("Company closed: Christmas", "closure") is True
    assert H.blocks_major_for(
        "Holy Week: no major events Thu 25 to Mon 29 Mar",
        "observance") is True
    assert H.blocks_major_for(
        "Ramadan (approx.): avoid late-evening events and meals at meetings",
        "observance") is False
    assert H.blocks_major_for("Ash Wednesday (Lent begins)",
                              "observance") is False


def test_ramadan_does_not_shut_the_year_for_a_month():
    """A month-long ban on major events was never what the brief said.

    The seed's note is about evening events and catering. Before
    `blocks_major_for` existed the importer marked every observance as
    blocking, and the calendar told anyone reading it that nothing significant
    could be scheduled for five weeks.
    """
    ramadan = [o for o in H.observances_for(2027)
               if o["name"].startswith("Ramadan")]
    assert len(ramadan) == 1
    assert (ramadan[0]["end"] - ramadan[0]["start"]).days > 25
    assert ramadan[0]["blocks_major"] is False
    assert ramadan[0]["blocks_all"] is False


def test_holy_week_blocks_major_events_but_does_not_shut_the_office():
    week = [o for o in H.observances_for(2027)
            if o["name"].startswith("Holy Week")][0]
    assert week["blocks_major"] is True
    assert week["blocks_all"] is False


def test_the_holy_week_label_names_both_months_when_it_straddles_one():
    # Easter 2029 is 1 April, so Maundy Thursday is still in March.
    assert H.easter(2029) == date(2029, 4, 1)
    week = [o for o in H.observances_for(2029)
            if o["name"].startswith("Holy Week")][0]
    assert week["name"] == "Holy Week: no major events Thu 29 Mar to Mon 2 Apr"
    # And says the month once when it does not.
    week = [o for o in H.observances_for(2027)
            if o["name"].startswith("Holy Week")][0]
    assert week["name"] == "Holy Week: no major events Thu 25 to Mon 29 Mar"


# ---------------------------------------------------------------------------
# The gate: does it reproduce the year we were given
# ---------------------------------------------------------------------------

def test_the_computed_2027_holidays_are_the_brief_s_twenty_one_rows(
        plan_2027, seed):
    got = [(r["date"].isoformat(), r["name"], r["kind"], r["confirmed"])
           for r in plan_2027["holidays"]]
    want = [(h["date"], h["name"], h["type"], h["confirmed"] is True)
            for h in seed["holidays"]]
    assert len(want) == 21
    assert got == want


def test_the_computed_2027_closures_are_the_brief_s_two(plan_2027, seed):
    got = [(c["start"].isoformat(), c["end"].isoformat(), c["name"])
           for c in plan_2027["closures"]]
    want = [(c["start"], c["end"], c["name"]) for c in seed["closures"]]
    assert got == want
    # Including the prose, which carries a date the generator has to get
    # right: 4 January 2028 is a Tuesday, and the sentence says so.
    assert got[1][2].endswith("(resume Tue 4 Jan 2028)")


def test_the_computed_2027_observances_are_the_brief_s_three(plan_2027, seed):
    got = [(o["start"].isoformat(), o["end"].isoformat(), o["name"])
           for o in plan_2027["observances"]]
    want = [(o["start"], o["end"], o["name"]) for o in seed["observances"]]
    assert got == want


def test_the_computed_2027_non_working_weekdays_are_the_brief_s_seventeen(
        plan_2027, seed):
    got = [d.isoformat() for d in plan_2027["non_working_weekdays"]]
    assert len(seed["non_working_weekdays"]) == 17
    assert got == seed["non_working_weekdays"]


def test_the_computed_financial_year_matches_the_brief(plan_2027, seed):
    assert plan_2027["financial_year"] == seed["financial_year"]


# ---------------------------------------------------------------------------
# What a person has to be told
# ---------------------------------------------------------------------------

def test_the_year_lists_what_still_needs_confirming(plan_2027):
    report = plan_2027["report"]
    # Ten of 2027's twenty-one rows are estimates: six Islamic days and four
    # weekend substitutes.
    assert len(report["unconfirmed"]) == 10
    assert any("estimates" in w for w in report["warnings"])
    assert [s["observed_on"] for s in report["substitutes"]] == [
        "2027-05-03", "2027-06-14", "2027-08-16", "2027-12-27", "2027-12-28"]


def test_two_holidays_on_one_day_are_reported_not_resolved():
    """2039 puts Eid-el-Kabir on Boxing Day.

    Whether the company grants an extra day for the overlap is a decision, so
    the year states the clash rather than inventing an answer. The days off
    stay correct either way: no two holidays are given the same substitute.
    """
    plan = H.year_plan(2039)
    assert plan["report"]["collisions"] == [
        {"date": "2039-12-26",
         "names": ["Boxing Day", "Eid-el-Kabir (estimated)"]}]
    assert any("more than one holiday" in w
               for w in plan["report"]["warnings"])


def test_a_clean_year_reports_no_collisions(plan_2027):
    assert plan_2027["report"]["collisions"] == []


def test_fifty_years_produce_a_coherent_year():
    """A sweep, because the interesting years are decades out.

    Not an assertion about any particular date -- it is here so that a change
    to the substitution loop cannot pass the 2027 gate while producing a
    holiday in the wrong year, a duplicate row, or a closure that ends before
    it starts, in 2039 or 2061 or 2072.
    """
    for year in range(2025, 2076):
        plan = H.year_plan(year)
        rows = plan["holidays"]
        assert rows, year
        assert len({(r["date"], r["name"]) for r in rows}) == len(rows), year
        for row in rows:
            assert row["date"].year == year, (year, row)
        for closure in plan["closures"]:
            assert closure["end"] >= closure["start"], (year, closure)
        for span in plan["observances"]:
            assert span["end"] >= span["start"], (year, span)
        assert plan["non_working_weekdays"] == sorted(
            set(plan["non_working_weekdays"])), year


# ---------------------------------------------------------------------------
# The cross-gate: 5b's output drives 5a's templates
# ---------------------------------------------------------------------------

def test_the_computed_year_reproduces_all_565_seeded_events(seed, elections):
    """The test this whole stage exists for.

    Stage 5a proved its forty-eight templates replay 2027 when the blocked
    days are read out of the seed file. This runs them again with the blocked
    days COMPUTED, and requires the same 565 dates. Passing means the seed
    file is no longer an input the generator needs, which is the only thing
    that was standing between it and FY2028.
    """
    plan = H.year_plan(2027, elections=elections)
    factory = H.blocked_factory(plan["holidays"], plan["closures"])
    window = H.operating_window(2027, holidays=plan["holidays"])

    groups: dict[tuple[str, str], list[dict]] = {}
    for event in seed["events"]:
        groups.setdefault((T._stem(event["title"]), event["cadence"]),
                          []).append(event)

    templates, report = T.derive(seed)
    assert report["mismatches"] == []

    produced = 0
    disagree = []
    for template in templates:
        key = (T._stem(template["title"]), template["cadence"])
        actual = sorted(date.fromisoformat(e["date"]) for e in groups[key])
        got = T.expand(template, year=2027, blocked_factory=factory,
                       window=window, year_opens=window[0])
        produced += len(got)
        if got != actual:
            disagree.append((key[0],
                             [d.isoformat() for d in actual if d not in got],
                             [d.isoformat() for d in got if d not in actual]))

    assert disagree == []
    assert produced == len(seed["events"]) == 565


def test_the_computed_blocked_days_agree_with_the_seed_s_day_by_day(
        seed, elections):
    """Not just the same events -- the same answer for every day of the year.

    The test above could pass while the two disagreed about a day no event
    happens to fall on, and that day is exactly where a NEW event would be
    placed wrongly.
    """
    plan = H.year_plan(2027, elections=elections)
    computed = H.blocked_factory(plan["holidays"], plan["closures"])(False)
    from_seed = T._blocked_from_seed(seed)(False)

    day = date(2027, 1, 1)
    differences = []
    while day <= date(2027, 12, 31):
        if bool(computed(day)) != bool(from_seed(day)):
            differences.append((day.isoformat(), computed(day),
                                from_seed(day)))
        day += timedelta(days=1)
    assert differences == []


def test_a_weekday_election_blocks_the_day_and_is_counted():
    """2027 hid this: both its election days are Saturdays.

    Nothing in the 2027 gate can tell whether an election day on a TUESDAY
    stops work, because neither of the brief's two falls on a working day.
    INEC has held weekday polls and off-cycle governorship elections happen,
    and if the generator did not block one it would schedule a management
    meeting on a day nobody can travel. An election is not a holiday -- nobody
    is owed the day -- but it is unavailable all the same.
    """
    polls = [{"date": "2028-03-14", "name": "Governorship election (Enugu)"}]
    assert date(2028, 3, 14).isoweekday() == 2

    rows = H.holidays_for(2028, elections=polls)
    closures = H.closures_for(2028, holidays=rows)

    assert date(2028, 3, 14) in H.non_working_weekdays(2028, rows, closures)

    blocked = H.blocked_factory(rows, closures)(False)
    assert blocked(date(2028, 3, 14)) == "Governorship election (Enugu)"

    # And it is still not a holiday: no substitute, and the kind says so.
    election = [r for r in rows if r["kind"] == "election"]
    assert len(election) == 1
    assert not [r for r in rows if r["source"] == "substitute"
                and "election" in r["name"]]


def test_an_observance_on_a_working_day_does_not_block_it():
    """Also hidden by 2027: Easter Sunday is always a Sunday.

    The factory's contract is that an observance shades a day without closing
    it, and the only observance the engine produces can never test that --
    it falls on a Sunday in every year there is. So the contract is driven
    directly, with an observance put on a Wednesday.
    """
    wednesday = date(2028, 3, 1)
    assert wednesday.isoweekday() == 3
    rows = [{"date": wednesday, "name": "Ash Wednesday",
             "kind": "observance", "confirmed": True, "key": None,
             "source": "computed"}]

    assert H.blocked_factory(rows, [])(False)(wednesday) is None
    assert H.non_working_weekdays(2028, rows, []) == []

    # The same row as a public holiday does block it, so the test is about
    # the kind and not about the date.
    rows[0]["kind"] = "public_holiday"
    assert H.blocked_factory(rows, [])(False)(wednesday) == "Ash Wednesday"
    assert H.non_working_weekdays(2028, rows, []) == [wednesday]


def test_saturday_opens_only_when_the_caller_asks(elections):
    """Outreaches are the only Saturday events, and that is 5a's doing.

    The factory has to honour `allow_weekend` the same way the seeded one
    does, or every outreach in a generated year would be shoved to the Monday.
    """
    plan = H.year_plan(2027, elections=elections)
    factory = H.blocked_factory(plan["holidays"], plan["closures"])
    saturday = date(2027, 2, 20)
    assert saturday.isoweekday() == 6
    assert factory(False)(saturday) == "Saturday"
    assert factory(True)(saturday) is None
    # Sunday is shut either way.
    sunday = saturday + timedelta(days=1)
    assert factory(True)(sunday) == "Sunday"
