"""Deriving next year's rules from the year we already have.

THE TEST THAT MATTERS
=====================
`test_every_template_reproduces_its_group_exactly` replays all 48 derived
templates over 2027 and demands the 565 dates the seed actually holds, to the
day. Everything else here guards a way that could stop being true quietly:

  * a group the rules do not cover (an event type silently dropped from next
    year, which looks like a thinner calendar and nothing else),
  * a rule in `RULES` the seed has no group for (a mistyped stem, which hides
    the real group in `not_covered` while looking busy),
  * a rule needing more than one override (a bad guess wearing a list of
    dates),
  * a template code carrying a year (which would make a 2028 run produce a
    second copy of every rule rather than reusing it).
"""
from __future__ import annotations

import datetime as dt
import os
from collections import defaultdict

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                        # noqa: E402
from app.services import calendar as cal                       # noqa: E402
from app.services import calendar_rules as R                   # noqa: E402
from app.services import calendar_templates as T               # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")

# Only the skip is global. This module mixes pure derivation tests, which need
# no database and no event loop, with tests that read one -- so the asyncio
# mark goes on the async tests individually rather than on everything.
pytestmark = pytest.mark.skipif(not TEST_DB,
                                reason="TEST_DATABASE_URL not set")

asyncio_module = pytest.mark.asyncio(loop_scope="module")

