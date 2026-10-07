"""Move the business WhatsApp number to 0916 615 8640.

WHY A MIGRATION AND NOT AN UPDATE BY HAND
=========================================
`x1023456789w` has already run everywhere, and its INSERT carries
ON CONFLICT DO NOTHING, so correcting the constant in that file changes
nothing on a database that has already seen it. Editing production directly
would leave the two out of step: a fresh clone would seed one number and the
live system would hold another, and the difference would only surface as
customer messages being dropped as "our own".

GUARDED, NOT BLIND
==================
The UPDATE matches on the old value. If somebody has since set the number
deliberately -- or this runs twice -- it does nothing rather than stamping
over a decision made later. A migration that overwrites whatever it finds is
indistinguishable from one that corrupts it.
"""
from alembic import op

revision = 'y1023456789x'
down_revision = 'x1023456789w'
branch_labels = None
depends_on = None

OLD = '2349028724839'
NEW = '2349166158640'


def upgrade():
    op.execute(f"""
        UPDATE app_settings
           SET value = '{NEW}'
         WHERE key = 'COMPANY_WHATSAPP_NUMBER'
           AND value = '{OLD}'
    """)
    # A database that somehow never received the seed still needs the row:
    # without it, every inbound message is treated as coming from a customer,
    # including the company's own echoes.
    op.execute(f"""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES ('COMPANY_WHATSAPP_NUMBER', '{NEW}', 'STRING',
                'The business WhatsApp number, normalised. Messages arriving from this number are the company''s own and are not treated as a customer writing in.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute(f"""
        UPDATE app_settings
           SET value = '{OLD}'
         WHERE key = 'COMPANY_WHATSAPP_NUMBER'
           AND value = '{NEW}'
    """)
