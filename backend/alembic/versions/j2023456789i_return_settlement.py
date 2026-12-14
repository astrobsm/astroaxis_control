"""A return is settled against what the customer owes, not refunded by default.

WHAT WAS WRONG
==============
`returned_stock.refund_status` was set to the string 'pending' at creation and
never decided by anybody. The returns screen counted those rows and reported
"Pending Refunds", so the business was looking at an obligation to pay money
back that nobody had agreed to and, in most cases, that does not exist: the
customer had not paid for the goods in the first place.

Worse, the accounting entry for a return was only posted when a refund amount
had been typed in. Every return on the live system carries 0.00, so none of
them reversed any revenue and none of them credited the customer's receivable.
The goods came back, the stock was restored, and the customer stayed invoiced
for them.

WHAT A RETURN ACTUALLY IS
=========================
Money follows the goods. If the customer has not paid for what came back, the
right answer is to reduce what they owe. A refund is only owed when the money
is already in the business, and even then the usual settlement in this trade is
a credit the customer spends on their next order rather than cash going out.

So a return's value is applied in this order:

    1. the order the goods were sold on, up to its outstanding balance
    2. that customer's other open orders, oldest first
    3. whatever is left becomes a credit on account

A cash refund is never automatic. It is a separate, explicit decision.

WHY THE VALUE IS CAPTURED, NOT LOOKED UP
========================================
`unit_price` is copied from the sales order line onto the return, the same way
`sales_order_lines.unit_cost` is snapshotted when a sale is made. A return
valued from today's price list would restate a settlement every time somebody
edits a price, and two people reading the same return a month apart would see
different numbers.

IDENTITY IS A USER ID, NEVER A NAME
===================================
`processed_by` was filled by matching a staff record whose first and last name
concatenated equalled the user's `full_name`. Any difference in spelling,
spacing or a middle name left it NULL -- which is why the live returns show
nobody recorded them -- and two staff sharing a name resolved to an arbitrary
one. An audit field cannot be a string match, so `recorded_by_user_id` holds
the real user, and `recorded_by_name` keeps the name as it read at the time,
because people change their names and a historic record should not.

NOTHING HERE REWRITES HISTORY
=============================
The returns already on the system are marked 'needs_review' and left otherwise
untouched. Their stored `refund_status` is not edited: it is simply no longer
what any screen counts. A person attaches each one to the order it came from,
and only then does anything move.

Revision ID: j2023456789i
Revises: i2023456789h
"""
from alembic import op

revision = 'j2023456789i'
down_revision = 'i2023456789h'
branch_labels = None
depends_on = None


