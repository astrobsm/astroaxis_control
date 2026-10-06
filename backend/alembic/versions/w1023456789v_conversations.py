"""Two-way conversations, with a human able to take the wheel at any moment.

WHY A CONVERSATION IS NOT A LIST OF MESSAGES
============================================
`outbound_messages` is an outbox: it answers "what did we send, why, and did
it arrive". It cannot answer "who is talking to this customer right now",
and that is the question that matters the moment a real person is on the
other end of the line.

A conversation is a thing with ONE party speaking for the company at a time.
That is the whole design. `handling` says who holds the wheel:

    AI      the agent may reply
    HUMAN   a named member of staff has taken over; the AI must stay silent
    PAUSED  nobody replies automatically; the thread is parked

TAKEOVER IS INSTANT AND UNCONDITIONAL
=====================================
Staff can seize a conversation at any moment, including while the AI is
mid-sentence. This is enforced by WHERE the check happens, not by hoping:
`conversations.may_ai_reply` takes a row lock and re-reads `handling` at the
instant of sending, after the reply has been composed. A takeover that lands
while the model is still generating wins, and the composed reply is thrown
away. Checking at the start of generation would leave a window in which the
AI talks over a human who has already stepped in, in front of the customer.

HANDBACK IS DELIBERATE
======================
The AI does not resume because staff went quiet for a while. A thread stays
HUMAN until somebody hands it back on purpose. The failure mode of the other
choice is an AI interrupting a live price negotiation because the sales rep
took a lunch break, and that failure is visible to the customer.

ONE OPEN THREAD PER NUMBER
==========================
A partial unique index allows exactly one OPEN conversation per
(channel, peer_address). Two open threads to one phone number means two
agents answering the same person without seeing each other, which reads to
the customer as a company that does not talk to itself.
"""
from alembic import op

revision = 'w1023456789v'
down_revision = 'v1023456789u'
branch_labels = None
depends_on = None


