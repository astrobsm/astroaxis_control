"""Who recorded the money, as an identity rather than a name.

`payments.recorded_by` and `payment_reconciliations.decided_by` both store a
display name. That was adequate while only administrators could record money.
Now that an admin can grant Payment Reconciliation to a named member of staff,
it is not: two people can share a name, a name can be edited afterwards, and
"Ijeoma" is not an answer to "who took this money".

So the id is stored alongside the name. Both, deliberately:

  * the ID is the identity, and survives a rename;
  * the NAME is what it said at the time, and survives the person being
    deleted or renamed -- the same reason an audit trail copies a name rather
    than joining to one.

Nothing is backfilled. Rows written before this have a name and no id, and
that is the honest record of what was captured. Guessing an id by matching
the name is exactly the kind of inference an audit trail exists to prevent.

Revision ID: u2023456789t
Revises: t2023456789s
"""
from alembic import op
import sqlalchemy as sa

revision = 'u2023456789t'
down_revision = 't2023456789s'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    conn.execute(sa.text(
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS recorded_by_id UUID"))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_payments_recorded_by_id "
        "ON payments (recorded_by_id)"))

    # payment_reconciliations is append-only by trigger. Adding a column is
    # DDL, not a row change, so the trigger does not object -- but the table
    # may not exist on a cut-down schema, hence the guard.
    if conn.execute(sa.text(
            "SELECT to_regclass('public.payment_reconciliations') IS NOT NULL"
    )).scalar():
        conn.execute(sa.text(
            "ALTER TABLE payment_reconciliations "
            "ADD COLUMN IF NOT EXISTS decided_by_id UUID"))
        conn.execute(sa.text(
            "CREATE INDEX IF NOT EXISTS ix_payment_recon_decided_by_id "
            "ON payment_reconciliations (decided_by_id)"))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_payments_recorded_by_id"))
    conn.execute(sa.text(
        "DROP INDEX IF EXISTS ix_payment_recon_decided_by_id"))
    conn.execute(sa.text(
        "ALTER TABLE payments DROP COLUMN IF EXISTS recorded_by_id"))
    conn.execute(sa.text(
        "ALTER TABLE payment_reconciliations "
        "DROP COLUMN IF EXISTS decided_by_id"))
