"""Stage 5c: generating a year, checked against the one we were given.

THE GATE
========
Generating 2027 from the templates must reproduce the seed's 565 events --
every date and every title. That is what says the three stages underneath this
one actually compose, rather than each passing its own test in isolation.

WHAT THE GATE CANNOT BE
=======================
The same event IDs. The seed numbers sequentially by date and start time, and
34 of its slots hold two events at the same moment; their order inside those
slots is the order the brief's author typed them in and follows nothing else.
So a generated 2027 agrees on every date and title and differs on 67 ids, and
`test_the_ids_cannot_match_the_seed_and_the_reason_is_recorded` pins that
number rather than leaving it as a surprise.

AND THEN 2028
=============
The year this was all built for generates, and the generator REFUSES to
publish it. One error: the year-end stock count would finish six days before
it started. That is the right outcome -- the fault is in a template rule a
person has to decide about, and the generator's job is to say so.
"""

from __future__ import annotations

import datetime as dt
from datetime import date, time

import pytest

from app.services import calendar as C
from app.services import calendar_generate as G
from app.services import calendar_holidays as H
from app.services import calendar_conflicts as X
from app.services import calendar_templates as T


@pytest.fixture(scope="module")
def seed():
    return T.load_seed()


@pytest.fixture(scope="module")
def templates(seed):
    built, report = T.derive(seed)
    assert report["mismatches"] == []
    return built


@pytest.fixture(scope="module")
def elections(seed):
    return [{"date": h["date"], "name": h["name"]}
            for h in seed["holidays"] if h["type"] == "election"]


@pytest.fixture(scope="module")
def gen_2027(templates, seed, elections):
    return G.generate(2027, templates=templates,
                      routines=seed["daily_routines"], elections=elections,
                      derived_from_year=2027)


@pytest.fixture(scope="module")
def gen_2028(templates, seed):
    return G.generate(2028, templates=templates,
                      routines=seed["daily_routines"], derived_from_year=2027)


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

def test_generating_2027_reproduces_every_seeded_event(gen_2027, seed):
    got = sorted((e["on_date"].isoformat(), e["title"])
                 for e in gen_2027["events"])
    want = sorted((e["date"], e["title"]) for e in seed["events"])
    assert len(want) == 565
    assert got == want


def test_the_generated_2027_is_publishable(gen_2027):
    verdict = gen_2027["conflicts"]
    assert verdict["errors"] == []
    assert gen_2027["publishable"] is True
    # The same single warning the approved calendar itself earns.
    assert [f["rule"] for f in verdict["warnings"]] == ["major_after_election"]


def test_the_times_and_leads_come_through(gen_2027, seed):
    """Not just the dates: the whole row has to be usable."""
    by_key = {(e["on_date"].isoformat(), e["title"]): e
              for e in gen_2027["events"]}
    for want in seed["events"]:
        got = by_key[(want["date"], want["title"])]
        assert got["start_time"] == T._as_time(want["start_time"]), want
        assert got["end_time"] == T._as_time(want["end_time"]), want
        assert got["lead_role"] == want["lead"], want
        assert got["category"] == want["category"], want


def test_no_generated_event_falls_outside_the_operating_year(gen_2027):
    opens, closes = H.operating_window(2027)
    for event in gen_2027["events"]:
        assert opens <= event["on_date"] <= closes, event["title"]


# ---------------------------------------------------------------------------
# The is_major bug, which no stage 5a test could see
# ---------------------------------------------------------------------------

def test_the_generated_majors_are_exactly_the_seeded_ones(gen_2027, seed):
    """One definition of "major", not two.

    Stage 5a derived this from the CADENCE and said in its docstring that the
    stage-1 import did too. It does not -- stage 1 reads the title. The two
    disagreed in both directions and both directions were harmful: cadence
    marked all thirteen board packs and planning meetings major, which stage 1
    deliberately excludes because circulating a document does not stop a
    company, and it missed all twelve monthly stock counts, which stage 1
    protects. A generated year would have shielded the paperwork from Holy
    Week and left the stock counts exposed.

    Nothing in stage 5a's own tests could notice, because 5a never places an
    event against a blackout.
    """
    generated = {(e["on_date"].isoformat(), e["title"])
                 for e in gen_2027["events"] if e["is_major"]}
    seeded = {(e["date"], e["title"]) for e in seed["events"]
              if C._is_major(e["title"], e["category"])}
    assert len(seeded) == 37
    assert generated == seeded


