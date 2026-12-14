"""A new customer that looks like an existing one needs a person to say so.

108 customer records held 18 duplicates of each other -- the same shop typed
twice, a name with its words the other way round, one phone number under four
spellings. Every one was created without anybody being told that a very similar
record already existed, because nothing looked.

Detection at the point of entry is the only cheap moment. Afterwards the
duplicate has orders on it, and combining them is a merge: permanent, and
somebody's afternoon.

WHY THIS IS AN ACKNOWLEDGEMENT AND NOT A BLOCK
==============================================
Two records on one phone number are often two real customers -- a husband and
wife, a hospital and the nurse who orders for it, a shared office line. A hard
block would teach people to type a digit wrong to get past it, which produces
the same duplicate with worse data.

So the app shows what it found and asks. Saying "these are different" is
allowed, requires a reason, and is kept: `duplicate_ack_reason` with who said
it and when. Next time the pair comes up, the reason is already on the record.

Revision ID: t2023456789s
Revises: s2023456789r
"""
from alembic import op
import sqlalchemy as sa

revision = 't2023456789s'
down_revision = 's2023456789r'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    for ddl in (
        # Who said this was a different customer, when, and why.
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_by UUID",
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_at TIMESTAMPTZ",
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_reason TEXT",
        # The records they were shown and judged distinct from. Kept so the
        # question is not asked again about the same pair, and so a merge
        # later can see that somebody had already considered it.
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS duplicate_ack_of JSONB",
    ):
        conn.execute(sa.text(ddl))

    # A reason is required WHEN an acknowledgement was made. Not required
    # otherwise, because the great majority of customers match nothing and
    # must not be made to carry an empty justification.
    #
    # NOT VALID: every row created before today has no acknowledgement and no
    # reason, which the rule already permits -- but validating 108 rows to
    # discover that is work for nothing, and a future ALTER ... VALIDATE can
    # confirm it whenever somebody wants the guarantee.
    exists = conn.execute(sa.text("""
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_customers_duplicate_ack'
    """)).first()
    if not exists:
        conn.execute(sa.text("""
            ALTER TABLE customers ADD CONSTRAINT ck_customers_duplicate_ack
            CHECK (
                duplicate_ack_by IS NULL
                OR (duplicate_ack_reason IS NOT NULL
                    AND length(btrim(duplicate_ack_reason)) >= 3)
            ) NOT VALID
        """))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "ALTER TABLE customers DROP CONSTRAINT IF EXISTS ck_customers_duplicate_ack"))
    for col in ("duplicate_ack_by", "duplicate_ack_at",
                "duplicate_ack_reason", "duplicate_ack_of"):
        conn.execute(sa.text(
            f"ALTER TABLE customers DROP COLUMN IF EXISTS {col}"))
