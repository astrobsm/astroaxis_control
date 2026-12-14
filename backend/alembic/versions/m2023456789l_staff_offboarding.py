"""Leaving the company is a recorded event, not a flag quietly flipped.

WHAT WAS THERE
==============
`staff.is_active` and nothing else. Somebody who left, somebody dismissed for
theft and somebody whose record was created by mistake all looked identical
afterwards: a false boolean with no date, no reason and nobody's name against
it. That is not enough to answer "why is this person not on the payroll any
more", which is a question that gets asked months later by whoever is checking
the accounts.

WHAT LEAVING NOW RECORDS
========================
When, why, under what category, and who decided. A staff member who is
inactive because they left carries all four; the constraint below insists on
it, so the record cannot be half-made.

THE HISTORY IS NOT DELETED, AND MUST NOT BE
===========================================
Nothing here removes attendance, payslips, stock movements, sales or deliveries
belonging to somebody who has left. That is deliberate and it matters most in
exactly the case it is most tempting to ignore -- dismissal for theft or fraud.

Those records ARE the evidence. They are what shows what was taken and when,
what a prosecution or an insurance claim rests on, and what the stock and the
ledger were built from. Deleting them would not erase the loss; it would erase
the proof of the loss and unbalance the books at the same time, because the
movements are real and other rows depend on them.

So a former employee disappears from the places where live staff belong -- the
payroll, the rota, the assignment lists -- and remains fully present in the
record of what happened.

ACCESS GOES FIRST
=================
The service that uses these columns also locks the matching login. Somebody
dismissed for fraud who can still sign in is a worse problem than somebody
still listed on a rota, and the two are easy to confuse because only one of
them is visible on a screen.

Revision ID: m2023456789l
Revises: l2023456789k
"""
from alembic import op

revision = 'm2023456789l'
down_revision = 'l2023456789k'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS terminated_on DATE",
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
        "  termination_category VARCHAR(32)",
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS termination_reason TEXT",
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
        "  terminated_by VARCHAR(255)",
        # Said plainly rather than inferred from the category later, because
        # the question "can we take this person back" has a different answer
        # from "why did they go" and both get asked.
        "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
        "  rehire_eligible BOOLEAN",
    ):
        op.execute(ddl)

    op.execute("ALTER TABLE staff DROP CONSTRAINT IF EXISTS "
               "ck_staff_termination_category")
    op.execute("""
        ALTER TABLE staff ADD CONSTRAINT ck_staff_termination_category
        CHECK (termination_category IS NULL
               OR termination_category IN
                  ('RESIGNED','DISMISSED','REDUNDANT','CONTRACT_ENDED',
                   'RETIRED','DECEASED','OTHER'))
    """)

    # A termination is all four facts or none of them. Half a record is how a
    # dismissal ends up looking like a clerical error a year later.
    op.execute("ALTER TABLE staff DROP CONSTRAINT IF EXISTS "
               "ck_staff_termination_complete")
    op.execute("""
        ALTER TABLE staff ADD CONSTRAINT ck_staff_termination_complete
        CHECK (terminated_on IS NULL
               OR (termination_category IS NOT NULL
                   AND termination_reason IS NOT NULL
                   AND terminated_by IS NOT NULL))
        NOT VALID
    """)

    # Somebody recorded as having left cannot also be on the active payroll.
    op.execute("ALTER TABLE staff DROP CONSTRAINT IF EXISTS "
               "ck_staff_terminated_not_active")
    op.execute("""
        ALTER TABLE staff ADD CONSTRAINT ck_staff_terminated_not_active
        CHECK (terminated_on IS NULL OR is_active = FALSE)
        NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_staff_terminated "
               "ON staff (terminated_on) WHERE terminated_on IS NOT NULL")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_staff_terminated")
    for c in ("ck_staff_terminated_not_active", "ck_staff_termination_complete",
              "ck_staff_termination_category"):
        op.execute(f"ALTER TABLE staff DROP CONSTRAINT IF EXISTS {c}")
    for col in ("terminated_on", "termination_category", "termination_reason",
                "terminated_by", "rehire_eligible"):
        op.execute(f"ALTER TABLE staff DROP COLUMN IF EXISTS {col}")