def test_a_board_pack_is_not_major_and_a_stock_count_is(gen_2027):
    by_title = {}
    for event in gen_2027["events"]:
        by_title.setdefault(event["title"], []).append(event)

    packs = [e for t, rows in by_title.items() if t.startswith("Board pack")
             for e in rows]
    assert len(packs) == 5
    assert not any(e["is_major"] for e in packs)

    counts = [e for t, rows in by_title.items()
              if t.startswith("Full physical stock count") for e in rows]
    assert len(counts) == 12
    assert all(e["is_major"] for e in counts)


def test_every_template_agrees_with_the_one_definition(templates):
    """The guard that stops the two drifting apart again."""
    for template in templates:
        titles = template.get("title_rotation") or [template["title"]]
        expected = any(C._is_major(t, template.get("category") or "")
                       for t in titles)
        assert bool(template["is_major"]) is expected, template["code"]


# ---------------------------------------------------------------------------
# Event ids
# ---------------------------------------------------------------------------

def test_the_ids_are_sequential_from_one(gen_2027):
    ids = [e["event_id"] for e in gen_2027["events"]]
    assert ids == [f"BSM27-{n:04d}" for n in range(1, len(ids) + 1)]


def test_generating_the_same_year_twice_gives_the_same_ids(
        templates, seed, elections):
    """Determinism to the last tie, or an id means nothing.

    Two events at the same time on the same day are ordered by the template's
    sort order and then by title, so there is no slot whose order depends on
    dictionary iteration or on the order the templates arrived in.
    """
    first = G.generate(2027, templates=templates,
                       routines=seed["daily_routines"], elections=elections,
                       derived_from_year=2027)
    second = G.generate(2027, templates=list(reversed(templates)),
                        routines=seed["daily_routines"], elections=elections,
                        derived_from_year=2027)
    assert [(e["event_id"], e["title"]) for e in first["events"]] == \
           [(e["event_id"], e["title"]) for e in second["events"]]


def test_the_ids_cannot_match_the_seed_and_the_reason_is_recorded(
        gen_2027, seed):
    """Stated as a number so it cannot drift unnoticed.

    34 of the seed's slots hold two events at the same time on the same day.
    Their order there is the brief author's own and follows neither the title,
    the cadence, the department nor the lead, so it is not recoverable. 67 of
    565 ids therefore differ while every date and title agrees.

    It matters exactly once: output records say "see BSM27-0123", so
    re-generating a year that has been published would point those references
    at a different event. That is why a published year is never regenerated.
    """
    generated = {(e["on_date"].isoformat(), e["title"]): e["event_id"]
                 for e in gen_2027["events"]}
    seeded = {(e["date"], e["title"]): e["event_id"] for e in seed["events"]}
    assert set(generated) == set(seeded)
    differ = [k for k in seeded if generated[k] != seeded[k]]
    assert len(differ) == 67

    ties = {}
    for event in seed["events"]:
        ties.setdefault((event["date"], event["start_time"]), []).append(event)
    assert len([v for v in ties.values() if len(v) > 1]) == 34


def test_a_daily_routine_is_numbered_in_its_own_scheme(gen_2028):
    routines = gen_2028["routines"]
    assert len(routines) == 9
    assert [r["event_id"] for r in routines] == [
        f"BSM28-DAILY-{n:02d}" for n in range(1, 10)]
    # Ordered by the time of day they happen, which is how anybody reads them.
    times = [r["start_time"] for r in routines]
    assert times == sorted(times)
    assert times[0] == time(7, 45)


# ---------------------------------------------------------------------------
# Titles: what moves, what cannot
# ---------------------------------------------------------------------------

def test_generating_the_source_year_rewrites_no_titles(gen_2027):
    assert gen_2027["report"]["years_rewritten"] == []


