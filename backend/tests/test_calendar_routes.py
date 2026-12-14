"""Stage 5c: the six generator routes, as routes.

WHY THIS FILE EXISTS SEPARATELY
===============================
The generator, the conflict rules and the holiday engine are tested without a
database because they need none; `test_calendar_publish` covers the parts that
write. None of those three touch the API, and the API is not a thin shell over
them -- it holds four decisions of its own:

  * only an administrator may generate or publish,
  * a year far outside the business is a typo and is refused before any work,
  * a database with no template rules in it is a 409, not an empty calendar,
  * the three downloads each carry their own media type and filename.

Every one of those is a line that could be deleted without a single existing
test noticing.

WHY THE ROUTE FUNCTIONS ARE CALLED DIRECTLY
===========================================
Four of this repository's hundred-odd test files start an ASGI client; the
other ninety-eight test the layer beneath. Calling the coroutine with an
explicit session and user follows the majority and still runs the real route
body -- the permission check, the year check, the 409s and the Response
construction are all in it. The one thing that needs FastAPI itself is the
`fmt` whitelist, because FastAPI enforces that before the body runs, so that
one is asserted against the generated OpenAPI schema instead.
"""

from __future__ import annotations

import datetime as dt
import json
import os

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                        # noqa: E402
from app.api import calendar as api                            # noqa: E402
from app.services import calendar_templates as T               # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")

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

# The approved year. It is the one year inside the generatable range that
# comes out with no errors, which is why the happy path is tested with it.
APPROVED = 2027
# 2028 generates 567 events and one error: the year-end stock count's day one
# lands after the count that completes it. Settling that is the owner's call,
# and until somebody does, 2028 is a year the publish route must refuse.
BROKEN = 2028

# 2027's two elections, from the seed. Nothing can compute an election date,
# so they are typed in -- which is exactly what the route body carries.
ELECTIONS = [
    {"date": dt.date(2027, 1, 16),
     "name": "Presidential & National Assembly elections "
             "(movement restrictions likely)"},
    {"date": dt.date(2027, 2, 6),
     "name": "Governorship & State Assembly elections "
             "(movement restrictions likely)"},
]


class _User:
    def __init__(self, uid, role="admin"):
        self.id = uid
        self.full_name = "Ada Okafor"
        self.email = "calendar-routes@example.test"
        self.role = role


# ---------------------------------------------------------------------------
# The four decisions that need no database
# ---------------------------------------------------------------------------

def test_only_an_administrator_can_generate():
    api._generator_admin(_User(None, "admin"))          # does not raise

    for role in ("staff", "manager", "accountant", "viewer"):
        with pytest.raises(HTTPException) as refused:
            api._generator_admin(_User(None, role))
        assert refused.value.status_code == 403
        assert "administrator" in refused.value.detail


def test_the_admin_check_survives_an_odd_role_value():
    """Absence is not permission, and neither is capitalisation.

    `require_module_access` grants nothing by default, so a user row whose
    role is NULL or blank has to be refused here rather than fall through.
    """
    api._generator_admin(_User(None, "ADMIN"))
    api._generator_admin(_User(None, "Admin"))

    for role in (None, "", "   ", "administrator", "admin2"):
        with pytest.raises(HTTPException) as refused:
            api._generator_admin(_User(None, role))
        assert refused.value.status_code == 403


def test_a_year_outside_the_business_is_a_typo_not_a_request():
    for year in (1823, 1999, 9999, 0):
        with pytest.raises(HTTPException) as refused:
            api._plausible_year(year)
        assert refused.value.status_code == 400
        assert str(year) in refused.value.detail


def test_the_generatable_range_is_read_from_the_clock():
    """Not a hardcoded span, or the module expires quietly.

    A calendar is generated for the year about to start, so the window has to
    follow the clock. The boundaries are asserted rather than a fixed pair of
    years so this test does not have to be edited in January.
    """
    now = dt.date.today().year

    for year in (now - 1, now, now + 1, now + 5):
        assert api._plausible_year(year) == year

    for year in (now - 2, now + 6):
        with pytest.raises(HTTPException):
            api._plausible_year(year)


