"""The January rise, and one payment per person per month.

THE TESTS THAT MATTER
=====================
`test_nobody_is_paid_twice_for_the_same_month` -- paying a month twice is not
recoverable by a code fix, so it is checked in the database, not just here.

`test_a_partial_run_does_not_lock_everybody_else_out` -- the old guard refused
a second run for a period outright, which meant a run covering two people shut
the other twelve out of that month entirely.

`test_the_rise_needs_nothing_to_run_on_the_first_of_january` -- the whole
reason the increment is derived instead of applied by a job.
"""
from __future__ import annotations

import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services.payroll import effective_monthly_salary

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "PAYA-"

SHARED = """
CREATE TABLE IF NOT EXISTS staff (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id VARCHAR(32) UNIQUE, first_name VARCHAR(120),
    last_name VARCHAR(120), is_active BOOLEAN NOT NULL DEFAULT TRUE,
    payment_mode VARCHAR(32), hourly_rate NUMERIC(18,2) DEFAULT 0,
    monthly_salary NUMERIC(18,2) DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payroll_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_number VARCHAR(64) UNIQUE NOT NULL,
    period_start DATE NOT NULL, period_end DATE NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
    gross_total NUMERIC(18,2) DEFAULT 0,
    deductions_total NUMERIC(18,2) DEFAULT 0,
    net_total NUMERIC(18,2) DEFAULT 0,
    employer_cost_total NUMERIC(18,2) DEFAULT 0,
    approved_by VARCHAR(255), approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS payslips (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id UUID NOT NULL REFERENCES payroll_runs(id),
    staff_id UUID NOT NULL REFERENCES staff(id),
    payslip_number VARCHAR(64),
    basic_salary NUMERIC(18,2) DEFAULT 0, gross_pay NUMERIC(18,2) DEFAULT 0,
    taxable_income NUMERIC(18,2) DEFAULT 0,
    total_deductions NUMERIC(18,2) DEFAULT 0, net_pay NUMERIC(18,2) DEFAULT 0,
    employer_contributions NUMERIC(18,2) DEFAULT 0,
    regular_hours NUMERIC(18,2) DEFAULT 0, overtime_hours NUMERIC(18,2) DEFAULT 0,
    paid_at TIMESTAMPTZ, payment_batch_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS monthly_salary NUMERIC(18,2) DEFAULT 0;
ALTER TABLE staff ADD COLUMN IF NOT EXISTS payment_mode VARCHAR(32);
-- Another test file drops and recreates payslips without the payment
-- columns, so these are re-added rather than assumed.
ALTER TABLE payslips ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ;
ALTER TABLE payslips ADD COLUMN IF NOT EXISTS payment_batch_id UUID;
ALTER TABLE staff ADD COLUMN IF NOT EXISTS clock_pin VARCHAR(4);
"""


def _apply(conn, name):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / name
    spec = importlib.util.spec_from_file_location(
        f"mig_{uuid.uuid4().hex[:6]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = MigrationContext.configure(conn)
    with Operations.context(ctx):
        mod.upgrade()


@pytest_asyncio.fixture
async def db():
    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SHARED.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "l2023456789k_payroll_automation.py")
        c.commit()
    seng.dispose()

    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _clear(session)
        yield session
        await _clear(session)
    await eng.dispose()