def test_a_year_in_a_title_moves_with_the_calendar(gen_2028):
    rewritten = {w["was"]: w["now"]
                 for w in gen_2028["report"]["years_rewritten"]}
    assert len(rewritten) == 6
    assert rewritten[
        "New year resumption and launch of FY2027 plan: targets cascaded "
        "to every department"
    ] == ("New year resumption and launch of FY2028 plan: targets cascaded "
          "to every department")
    assert rewritten["FY2028 begins"] == "FY2029 begins"
    # The year-end board meeting approves NEXT year's plan, so in the 2028
    # calendar it approves FY2029. Getting this wrong by one is exactly the
    # kind of thing nobody notices until the meeting.
    assert rewritten[
        "Year-end Board meeting: approve FY2028 plan, budget and calendar; "
        "board evaluation"
    ].startswith("Year-end Board meeting: approve FY2029 plan")

    # A year inside a DATE shifts too, and has to: the retreat's own wording
    # names the day FY2029 begins, which is 21 December 2028.
    assert rewritten["Strategy and budget retreat for FY2028 "
                     "(starts 21 Dec 2027)"] == (
        "Strategy and budget retreat for FY2029 (starts 21 Dec 2028)")
    assert gen_2028["plan"]["financial_year"]["FY2029_start"] == "2028-12-21"

    # 2027 still appears in one title, and correctly: the 2028 AGM signs off
    # the FY2027 accounts, where the 2027 AGM signed off FY2026's. A blanket
    # "no title mentions the old year" check would call that a bug.
    assert rewritten["Annual General Meeting of shareholders "
                     "(audited FY2026 accounts)"] == (
        "Annual General Meeting of shareholders (audited FY2027 accounts)")


def test_a_date_in_a_title_is_left_alone_and_reported(gen_2028):
    """Thirteen rows a person has to reword; none of them silently wrong.

    "Q1 performance check-ins (22-24 Mar)" describes three working days in
    late March, and which three depends on the year in a way the title does
    not say. Shifting the number would be a guess, so the generator reports
    the event id and leaves the words alone.
    """
    reported = gen_2028["report"]["dates_in_titles"]
    assert len(reported) == 13
    titles = {r["title"] for r in reported}
    assert "Q1 performance check-ins (22-24 Mar)" in titles
    assert any(t.startswith("Customer satisfaction survey opens (closes")
               for t in titles)
    # Reported against a date and a template, so they can be found.
    for row in reported:
        assert row["on_date"].startswith("2028-")
        assert row["code"]
    assert any("reworded" in w for w in gen_2028["report"]["warnings"])


def test_a_title_rotation_is_walked_in_order(gen_2028):
    """Twelve training subjects, not January's twelve times."""
    training = sorted((e["on_date"], e["title"]) for e in gen_2028["events"]
                      if e["title"].startswith("Monthly training:"))
    assert len(training) == 12
    assert len({t for _, t in training}) == 12
    assert training[0][1].endswith("GMP and NAFDAC regulatory update")
    assert training[-1][1].endswith(
        "Year review: lessons from audits, complaints and recalls")


def test_a_rotation_shorter_than_the_year_is_reported(templates, seed):
    """Not a thing that happens in 2028, so it is driven directly.

    A twelve-subject training course placed in a year that somehow produced
    thirteen occurrences would quietly repeat January's subject. The generator
    cycles the rotation rather than crashing, and says it did.
    """
    one = next(t for t in templates
               if t["title"].startswith("Monthly training"))
    short = {**one, "title_rotation": one["title_rotation"][:3]}
    out = G.generate(2028, templates=[short], derived_from_year=2027)
    assert out["report"]["rotation_cycled"] == [
        {"code": short["code"], "title": short["title"],
         "rotation": 3, "occurrences": 12}]
    titles = [e["title"] for e in out["events"]]
    assert titles[0] == titles[3] == short["title_rotation"][0]


# ---------------------------------------------------------------------------
# FY2028, which is what this is for
# ---------------------------------------------------------------------------

def test_fy2028_generates_a_full_year(gen_2028):
    assert gen_2028["report"]["events"] == 567
    assert gen_2028["report"]["routines"] == 9
    assert gen_2028["conflicts"]["majors"] == 37
    assert gen_2028["report"]["produced_nothing"] == []
    assert gen_2028["events"][0]["on_date"] == date(2028, 1, 4)
    assert gen_2028["plan"]["financial_year"]["FY2028"] == [
        "2027-12-21", "2028-12-20"]


def test_fy2028_is_refused_for_the_stock_count_that_finishes_first(gen_2028):
    """The generator will not publish it, and says exactly why.

    Both stock-count templates reproduce 2027 perfectly, which is all stage 5a
    asked of them. In 2028 the year-end count's day one lands on Thursday the
    21st and the count that finishes it on Friday the 15th. Nothing except a
    conflict rule could have caught that, and nobody reading 567 rows would
    have.
    """
    assert gen_2028["publishable"] is False
    errors = gen_2028["conflicts"]["errors"]
    assert len(errors) == 1
    assert errors[0]["rule"] == "out_of_order"
    assert errors[0]["on_date"] == date(2028, 12, 21)
    assert "6 days BEFORE it" in errors[0]["detail"]


