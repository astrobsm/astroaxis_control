"""How each product is treated for VAT, and the rate behind it.

WHY THIS MATTERS MORE THAN IT LOOKS
===================================
Under the Nigeria Tax Act 2025 medical and pharmaceutical products are
ZERO-RATED, not exempt. The two produce the same number on a customer's
invoice -- nothing -- and a completely different number for the company:

    exempt       0% charged, input VAT on related costs NOT recoverable
    zero-rated   0% charged, input VAT on related costs FULLY recoverable

A wound-care manufacturer buying raw materials and packaging at 7.5% is
therefore entitled to reclaim that VAT, and the difference between the two
treatments is real money every month. The system had no way to say which a
product was, so the question could not even be asked.

NOTHING IS CLASSIFIED BY DEFAULT
================================
`vat_treatment` is left NULL on every existing product rather than defaulted
to anything. A default would be a guess wearing the appearance of a decision,
and for the one treatment that matters here it would be a guess about tax law.
Unclassified products behave exactly as they do today -- no VAT charged -- and
the screens say plainly that they are unclassified rather than implying a nil
rate was chosen.

THE RATE IS NOT TRUSTED UNTIL SOMEBODY SIGNS FOR IT
===================================================
`vat_configs` mirrors `payroll_rate_configs` deliberately, including the
confirmation gate. The seeded 7.5% is what the research says the standard rate
is; it is marked unconfirmed, and it stays that way until an accountant puts
their name against it. The same reasoning as payroll: a rate nobody checked
produces plausible figures that are wrong, and plausible-but-wrong is the
expensive kind.

THE AUTHORITY IS NOW THE NRS
============================
FIRS became the Nigeria Revenue Service. The existing `firs_reference` column
on `vat_returns` is left alone -- renaming a column that already holds filed
references would break the record of what was submitted and under what number.
New text says NRS.

Revision ID: n2023456789m
Revises: m2023456789l
"""
from alembic import op

revision = 'n2023456789m'
down_revision = 'm2023456789l'
branch_labels = None
depends_on = None


TREATMENTS = "('ZERO_RATED','STANDARD','EXEMPT','OUT_OF_SCOPE')"


def upgrade():
    # --- the rate, with the same gate payroll rates have -----------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS vat_configs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name VARCHAR(255) NOT NULL,
            effective_from DATE NOT NULL,
            effective_to DATE,
            standard_rate NUMERIC(6,3) NOT NULL,
            is_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
            confirmed_by VARCHAR(255),
            confirmed_at TIMESTAMPTZ,
            source_reference VARCHAR(255),
            notes TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_vat_rate_sane CHECK (
                standard_rate >= 0 AND standard_rate <= 100),
            -- A confirmation is a name and a time together, or neither.
            CONSTRAINT ck_vat_confirmation CHECK (
                is_confirmed = FALSE
                OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL))
        )
    """)

    # --- how each product is treated --------------------------------------
    op.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS "
               "  vat_treatment VARCHAR(16)")
    op.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS "
               "  vat_treatment_basis VARCHAR(255)")
    op.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS "
               "  vat_classified_by VARCHAR(255)")
    op.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS "
               "  vat_classified_at TIMESTAMPTZ")

    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS "
               "ck_product_vat_treatment")
    op.execute(f"""
        ALTER TABLE products ADD CONSTRAINT ck_product_vat_treatment
        CHECK (vat_treatment IS NULL OR vat_treatment IN {TREATMENTS})
    """)

    # A classification says which law it rests on and who decided. Without
    # that it is somebody's recollection, and the whole point of zero-rating
    # is that it has to survive being questioned.
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS "
               "ck_product_vat_classified_properly")
    op.execute("""
        ALTER TABLE products ADD CONSTRAINT ck_product_vat_classified_properly
        CHECK (vat_treatment IS NULL
               OR (vat_treatment_basis IS NOT NULL
                   AND vat_classified_by IS NOT NULL))
        NOT VALID
    """)

    # --- input VAT has to be attributable to a document -------------------
    op.execute("ALTER TABLE purchase_invoices ADD COLUMN IF NOT EXISTS "
               "  vat_recoverable BOOLEAN NOT NULL DEFAULT TRUE")
    op.execute("ALTER TABLE purchase_invoices ADD COLUMN IF NOT EXISTS "
               "  recorded_by VARCHAR(255)")
    op.execute("ALTER TABLE purchase_invoices ADD COLUMN IF NOT EXISTS "
               "  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()")

    # Input VAT claimed with no invoice number behind it is the first thing an
    # audit removes, so it cannot be entered that way.
    op.execute("ALTER TABLE purchase_invoices DROP CONSTRAINT IF EXISTS "
               "ck_purchase_vat_needs_document")
    op.execute("""
        ALTER TABLE purchase_invoices ADD CONSTRAINT
            ck_purchase_vat_needs_document
        CHECK (COALESCE(tax_amount, 0) = 0
               OR (invoice_number IS NOT NULL AND invoice_date IS NOT NULL))
        NOT VALID
    """)

    op.execute("CREATE INDEX IF NOT EXISTS ix_purchase_invoices_date "
               "ON purchase_invoices (invoice_date)")

    # --- seed the rate, unverified ----------------------------------------
    #
    # 7.5% is what the standard rate is understood to be. It is seeded so that
    # somebody can see and check it, NOT so that it can be used: is_confirmed
    # stays false and the service refuses to charge VAT from an unconfirmed
    # configuration.
    op.execute("""
        INSERT INTO vat_configs
            (name, effective_from, standard_rate, is_confirmed, notes)
        SELECT 'Nigeria VAT (UNVERIFIED - review before use)',
               DATE '2026-01-01', 7.500, FALSE,
               'Standard rate understood to be 7.5%. Medical and '
               'pharmaceutical products are understood to be ZERO-RATED '
               'under the Nigeria Tax Act 2025, which means input VAT on '
               'related costs is recoverable. NOT verified against the Act '
               '-- an accountant must confirm before any VAT is charged or '
               'reclaimed.'
         WHERE NOT EXISTS (SELECT 1 FROM vat_configs)
    """)


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_purchase_invoices_date")
    op.execute("ALTER TABLE purchase_invoices DROP CONSTRAINT IF EXISTS "
               "ck_purchase_vat_needs_document")
    for col in ("vat_recoverable", "recorded_by"):
        op.execute(
            f"ALTER TABLE purchase_invoices DROP COLUMN IF EXISTS {col}")
    for c in ("ck_product_vat_classified_properly", "ck_product_vat_treatment"):
        op.execute(f"ALTER TABLE products DROP CONSTRAINT IF EXISTS {c}")
    for col in ("vat_treatment", "vat_treatment_basis", "vat_classified_by",
                "vat_classified_at"):
        op.execute(f"ALTER TABLE products DROP COLUMN IF EXISTS {col}")
    op.execute("DROP TABLE IF EXISTS vat_configs")