async def _clear(session):
    await session.execute(text(
        f"""DELETE FROM payslips WHERE staff_id IN
                (SELECT id FROM staff WHERE employee_id LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM payroll_runs WHERE run_number LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM staff WHERE employee_id LIKE '{MARK}%'"))
    await session.commit()


class Row:
    """Just enough of a staff row for the salary rule."""
    def __init__(self, **kw):
        self.monthly_salary = kw.get("monthly_salary", 0)
        self.annual_increment = kw.get("annual_increment", 0)
        self.salary_base_year = kw.get("salary_base_year")


async def _staff(db, *, salary=70000, increment=0, base_year=None):
    sid = uuid.uuid4()
    # clock_pin is NOT NULL on the real staff table; the shared test database
    # carries the full shape, not the cut-down one declared above.
    await db.execute(text(
        """INSERT INTO staff (id, employee_id, first_name, last_name,
                              payment_mode, monthly_salary, annual_increment,
                              salary_base_year, clock_pin)
           VALUES (:i, :e, 'Ijeoma', 'Ezeigedikwa', 'monthly', :s, :a, :y,
                   :pin)"""),
        {"i": str(sid), "e": f"{MARK}{uuid.uuid4().hex[:6].upper()}",
         "s": salary, "a": increment, "y": base_year,
         # clock_pin is VARCHAR(4) -- a 4-digit PIN, not an id.
         "pin": f"{uuid.uuid4().int % 10000:04d}"})
    await db.commit()
    return sid


async def _run(db, *, start, end, status="DRAFT"):
    rid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO payroll_runs (id, run_number, period_start, period_end,
                                     status)
           VALUES (:i, :n, :s, :e, :st)"""),
        {"i": str(rid), "n": f"{MARK}{uuid.uuid4().hex[:6].upper()}",
         "s": start, "e": end, "st": status})
    await db.commit()
    return rid


async def _payslip(db, run_id, staff_id, *, start, end, paid=False):
    await db.execute(text(
        """INSERT INTO payslips (run_id, staff_id, payslip_number, net_pay,
                                 period_start, period_end, paid_at)
           VALUES (:r, :s, :n, 70000, :ps, :pe,
                   CASE WHEN :paid THEN NOW() ELSE NULL END)"""),
        {"r": str(run_id), "s": str(staff_id),
         "n": f"PS-{uuid.uuid4().hex[:6]}", "ps": start, "pe": end,
         "paid": paid})
    await db.commit()


# ---------------------------------------------------------------------------
# The January rise
# ---------------------------------------------------------------------------

def test_the_agreed_salary_is_paid_in_its_own_year():
    row = Row(monthly_salary=70000, annual_increment=10000,
              salary_base_year=2026)
    assert effective_monthly_salary(row, on=date(2026, 6, 30)) == Decimal("70000.00")


def test_the_rise_needs_nothing_to_run_on_the_first_of_january():
    """The reason this is derived rather than applied by a job: there is no
    scheduler whose failure anybody would notice before somebody is underpaid
    for a year."""
    row = Row(monthly_salary=70000, annual_increment=10000,
              salary_base_year=2026)
    assert effective_monthly_salary(row, on=date(2026, 12, 31)) == Decimal("70000.00")
    assert effective_monthly_salary(row, on=date(2027, 1, 1)) == Decimal("80000.00")


def test_the_rise_compounds_by_year_not_by_run():
    row = Row(monthly_salary=70000, annual_increment=10000,
              salary_base_year=2026)
    assert effective_monthly_salary(row, on=date(2029, 3, 1)) == Decimal("100000.00")
    # Reading it twice gives the same answer, which a stored figure edited by
    # a job does not guarantee.
    assert effective_monthly_salary(row, on=date(2029, 3, 1)) == Decimal("100000.00")


def test_stopping_the_rise_is_setting_it_to_zero():
    """What "until I say otherwise" means in practice."""
    row = Row(monthly_salary=90000, annual_increment=0, salary_base_year=2026)
    assert effective_monthly_salary(row, on=date(2031, 1, 1)) == Decimal("90000.00")


def test_staff_without_a_base_year_never_rise():
    """Everybody whose pay is negotiated rather than scheduled."""
    row = Row(monthly_salary=50000, annual_increment=10000, salary_base_year=None)
    assert effective_monthly_salary(row, on=date(2030, 1, 1)) == Decimal("50000.00")


def test_the_rise_never_runs_backwards():
    """A period before the agreement pays the agreed figure, not less."""
    row = Row(monthly_salary=70000, annual_increment=10000,
              salary_base_year=2026)
    assert effective_monthly_salary(row, on=date(2024, 5, 1)) == Decimal("70000.00")


