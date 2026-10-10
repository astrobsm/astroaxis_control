"""Approvals name a real person, and not the person who asked.

WHAT WAS WRONG
==============
`purchase_requests.requested_by` and `approved_by` are free-text strings
taken straight from the request body. `/requests/{id}/approve` has no user
dependency at all, so any authenticated account could approve any request,
and the approver recorded was whatever string the caller supplied --
defaulting to the literal 'Admin'.

That makes "approved by somebody else" unverifiable by construction. There
is no way, after the fact, to tell an approval from a self-approval, or a
real name from a typed one.

The strings stay, because reports and the UI read them and they are the only
record on existing rows. What is added is the identity that can actually be
checked: a foreign key to `users`, written from the token and never from the
body.

THE RULE, MATCHING THE ONE PLACE THAT ALREADY HAD IT
====================================================
`wallet.py` refuses to let somebody decide their own request for funds --
the only separation-of-duties control that existed anywhere in this system.
Purchases now carry the same rule, enforced by CHECK so a future route
cannot quietly skip it:

    approved_by_id <> requested_by_id

NOT VALID, deliberately: existing rows were written before anybody's
identity was captured and cannot be assessed against a rule they predate.
New rows are checked.
"""
from alembic import op

revision = 'd2023456789c'
down_revision = 'c2023456789b'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  requested_by_id UUID REFERENCES users(id)",
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  approved_by_id UUID REFERENCES users(id)",
        "ALTER TABLE purchase_requests ADD COLUMN IF NOT EXISTS "
        "  decided_at TIMESTAMPTZ",
    ):
        op.execute(ddl)

    op.execute("ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS "
               "ck_purchase_request_two_party")
    op.execute("""
        ALTER TABLE purchase_requests ADD CONSTRAINT
            ck_purchase_request_two_party
            CHECK (approved_by_id IS NULL OR requested_by_id IS NULL
                   OR approved_by_id <> requested_by_id) NOT VALID
    """)

    # A rejection without a reason is a decision nobody can appeal or learn
    # from. Same principle as the shortage and damage reasons elsewhere.
    op.execute("ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS "
               "ck_purchase_request_rejection")
    op.execute("""
        ALTER TABLE purchase_requests ADD CONSTRAINT
            ck_purchase_request_rejection
            CHECK (lower(status) <> 'rejected'
                   OR (rejection_reason IS NOT NULL
                       AND length(trim(rejection_reason)) >= 3)) NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_purchase_requests_awaiting "
               "ON purchase_requests (created_at DESC) "
               "WHERE lower(status) = 'submitted'")

    # Purchase orders have the same hole: `received_by` is not captured at
    # all, so a goods receipt names nobody.
    for ddl in (
        "ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS "
        "  received_by_id UUID REFERENCES users(id)",
        "ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS "
        "  received_by_name VARCHAR(255)",
        "ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS "
        "  created_by_id UUID REFERENCES users(id)",
    ):
        op.execute(ddl)


def downgrade():
    for name in ("ck_purchase_request_two_party",
                 "ck_purchase_request_rejection"):
        op.execute("ALTER TABLE purchase_requests DROP CONSTRAINT IF EXISTS "
                   f"{name}")
    op.execute("DROP INDEX IF EXISTS ix_purchase_requests_awaiting")
    for col in ("requested_by_id", "approved_by_id", "decided_at"):
        op.execute(f"ALTER TABLE purchase_requests DROP COLUMN IF EXISTS {col}")
    for col in ("received_by_id", "received_by_name", "created_by_id"):
        op.execute(f"ALTER TABLE purchase_orders DROP COLUMN IF EXISTS {col}")
