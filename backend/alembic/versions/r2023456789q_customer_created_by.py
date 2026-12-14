"""Record who registered a customer.

`customers` has carried a `created_at` since the first schema but never a
`created_by`, so the book could say WHEN a record appeared and never WHO put
it there. With 108 customers, 29 of them duplicates of each other, that is the
one question nobody could answer -- and the one that would say whether the
duplicates come from one person's habit or from everybody working without a
search box.

NOTHING IS BACKFILLED. The fact was not captured, so there is no honest source
to recover it from: the audit log holds 583 rows and every one of them is an
authentication event, and `sales_orders.created_by` is NULL on all 254 orders.
Guessing from who raised a customer's first order would produce a name that
looks like a record and is not one. Existing rows stay NULL and the screen
says "not recorded" rather than inventing an answer.

Nullable forever, for the same reason: a NOT NULL column would force a
backfill, and the only value available to backfill with would be a fiction.

Revision ID: r2023456789q
Revises: q2023456789p
"""
from alembic import op
import sqlalchemy as sa

revision = 'r2023456789q'
down_revision = 'q2023456789p'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # IF NOT EXISTS: the same additive statement must be safe to re-run, and
    # the test database is shared by files that build `customers` themselves.
    conn.execute(sa.text(
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS created_by UUID"))

    # The foreign key is added separately and tolerantly: `users` exists in
    # production but a cut-down test schema may not carry it, and failing the
    # whole migration over a convenience constraint would be the wrong trade.
    exists = conn.execute(sa.text("""
        SELECT 1 FROM information_schema.table_constraints
         WHERE table_name = 'customers' AND constraint_name = 'fk_customers_created_by'
    """)).first()
    if not exists and conn.execute(sa.text(
            "SELECT to_regclass('public.users') IS NOT NULL")).scalar():
        conn.execute(sa.text("""
            ALTER TABLE customers
              ADD CONSTRAINT fk_customers_created_by
              FOREIGN KEY (created_by) REFERENCES users(id)
        """))

    # Finding every customer one person registered is the question this column
    # exists to answer, so it is indexed for it.
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_customers_created_by "
        "ON customers (created_by)"))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_customers_created_by"))
    conn.execute(sa.text(
        "ALTER TABLE customers DROP CONSTRAINT IF EXISTS fk_customers_created_by"))
    conn.execute(sa.text(
        "ALTER TABLE customers DROP COLUMN IF EXISTS created_by"))