# ---------------------------------------------------------------------------
# One payment per person per month
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_nobody_is_paid_twice_for_the_same_month(db):
    """Enforced by the database, because a code fix cannot recover the money."""
    staff = await _staff(db)
    start, end = date(2026, 9, 1), date(2026, 9, 30)
    run_a = await _run(db, start=start, end=end)
    await _payslip(db, run_a, staff, start=start, end=end)

    run_b = await _run(db, start=start, end=end)
    with pytest.raises(Exception) as err:
        await _payslip(db, run_b, staff, start=start, end=end)
    await db.rollback()
    assert "UniqueViolation" in str(err.value)


@pytest.mark.asyncio
async def test_a_partial_run_does_not_lock_everybody_else_out(db):
    """The old guard refused any second run for a period, so paying two people
    shut the rest of the staff out of that month entirely."""
    paid_one = await _staff(db)
    not_yet = await _staff(db)
    start, end = date(2026, 9, 1), date(2026, 9, 30)

    run_a = await _run(db, start=start, end=end)
    await _payslip(db, run_a, paid_one, start=start, end=end)

    run_b = await _run(db, start=start, end=end)
    await _payslip(db, run_b, not_yet, start=start, end=end)

    count = (await db.execute(text(
        """SELECT COUNT(*) FROM payslips
            WHERE period_start = :s AND NOT is_void"""),
        {"s": start})).scalar()
    assert count == 2


@pytest.mark.asyncio
async def test_cancelling_a_run_frees_the_period_again(db):
    staff = await _staff(db)
    start, end = date(2026, 9, 1), date(2026, 9, 30)
    run_a = await _run(db, start=start, end=end)
    await _payslip(db, run_a, staff, start=start, end=end)

    await db.execute(text(
        "UPDATE payslips SET is_void = TRUE WHERE run_id = :r"),
        {"r": str(run_a)})
    await db.commit()

    run_b = await _run(db, start=start, end=end)
    await _payslip(db, run_b, staff, start=start, end=end)
    live = (await db.execute(text(
        """SELECT COUNT(*) FROM payslips
            WHERE staff_id = :s AND NOT is_void"""),
        {"s": str(staff)})).scalar()
    assert live == 1


@pytest.mark.asyncio
async def test_a_different_month_is_a_different_payment(db):
    staff = await _staff(db)
    sep = await _run(db, start=date(2026, 9, 1), end=date(2026, 9, 30))
    await _payslip(db, sep, staff, start=date(2026, 9, 1), end=date(2026, 9, 30))
    octo = await _run(db, start=date(2026, 10, 1), end=date(2026, 10, 31))
    await _payslip(db, octo, staff, start=date(2026, 10, 1), end=date(2026, 10, 31))

    count = (await db.execute(text(
        "SELECT COUNT(*) FROM payslips WHERE staff_id = :s AND NOT is_void"),
        {"s": str(staff)})).scalar()
    assert count == 2


@pytest.mark.asyncio
async def test_a_cancelled_run_must_say_who_and_why(db):
    await _run(db, start=date(2026, 9, 1), end=date(2026, 9, 30))
    with pytest.raises(Exception) as err:
        await db.execute(text(
            """INSERT INTO payroll_runs
                   (run_number, period_start, period_end, status)
               VALUES (:n, :s, :e, 'CANCELLED')"""),
            {"n": f"{MARK}{uuid.uuid4().hex[:6]}",
             "s": date(2026, 8, 1), "e": date(2026, 8, 31)})
    await db.rollback()
    assert "CheckViolation" in str(err.value)


def test_the_month_is_first_day_to_last_day():
    from app.services.payroll_run import month_bounds
    assert month_bounds(date(2026, 2, 14)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert month_bounds(date(2028, 2, 14)) == (date(2028, 2, 1), date(2028, 2, 29))
    assert month_bounds(date(2026, 9, 9)) == (date(2026, 9, 1), date(2026, 9, 30))