def upgrade():
    for ddl in (
        # --- what came back, and what it was worth -----------------------
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  sales_order_line_id UUID REFERENCES sales_order_lines(id)",
        # Snapshotted from the order line, never read from the price list.
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  unit_price NUMERIC(18,6)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  return_value NUMERIC(18,2)",

        # --- who recorded it ---------------------------------------------
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  recorded_by_user_id UUID REFERENCES users(id)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  recorded_by_name VARCHAR(255)",

        # --- where it stands ----------------------------------------------
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  settlement_status VARCHAR(32) NOT NULL DEFAULT 'needs_review'",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  settled_at TIMESTAMPTZ",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_approved_by UUID REFERENCES users(id)",
        "ALTER TABLE returned_stock ADD COLUMN IF NOT EXISTS "
        "  refund_approved_reason TEXT",
    ):
        op.execute(ddl)

    op.execute("""
        ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS
            ck_return_settlement_status
    """)
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_return_settlement_status
        CHECK (settlement_status IN
            ('needs_review','settled','refund_approved','refund_paid','void'))
    """)

    # A settled return has to know what it was worth. Without this a return can
    # be called settled while carrying no value, which is the exact state the
    # live rows are in today.
    op.execute("""
        ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS
            ck_return_settled_has_value
    """)
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_return_settled_has_value
        CHECK (settlement_status = 'needs_review'
               OR settlement_status = 'void'
               OR (return_value IS NOT NULL AND customer_id IS NOT NULL))
        NOT VALID
    """)

    # A cash refund is a decision somebody makes and signs for.
    op.execute("""
        ALTER TABLE returned_stock DROP CONSTRAINT IF EXISTS
            ck_return_refund_is_approved
    """)
    op.execute("""
        ALTER TABLE returned_stock ADD CONSTRAINT ck_return_refund_is_approved
        CHECK (settlement_status NOT IN ('refund_approved','refund_paid')
               OR (refund_approved_by IS NOT NULL
                   AND refund_approved_reason IS NOT NULL))
        NOT VALID
    """)

    # --- where each return's value went ----------------------------------
    #
    # One row per allocation. A NULL sales_order_id means the money had nowhere
    # left to go and sits as a credit on the customer's account. Read rather
    # than stored on the order: a balance kept on sales_orders would need
    # maintaining every time anything changed and would be wrong the first time
    # somebody forgot.
    op.execute("""
        CREATE TABLE IF NOT EXISTS return_credits (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            return_id UUID NOT NULL REFERENCES returned_stock(id),
            customer_id UUID NOT NULL REFERENCES customers(id),
            sales_order_id UUID REFERENCES sales_orders(id),
            amount NUMERIC(18,2) NOT NULL,
            note TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            created_by UUID REFERENCES users(id),
            created_by_name VARCHAR(255),
            reversed_at TIMESTAMPTZ,
            reversed_by UUID REFERENCES users(id),
            reversal_reason TEXT,

            CONSTRAINT ck_return_credit_amount CHECK (amount > 0),
            -- A reversal is an event with a reason, not a quiet nulling.
            CONSTRAINT ck_return_credit_reversal CHECK (
                reversed_at IS NULL
                OR (reversed_by IS NOT NULL AND reversal_reason IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_return_credits_order "
               "ON return_credits (sales_order_id) "
               "WHERE reversed_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_return_credits_customer "
               "ON return_credits (customer_id) WHERE reversed_at IS NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_return_credits_return "
               "ON return_credits (return_id)")

    # Append-only, like every other record in this system that money is read
    # from. A credit that can be edited in place is a credit nobody can audit;
    # withdrawing one is a reversal, which leaves both facts visible.
    op.execute("""
        CREATE OR REPLACE FUNCTION return_credits_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION
                    'return_credits is append-only: reverse the credit instead';
            END IF;
            -- The reversal fields are the only ones that may ever change.
            IF (NEW.return_id, NEW.customer_id, NEW.sales_order_id, NEW.amount,
                NEW.created_at, NEW.created_by)
               IS DISTINCT FROM
               (OLD.return_id, OLD.customer_id, OLD.sales_order_id, OLD.amount,
                OLD.created_at, OLD.created_by) THEN
                RAISE EXCEPTION
                    'return_credits is append-only: only a reversal may be written';
            END IF;
            IF OLD.reversed_at IS NOT NULL THEN
                RAISE EXCEPTION 'this credit was already reversed';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS trg_return_credits_append_only "
               "ON return_credits")
    op.execute("""
        CREATE TRIGGER trg_return_credits_append_only
        BEFORE UPDATE OR DELETE ON return_credits
        FOR EACH ROW EXECUTE FUNCTION return_credits_append_only()
    """)

    # ONE definition of "credits applied to this order". The debt module and
    # the settlement waterfall both read it, so they cannot drift apart -- and
    # they must not, because one decides what to chase the customer for and the
    # other decides how much of a return is still unapplied.
    op.execute("""
        CREATE OR REPLACE VIEW order_credit_totals AS
        SELECT sales_order_id, SUM(amount) AS credited
          FROM return_credits
         WHERE reversed_at IS NULL AND sales_order_id IS NOT NULL
         GROUP BY sales_order_id
    """)

    # Everything already on the system predates any of this and nobody has
    # looked at it yet. Say so, rather than inventing a settlement for it.
    op.execute("""
        UPDATE returned_stock SET settlement_status = 'needs_review'
         WHERE settlement_status IS NULL
    """)


def downgrade():
    op.execute("DROP VIEW IF EXISTS order_credit_totals")
    op.execute("DROP TRIGGER IF EXISTS trg_return_credits_append_only "
               "ON return_credits")
    op.execute("DROP FUNCTION IF EXISTS return_credits_append_only()")
    op.execute("DROP TABLE IF EXISTS return_credits")
    for col in ("sales_order_line_id", "unit_price", "return_value",
                "recorded_by_user_id", "recorded_by_name",
                "settlement_status", "settled_at",
                "refund_approved_by", "refund_approved_reason"):
        op.execute(f"ALTER TABLE returned_stock DROP COLUMN IF EXISTS {col}")