def test_fy2028_says_what_a_person_has_to_settle(gen_2028):
    report = gen_2028["report"]
    warnings = " ".join(report["warnings"])
    # No elections were given, and 2028 may or may not have one.
    assert "election" in warnings
    # Nine Islamic dates and substitutes await the Government's declaration.
    assert len(report["unconfirmed"]) == 9
    assert "estimates" in warnings
    assert "13 titles" in warnings

    summary = G.summary(gen_2028)
    assert summary == {
        "year": 2028, "events": 567, "routines": 9, "majors": 37,
        "errors": 1, "warnings": 1, "publishable": False,
        "titles_to_reword": 13, "titles_rewritten": 6,
        "dates_awaiting_declaration": 9,
        "first_event": "2028-01-04", "last_event": "2028-12-22"}


def test_an_election_entered_by_hand_reaches_the_generated_year(templates,
                                                                seed):
    polls = [{"date": "2028-03-14", "name": "Governorship election (Enugu)"}]
    out = G.generate(2028, templates=templates,
                     routines=seed["daily_routines"], elections=polls,
                     derived_from_year=2027)
    assert not [e for e in out["events"]
                if e["on_date"] == date(2028, 3, 14)]
    assert any(h["kind"] == "election" for h in out["plan"]["holidays"])
    # And the warning about missing elections is gone.
    assert not [w for w in out["report"]["warnings"] if "election" in w]


def test_no_generated_event_lands_on_an_unavailable_day(gen_2028):
    """Belt and braces: the conflict checker says so, and so does this.

    The checker could in principle be handed the wrong holiday list, in which
    case it would agree with itself and be wrong. This asks the holiday engine
    directly.
    """
    blocked = H.blocked_factory(gen_2028["plan"]["holidays"],
                                gen_2028["plan"]["closures"])
    weekday_only, weekend_ok = blocked(False), blocked(True)
    for event in gen_2028["events"]:
        reason = (weekend_ok if event["allow_weekend"]
                  else weekday_only)(event["on_date"])
        assert reason is None, (event["on_date"], event["title"], reason)


def test_the_only_weekend_events_are_the_outreaches(gen_2028):
    weekend = [e for e in gen_2028["events"]
               if e["on_date"].isoweekday() > 5]
    assert len(weekend) == 4
    assert all("outreach" in e["title"].lower() for e in weekend)
    assert all(e["on_date"].isoweekday() == 6 for e in weekend)


# ---------------------------------------------------------------------------
# Branches the real template set never reaches
#
# Mutation testing found six decisions in this module that no amount of
# generating real years could exercise, because the 48 derived templates
# happen not to contain the cases. Each is driven here with a synthetic
# template instead -- the same blind spot 2027 produced in stage 5b, where
# every election day and the only observance fell on a weekend.
# ---------------------------------------------------------------------------

def test_majorness_is_decided_per_event_not_per_template(templates):
    """No real template has a rotation that mixes the two, but one could.

    Majorness is read from the event's own title, so a rotation whose entries
    differ gives different answers per occurrence. Taking it from the template
    would mark the whole series by whichever entry happened to decide it.
    """
    base = next(t for t in templates
                if t["title"].startswith("Health and safety drill"))
    mixed = {**base, "code": "TPL-TEST-MIXED",
             "title_rotation": ["Health and safety drill",
                                "Mock recall of one batch",
                                "Health and safety drill",
                                "Mock recall of one batch"]}
    out = G.generate(2028, templates=[mixed], derived_from_year=2027)
    flags = [(e["title"], e["is_major"]) for e in out["events"]]
    assert len(flags) == 4
    assert [major for _, major in flags] == [False, True, False, True]


def test_a_daily_template_produces_no_dated_events(templates):
    """Templates read from the database include the nine daily routines.

    `derive()` never makes one, so generating a real year cannot test this --
    but the loader writes nine templates with cadence `daily`, and once the
    generator reads templates from the table rather than from the derivation
    they arrive mixed in with the rest. Expanding one would put a routine on
    the calendar 250 times.
    """
    one = dict(templates[0])
    one.update(code="TPL-TEST-DAILY", cadence="daily",
               recurrence_rule="weekly:MON")
    out = G.generate(2028, templates=[one], derived_from_year=2027)
    assert out["events"] == []
    assert out["report"]["events"] == 0
    assert out["report"]["produced_nothing"] == []