def test_a_finding_is_made_json_safe():
    on_date = dt.date(2028, 12, 21)
    out = api._finding_out(
        {"rule": "out_of_order", "severity": "error", "on_date": on_date,
         "title": "Year-end stock count, day 1"})
    assert out["on_date"] == "2028-12-21"
    assert out["rule"] == "out_of_order"
    assert out["title"] == "Year-end stock count, day 1"

    # A rule about a whole year, not a day, carries no date.
    assert api._finding_out({"rule": "prep_gap", "on_date": None})["on_date"] \
        is None
    assert api._finding_out({"rule": "prep_gap"})["on_date"] is None


def test_the_export_route_accepts_only_the_three_formats():
    """FastAPI refuses an unknown format before the route body runs.

    Asserted through the schema because that is where the whitelist actually
    lives; calling the coroutine directly would bypass it, which is the one
    thing the rest of this file cannot cover.
    """
    probe = FastAPI()
    probe.include_router(api.router)
    paths = probe.openapi()["paths"]

    fmt = next(p for p in paths["/api/calendar/generate/export"]["post"]
               ["parameters"] if p["name"] == "fmt")
    assert fmt["schema"]["pattern"] == "^(json|csv|ics)$"
    assert fmt["schema"]["default"] == "json"


def test_all_six_generator_routes_are_registered():
    """`main.py` refuses to start if a module registers nothing. It does not
    notice a route that was never added, and the screen calls all six."""
    probe = FastAPI()
    probe.include_router(api.router)
    paths = probe.openapi()["paths"]

    assert "post" in paths["/api/calendar/generate/preview"]
    assert "post" in paths["/api/calendar/generate/draft"]
    assert "get" in paths["/api/calendar/generate/review/{year}"]
    assert "post" in paths["/api/calendar/generate/publish/{year}"]
    assert "delete" in paths["/api/calendar/generate/draft/{year}"]
    assert "post" in paths["/api/calendar/generate/export"]


