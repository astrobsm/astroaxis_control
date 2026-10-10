"""Production order status is lower case, because it always was.

WHAT WENT WRONG
===============
`a2023456789z` upper-cased every status and added a CHECK that only allowed
upper-case values. The production module this table has always belonged to
writes lower case and compares on it literally -- `order.status != 'planned'`
in half a dozen places, and a Pydantic pattern of
`^(planned|in_progress|completed|cancelled)$`.

So two things broke at once: every new order was refused by the CHECK, and
the one pre-existing row was upper-cased out of reach of the comparisons
that drive its lifecycle.

The convention was not wrong, the change was. Lower case wins because it is
what the larger body of code already speaks, and a new module does not get
to rename the vocabulary of the one it is joining.

CASE-INSENSITIVE ON PURPOSE
===========================
The CHECK compares `lower(status)` rather than the raw value, and a trigger
normalises on write. Between them an upper-case value can neither be stored
nor cause a refusal, so the mistake above cannot repeat from either
direction -- including from rows written by the newer service before this
migration lands.
"""
from alembic import op

revision = 'b2023456789a'
down_revision = 'a2023456789z'
branch_labels = None
depends_on = None

# planned/in_progress/completed/cancelled are the module's originals.
# draft/approved are the two states the order lifecycle added.
ALLOWED = ('draft', 'planned', 'approved', 'in_progress', 'completed',
           'cancelled')


def upgrade():
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_status")

    op.execute("UPDATE production_orders SET status = lower(trim(status))")

    values = ", ".join("'%s'" % v for v in ALLOWED)
    op.execute(f"""
        ALTER TABLE production_orders ADD CONSTRAINT ck_production_status
            CHECK (lower(status) IN ({values})) NOT VALID
    """)

    # Normalised on write so one spelling reaches the column whatever the
    # caller sends. Cheaper than auditing every INSERT in the module, and it
    # cannot be forgotten by the next one somebody adds.
    op.execute("""
        CREATE OR REPLACE FUNCTION trg_production_status_lower()
        RETURNS TRIGGER AS $$
        BEGIN
            IF NEW.status IS NOT NULL THEN
                NEW.status := lower(trim(NEW.status));
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS production_status_lower "
               "ON production_orders")
    op.execute("""
        CREATE TRIGGER production_status_lower
            BEFORE INSERT OR UPDATE ON production_orders
            FOR EACH ROW EXECUTE FUNCTION trg_production_status_lower()
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS production_status_lower "
               "ON production_orders")
    op.execute("DROP FUNCTION IF EXISTS trg_production_status_lower()")
    op.execute("ALTER TABLE production_orders DROP CONSTRAINT IF EXISTS "
               "ck_production_status")