def test_a_template_that_places_nothing_is_reported(templates):
    """Silence here would be the worst outcome.

    A rule that cannot be placed in a year is far more likely to be a broken
    rule than an event that genuinely does not happen, and 48 templates
    producing 47 series is not something anybody counts.
    """
    one = dict(templates[0])
    one.update(code="TPL-TEST-EMPTY", recurrence_rule="annual:fixed:12-26",
               move_policy="none", title_rotation=[], months=[],
               placements=[])
    out = G.generate(2028, templates=[one], derived_from_year=2027)
    assert out["events"] == []
    assert out["report"]["produced_nothing"] == [
        {"code": "TPL-TEST-EMPTY", "title": one["title"],
         "rule": "annual:fixed:12-26"}]
    assert any("produced no dates" in w for w in out["report"]["warnings"])


def test_the_routines_are_ordered_by_time_whatever_order_they_arrive_in(seed):
    shuffled = list(reversed(seed["daily_routines"]))
    out = G.generate(2028, templates=[], routines=shuffled,
                     derived_from_year=2027)
    times = [r["start_time"] for r in out["routines"]]
    assert times == sorted(times)
    assert out["routines"][0]["event_id"] == "BSM28-DAILY-01"
    assert out["routines"][0]["title"] == "Arrival, gowning and hygiene check"


def test_no_event_is_ever_pushed_into_the_next_year(templates, seed):
    """What the operating window is actually for.

    Inside a year the window is the complement of the two closures, so the
    blocked days already refuse everything it refuses -- for 2027 the two give
    identical output. Its real job is the boundary: an event sitting on the
    last working day before Christmas and moved forward would otherwise land
    in January of the FOLLOWING year, and 2027's calendar would carry an event
    dated 2028-01-04. Checked over a decade because which years can do it
    depends on where Christmas falls.
    """
    for year in range(2028, 2039):
        out = G.generate(year, templates=templates,
                         routines=seed["daily_routines"],
                         derived_from_year=2027)
        for event in out["events"]:
            assert event["on_date"].year == year, (year, event["title"])
        closure = next(c for c in out["plan"]["closures"]
                       if c["start"].month == 12)
        assert max(e["on_date"] for e in out["events"]) < closure["start"]


def test_the_observances_reach_the_conflict_checker(templates):
    """Otherwise the Holy Week rule is wired to nothing.

    The checker is given the closures and the observances together; dropping
    the observances would leave `major_in_blackout` unable to fire at all, and
    no real year would notice because no real year puts a major event there.
    """
    base = next(t for t in templates
                if t["title"].startswith("Mock recall"))
    holy = {**base, "code": "TPL-TEST-HOLY", "cadence": "annual",
            "recurrence_rule": "annual:fixed:04-13", "months": [],
            "placements": [], "title_rotation": [],
            "title": "Mock recall of one batch", "move_policy": "none"}
    # 13 April 2028 is Maundy Thursday: inside Holy Week, and a working day.
    assert H.easter(2028) == date(2028, 4, 16)
    out = G.generate(2028, templates=[holy], derived_from_year=2027)
    assert [e["on_date"] for e in out["events"]] == [date(2028, 4, 13)]
    assert out["publishable"] is False
    assert [f["rule"] for f in out["conflicts"]["errors"]] == [
        "major_in_blackout"]
    assert "Holy Week" in out["conflicts"]["errors"][0]["detail"]


# ---------------------------------------------------------------------------
# Board packs: placed relative to the meeting, not alongside it
# ---------------------------------------------------------------------------

def test_the_2027_packs_need_no_reseating(gen_2027):
    """The gate again: the pass must change nothing about the approved year."""
    assert gen_2027["report"]["packs_reseated"] == []
    assert gen_2027["report"]["packs_unseated"] == []