# ---------------------------------------------------------------------------
# The routes against a real database
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        for name in MIGRATIONS:
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await session.execute(
            text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
        yield session
        await session.execute(
            text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
    await eng.dispose()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def actor(db):
    # `users` is shared with every other test file and is not truncated, so
    # this upserts rather than inserts.
    uid = (await db.execute(text("""
        INSERT INTO users (email, full_name, role, is_active)
        VALUES ('calendar-routes@example.test', 'Ada Okafor', 'admin', TRUE)
        ON CONFLICT (email) DO UPDATE SET full_name = 'Ada Okafor',
                                          role = 'admin'
        RETURNING id
    """))).scalar()
    await db.commit()
    return _User(uid)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def loaded(db, actor):
    """The 48 rules in the table, which is what the routes generate from."""
    built, report = T.derive()
    assert report["mismatches"] == []
    await T.load(db, templates=built, actor=actor)
    await db.commit()
    return built


def _payload(year, **extra):
    return api.GenerateIn(year=year, **extra)


async def _year_row(db, year):
    return (await db.execute(text(
        "SELECT status FROM calendar_years WHERE year = :y"),
        {"y": year})).scalar()


# -- the empty database ------------------------------------------------------
# This runs before `loaded` is built, and asks for an empty table on purpose.

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_generating_with_no_rules_loaded_is_refused(db, actor):
    await db.execute(text("TRUNCATE calendar_template_placements, "
                          "calendar_event_templates CASCADE"))
    await db.commit()

    with pytest.raises(HTTPException) as refused:
        await api.generate_preview(_payload(APPROVED), db=db, user=actor)
    assert refused.value.status_code == 409
    assert "no template rules" in refused.value.detail


# -- preview -----------------------------------------------------------------

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_preview_leaves_no_draft_behind(db, actor, loaded):
    """The whole point of a separate preview: look three times, save nothing.

    Checked by the absence of a `calendar_years` row rather than by counting
    events, because a year row with no events would still be a draft that
    somebody has to notice and discard.
    """
    out = await api.generate_preview(_payload(2029), db=db, user=actor)

    assert await _year_row(db, 2029) is None
    assert out["summary"]["events"] > 500
    assert out["conflicts"]["publishable"] in (True, False)
    assert len(out["sample"]) == 25
    assert all(len(row["date"]) == 10 for row in out["sample"])
    # Every holiday and closure is JSON-safe: the screen renders them.
    assert all(isinstance(h["date"], str) for h in out["holidays"])
    assert all(isinstance(c["start"], str) for c in out["closures"])
    # Islamic dates come back unconfirmed, which is what the screen warns on.
    assert any(h["confirmed"] is False for h in out["holidays"])


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_previewed_election_moves_the_year(db, actor, loaded):
    """The elections in the body reach the holiday engine.

    Nothing can compute an election date, so it is typed in. If the body were
    dropped on the way through, the preview would look right and be wrong.
    """
    plain = await api.generate_preview(_payload(2029), db=db, user=actor)
    voted = await api.generate_preview(
        _payload(2029, elections=[{"date": dt.date(2029, 3, 14),
                                   "name": "Presidential election"}]),
        db=db, user=actor)

    names = {h["name"] for h in voted["holidays"]}
    assert "Presidential election" in names
    assert "Presidential election" not in {h["name"] for h in plain["holidays"]}
    assert len(voted["holidays"]) == len(plain["holidays"]) + 1


# -- the three downloads -----------------------------------------------------

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_the_three_exports_carry_their_own_type_and_filename(
        db, actor, loaded):
    ics = await api.generate_export(_payload(2029), fmt="ics", db=db,
                                    user=actor)
    assert ics.media_type.startswith("text/calendar")
    assert 'filename="bonnesante_2029.ics"' in \
        ics.headers["content-disposition"]
    body = ics.body.decode("utf-8")
    assert body.startswith("BEGIN:VCALENDAR\r\n")
    assert body.endswith("END:VCALENDAR\r\n")
    assert "\n" not in body.replace("\r\n", "")

    csv_out = await api.generate_export(_payload(2029), fmt="csv", db=db,
                                        user=actor)
    assert csv_out.media_type.startswith("text/csv")
    assert 'filename="bonnesante_2029_events.csv"' in \
        csv_out.headers["content-disposition"]
    # utf-8-sig: Excel on a Nigerian desktop opens it without mangling the
    # naira sign and the accented names.
    assert csv_out.body.startswith(b"\xef\xbb\xbf")

    js_events = (await api.generate_preview(
        _payload(2029), db=db, user=actor))["summary"]["events"]
    js = await api.generate_export(_payload(2029), fmt="json", db=db,
                                   user=actor)
    assert js.media_type.startswith("application/json")
    assert 'filename="bonnesante_2029_calendar.json"' in \
        js.headers["content-disposition"]
    parsed = json.loads(js.body.decode("utf-8"))
    # The seed file's own shape, so a generated year can be corrected in a
    # spreadsheet and imported back: `calendar_year`, not `year`.
    assert parsed["calendar_year"] == 2029
    assert parsed["company"] == "BonneSante Medicals (AstroBSM)"
    assert parsed["timezone"] == "Africa/Lagos"
    assert len(parsed["events"]) == js_events
    assert all(e["event_id"].startswith("BSM29-") for e in parsed["events"])
    assert parsed["review"]["publishable"] in (True, False)

    # No export writes anything.
    assert await _year_row(db, 2029) is None


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_every_route_that_generates_checks_the_year(db, actor, loaded):
    """The guard has to be at each of the three call sites, not just in one.

    Tested at the routes and not only on the helper, because deleting the
    call from `generate_preview` would leave the helper fully covered and the
    route wide open: 9999 would compute a holiday year and place 565 events.
    """
    for call in (
        lambda: api.generate_preview(_payload(1999), db=db, user=actor),
        lambda: api.generate_draft(_payload(1999), db=db, user=actor),
        lambda: api.generate_export(_payload(1999), fmt="ics", db=db,
                                    user=actor),
    ):
        with pytest.raises(HTTPException) as refused:
            await call()
        assert refused.value.status_code == 400
        assert "1999" in refused.value.detail

    # And nothing was saved on the way to being refused.
    assert await _year_row(db, 1999) is None


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_every_route_that_writes_checks_the_role(db, actor, loaded):
    """Same reasoning: the permission check is per route, so test per route.

    `generate_review` is left out deliberately -- reading a year is what the
    rest of the calendar module already allows anybody with module access to
    do, and the screen shows the review to whoever can see the calendar.
    """
    staff = _User(actor.id, role="staff")
    for call in (
        lambda: api.generate_preview(_payload(APPROVED), db=db, user=staff),
        lambda: api.generate_draft(_payload(APPROVED), db=db, user=staff),
        lambda: api.generate_publish(APPROVED, db=db, user=staff),
        lambda: api.generate_discard(APPROVED, db=db, user=staff),
        lambda: api.generate_export(_payload(APPROVED), fmt="json", db=db,
                                    user=staff),
    ):
        with pytest.raises(HTTPException) as refused:
            await call()
        assert refused.value.status_code == 403


# -- draft, review, publish --------------------------------------------------

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_the_approved_year_goes_draft_review_publish(db, actor, loaded):
    saved = await api.generate_draft(_payload(APPROVED, elections=ELECTIONS),
                                     db=db, user=actor)
    assert saved["saved"]["year_created"] is True
    assert saved["saved"]["events"] == saved["summary"]["events"]
    assert await _year_row(db, APPROVED) == "draft"

    checked = await api.generate_review(APPROVED, db=db, user=actor)
    assert checked["publishable"] is True
    assert checked["errors"] == []
    assert checked["published_at"] is None
    # The one known warning, and the proof that the elections in the request
    # body survived the round trip: they are written as blackout rows, and the
    # review re-reads them from the table rather than from the draft. A major
    # event lands inside the window after the Saturday 6 February
    # governorship election -- the approved calendar does that, which is why
    # the rule is a warning and not an error.
    assert checked["by_rule"] == {"major_after_election": 1}
    assert all(isinstance(w["on_date"], (str, type(None)))
               for w in checked["warnings"])

    published = await api.generate_publish(APPROVED, db=db, user=actor)
    assert published["status"] == "published"
    assert await _year_row(db, APPROVED) == "published"

    after = await api.generate_review(APPROVED, db=db, user=actor)
    assert after["published_at"] is not None
    assert len(after["published_at"]) >= 10


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_published_year_is_not_redrafted_by_accident(db, actor,
                                                             loaded):
    with pytest.raises(HTTPException) as refused:
        await api.generate_draft(_payload(APPROVED), db=db, user=actor)
    assert refused.value.status_code == 409
    assert "already published" in refused.value.detail

    # And deliberately is allowed, through the same route.
    again = await api.generate_draft(
        _payload(APPROVED, elections=ELECTIONS, supersede=True),
        db=db, user=actor)
    assert again["saved"]["year_created"] is False


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_published_year_cannot_be_discarded(db, actor, loaded):
    await api.generate_publish(APPROVED, db=db, user=actor)
    with pytest.raises(HTTPException) as refused:
        await api.generate_discard(APPROVED, db=db, user=actor)
    assert refused.value.status_code == 409
    assert await _year_row(db, APPROVED) == "published"


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_reviewing_a_year_that_is_not_there_is_a_404(db, actor, loaded):
    with pytest.raises(HTTPException) as missing:
        await api.generate_review(2044, db=db, user=actor)
    assert missing.value.status_code == 404
    assert "2044" in missing.value.detail


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_year_with_an_error_is_refused_at_the_publish_route(
        db, actor, loaded):
    """A draft saves whatever the rules produce; publishing is the gate.

    Saving a broken year is deliberate -- a person has to be able to look at
    it to fix it -- so the refusal belongs at publish, where it is.
    """
    saved = await api.generate_draft(_payload(BROKEN), db=db, user=actor)
    assert saved["saved"]["year_created"] is True

    checked = await api.generate_review(BROKEN, db=db, user=actor)
    assert checked["publishable"] is False
    assert checked["errors"], "2028 is the year the stock-count pair inverts"
    assert "out_of_order" in checked["by_rule"]

    with pytest.raises(HTTPException) as refused:
        await api.generate_publish(BROKEN, db=db, user=actor)
    assert refused.value.status_code == 409
    assert await _year_row(db, BROKEN) == "draft"


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set")
async def test_a_draft_can_be_discarded_through_the_route(db, actor, loaded):
    out = await api.generate_discard(BROKEN, db=db, user=actor)
    assert out == {"year": BROKEN, "discarded": True}
    assert await _year_row(db, BROKEN) is None
    assert (await db.execute(text("""
        SELECT count(*) FROM calendar_events e
        JOIN calendar_years y ON y.id = e.calendar_year_id
        WHERE y.year = :y
    """), {"y": BROKEN})).scalar() == 0
