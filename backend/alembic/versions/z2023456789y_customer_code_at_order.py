"""The customer's delivery code is minted when the order is created, and
can be read back only by the admin and the person who created the order.

WHAT CHANGED AND WHY
====================
The code used to be minted on the Dispatch Desk and shown exactly once.
Two problems with that:

  * IT ARRIVED TOO LATE. The customer is supposed to have the code before
    anybody sets off, so that the marketer cannot be the one who tells
    them what it is. Minting it at the dispatch desk puts it in the hands
    of the dispatch desk.

  * NOBODY COULD RESEND IT. A customer who lost the WhatsApp message could
    only be given a NEW code -- which silently kills the one already in
    their phone. "They did not open it" is not "they are not holding it".

So the code is now issued at order creation and kept twice: the hash the
delivery screen checks against, and a sealed copy that can be decrypted
only by the server, shown only to the admin or the sales person who
created that order, and recorded in the trail every single time it is
looked at.

THE MARKETER MUST NEVER SEE IT. That is the entire point of the code: it
is the customer's proof that the goods arrived. A delivery person who can
read it can mark an order delivered from the car park.
"""
from alembic import op
import sqlalchemy as sa

revision = 'z2023456789y'
down_revision = 'y2023456789x'
branch_labels = None
depends_on = None


ADD = [
    # Encrypted, not plaintext: a copy of the database must not be a list
    # of every delivery code in the company. See services/sealed.py.
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS pin_sealed TEXT",
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS token_sealed TEXT",

    # The customer's own link has to find its row from the token alone, and
    # token_hash is salted per row so it cannot be searched. This is the
    # same token under one company-wide pepper: deterministic, therefore
    # indexable. Safe to index because the token is 24 random bytes -- there
    # is nothing to brute-force a rainbow table against.
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS token_lookup TEXT",

    # Who is allowed to see it, resolved once at issue so a later change of
    # staff does not rewrite who was entitled at the time.
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS "
    "issued_to_name TEXT",
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS "
    "issued_at_creation BOOLEAN NOT NULL DEFAULT FALSE",

    # Looking at a delivery code is itself an event worth counting. The
    # full who/when/where goes to fulfilment_events; this is the cheap
    # number the screen shows next to the code.
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS "
    "viewed_count INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS "
    "last_viewed_at TIMESTAMPTZ",
    "ALTER TABLE delivery_codes ADD COLUMN IF NOT EXISTS "
    "last_viewed_by_name TEXT",
]


def upgrade():
    conn = op.get_bind()
    for ddl in ADD:
        conn.execute(sa.text(ddl))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_delivery_codes_order "
        "ON delivery_codes (sales_order_id)"))
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_delivery_codes_lookup "
        "ON delivery_codes (token_lookup) WHERE token_lookup IS NOT NULL"))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_delivery_codes_order"))
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_delivery_codes_lookup"))
    for c in ("pin_sealed", "token_sealed", "token_lookup", "issued_to_name",
              "issued_at_creation", "viewed_count", "last_viewed_at",
              "last_viewed_by_name"):
        conn.execute(sa.text(
            f"ALTER TABLE delivery_codes DROP COLUMN IF EXISTS {c}"))