def test_a_pack_follows_its_meeting_when_the_meeting_moves(templates, seed):
    """2039's Q4 pack was nine days early before this pass existed.

    Stage 5a proved the NOMINAL dates are always seven days apart. What it
    could not prove is what survives `place()`: each end is moved off any
    unavailable day independently, so one can shift and the other not. A pack
    that goes out nine days early goes out before the figures in it are
    closed.
    """
    out = G.generate(2039, templates=templates,
                     routines=seed["daily_routines"], derived_from_year=2027)
    reseated = out["report"]["packs_reseated"]
    assert len(reseated) == 1
    assert reseated[0]["title"] == "Board pack circulated (Q4 Board meeting)"
    assert reseated[0]["was"] == "2039-10-13"
    assert reseated[0]["now"] == "2039-10-14"
    assert reseated[0]["meeting"] == "2039-10-21"
    assert out["conflicts"]["errors"] == []


def test_every_pack_is_exactly_a_week_ahead_or_is_reported(templates, seed):
    for year in range(2028, 2041):
        out = G.generate(year, templates=templates,
                         routines=seed["daily_routines"],
                         derived_from_year=2027)
        rows = X._normalise(out["events"])
        unseated = {u["title"] for u in out["report"]["packs_unseated"]}
        for pack in rows:
            if not pack["title"].startswith("Board pack circulated"):
                continue
            parent = X._parent_of(pack, rows)
            assert parent is not None, (year, pack["title"])
            gap = (parent["on_date"] - pack["on_date"]).days
            if gap != 7:
                # The only way this is allowed is that the day a week before
                # the meeting could not be used, and the year says so.
                assert pack["title"] in unseated, (year, pack["title"], gap)


def test_a_pack_that_cannot_keep_its_distance_is_reported_not_moved(
        templates, seed):
    """2032 is the case: 14 and 15 January are the two Eid days.

    The pack's meeting is on the 22nd, so a week before is the 15th, which is
    unavailable -- and so is the 14th. There is no date that is both free and
    exactly a week ahead, so the pass leaves it where the rule put it and
    records why. Moving it anyway and calling it reseated would read as a fix.
    """
    out = G.generate(2032, templates=templates,
                     routines=seed["daily_routines"], derived_from_year=2027)
    unseated = out["report"]["packs_unseated"]
    assert len(unseated) == 1
    assert unseated[0]["title"] == "Board pack circulated (Q1 Board meeting)"
    assert unseated[0]["wanted"] == "2032-01-15"
    assert unseated[0]["meeting"] == "2032-01-22"
    assert "not available" in unseated[0]["reason"]
    # And the conflict rules still call it a problem, because it is one.
    assert any(f["rule"] == "prep_gap" and "board pack" in f["detail"]
               for f in out["conflicts"]["errors"])


# ---------------------------------------------------------------------------
# The three downloads
# ---------------------------------------------------------------------------

STAMP = dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)


def test_the_ics_is_a_well_formed_calendar(gen_2028):
    body = G.events_ics(gen_2028["events"], year=2028,
                        holiday_rows=gen_2028["plan"]["holidays"],
                        stamp=STAMP)
    assert body.startswith("BEGIN:VCALENDAR\r\n")
    assert body.endswith("END:VCALENDAR\r\n")
    # One VEVENT per dated event, plus one per holiday.
    assert body.count("BEGIN:VEVENT") == (
        len(gen_2028["events"]) + len(gen_2028["plan"]["holidays"]))
    assert body.count("BEGIN:VEVENT") == body.count("END:VEVENT")
    # CRLF throughout, which RFC 5545 requires and some clients enforce.
    assert body.count("\n") == body.count("\r")
    # And no line longer than 75 octets, counted as octets.
    for line in body.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75, line


def test_the_ics_puts_a_timed_event_in_lagos_and_a_holiday_on_a_whole_day(
        gen_2028):
    body = G.events_ics(gen_2028["events"], year=2028,
                        holiday_rows=gen_2028["plan"]["holidays"],
                        stamp=STAMP)
    assert "DTSTART;TZID=Africa/Lagos:20280104T081500" in body
    assert "TZID:Africa/Lagos" in body
    # An all-day DTEND is EXCLUSIVE: a one-day holiday ends the NEXT day.
    # Getting this wrong shows the holiday as zero-length in some clients
    # and as two days in others.
    assert "DTSTART;VALUE=DATE:20280101" in body
    assert "DTEND;VALUE=DATE:20280102" in body
    # An estimated holiday says so in the calendar somebody subscribes to.
    assert "NOT YET DECLARED" in body
    # Holidays are free time, not busy.
    assert body.count("TRANSP:TRANSPARENT") == len(
        gen_2028["plan"]["holidays"])


