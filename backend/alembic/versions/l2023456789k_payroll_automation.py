"""Salaried staff, the January rise, and one payment per person per month.

THE JANUARY RISE IS DERIVED, NOT APPLIED
========================================
Two staff are paid a flat monthly salary that rises by a fixed amount every
January. The obvious implementation is a job that runs on 1 January and edits
`monthly_salary`. This system has no reliable scheduler -- the one gap the
notification audit found -- and a rise that silently fails to run is a person
underpaid for a year before anybody notices.

So the rise is computed instead:

    effective salary = monthly_salary + annual_increment x (year - base_year)

`monthly_salary` is the figure agreed in `salary_base_year` and never changes
on its own. Nothing has to run on any particular day, the figure is correct
the moment the calendar turns, and reading it twice always gives the same
answer. Stopping the rise is setting `annual_increment` to zero, which is
what "until I say otherwise" means in practice.

ONE PAYMENT PER PERSON PER PERIOD
=================================
The old guard refused a second RUN for a period. That is both too strong and
too weak at once: too strong because a run covering two people blocked the
other twelve from ever being paid for that month, and too weak because it was
only ever a service-level check with nothing in the database behind it.

Payslips now carry the period they cover and a unique index refuses a second
one for the same person and period. Paying somebody twice for one month is
not recoverable by a code fix, so the rule belongs where it cannot be gone
around.

A RUN CAN NOW BE CANCELLED
==========================
`CANCELLED` appeared in three queries and nothing in the system ever set it.
The error message when a period clashed told the user to "cancel it before
creating another", which was impossible. Cancelling is now a real operation
with a reason against a name; it voids the payslips so the period frees up.
A run that has already paid people cannot be cancelled -- the money is gone,
and the correction for that is a further payment, not an erasure.

Revision ID: l2023456789k
Revises: k2023456789j
"""
from alembic import op

revision = 'l2023456789k'
down_revision = 'k2023456789j'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        # --- the January rise ---------------------------------------------
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
        "  annual_increment NUMERIC(18,2) NOT NULL DEFAULT 0",
        # The year `monthly_salary` was agreed for. Null means no automatic
        # rise applies, which is the right default for everybody else.
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
        "  salary_base_year INTEGER",

        # --- what period a payslip covers ---------------------------------
        "ALTER TABLE payslips ADD COLUMN IF NOT EXISTS period_start DATE",
        "ALTER TABLE payslips ADD COLUMN IF NOT EXISTS period_end DATE",
        # Set when the run is cancelled. The payslip stays -- it is a record
        # of what was calculated -- but it stops holding the period shut.
        "ALTER TABLE payslips ADD COLUMN IF NOT EXISTS "
        "  is_void BOOLEAN NOT NULL DEFAULT FALSE",

        # --- cancelling a run ----------------------------------------------
        "ALTER TABLE payroll_runs ADD COLUMN IF NOT EXISTS "
        "  cancelled_at TIMESTAMPTZ",
        "ALTER TABLE payroll_runs ADD COLUMN IF NOT EXISTS "
        "  cancelled_by VARCHAR(255)",
        "ALTER TABLE payroll_runs ADD COLUMN IF NOT EXISTS "
        "  cancellation_reason TEXT",
    ):
        op.execute(ddl)

    # Backfill the period onto payslips that predate the column, from the run
    # they belong to. Without this the unique index below would let every
    # historic person be paid again for a month they have already had.
    op.execute("""
        UPDATE payslips p
           SET period_start = r.period_start, period_end = r.period_end
          FROM payroll_runs r
         WHERE r.id = p.run_id
           AND (p.period_start IS NULL OR p.period_end IS NULL)
    """)
    op.execute("""
        UPDATE payslips p SET is_void = TRUE
          FROM payroll_runs r
         WHERE r.id = p.run_id AND r.status = 'CANCELLED'
    """)

    # The rule that matters. Partial, so a cancelled run releases the period.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_payslip_staff_period
            ON payslips (staff_id, period_start, period_end)
         WHERE NOT is_void
    """)

    # Money already paid cannot be un-paid by changing a status.
    op.execute("ALTER TABLE payroll_runs DROP CONSTRAINT IF EXISTS "
               "ck_payroll_run_cancellation")
    op.execute("""
        ALTER TABLE payroll_runs ADD CONSTRAINT ck_payroll_run_cancellation
        CHECK (status <> 'CANCELLED'
               OR (cancelled_at IS NOT NULL
                   AND cancelled_by IS NOT NULL
                   AND cancellation_reason IS NOT NULL))
        NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_payslips_period "
               "ON payslips (period_start, period_end)")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_payslips_period")
    op.execute("DROP INDEX IF EXISTS ux_payslip_staff_period")
    op.execute("ALTER TABLE payroll_runs DROP CONSTRAINT IF EXISTS "
               "ck_payroll_run_cancellation")
    for col in ("cancelled_at", "cancelled_by", "cancellation_reason"):
        op.execute(f"ALTER TABLE payroll_runs DROP COLUMN IF EXISTS {col}")
    for col in ("period_start", "period_end", "is_void"):
        op.execute(f"ALTER TABLE payslips DROP COLUMN IF EXISTS {col}")
    for col in ("annual_increment", "salary_base_year"):
        op.execute(f"ALTER TABLE staff DROP COLUMN IF EXISTS {col}")