def upgrade():
    # ---- the thread --------------------------------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

            -- Nullable on purpose: somebody messages the company before
            -- anybody knows who they are. Identifying them later is an
            -- UPDATE, not a reason to refuse the message.
            customer_id UUID REFERENCES customers(id) ON DELETE SET NULL,

            channel VARCHAR(16) NOT NULL,
            peer_address VARCHAR(160) NOT NULL,
            display_name VARCHAR(255),

            handling VARCHAR(16) NOT NULL DEFAULT 'AI',
            assigned_to UUID REFERENCES users(id),
            assigned_to_name VARCHAR(255),

            status VARCHAR(16) NOT NULL DEFAULT 'OPEN',

            -- Denormalised deliberately: the inbox list sorts and filters on
            -- these on every refresh, and recomputing them from the message
            -- table turns the list into a scan.
            last_inbound_at TIMESTAMPTZ,
            last_outbound_at TIMESTAMPTZ,
            last_message_at TIMESTAMPTZ,
            unread_count INTEGER NOT NULL DEFAULT 0,

            closed_at TIMESTAMPTZ,
            closed_by UUID REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT ck_conv_channel CHECK (channel IN
                ('WHATSAPP','SMS','EMAIL')),
            CONSTRAINT ck_conv_handling CHECK (handling IN
                ('AI','HUMAN','PAUSED')),
            CONSTRAINT ck_conv_status CHECK (status IN ('OPEN','CLOSED')),

            -- A thread held by a human names that human. "Somebody is
            -- handling it" is not an answer anyone can act on.
            CONSTRAINT ck_conv_assigned CHECK (
                handling <> 'HUMAN' OR assigned_to IS NOT NULL),
            CONSTRAINT ck_conv_closed CHECK (
                status <> 'CLOSED' OR closed_at IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_conv_one_open
            ON conversations (channel, peer_address)
         WHERE status = 'OPEN'
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_conv_inbox "
               "ON conversations (status, last_message_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_conv_mine "
               "ON conversations (assigned_to, last_message_at DESC) "
               "WHERE status = 'OPEN'")
    op.execute("CREATE INDEX IF NOT EXISTS ix_conv_customer "
               "ON conversations (customer_id, last_message_at DESC) "
               "WHERE customer_id IS NOT NULL")

    # ---- what was actually said -------------------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversation_messages (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            conversation_id UUID NOT NULL
                REFERENCES conversations(id) ON DELETE CASCADE,

            direction VARCHAR(8) NOT NULL,

            -- WHO said it, kept separate from direction. "Outbound" does not
            -- distinguish the agent from the sales rep, and after the fact
            -- that distinction is the first thing anybody asks about.
            author_kind VARCHAR(16) NOT NULL,
            author_id UUID REFERENCES users(id),
            author_name VARCHAR(255),

            body TEXT NOT NULL,
            media_url TEXT,

            -- The provider's own id, so a redelivered webhook is recognised
            -- rather than shown to staff as the customer repeating himself.
            provider_message_id VARCHAR(160) UNIQUE,
            outbound_message_id UUID REFERENCES outbound_messages(id),

            delivery_status VARCHAR(16),
            failed_reason TEXT,

            -- What produced an AI message, recorded at the time. The model
            -- behind the agent will change, and "which one said this" stops
            -- being answerable the moment it does.
            ai_model VARCHAR(80),
            ai_prompt_version VARCHAR(40),

            sent_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_cmsg_direction CHECK (direction IN
                ('INBOUND','OUTBOUND')),
            CONSTRAINT ck_cmsg_author CHECK (author_kind IN
                ('CUSTOMER','AI','STAFF','SYSTEM')),
            -- Direction and author have to agree. An INBOUND message authored
            -- by STAFF is a bug that would otherwise sit in the transcript
            -- looking like the customer said it.
            CONSTRAINT ck_cmsg_agreement CHECK (
                (direction = 'INBOUND' AND author_kind = 'CUSTOMER')
                OR (direction = 'OUTBOUND'
                    AND author_kind IN ('AI','STAFF','SYSTEM'))),
            CONSTRAINT ck_cmsg_staff_named CHECK (
                author_kind <> 'STAFF' OR author_id IS NOT NULL),
            CONSTRAINT ck_cmsg_body CHECK (length(trim(body)) > 0)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_cmsg_thread "
               "ON conversation_messages (conversation_id, created_at)")

    # The transcript is the record of what a customer was told. Delivery
    # status may be updated as the provider reports it; nothing may be
    # unsaid.
    op.execute("""
        CREATE OR REPLACE FUNCTION trg_no_delete_conversation_messages()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
              'conversation_messages is append-only: it is the record of what the customer was told';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        DROP TRIGGER IF EXISTS no_delete_conversation_messages
            ON conversation_messages
    """)
    op.execute("""
        CREATE TRIGGER no_delete_conversation_messages
            BEFORE DELETE ON conversation_messages
            FOR EACH ROW EXECUTE FUNCTION
                trg_no_delete_conversation_messages()
    """)

    # ---- who took the wheel, when, and why --------------------------------
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversation_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            conversation_id UUID NOT NULL
                REFERENCES conversations(id) ON DELETE CASCADE,

            event VARCHAR(24) NOT NULL,
            from_handling VARCHAR(16),
            to_handling VARCHAR(16),

            actor_id UUID REFERENCES users(id),
            actor_name VARCHAR(255),
            reason TEXT,

            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

            CONSTRAINT ck_cevent_event CHECK (event IN
                ('OPENED','TAKEOVER','HANDBACK','ASSIGNED','PAUSED',
                 'RESUMED','CLOSED','REOPENED','IDENTIFIED','AI_SUPPRESSED'))
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_cevent_thread "
               "ON conversation_events (conversation_id, created_at)")
    op.execute("""
        CREATE OR REPLACE FUNCTION trg_no_delete_conversation_events()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
              'conversation_events is append-only: it is the record of who was answering this customer';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS no_delete_conversation_events "
               "ON conversation_events")
    op.execute("""
        CREATE TRIGGER no_delete_conversation_events
            BEFORE DELETE ON conversation_events
            FOR EACH ROW EXECUTE FUNCTION
                trg_no_delete_conversation_events()
    """)

    # ---- settings this module reads ---------------------------------------
    # Every one of them off. The agent does not start answering customers
    # because a migration ran.
    op.execute("""
        INSERT INTO app_settings (key, value, value_type, description)
        VALUES
          ('AI_AGENT_ENABLED', 'false', 'BOOLEAN',
           'Whether the AI agent may reply to customers at all. Off means every conversation waits for a human.'),
          ('AI_AGENT_AUTO_TAKEOVER_ON_KEYWORD', 'true', 'BOOLEAN',
           'Hand a conversation to staff automatically when the customer asks for a person, complains, or mentions a refund.'),
          ('AI_AGENT_QUIET_HOURS', '21:00-07:00', 'STRING',
           'The agent does not start conversations during these hours. Replies to a customer who messaged first are always allowed.'),
          ('CONVERSATION_IDLE_CLOSE_DAYS', '14', 'INTEGER',
           'Close a conversation with no messages for this many days. It reopens by itself if the customer writes again.')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN "
               "('AI_AGENT_ENABLED','AI_AGENT_AUTO_TAKEOVER_ON_KEYWORD',"
               " 'AI_AGENT_QUIET_HOURS','CONVERSATION_IDLE_CLOSE_DAYS')")
    op.execute("DROP TABLE IF EXISTS conversation_events CASCADE")
    op.execute("DROP TABLE IF EXISTS conversation_messages CASCADE")
    op.execute("DROP TABLE IF EXISTS conversations CASCADE")
    op.execute("DROP FUNCTION IF EXISTS trg_no_delete_conversation_events()")
    op.execute("DROP FUNCTION IF EXISTS trg_no_delete_conversation_messages()")
