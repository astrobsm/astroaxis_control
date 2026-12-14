"""Clinical product information for the people who have to answer for it.

WHY THIS IS NOT JUST A LONGER DESCRIPTION FIELD
===============================================
A marketer standing in front of a wound care nurse is asked what is in the
product, whether it can go on a dry wound, what happens with an iodine
allergy, and how often it is changed. Until now the app answered with a price
list. The clinical facts lived in a PDF on somebody's laptop.

Putting them in the app is not a convenience. Statements a representative
makes about a medical device are product claims, and a claim that does not
match the approved product information is a regulatory problem whoever says
it. So this content is versioned, approved, and read-only to the people who
present it -- the same treatment any controlled document gets.

CONTRAINDICATIONS ARE NOT A PARAGRAPH
=====================================
`contraindications` is a separate column from `precautions`, and both are
separate from the prose. WoundCare Honey Gauze must not go on a dry wound
without Hera Gel underneath, and in the source document that sentence sits
mid-paragraph between two marketing claims. A field that can be rendered
unmissably is the difference between a representative who repeats it and one
who never saw it.

FAQs ARE A SEPARATE TABLE BECAUSE THEY ARE SEARCHED, NOT READ
=============================================================
Nobody in a clinic reads a dossier front to back. They are asked a question
and have seconds to answer it. Questions and answers are rows so they can be
searched, ranked and counted -- and so the questions actually being asked can
be seen later.

Revision ID: p2023456789o
Revises: o2023456789n
"""
from alembic import op

revision = 'p2023456789o'
down_revision = 'o2023456789n'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS clinical_dossiers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            code VARCHAR(64) UNIQUE NOT NULL,
            product_name VARCHAR(255) NOT NULL,
            strapline VARCHAR(255),
            overview TEXT NOT NULL,

            -- Structured rather than prose so each can be rendered on its
            -- own. A representative needs the precautions without reading
            -- the benefits first.
            composition JSONB NOT NULL DEFAULT '[]'::jsonb,
            mechanism JSONB NOT NULL DEFAULT '[]'::jsonb,
            indications JSONB NOT NULL DEFAULT '[]'::jsonb,
            how_to_use JSONB NOT NULL DEFAULT '[]'::jsonb,
            precautions JSONB NOT NULL DEFAULT '[]'::jsonb,
            -- Kept apart from precautions: these are the ones where being
            -- wrong harms a patient.
            contraindications JSONB NOT NULL DEFAULT '[]'::jsonb,
            storage JSONB NOT NULL DEFAULT '[]'::jsonb,
            evidence JSONB NOT NULL DEFAULT '[]'::jsonb,

            version VARCHAR(16) NOT NULL DEFAULT '1.0',
            status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
            source_document VARCHAR(255),
            approved_by VARCHAR(255),
            approved_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_dossier_status CHECK (
                status IN ('DRAFT', 'APPROVED', 'WITHDRAWN')),
            -- An approved claim carries the name of whoever approved it.
            CONSTRAINT ck_dossier_approval CHECK (
                status <> 'APPROVED'
                OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
        )
    """)

    # Which actual products a dossier speaks for. One dossier covers several
    # SKUs -- Hera Wound Gel comes in 40g and 100g and the clinical facts do
    # not differ by tube size.
    op.execute("""
        CREATE TABLE IF NOT EXISTS clinical_dossier_products (
            dossier_id UUID NOT NULL REFERENCES clinical_dossiers(id)
                ON DELETE CASCADE,
            product_id UUID NOT NULL REFERENCES products(id),
            PRIMARY KEY (dossier_id, product_id)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_dossier_products_product "
               "ON clinical_dossier_products (product_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS clinical_faqs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            dossier_id UUID REFERENCES clinical_dossiers(id) ON DELETE CASCADE,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            sequence INTEGER NOT NULL DEFAULT 0,
            -- Counted so the questions actually being asked in the field can
            -- be seen, and the answers improved where they are weak.
            asked_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_clinical_faqs_dossier "
               "ON clinical_faqs (dossier_id, sequence)")
    # Free-text search across both question and answer: in a clinic somebody
    # types a word, not a question.
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_clinical_faqs_search
            ON clinical_faqs USING gin (
                to_tsvector('english', question || ' ' || answer))
    """)

    # Teaching material a representative presents: the seminar, the dressing
    # procedure, wound assessment. Structured as sections so it can be shown
    # a screen at a time rather than handed over as a file.
    op.execute("""
        CREATE TABLE IF NOT EXISTS clinical_resources (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            code VARCHAR(64) UNIQUE NOT NULL,
            title VARCHAR(255) NOT NULL,
            kind VARCHAR(32) NOT NULL,
            summary TEXT,
            sections JSONB NOT NULL DEFAULT '[]'::jsonb,
            references_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            version VARCHAR(16) NOT NULL DEFAULT '1.0',
            status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
            source_document VARCHAR(255),
            approved_by VARCHAR(255),
            approved_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_resource_status CHECK (
                status IN ('DRAFT', 'APPROVED', 'WITHDRAWN')),
            CONSTRAINT ck_resource_approval CHECK (
                status <> 'APPROVED'
                OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
        )
    """)


def downgrade():
    op.execute("DROP TABLE IF EXISTS clinical_resources")
    op.execute("DROP TABLE IF EXISTS clinical_faqs")
    op.execute("DROP TABLE IF EXISTS clinical_dossier_products")
    op.execute("DROP TABLE IF EXISTS clinical_dossiers")
