"""Stage 5c: the conflict rules, measured against the year the owner approved.

THE GATE
========
The 2027 calendar is what the company signed off, so the checker must find
NOTHING wrong with it that would stop it being published. If a rule fires on
the approved year, that rule would fire on every generated year and would be
switched off within a week -- so the gate is zero errors, and the one warning
that the approved year genuinely does earn.

That gate is necessary and nowhere near sufficient. A rule whose titles never
match anything produces no findings, which looks exactly like a rule that
passes, so the tests below check twice: that 2027 is clean, AND that each rule
found the events it was supposed to be looking at. Then each rule is driven
with a deliberate violation to prove it can fail at all.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.services import calendar as C
from app.services import calendar_conflicts as X
from app.services import calendar_holidays as H
from app.services import calendar_templates as T


@pytest.fixture(scope="module")
def seed():
    return T.load_seed()


@pytest.fixture(scope="module")
def elections(seed):
    return [{"date": h["date"], "name": h["name"]}
            for h in seed["holidays"] if h["type"] == "election"]


@pytest.fixture(scope="module")
def year_2027(elections):
    return H.year_plan(2027, elections=elections)


@pytest.fixture(scope="module")
def approved(seed):
    """The 565 approved events, with the Saturday outreaches flagged.

    `allow_weekend` is not in the seed file -- stage 1 derives it from the
    title on import -- so it is derived the same way here.
    """
    return [{**e, "allow_weekend": "outreach" in e["title"].lower()}
            for e in seed["events"]]


def _check(events, plan, **kwargs):
    return X.check(events, holidays=plan["holidays"],
                   blackouts=plan["closures"] + plan["observances"], **kwargs)


@pytest.fixture(scope="module")
def result(approved, year_2027):
    return _check(approved, year_2027)


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

def test_the_approved_2027_calendar_is_publishable(result):
    assert result["events"] == 565
    assert result["majors"] == 37
    assert result["errors"] == []
    assert result["publishable"] is True


def test_the_only_thing_wrong_with_2027_is_the_one_known_warning(result):
    """The brief's own year breaks one of the brief's own rules.

    The internal GMP audit on Tuesday 9 February 2027 is two working days
    after the Saturday 6 February governorship election. That is why the
    election rule is a warning and not an error: making it an error would mean
    the generator refuses to reproduce the calendar the owner approved.

    It may be deliberate -- an internal audit is not a public event, and the
    restriction is on movement -- or it may be something nobody caught. The
    checker's job is to put it in front of a person, not to decide.
    """
    assert len(result["warnings"]) == 1
    only = result["warnings"][0]
    assert only["rule"] == "major_after_election"
    assert only["on_date"] == date(2027, 2, 9)
    assert only["title"] == "Internal GMP audit: premises and equipment"
    assert "2 working days" in only["detail"]
    assert result["by_rule"] == {"major_after_election": 1}


def test_every_rule_ran(result):
    assert result["rules_run"] == [
        "unavailable_day", "major_in_holy_week", "major_after_election",
        "two_majors_one_lead", "two_majors_one_day", "lead_overloaded",
        "prep_gap", "adjacent_pairs"]


# ---------------------------------------------------------------------------
# Did the rules look at anything? A rule that matches nothing always passes.
# ---------------------------------------------------------------------------

def test_the_prep_rule_resolved_all_thirteen_parents(approved):
    """Otherwise "no prep problems in 2027" would mean "found no preps"."""
    rows = X._normalise(approved)
    for row in rows:
        row["is_major"] = C._is_major(row["title"], row.get("category") or "")
    preps = [r for r in rows if r["title"].startswith(C.PREP_PREFIXES)]
    assert len(preps) == 13

    gaps = {}
    for prep in preps:
        parent = X._parent_of(prep, rows)
        assert parent is not None, prep["title"]
        gaps[prep["title"]] = (parent["on_date"] - prep["on_date"]).days

    packs = {t: g for t, g in gaps.items()
             if t.startswith("Board pack circulated")}
    plans = {t: g for t, g in gaps.items()
             if t.startswith("Planning meeting:")}
    assert len(packs) == 5 and set(packs.values()) == {7}
    assert len(plans) == 8
    # 16 to 23 days in the approved year, which is what sets the band.
    assert min(plans.values()) == 16 and max(plans.values()) == 23
    assert all(X.PLANNING_MIN_DAYS <= g <= X.PLANNING_MAX_DAYS
               for g in plans.values())


def test_the_adjacency_rule_found_its_one_pair(approved):
    rows = X._normalise(approved)
    for first, second in X.ADJACENT_PAIRS:
        firsts = [r for r in rows if r["title"].startswith(first)]
        seconds = [r for r in rows if r["title"].startswith(second)]
        assert len(firsts) == 1, first
        assert len(seconds) == 1, second
    # And in 2027 they are consecutive working days, which is the whole
    # reason the pair looks fine until you generate another year.
    assert firsts[0]["on_date"] == date(2027, 12, 16)
    assert seconds[0]["on_date"] == date(2027, 12, 17)


def test_holy_week_contains_ordinary_events_but_no_major_ones(approved,
                                                              year_2027):
    """The rule has to be selective, not just quiet.

    Ten ordinary events sit inside Holy Week 2027. If the rule flagged events
    rather than MAJOR events it would have fired ten times on the approved
    year.
    """
    week = [b for b in year_2027["observances"]
            if b["name"].startswith("Holy Week")][0]
    inside = [e for e in approved
              if week["start"] <= date.fromisoformat(e["date"]) <= week["end"]]
    assert len(inside) == 10
    assert not [e for e in inside
                if C._is_major(e["title"], e["category"])]


# ---------------------------------------------------------------------------
# Each rule, driven with a deliberate violation
# ---------------------------------------------------------------------------

def _event(day, title, **kw):
    return {"event_id": kw.pop("event_id", "BSM28-9001"),
            "date": day if isinstance(day, str) else day.isoformat(),
            "title": title, "category": kw.pop("category", "Governance"),
            "lead": kw.pop("lead", "Managing Director"), **kw}


@pytest.fixture(scope="module")
def year_2028():
    return H.year_plan(2028)


def test_an_event_on_a_public_holiday_is_an_error(year_2028):
    # 17 April 2028 is Easter Monday.
    out = _check([_event("2028-04-17", "Management meeting")], year_2028)
    assert out["publishable"] is False
    assert [f["rule"] for f in out["errors"]] == ["unavailable_day"]
    assert "Easter Monday" in out["errors"][0]["detail"]


def test_an_event_inside_the_christmas_closure_is_an_error(year_2028):
    out = _check([_event("2028-12-27", "Week close")], year_2028)
    assert [f["rule"] for f in out["errors"]] == ["unavailable_day"]
    assert "closure" in out["errors"][0]["detail"].lower()


def test_a_saturday_event_is_an_error_unless_it_says_otherwise(year_2028):
    saturday = date(2028, 2, 19)
    assert saturday.isoweekday() == 6

    out = _check([_event(saturday, "Management meeting")], year_2028)
    assert [f["rule"] for f in out["errors"]] == ["unavailable_day"]
    assert "Saturday" in out["errors"][0]["detail"]

    # The four community outreaches are the only legitimate Saturday events.
    allowed = _check([_event(saturday, "Quarterly community wound care "
                                       "outreach (Q1)", allow_weekend=True)],
                     year_2028)
    assert allowed["errors"] == []


def test_a_sunday_event_is_an_error_even_with_allow_weekend(year_2028):
    """`allow_weekend` means Saturday. Nothing is scheduled on a Sunday."""
    sunday = date(2028, 2, 20)
    assert sunday.isoweekday() == 7
    out = _check([_event(sunday, "Quarterly community wound care outreach",
                         allow_weekend=True)], year_2028)
    assert [f["rule"] for f in out["errors"]] == ["unavailable_day"]
    assert "Sunday" in out["errors"][0]["detail"]


def test_a_major_event_in_holy_week_is_an_error(year_2028):
    # Holy Week 2028 runs 9 to 16 April; the 13th is Maundy Thursday.
    out = _check([_event("2028-04-13", "Q2 Board of Directors meeting")],
                 year_2028)
    assert [f["rule"] for f in out["errors"]] == ["major_in_blackout"]
    assert "Holy Week" in out["errors"][0]["detail"]


def test_an_ordinary_event_in_holy_week_is_allowed(year_2028):
    out = _check([_event("2028-04-13", "Stock spot count",
                         category="Inventory")], year_2028)
    assert out["findings"] == []


def test_a_major_event_in_ramadan_is_allowed(year_2028):
    """Ramadan is advice about evenings, so it is not a blackout for events.

    This is the stage 5b decision reaching the conflict rules: if Ramadan
    still carried `blocks_major`, five weeks of every year would refuse a
    board meeting.
    """
    ramadan = [b for b in H.year_plan(2028)["observances"]
               if b["name"].startswith("Ramadan")][0]
    middle = ramadan["start"] + timedelta(days=10)
    while middle.isoweekday() > 5:
        middle += timedelta(days=1)
    out = _check([_event(middle, "Q1 Board of Directors meeting")], year_2028)
    assert out["findings"] == []


def test_a_major_event_just_after_an_election_is_a_warning_not_an_error():
    polls = [{"date": "2031-02-15", "name": "Presidential election"}]
    plan = H.year_plan(2031, elections=polls)
    after = date(2031, 2, 17)
    assert after.isoweekday() == 1            # the Monday after
    out = _check([_event(after, "Q1 Board of Directors meeting")], plan)
    assert out["errors"] == []
    assert out["publishable"] is True
    assert [f["rule"] for f in out["warnings"]] == ["major_after_election"]


def test_an_ordinary_event_just_after_an_election_is_not_flagged():
    polls = [{"date": "2031-02-15", "name": "Presidential election"}]
    plan = H.year_plan(2031, elections=polls)
    out = _check([_event(date(2031, 2, 17), "Management meeting")], plan)
    assert out["findings"] == []


def test_the_election_window_is_counted_in_working_days():
    """A weekend in the window pushes it out, which is the point of it.

    The 2031 election is a Saturday, so the two working days after it are the
    Monday and the Tuesday -- not the Sunday and the Monday.
    """
    polls = [{"date": "2031-02-15", "name": "Presidential election"}]
    plan = H.year_plan(2031, elections=polls)
    flagged = []
    for offset in range(1, 6):
        day = date(2031, 2, 15) + timedelta(days=offset)
        out = _check([_event(day, "Q1 Board of Directors meeting",
                             allow_weekend=True)], plan)
        if any(f["rule"] == "major_after_election" for f in out["findings"]):
            flagged.append(day)
    assert date(2031, 2, 15).strftime("%a") == "Sat"
    assert flagged == [date(2031, 2, 17), date(2031, 2, 18)]
    # The Sunday in between is skipped, not counted.
    assert date(2031, 2, 16) not in flagged


def test_one_lead_with_two_major_events_in_a_day_is_an_error(year_2028):
    out = _check([
        _event("2028-03-02", "Q1 Board of Directors meeting",
               lead="Managing Director", event_id="BSM28-0001"),
        _event("2028-03-02", "Annual General Meeting of shareholders",
               lead="Managing Director", event_id="BSM28-0002"),
    ], year_2028)
    assert out["publishable"] is False
    rules = {f["rule"] for f in out["errors"]}
    assert rules == {"two_majors_one_lead"}
    # Both events are named, so whoever reads the draft can see the pair --
    # and each names the OTHER one, whichever order they are sorted into.
    assert len(out["errors"]) == 2
    named = {f["title"]: f["others"] for f in out["errors"]}
    assert named == {
        "Q1 Board of Directors meeting": [
            "Annual General Meeting of shareholders"],
        "Annual General Meeting of shareholders": [
            "Q1 Board of Directors meeting"],
    }


def test_two_major_events_with_different_leads_is_only_a_warning(year_2028):
    out = _check([
        _event("2028-03-02", "Q1 Board of Directors meeting",
               lead="Managing Director", event_id="BSM28-0001"),
        _event("2028-03-02", "Internal GMP audit: premises",
               lead="QC Officer", event_id="BSM28-0002", category="Quality"),
    ], year_2028)
    assert out["errors"] == []
    assert [f["rule"] for f in out["warnings"]] == ["two_majors_one_day"]


def test_a_lead_busier_than_anyone_was_in_2027_is_a_warning(year_2028):
    assert X.LEAD_EVENTS_PER_DAY == 3
    events = [_event("2028-03-02", f"Management meeting {n}",
                     lead="Managing Director", event_id=f"BSM28-000{n}")
              for n in range(1, 5)]
    out = _check(events, year_2028)
    assert out["errors"] == []
    assert [f["rule"] for f in out["warnings"]] == ["lead_overloaded"]
    assert out["warnings"][0]["count"] == 4

    # Three is what the approved year's busiest lead carried, so three is fine.
    out = _check(events[:3], year_2028)
    assert out["findings"] == []


def test_a_board_pack_that_is_not_exactly_a_week_early_is_an_error(year_2028):
    # The meeting is Thursday 24 February 2028; the pack goes out on the 17th.
    for gap, expect_error in ((7, False), (6, True), (8, True), (14, True)):
        meeting = date(2028, 2, 24)
        out = _check([
            _event(meeting, "Q1 Board of Directors meeting",
                   event_id="BSM28-0002"),
            _event(meeting - timedelta(days=gap),
                   "Board pack circulated (Q1 Board meeting)",
                   event_id="BSM28-0001"),
        ], year_2028)
        bad = [f for f in out["errors"] if f["rule"] == "prep_gap"]
        assert bool(bad) is expect_error, (gap, out["findings"])


def test_a_planning_meeting_outside_the_band_is_an_error(year_2028):
    seminar = date(2028, 3, 16)
    for gap, expect_error in ((14, False), (21, False), (28, False),
                              (13, True), (29, True), (3, True)):
        out = _check([
            _event(seminar, "Quarterly academic seminar on wound care (Q1)",
                   event_id="BSM28-0002", category="Training"),
            _event(seminar - timedelta(days=gap),
                   "Planning meeting: Quarterly academic seminar on wound "
                   "care (Q1)", event_id="BSM28-0001", category="Training"),
        ], year_2028)
        bad = [f for f in out["errors"] if f["rule"] == "prep_gap"]
        assert bool(bad) is expect_error, (gap, out["findings"])


def test_a_planning_meeting_after_its_own_seminar_is_an_error(year_2028):
    """The failure the band exists to catch.

    A generated year where the parent moved but the planning meeting did not
    can put the two in the wrong order, and a negative gap is not something
    anybody would spot in a list of 565 rows.
    """
    seminar = date(2028, 3, 16)
    out = _check([
        _event(seminar, "Quarterly academic seminar on wound care (Q1)",
               event_id="BSM28-0002", category="Training"),
        _event(seminar + timedelta(days=5),
               "Planning meeting: Quarterly academic seminar on wound care "
               "(Q1)", event_id="BSM28-0001", category="Training"),
    ], year_2028)
    assert [f["rule"] for f in out["errors"]] == ["prep_without_parent"]


def test_a_prep_event_whose_parent_is_missing_is_an_error(year_2028):
    out = _check([_event("2028-02-17",
                         "Board pack circulated (Q1 Board meeting)")],
                 year_2028)
    assert [f["rule"] for f in out["errors"]] == ["prep_without_parent"]
    assert "would not be linked" in out["errors"][0]["detail"]


# ---------------------------------------------------------------------------
# The reason this stage has an adjacency rule at all
# ---------------------------------------------------------------------------

def test_the_2028_stock_count_would_finish_before_it_started(seed, year_2028):
    """The most fragile row stage 5a produces, caught by a rule.

    Two templates, two recurrences, no relationship between them: the year-end
    count's day one is the third Thursday of December, and the count that
    finishes it is the month-end count, which December overrides to the third
    Friday. In 2027 those are the 16th and the 17th -- consecutive, and the
    pair looks sound. In 2028 the third Thursday is the 21st and the third
    Friday is the 15th, so the count finishes six days before it starts.

    Nothing in stage 5a could notice: both templates reproduce 2027 exactly,
    which is all that stage asks of them. This is the check that stops that
    year being published.
    """
    templates, _ = T.derive(seed)
    pair = {t["code"]: t for t in templates
            if "stock count" in t["title"].lower()
            and ("year-end" in t["title"].lower() or t["cadence"] == "monthly")}
    factory = H.blocked_factory(year_2028["holidays"], year_2028["closures"])
    window = H.operating_window(2028, holidays=year_2028["holidays"])

    december = {}
    for code, template in pair.items():
        got = T.expand(template, year=2028, blocked_factory=factory,
                       window=window, year_opens=window[0])
        december[template["title"]] = [d for d in got if d.month == 12]

    day_one = december["Year-end stock count, day 1 (finishes 17 Dec)"]
    finishes = [v for k, v in december.items()
                if k.startswith("Full physical stock count")][0]
    assert day_one == [date(2028, 12, 21)]
    assert finishes == [date(2028, 12, 15)]

    out = _check([
        _event(day_one[0], "Year-end stock count, day 1 (finishes 17 Dec)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0501"),
        _event(finishes[0], "Full physical stock count and reconciliation "
                            "against inventory software (year-end)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0502"),
    ], year_2028)
    assert out["publishable"] is False
    assert [f["rule"] for f in out["errors"]] == ["out_of_order"]
    assert "6 days BEFORE it" in out["errors"][0]["detail"]


def test_a_pair_that_is_consecutive_passes(year_2028):
    out = _check([
        _event("2028-12-20", "Year-end stock count, day 1 (finishes 17 Dec)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0501"),
        _event("2028-12-21", "Full physical stock count and reconciliation "
                             "against inventory software (year-end)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0502"),
    ], year_2028)
    assert out["errors"] == []
    assert out["findings"] == []


def test_a_gap_between_the_pair_is_a_warning_not_an_error(year_2028):
    """Day two a week later is wrong, but it is not nonsense like day two
    coming first, and a person may have moved it on purpose."""
    out = _check([
        _event("2028-12-13", "Year-end stock count, day 1 (finishes 17 Dec)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0501"),
        _event("2028-12-20", "Full physical stock count and reconciliation "
                             "against inventory software (year-end)",
               category="Inventory", lead="Store Keeper",
               event_id="BSM28-0502"),
    ], year_2028)
    assert out["errors"] == []
    assert [f["rule"] for f in out["warnings"]] == ["not_adjacent"]
    assert out["warnings"][0]["expected"] == "2028-12-14"


# ---------------------------------------------------------------------------
# One problem, one finding
# ---------------------------------------------------------------------------

def test_a_major_event_in_the_closure_is_reported_once_not_twice(year_2028):
    """A closure blocks everything, so it needs no second rule.

    The Christmas closure sets both `blocks_all` and `blocks_major`, so a
    major event inside it would earn an `unavailable_day` error AND a
    `major_in_blackout` error for the same date and the same reason. The
    blackout rule skips anything that blocks everything for exactly that
    reason: a review screen that shows one problem twice teaches whoever reads
    it to skim.
    """
    out = _check([_event("2028-12-27", "Q4 Board of Directors meeting")],
                 year_2028)
    assert len(out["findings"]) == 1
    assert out["findings"][0]["rule"] == "unavailable_day"


def test_two_majors_for_one_lead_is_not_also_reported_as_a_crowded_day(
        year_2028):
    """The error says it; the warning would say it again, less usefully."""
    out = _check([
        _event("2028-03-02", "Q1 Board of Directors meeting",
               lead="Managing Director", event_id="BSM28-0001"),
        _event("2028-03-02", "Annual General Meeting of shareholders",
               lead="Managing Director", event_id="BSM28-0002"),
    ], year_2028)
    assert {f["rule"] for f in out["findings"]} == {"two_majors_one_lead"}
    assert out["warnings"] == []


# ---------------------------------------------------------------------------
# The shapes the checker has to accept
# ---------------------------------------------------------------------------

def test_a_database_row_and_a_seed_row_are_checked_the_same(year_2028):
    """`on_date`/`lead_role` from the table, `date`/`lead` from the seed.

    The checker is run against both -- the seeded year to prove the rules are
    sane, a generated year before it is written, and a stored year when
    somebody moves an event -- so it takes either spelling rather than making
    three callers translate.
    """
    from_table = {"event_id": "BSM28-0001", "on_date": date(2028, 4, 17),
                  "title": "Management meeting", "category": "Governance",
                  "lead_role": "Managing Director"}
    from_seed = _event("2028-04-17", "Management meeting")
    a = _check([from_table], year_2028)
    b = _check([from_seed], year_2028)
    assert [f["rule"] for f in a["errors"]] == ["unavailable_day"]
    assert a["errors"][0]["detail"] == b["errors"][0]["detail"]


def test_an_empty_year_is_publishable_and_says_nothing(year_2028):
    out = _check([], year_2028)
    assert out == {**out, "events": 0, "majors": 0, "findings": [],
                   "publishable": True}


def test_is_major_is_not_recomputed_when_the_caller_states_it(year_2028):
    """A stored event carries `is_major`; a seed row does not.

    The column is the one that counts once a year is saved, because an admin
    can change it. Deriving it from the title again would quietly overrule
    them.
    """
    out = _check([_event("2028-04-13", "Stock spot count",
                         category="Inventory", is_major=True)], year_2028)
    assert [f["rule"] for f in out["errors"]] == ["major_in_blackout"]

    out = _check([_event("2028-04-13", "Q1 Board of Directors meeting",
                         is_major=False)], year_2028)
    assert out["findings"] == []


def test_findings_are_ordered_errors_first_then_by_date(year_2028):
    out = _check([
        _event("2028-06-12", "Q2 Board of Directors meeting",
               event_id="BSM28-0003"),              # Democracy Day: error
        _event("2028-03-02", "Q1 Board of Directors meeting",
               lead="Managing Director", event_id="BSM28-0001"),
        _event("2028-03-02", "Internal GMP audit: premises",
               lead="QC Officer", category="Quality", event_id="BSM28-0002"),
    ], year_2028)
    assert [(f["severity"], f["rule"]) for f in out["findings"]] == [
        ("error", "unavailable_day"), ("warning", "two_majors_one_day")]


def test_a_severity_that_is_not_a_severity_is_refused():
    with pytest.raises(ValueError):
        X._finding("made_up", "catastrophe")