def test_the_ics_escapes_the_characters_that_would_corrupt_it():
    """A comma in a title is not a field separator and must not become one."""
    assert G._ics_text("a,b") == "a\\,b"
    assert G._ics_text("a;b") == "a\\;b"
    assert G._ics_text("a\\b") == "a\\\\b"
    assert G._ics_text("a\nb") == "a\\nb"
    # The backslash is escaped FIRST, or the escapes introduced by the others
    # get escaped again and the file is corrupt.
    assert G._ics_text("a\\,b") == "a\\\\\\,b"


def test_a_long_line_folds_without_splitting_a_character():
    """Folded at 75 octets, and never mid-character.

    A title with a non-ASCII character in it could otherwise be cut between
    the bytes of one letter, which makes the file invalid UTF-8.
    """
    long_title = "Na\u00efve r\u00e9sum\u00e9 review " * 8
    folded = G._ics_fold("SUMMARY:" + long_title)
    assert len(folded) > 1
    for line in folded:
        assert len(line.encode("utf-8")) <= 75
    for line in folded[1:]:
        assert line.startswith(" ")
    rebuilt = folded[0] + "".join(line[1:] for line in folded[1:])
    assert rebuilt == "SUMMARY:" + long_title


def test_the_json_export_is_shaped_like_the_seed(gen_2028, seed):
    """So it can be read back by `import_seed` after a person corrects it.

    A shape of its own would mean a generated year could be downloaded and
    not re-imported, which is exactly the workflow somebody will want when
    they have thirteen titles to reword in a spreadsheet.
    """
    out = G.year_json(gen_2028)
    assert sorted(out) == sorted(list(seed) + ["review"])
    assert out["calendar_year"] == 2028
    assert len(out["events"]) == len(gen_2028["events"])
    assert len(out["daily_routines"]) == 9

    first = out["events"][0]
    assert sorted(first) == sorted(seed["events"][0])
    assert first["date"] == "2028-01-04"
    assert first["event_id"] == "BSM28-0001"
    assert first["weekday"] == "Tue"

    # The review block is the extra: what a person still has to settle.
    assert out["review"]["publishable"] is False
    assert len(out["review"]["errors"]) == 1
    assert len(out["review"]["titles_to_reword"]) == 13
    assert len(out["review"]["titles_rewritten"]) == 6


def test_the_json_export_serialises_without_a_date_encoder(gen_2028):
    """It is handed straight to `json.dumps`, so nothing may be a date."""
    import json
    body = json.dumps(G.year_json(gen_2028))
    assert len(body) > 100000
    assert json.loads(body)["calendar_year"] == 2028


def test_the_csv_export_uses_the_seeds_own_columns(gen_2028):
    from app.services import calendar as svc
    body = svc.events_csv(gen_2028["events"])
    header = body.splitlines()[0].split(",")
    assert header[:4] == ["event_id", "date", "weekday", "start_time"]
    assert len(body.splitlines()) == len(gen_2028["events"]) + 1


# ---------------------------------------------------------------------------
# Years further out, because FY2028 is not the last one
# ---------------------------------------------------------------------------

def test_the_generator_keeps_working_for_a_decade(templates, seed):
    """Not an assertion about any date -- a check that nothing collapses.

    A year that produced no events, or whose titles stopped shifting, or whose
    ids stopped being sequential, would be a broken generator and not a quiet
    one.
    """
    for year in range(2028, 2039):
        out = G.generate(year, templates=templates,
                         routines=seed["daily_routines"],
                         derived_from_year=2027)
        count = out["report"]["events"]
        assert 540 <= count <= 590, (year, count)
        assert out["report"]["produced_nothing"] == [], year
        assert out["conflicts"]["majors"] == 37, year
        ids = [e["event_id"] for e in out["events"]]
        assert ids == [f"BSM{year % 100:02d}-{n:04d}"
                       for n in range(1, count + 1)], year
        assert len(out["report"]["years_rewritten"]) == 6, year
        # Every year named in a title has moved by the full gap, so no title
        # is left describing 2027's financial year in a later calendar. The
        # AGM's "audited FY{n-1} accounts" is the one that proves the shift
        # tracks the calendar rather than being blanked out.
        agm = next(e["title"] for e in out["events"]
                   if e["title"].startswith("Annual General Meeting"))
        assert agm == (f"Annual General Meeting of shareholders "
                       f"(audited FY{year - 1} accounts)"), year
