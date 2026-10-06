"""The company's own WhatsApp number, and the switches around it.

WHY THE SYSTEM HAS TO KNOW ITS OWN NUMBER
=========================================
Meta's webhook delivers messages sent FROM the business number as well as
messages sent TO it -- a reply typed by a member of staff in the WhatsApp app
on the office phone arrives back here looking like inbound traffic. Without
knowing its own number, this system would file that as the customer speaking,
show it in the transcript attributed to them, and quite possibly have the AI
answer the company's own sales rep.

So COMPANY_WHATSAPP_NUMBER is not decoration. It is the thing that lets an
echo be recognised as an echo.

THE NUMBER IS NOT THE CREDENTIAL
================================
Meta issues a `phone_number_id` for a number during onboarding, and that id,
not the number, is what the API is called with. The number is stored here for
identity; the id lives in the environment beside the access token, because it
is paired with a secret and belongs where secrets are kept.
"""
from alembic import op

revision = 'x1023456789w'
down_revision = 'w1023456789v'
branch_labels = None
depends_on = None

# Normalised the way `messaging.normalise_msisdn` normalises everything else,
# so a comparison against an inbound `from` field matches without special
# cases: country code, no plus, no leading zero.
COMPANY_NUMBER = '2349028724839'


def upgrade():
    op.execute(f"""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES
          ('COMPANY_WHATSAPP_NUMBER', '{COMPANY_NUMBER}', 'STRING',
           'The business WhatsApp number, normalised. Messages arriving from this number are the company''s own and are not treated as a customer writing in.'),
          ('WHATSAPP_SIGNATURE_REQUIRED', 'true', 'BOOLEAN',
           'Refuse inbound WhatsApp callbacks that are not signed by Meta. Turning this off accepts anything that knows the webhook URL.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('COMPANY_WHATSAPP_NUMBER','WHATSAPP_SIGNATURE_REQUIRED')")