MIGRATIONS = ("c1023456789b_company_calendar.py",
              "c2023456789c_calendar_logging.py",
              "c3023456789d_calendar_template_rules.py")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64),
    is_active BOOLEAN DEFAULT TRUE
);
"""

TABLES = (
    "calendar_template_placements", "calendar_action_items",
    "calendar_events_audit", "calendar_event_logs",
    "calendar_event_log_drafts", "calendar_events",
    "calendar_event_templates", "calendar_role_members", "calendar_roles",
    "calendar_blackouts", "calendar_holidays", "calendar_years",
)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        for name in MIGRATIONS:
            # Twice each: a migration that is not safe to re-run is a
            # migration that fails the next time somebody deploys.
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await session.execute(text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
        yield session
        await session.execute(text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
    await eng.dispose()


# ---------------------------------------------------------------------------
# The derivation, which needs no database
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def seed():
    return T.load_seed()


@pytest.fixture(scope="module")
def derived(seed):
    return T.derive(seed)


@pytest.fixture(scope="module")
def groups(seed):
    out = defaultdict(list)
    for event in seed["events"]:
        out[(T._stem(event["title"]), event["cadence"])].append(
            dt.date.fromisoformat(event["date"]))
    for dates in out.values():
        dates.sort()
    return out


def test_every_group_in_the_seed_has_a_rule(derived):
    """Nothing is dropped from next year without somebody saying so.

    An uncovered group would simply not appear in a generated calendar, and a
    missing event type looks exactly like a quieter year.
    """
    templates, report = derived
    assert report["not_covered"] == [], (
        f"{len(report['not_covered'])} groups have no rule: "
        f"{[g['stem'] for g in report['not_covered']]}")
    assert report["groups"] == len(templates) == 48
    assert report["events_covered"] == report["events_total"] == 565


def test_no_rule_is_written_for_a_group_that_does_not_exist(derived):
    """A mistyped stem is invisible otherwise.

    The group it was meant to match falls into `not_covered`, and this entry
    sits in RULES looking as though it is doing its job.
    """
    _, report = derived
    assert report["unused_rules"] == []


def test_every_template_reproduces_its_group_exactly(seed, derived, groups):
    """48 templates, 565 dates, to the day.

    The whole justification for generating a calendar from rules: if these
    rules cannot reproduce the year a person already signed off, they have no
    business producing the one nobody has checked yet.
    """
    templates, _ = derived
    blocked = T._blocked_from_seed(seed)
    window = T._operating_window(seed)
    opens = min(dt.date.fromisoformat(e["date"]) for e in seed["events"])

    accounted = 0
    for template in templates:
        key = next(k for k in groups if T._code(*k) == template["code"])
        actual = groups[key]
        produced = T.expand(template, year=2027, blocked_factory=blocked,
                            window=window, year_opens=opens)
        assert produced == actual, (
            f"{template['code']}: missing "
            f"{[str(d) for d in actual if d not in produced][:5]}, extra "
            f"{[str(d) for d in produced if d not in actual][:5]}")
        accounted += len(actual)
    assert accounted == 565


def test_no_rule_needs_more_than_one_override(derived):
    """One exception is a rule with an exception. Several is a bad guess.

    An override makes the replay pass whatever the rule says, so the replay
    test alone cannot tell a good rule from a list of dates in disguise. This
    is what stops that.
    """
    _, report = derived
    assert report["poor_fit"] == [], (
        "these rules are reproducing dates rather than describing them: "
        f"{report['poor_fit']}")
    for stem, overrides in report["overrides"].items():
        assert len(overrides) == 1, f"{stem} has {len(overrides)} overrides"


def test_the_overrides_are_the_four_known_ones(derived):
    """Three in January and one in December, and nothing else.

    The January three are the monthly reviews that sit a week later in the
    month the company comes back from the closure. December's is the year-end
    stock count. Pinned so that a change to a rule cannot quietly add a
    fourth January exception nobody looked at.
    """
    _, report = derived
    months = sorted(o["month"] for rows in report["overrides"].values()
                    for o in rows)
    assert months == [1, 1, 1, 12]
    assert sorted(report["overrides"]) == [
        "Complaints, returns and adverse-event review",
        "Financial and sales report",
        "Full physical stock count and reconciliation against inventory "
        "software",
        "Monthly quality review",
    ]


def test_the_derivation_checks_its_own_work(derived):
    """`derive` re-expands every template and compares. Nothing may differ.

    The overrides are built from a diff against these same dates, so agreement
    is expected -- which is the reason it is asserted in the code and not only
    here. An override can describe a month holding ONE occurrence; a weekly
    rule that went wrong cannot be patched by one, and without this check the
    loader would happily store a template that does not reproduce the year it
    was derived from.
    """
    _, report = derived
    assert report["mismatches"] == [], report["mismatches"]


def test_a_weekly_rule_that_is_wrong_is_reported_and_not_papered_over(
        seed, monkeypatch):
    """A month with several occurrences must not be collapsed to one.

    Given the wrong weekday, the management meeting produces Thursdays where
    the seed has Mondays. Every month then disagrees -- but each holds four or
    five occurrences, and an override can only name one date for a month. The
    right behaviour is to emit NO override and report the mismatch; inventing
    one would turn 51 weekly meetings into 12 and make the replay 'pass'.
    """
    broken = dict(T.RULES)
    broken[("Management meeting", "weekly")] = {
        "rule": "weekly:THU", "policy": "next_working_day"}
    monkeypatch.setattr(T, "RULES", broken)

    _, report = T.derive(seed)

    assert any(m["stem"] == "Management meeting"
               for m in report["mismatches"]), report["mismatches"]
    assert "Management meeting" not in report["overrides"], (
        "an override was invented for a month holding five occurrences, which "
        "would silently reduce a weekly event to a monthly one")


def test_a_monthly_rule_that_is_wrong_is_called_a_poor_fit(seed, monkeypatch):
    """Twelve overrides is not a rule with an exception. It is a date list.

    One override is a known exception worth keeping. A rule that needs one
    every month has been guessed wrong, and the report has to say so -- the
    replay would otherwise pass, because the overrides are what it replays.
    """
    broken = dict(T.RULES)
    broken[("Monthly training", "monthly")] = {
        "rule": "monthly:nth:1:WED", "policy": "next_working_day"}
    monkeypatch.setattr(T, "RULES", broken)

    _, report = T.derive(seed)

    poor = [p for p in report["poor_fit"] if p["stem"] == "Monthly training"]
    assert poor, report["poor_fit"]
    assert poor[0]["overrides"] == 12
    assert poor[0]["rule"] == "monthly:nth:1:WED"
    # And having been patched month by month, it does reproduce the year --
    # which is exactly why `poor_fit` has to exist alongside the replay check.
    assert not any(m["stem"] == "Monthly training"
                   for m in report["mismatches"])


def test_every_rule_parses(derived):
    templates, _ = derived
    for template in templates:
        rule = template["recurrence_rule"]
        if rule == "annual:year_opens":
            continue
        assert R.parse_rule(rule)["kind"]


def test_a_template_code_carries_no_year(derived):
    """Year-free, unlike the daily routines' BSM27-DAILY-01.

    A rule generates any year, so a code with a year in it would make a 2028
    run insert a second copy of all 48 rather than reuse them -- and the
    duplicate set would be the one nobody edits.
    """
    templates, _ = derived
    for template in templates:
        assert "2027" not in template["code"]
        assert "BSM27" not in template["code"]
        assert template["code"].startswith("TPL-")
    assert len({t["code"] for t in templates}) == len(templates)


def test_a_pack_placement_is_always_exactly_a_week_earlier():
    """Why a board pack is stored as a placement and not as 'minus 7 days'.

    Consecutive occurrences of the same weekday in a month are seven days
    apart, always. So the (n-1)th Thursday is exactly a week before the nth,
    in every year -- which makes the placement and the offset the same thing
    rather than an approximation of it.
    """
    for year in (2027, 2028, 2029, 2030):
        for month in range(1, 13):
            for nth in (2, 3, 4):
                later = R.nth_weekday(year, month, 4, nth)
                earlier = R.nth_weekday(year, month, 4, nth - 1)
                assert later is not None and earlier is not None
                assert (later - earlier).days == 7


def test_the_titles_carrying_a_date_are_reported(derived):
    """The generator cannot rewrite prose, so it must say which titles lie.

    "Q1 performance check-ins (22-24 Mar)" in a 2028 calendar would sit in a
    different week than the one its own title names. Thirteen titles are like
    this and all of them need a person.
    """
    _, report = derived
    found = set(report["dates_in_titles"])
    assert len(found) == 13, sorted(found)
    assert "Q1 performance check-ins (22-24 Mar)" in found
    assert "Full GMP self-inspection of the facility (15-17 Jun)" in found
    # And nothing without a date in it has been swept up.
    assert not any("SOP refresher (15 min)" == t for t in found)


def test_the_titles_carrying_a_year_are_reported(derived):
    """A year in a title is worse than a date in one.

    "New year resumption and launch of FY2027 plan" in a 2028 calendar is
    plainly wrong to anybody reading it, and "approve FY2028 plan" in the 2028
    year-end board meeting should say FY2029. The generator will not rewrite
    somebody's words, so it has to hand the list to a person.
    """
    _, report = derived
    found = set(report["years_in_titles"])
    assert len(found) == 6, sorted(found)
    assert any("launch of FY2027 plan" in t for t in found)
    assert any(t.startswith("FY2028 begins") for t in found)
    assert any("approve FY2028 plan" in t for t in found)
    # A title with a duration and no year is not swept up.
    assert not any("SOP refresher" in t for t in found)


def test_a_template_code_survives_the_year_in_its_own_title(derived):
    """The code drops the year the title keeps.

    Three titles carry one. If the code kept it, a 2028 run would insert a
    second template beside the first rather than reusing it -- and the
    duplicate would be the copy nobody edits.
    """
    templates, _ = derived
    assert T._code("New year resumption and launch of FY2027 plan",
                   "annual") == T._code(
        "New year resumption and launch of FY2028 plan", "annual")
    assert T._code("FY2028 begins", "annual") == "TPL-ANNU-fy-begins"
    for template in templates:
        assert not any(y in template["code"]
                       for y in ("2026", "2027", "2028", "2029"))


def test_the_q4_board_meeting_is_stored_verbatim_with_its_reason(derived):
    """The one date in the set that is known to contradict the written rules.

    It must not arrive in a generated year looking as settled as the others.
    """
    templates, _ = derived
    q4 = next(t for t in templates
              if t["code"] == T._code("Q4 Board of Directors meeting",
                                      "quarterly"))
    assert q4["confidence"] == "verbatim"
    assert "THIRD" in (q4["notes"] or "")
    assert q4["placements"][0]["nth"] == 3


def test_a_date_that_is_the_last_of_its_month_is_stored_as_last(derived):
    """`last`, not `5`.

    The last Friday is the last Friday in every year. A fifth Friday exists in
    only some months, so a placement that said 5 would vanish in the months
    that have four.
    """
    assert T._placement_of(dt.date(2027, 3, 31)) == (3, None, "WED")
    assert T._placement_of(dt.date(2027, 3, 24)) == (3, 4, "WED")

    templates, _ = derived
    drill = next(t for t in templates
                 if t["code"] == T._code("Health and safety drill",
                                         "quarterly"))
    march = next(p for p in drill["placements"] if p["month"] == 3)
    assert march["nth"] is None


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

@asyncio_module
async def test_loading_writes_every_template_and_is_idempotent(db, derived):
    """Twice, with the same result. The seed import works the same way.

    A loader that is not safe to re-run is a loader nobody dares run after
    editing a rule.
    """
    templates, _ = derived

    first = await T.load(db, templates=templates)
    await db.commit()
    assert first["created"] == 48
    assert first["updated"] == 0
    assert first["placements"] > 0

    second = await T.load(db, templates=templates)
    await db.commit()
    assert second["created"] == 0
    assert second["updated"] == 48
    assert second["placements"] == first["placements"]

    count = (await db.execute(text(
        "SELECT count(*) FROM calendar_event_templates"
        " WHERE cadence <> 'daily'"))).scalar()
    assert count == 48

    placements = (await db.execute(text(
        "SELECT count(*) FROM calendar_template_placements"))).scalar()
    assert placements == first["placements"], (
        "a reload duplicated placements instead of replacing them")


@asyncio_module
async def test_a_placement_removed_from_a_rule_is_removed_from_the_table(
        db, derived):
    """Placements are replaced, not merged.

    Merged, a placement could never be deleted: the rows carry no identity a
    caller could address, so there would be no way to say which one to drop.
    """
    templates, _ = derived
    drill = next(t for t in templates
                 if t["code"] == T._code("Health and safety drill",
                                         "quarterly"))
    trimmed = dict(drill, placements=drill["placements"][:2])

    await T.load(db, templates=[trimmed])
    await db.commit()
    rows = (await db.execute(text("""
        SELECT count(*) FROM calendar_template_placements p
        JOIN calendar_event_templates t ON t.id = p.template_id
        WHERE t.code = :c
    """), {"c": drill["code"]})).scalar()
    assert rows == 2

    # Put it back, so the rest of the module sees the real rule set.
    await T.load(db, templates=[drill])
    await db.commit()


@asyncio_module
async def test_the_loaded_rules_round_trip_through_the_database(db, seed,
                                                               derived):
    """What was derived in memory is what comes back out of Postgres.

    The generator will read these rows and not the Python, so a column that
    did not survive the insert -- a months list, an override flag -- would
    produce a different year than the one the replay test passed on.
    """
    templates, _ = derived
    await T.load(db, templates=templates)
    await db.commit()

    stored = await T.templates_with_placements(db)
    assert len(stored) == 48

    by_code = {t["code"]: t for t in templates}
    blocked = T._blocked_from_seed(seed)
    window = T._operating_window(seed)
    opens = min(dt.date.fromisoformat(e["date"]) for e in seed["events"])

    for row in stored:
        expected = by_code[row["code"]]
        assert row["recurrence_rule"] == expected["recurrence_rule"]
        assert (row["months"] or []) == expected["months"]
        assert row["move_policy"] == expected["move_policy"]
        assert row["allow_weekend"] == expected["allow_weekend"]
        assert row["confidence"] == expected["confidence"]
        assert row["derived_from_year"] == 2027
        assert len(row["placements"]) == len(expected["placements"])

        # The real check: the stored row produces the same dates.
        from_db = T.expand(row, year=2027, blocked_factory=blocked,
                           window=window, year_opens=opens)
        from_memory = T.expand(expected, year=2027, blocked_factory=blocked,
                               window=window, year_opens=opens)
        assert from_db == from_memory, row["code"]


@asyncio_module
async def test_an_override_can_only_exist_once_per_month(db, derived):
    """The database refuses the second one.

    Two overrides for January would make the generated date depend on row
    order, which is the kind of bug that reproduces only on somebody else's
    machine.
    """
    templates, _ = derived
    await T.load(db, templates=templates)
    await db.commit()

    template_id = (await db.execute(text(
        "SELECT id FROM calendar_event_templates WHERE code = :c"),
        {"c": T._code("Monthly quality review", "monthly")})).scalar()

    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        await db.execute(text("""
            INSERT INTO calendar_template_placements
                (template_id, month, nth, weekday, is_override)
            VALUES (CAST(:t AS uuid), 1, 4, 2, TRUE)
        """), {"t": str(template_id)})
        await db.flush()
    await db.rollback()


@asyncio_module
async def test_the_daily_routines_are_not_mistaken_for_rules(db, derived):
    """`templates_with_placements` excludes them, and must keep doing so.

    The nine daily routines are coded against a year (BSM27-DAILY-01) and are
    not generated into events at all -- the week view shows them once. A
    generator that picked them up would produce roughly 2,340 rows a year and
    bury the 565 that are actually scheduled.
    """
    templates, _ = derived
    await T.load(db, templates=templates)
    report = await cal.import_seed(db)
    await db.commit()
    assert report["templates"] == {"seen": 9, "created": 9}

    stored = await T.templates_with_placements(db)
    assert len(stored) == 48
    assert not any(t["cadence"] == "daily" for t in stored)
    assert not any("DAILY" in t["code"] for t in stored)
