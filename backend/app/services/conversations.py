"""Two-way conversations where a human can take the wheel mid-sentence.

THE ONE RULE THIS MODULE EXISTS TO ENFORCE
==========================================
**The AI checks whether it is still allowed to speak at the instant of
sending, not when it started composing.**

`may_ai_reply` takes `FOR UPDATE` on the conversation row and re-reads
`handling`. `post_ai_reply` calls it inside the same transaction as the
INSERT, so a takeover that lands while the model was generating wins and the
composed reply is discarded unsent.

The tempting alternative -- check once, generate, send -- leaves a window of
exactly the length of a model call in which a sales rep takes over, starts
typing, and the AI's earlier thought arrives on top of theirs. The customer
sees the company talking over itself. That window is why the check lives
where it does, and why it is a lock and not a read.

HANDBACK IS NEVER AUTOMATIC
===========================
Nothing in here returns a thread to the AI on a timer. A rep who steps away
mid-negotiation has not finished; silence is not consent. `hand_back` is an
explicit act by a named person, recorded with a reason.

WHAT STAFF TYPING MEANS
=======================
If a member of staff sends a message into a thread the AI is holding, that
IS a takeover and is recorded as one. Asking them to press "take over" first
and then type would mean the AI could answer in between -- the click and the
message would be two separate moments, and the customer lives in the gap.

THE 24-HOUR WINDOW IS A META RULE, NOT OURS
===========================================
WhatsApp allows free-form replies only within 24 hours of the customer's own
last message. Outside it, only pre-approved templates may be sent. That is
enforced by Meta regardless of what this system thinks, so `window_state`
reports it plainly and the UI shows it, rather than letting staff type a
message that will be silently rejected by the provider.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import messaging as msg

# Reasons a conversation should stop being handled by a machine. These are
# deliberately broad: the cost of handing a conversation to a person who did
# not need to take it is a minute of their time, and the cost of the other
# mistake is a complaint answered by a robot.
ESCALATION_PATTERNS = [
    (re.compile(r"\b(human|person|someone|agent|representative|rep)\b.{0,20}"
                r"\b(please|now|talk|speak|chat)\b", re.I),
     "asked to speak to a person"),
    (re.compile(r"\b(speak|talk|chat)\b.{0,20}\b(human|person|someone|agent|"
                r"manager|supervisor)\b", re.I),
     "asked to speak to a person"),
    (re.compile(r"\b(refund|chargeback|money back|return my money)\b", re.I),
     "mentioned a refund"),
    (re.compile(r"\b(complain|complaint|lawyer|sue|court|police|efcc|scam|"
                r"fraud|cheat)\b", re.I),
     "raised a complaint or an accusation"),
    (re.compile(r"\b(wrong|damaged|expired|broken|faulty|defect|contaminat)",
                re.I),
     "reported a problem with goods"),
    (re.compile(r"\b(urgent|emergency|immediately|asap)\b", re.I),
     "said it was urgent"),
]

WHATSAPP_WINDOW = timedelta(hours=24)

HANDLING = ("AI", "HUMAN", "PAUSED")


def _actor_name(actor) -> Optional[str]:
    if actor is None:
        return None
    return (getattr(actor, "full_name", None)
            or getattr(actor, "username", None)
            or getattr(actor, "email", None))


def _actor_id(actor) -> Optional[str]:
    return str(actor.id) if actor is not None else None


def escalation_reason(body: str) -> Optional[str]:
    """Why this message should go to a person, or None."""
    if not body:
        return None
    for pattern, reason in ESCALATION_PATTERNS:
        if pattern.search(body):
            return reason
    return None


async def _event(session: AsyncSession, *, conversation_id, event: str,
                 actor=None, reason: Optional[str] = None,
                 from_handling: Optional[str] = None,
                 to_handling: Optional[str] = None) -> None:
    await session.execute(
        text("""INSERT INTO conversation_events
                    (conversation_id, event, from_handling, to_handling,
                     actor_id, actor_name, reason)
                VALUES (:c, :e, :f, :t, :ai, :an, :r)"""),
        {"c": str(conversation_id), "e": event, "f": from_handling,
         "t": to_handling, "ai": _actor_id(actor), "an": _actor_name(actor),
         "r": reason})


async def _locked(session: AsyncSession, conversation_id) -> dict:
    row = (await session.execute(
        text("""SELECT id, customer_id, channel, peer_address, handling,
                       assigned_to, assigned_to_name, status, last_inbound_at
                  FROM conversations WHERE id = :i FOR UPDATE"""),
        {"i": str(conversation_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return dict(row)


# ---------------------------------------------------------------------------
# Opening and identifying
# ---------------------------------------------------------------------------

async def _identify(session: AsyncSession, *, channel: str,
                    peer_address: str) -> Optional[str]:
    """Which customer this number belongs to, if exactly one does.

    Returns None when the number matches no customer OR more than one. An
    ambiguous match is worse than no match: it puts one customer's order
    history in front of a conversation with a different person. The duplicate
    cleanup is what resolves these, and until it is done the thread simply
    stays unidentified and a human can say who it is.
    """
    if channel != "WHATSAPP":
        return None
    rows = (await session.execute(
        text("""SELECT id FROM customers
                 WHERE merged_into_id IS NULL
                   AND (whatsapp_number = :p OR phone = :p)
                 LIMIT 2"""),
        {"p": peer_address})).all()
    return str(rows[0][0]) if len(rows) == 1 else None


async def ensure_open(
    session: AsyncSession, *, channel: str, peer_address: str,
    display_name: Optional[str] = None, customer_id: Optional[UUID] = None,
    actor=None,
) -> dict:
    """The open thread for this number, creating one if there is none."""
    channel = (channel or "WHATSAPP").upper()
    if channel not in msg.CHANNELS:
        raise HTTPException(status_code=400,
                            detail=f"Unknown channel {channel}.")
    address = (msg.normalise_msisdn(peer_address)
               if channel in ("WHATSAPP", "SMS") else (peer_address or "").strip())
    if not address:
        raise HTTPException(status_code=400,
                            detail="A conversation needs an address.")

    existing = (await session.execute(
        text("""SELECT id FROM conversations
                 WHERE channel = :c AND peer_address = :p AND status = 'OPEN'"""),
        {"c": channel, "p": address})).scalar()
    if existing:
        return await _locked(session, existing)

    cid = str(customer_id) if customer_id else await _identify(
        session, channel=channel, peer_address=address)

    try:
        async with session.begin_nested():
            new_id = (await session.execute(
                text("""INSERT INTO conversations
                            (customer_id, channel, peer_address, display_name)
                        VALUES (:cu, :c, :p, :d) RETURNING id"""),
                {"cu": cid, "c": channel, "p": address,
                 "d": display_name})).scalar()
    except IntegrityError:
        # Another request opened it between the SELECT and the INSERT. The
        # partial unique index is what makes that safe to discover here
        # rather than ending with two open threads.
        existing = (await session.execute(
            text("""SELECT id FROM conversations
                     WHERE channel = :c AND peer_address = :p
                       AND status = 'OPEN'"""),
            {"c": channel, "p": address})).scalar()
        return await _locked(session, existing)

    await _event(session, conversation_id=new_id, event="OPENED", actor=actor,
                 to_handling="AI")
    if cid:
        await _event(session, conversation_id=new_id, event="IDENTIFIED",
                     reason="Matched a single customer on this number.")
    return await _locked(session, new_id)


async def identify_as(session: AsyncSession, *, conversation_id: UUID,
                      customer_id: UUID, actor=None) -> dict:
    """Say who this thread is with, when the system could not work it out."""
    conv = await _locked(session, conversation_id)
    name = (await session.execute(
        text("SELECT name FROM customers WHERE id = :i AND merged_into_id IS NULL"),
        {"i": str(customer_id)})).scalar()
    if not name:
        raise HTTPException(
            status_code=404,
            detail="No such customer, or that record has been merged away.")
    await session.execute(
        text("UPDATE conversations SET customer_id = :cu WHERE id = :i"),
        {"cu": str(customer_id), "i": str(conversation_id)})
    await _event(session, conversation_id=conversation_id, event="IDENTIFIED",
                 actor=actor, reason=f"Identified as {name}.")
    return {"conversation_id": str(conversation_id), "customer": name}


# ---------------------------------------------------------------------------
# Inbound
# ---------------------------------------------------------------------------

async def record_inbound(
    session: AsyncSession, *, channel: str, peer_address: str, body: str,
    provider_message_id: Optional[str] = None,
    display_name: Optional[str] = None, media_url: Optional[str] = None,
    received_at: Optional[datetime] = None,
) -> dict:
    """File a message from a customer and decide whether a person is needed.

    Returns what happened, including whether the AI may answer. The caller
    (the provider webhook) does not decide that; it only reports what
    arrived.
    """
    # Meta echoes messages sent FROM the business number back through the same
    # webhook -- a rep replying in the WhatsApp app on the office phone arrives
    # here looking like inbound traffic. Filing that as the customer speaking
    # would put the company's own words in their mouth, and could have the
    # agent answer its own sales rep.
    own = await msg.get_setting(session, "COMPANY_WHATSAPP_NUMBER", None)
    if own and msg.normalise_msisdn(peer_address) == own:
        return {"conversation_id": None, "duplicate": False,
                "ai_may_reply": False, "ignored": "own_number",
                "detail": "This is the company's own number, not a customer."}

    conv = await ensure_open(session, channel=channel,
                             peer_address=peer_address,
                             display_name=display_name)

    # A provider that redelivers is normal, not exceptional. Recognising the
    # id is the difference between a reliable webhook and staff seeing the
    # customer apparently say the same thing three times.
    if provider_message_id:
        seen = (await session.execute(
            text("SELECT id FROM conversation_messages "
                 " WHERE provider_message_id = :p"),
            {"p": provider_message_id})).scalar()
        if seen:
            return {"conversation_id": str(conv["id"]), "duplicate": True,
                    "ai_may_reply": False,
                    "detail": "Already recorded; nothing was changed."}

    when = received_at or datetime.now(timezone.utc)
    await session.execute(
        text("""INSERT INTO conversation_messages
                    (conversation_id, direction, author_kind, body, media_url,
                     provider_message_id, sent_at)
                VALUES (:c, 'INBOUND', 'CUSTOMER', :b, :m, :p, :t)"""),
        {"c": str(conv["id"]), "b": body, "m": media_url,
         "p": provider_message_id, "t": when})

    await session.execute(
        text("""UPDATE conversations
                   SET last_inbound_at = :t, last_message_at = :t,
                       unread_count = unread_count + 1,
                       display_name = COALESCE(display_name, :d)
                 WHERE id = :i"""),
        {"t": when, "d": display_name, "i": str(conv["id"])})

    result = {"conversation_id": str(conv["id"]), "duplicate": False,
              "customer_id": conv["customer_id"], "escalated": False}

    # STOP and START are consent, not conversation, and they are honoured
    # whoever is holding the thread.
    intent = msg.classify_reply(body)
    if intent and conv["customer_id"]:
        # `classify_reply` already returns the consent value itself, so it is
        # passed straight through rather than re-derived.
        await msg.set_consent(
            session, customer_id=conv["customer_id"], consent=intent,
            source="CUSTOMER_REPLY", channel=conv["channel"],
            evidence=f"Customer replied: {body.strip()[:120]}")
        result["consent"] = intent

    reason = escalation_reason(body)
    auto = await msg.get_setting(
        session, "AI_AGENT_AUTO_TAKEOVER_ON_KEYWORD", True)
    if reason and auto and conv["handling"] == "AI":
        await session.execute(
            text("UPDATE conversations SET handling = 'PAUSED' WHERE id = :i"),
            {"i": str(conv["id"])})
        await _event(session, conversation_id=conv["id"],
                     event="AI_SUPPRESSED", from_handling="AI",
                     to_handling="PAUSED",
                     reason=f"Customer {reason}. Waiting for a person.")
        result.update(escalated=True, escalation_reason=reason)
        conv["handling"] = "PAUSED"

    allowed, why = await _ai_allowed(session, conv)
    result["ai_may_reply"] = allowed
    result["ai_blocked_reason"] = None if allowed else why
    return result


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

async def _ai_allowed(session: AsyncSession, conv: dict) -> tuple:
    if conv["status"] != "OPEN":
        return False, "This conversation is closed."
    if conv["handling"] == "HUMAN":
        who = conv["assigned_to_name"] or "a member of staff"
        return False, f"{who} has taken over this conversation."
    if conv["handling"] == "PAUSED":
        return False, "This conversation is waiting for a person."
    if not await msg.get_setting(session, "AI_AGENT_ENABLED", False):
        return False, "The AI agent is switched off."
    if not await msg.get_setting(session, "OUTBOUND_MESSAGING_ENABLED", False):
        return False, "Outbound messaging is switched off."
    return True, None


async def may_ai_reply(session: AsyncSession, conversation_id: UUID) -> dict:
    """Whether the agent may speak RIGHT NOW. Takes a row lock to find out.

    Call this immediately before sending, never before composing.
    """
    conv = await _locked(session, conversation_id)
    allowed, why = await _ai_allowed(session, conv)
    return {"allowed": allowed, "reason": why, "handling": conv["handling"]}


async def post_ai_reply(
    session: AsyncSession, *, conversation_id: UUID, body: str,
    model: Optional[str] = None, prompt_version: Optional[str] = None,
) -> dict:
    """Record a reply from the agent, if it is still allowed to speak.

    The lock taken by `may_ai_reply` is held until this transaction commits,
    so a takeover cannot slip in between the check and the INSERT.
    """
    gate = await may_ai_reply(session, conversation_id)
    if not gate["allowed"]:
        return {"sent": False, "reason": gate["reason"],
                "detail": ("The reply was composed but not sent. "
                           + (gate["reason"] or ""))}

    now = datetime.now(timezone.utc)
    mid = (await session.execute(
        text("""INSERT INTO conversation_messages
                    (conversation_id, direction, author_kind, body,
                     ai_model, ai_prompt_version, sent_at)
                VALUES (:c, 'OUTBOUND', 'AI', :b, :m, :v, :t)
             RETURNING id"""),
        {"c": str(conversation_id), "b": body, "m": model,
         "v": prompt_version, "t": now})).scalar()
    await session.execute(
        text("""UPDATE conversations
                   SET last_outbound_at = :t, last_message_at = :t
                 WHERE id = :i"""),
        {"t": now, "i": str(conversation_id)})
    return {"sent": True, "message_id": str(mid)}


async def record_delivery(
    session: AsyncSession, *, provider_message_id: str, status: str,
    error: Optional[str] = None,
) -> int:
    """File a delivery receipt against a message this system sent.

    Returns how many rows were touched, which is 0 for a receipt about a
    message we have no record of -- normal, not an error: receipts arrive for
    template sends made from Meta's own console too.

    Status only ever moves forward. Meta does not guarantee the order of
    `sent`, `delivered` and `read`, and without this a `read` receipt
    overtaken by a late `delivered` would make a message staff watched the
    customer open go backwards on screen.
    """
    rank = {"SENT": 1, "DELIVERED": 2, "READ": 3, "FAILED": 4}
    if status not in rank:
        return 0
    result = await session.execute(
        text("""UPDATE conversation_messages
                   SET delivery_status = :s,
                       failed_reason = COALESCE(:e, failed_reason)
                 WHERE provider_message_id = :p
                   AND (delivery_status IS NULL
                        OR CASE delivery_status
                             WHEN 'SENT' THEN 1 WHEN 'DELIVERED' THEN 2
                             WHEN 'READ' THEN 3 WHEN 'FAILED' THEN 4
                             ELSE 0 END < :r)"""),
        {"s": status, "e": error, "p": provider_message_id, "r": rank[status]})
    return result.rowcount or 0


# ---------------------------------------------------------------------------
# Handover
# ---------------------------------------------------------------------------

async def take_over(session: AsyncSession, *, conversation_id: UUID,
                    actor, reason: Optional[str] = None) -> dict:
    """A named person takes the wheel. Works from any state, immediately."""
    if actor is None:
        raise HTTPException(status_code=401,
                            detail="Taking over a conversation needs a signed-in user.")
    conv = await _locked(session, conversation_id)
    if conv["status"] != "OPEN":
        raise HTTPException(status_code=400,
                            detail="This conversation is closed. Reopen it first.")
    if conv["handling"] == "HUMAN" and str(conv["assigned_to"]) != str(actor.id):
        # Not refused: a rep going home mid-thread should not strand the
        # customer. It is recorded, so the handover is visible to both.
        await _event(session, conversation_id=conversation_id,
                     event="ASSIGNED", actor=actor,
                     reason=(f"Taken from {conv['assigned_to_name']}. "
                             + (reason or "")).strip())

    await session.execute(
        text("""UPDATE conversations
                   SET handling = 'HUMAN', assigned_to = :a,
                       assigned_to_name = :n, unread_count = 0
                 WHERE id = :i"""),
        {"a": str(actor.id), "n": _actor_name(actor),
         "i": str(conversation_id)})
    await _event(session, conversation_id=conversation_id, event="TAKEOVER",
                 actor=actor, reason=reason,
                 from_handling=conv["handling"], to_handling="HUMAN")
    return {"handling": "HUMAN", "assigned_to": _actor_name(actor),
            "detail": "You are now answering this conversation. "
                      "The agent will not reply while you hold it."}


async def hand_back(session: AsyncSession, *, conversation_id: UUID,
                    actor, reason: Optional[str] = None) -> dict:
    """Give the thread back to the agent. Always deliberate, never a timeout."""
    conv = await _locked(session, conversation_id)
    if conv["handling"] == "AI":
        return {"handling": "AI", "detail": "The agent already has this one."}
    await session.execute(
        text("""UPDATE conversations
                   SET handling = 'AI', assigned_to = NULL,
                       assigned_to_name = NULL
                 WHERE id = :i"""),
        {"i": str(conversation_id)})
    await _event(session, conversation_id=conversation_id, event="HANDBACK",
                 actor=actor, reason=reason,
                 from_handling=conv["handling"], to_handling="AI")
    return {"handling": "AI",
            "detail": "The agent will answer this conversation from now on."}


async def pause(session: AsyncSession, *, conversation_id: UUID, actor,
                reason: Optional[str] = None) -> dict:
    """Nobody answers automatically. Used when a thread needs thinking about."""
    conv = await _locked(session, conversation_id)
    await session.execute(
        text("""UPDATE conversations
                   SET handling = 'PAUSED', assigned_to = NULL,
                       assigned_to_name = NULL
                 WHERE id = :i"""),
        {"i": str(conversation_id)})
    await _event(session, conversation_id=conversation_id, event="PAUSED",
                 actor=actor, reason=reason,
                 from_handling=conv["handling"], to_handling="PAUSED")
    return {"handling": "PAUSED",
            "detail": "Nothing will be sent automatically on this thread."}


async def send_as_staff(
    session: AsyncSession, *, conversation_id: UUID, body: str, actor,
) -> dict:
    """A person speaks. If the AI held the thread, this takes it over.

    One action, not two. Requiring a separate "take over" click first would
    leave the AI free to answer in the gap between the click and the message.
    """
    if actor is None:
        raise HTTPException(status_code=401,
                            detail="Sending needs a signed-in user.")
    if not (body or "").strip():
        raise HTTPException(status_code=400, detail="The message is empty.")

    conv = await _locked(session, conversation_id)
    if conv["status"] != "OPEN":
        raise HTTPException(status_code=400,
                            detail="This conversation is closed. Reopen it first.")

    took_over = conv["handling"] != "HUMAN" or str(conv["assigned_to"]) != str(actor.id)
    if took_over:
        await session.execute(
            text("""UPDATE conversations
                       SET handling = 'HUMAN', assigned_to = :a,
                           assigned_to_name = :n
                     WHERE id = :i"""),
            {"a": str(actor.id), "n": _actor_name(actor),
             "i": str(conversation_id)})
        await _event(session, conversation_id=conversation_id,
                     event="TAKEOVER", actor=actor,
                     reason="Replied directly.",
                     from_handling=conv["handling"], to_handling="HUMAN")

    now = datetime.now(timezone.utc)
    mid = (await session.execute(
        text("""INSERT INTO conversation_messages
                    (conversation_id, direction, author_kind, author_id,
                     author_name, body, sent_at)
                VALUES (:c, 'OUTBOUND', 'STAFF', :a, :n, :b, :t)
             RETURNING id"""),
        {"c": str(conversation_id), "a": str(actor.id),
         "n": _actor_name(actor), "b": body, "t": now})).scalar()
    await session.execute(
        text("""UPDATE conversations
                   SET last_outbound_at = :t, last_message_at = :t,
                       unread_count = 0
                 WHERE id = :i"""),
        {"t": now, "i": str(conversation_id)})

    out = {"sent": True, "message_id": str(mid), "took_over": took_over}
    if took_over:
        out["detail"] = ("You have taken over this conversation. The agent "
                         "will not reply while you hold it.")
    return out


async def deliver(session: AsyncSession, *, message_id: UUID) -> dict:
    """Hand an already-recorded outbound message to WhatsApp.

    CALLED AFTER THE MESSAGE IS COMMITTED, DELIBERATELY
    ==================================================
    Record first, then send. The two orderings fail differently and only one
    of them is recoverable:

      record then send -- a send that fails leaves a visible row marked
                          undelivered, which staff can see and retry
      send then record -- a record that fails leaves a message the customer
                          received and this system has never heard of

    The second is invisible, and invisible is the one that hurts. So the
    message exists in the transcript before it exists at Meta, and its
    delivery status is corrected afterwards.
    """
    row = (await session.execute(
        text("""SELECT m.id, m.body, m.delivery_status, c.peer_address,
                       c.channel
                  FROM conversation_messages m
                  JOIN conversations c ON c.id = m.conversation_id
                 WHERE m.id = :i"""),
        {"i": str(message_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Message not found.")
    if row["delivery_status"] in ("SENT", "DELIVERED", "READ"):
        return {"sent": True, "detail": "Already delivered."}

    from app.services import whatsapp  # imported here: optional dependency

    if row["channel"] != "WHATSAPP":
        return {"sent": False, "detail": f"{row['channel']} is not wired up."}

    if not whatsapp.configured():
        # Said loudly rather than silently queued. A rep who believes they
        # answered a customer, and did not, is the worst outcome here.
        await session.execute(
            text("""UPDATE conversation_messages
                       SET delivery_status = 'FAILED', failed_reason = :r
                     WHERE id = :i"""),
            {"i": str(message_id),
             "r": ("WhatsApp is not connected yet, so this was NOT sent to "
                   "the customer. It is saved here only.")})
        return {"sent": False, "detail":
                ("Saved, but NOT sent: WhatsApp is not connected on this "
                 "server yet. The customer has not seen this.")}

    try:
        result = await whatsapp.send_text(to=row["peer_address"],
                                          body=row["body"])
    except HTTPException as exc:
        await session.execute(
            text("""UPDATE conversation_messages
                       SET delivery_status = 'FAILED', failed_reason = :r
                     WHERE id = :i"""),
            {"i": str(message_id), "r": str(exc.detail)})
        return {"sent": False, "detail": str(exc.detail)}

    await session.execute(
        text("""UPDATE conversation_messages
                   SET delivery_status = 'SENT', provider_message_id = :p,
                       failed_reason = NULL
                 WHERE id = :i"""),
        {"i": str(message_id), "p": result.get("provider_message_id")})
    return {"sent": True, "provider_message_id": result.get("provider_message_id")}


async def close(session: AsyncSession, *, conversation_id: UUID, actor,
                reason: Optional[str] = None) -> dict:
    conv = await _locked(session, conversation_id)
    if conv["status"] == "CLOSED":
        return {"status": "CLOSED", "detail": "Already closed."}
    await session.execute(
        text("""UPDATE conversations
                   SET status = 'CLOSED', closed_at = NOW(), closed_by = :b,
                       unread_count = 0
                 WHERE id = :i"""),
        {"b": _actor_id(actor), "i": str(conversation_id)})
    await _event(session, conversation_id=conversation_id, event="CLOSED",
                 actor=actor, reason=reason)
    return {"status": "CLOSED",
            "detail": "Closed. If this customer writes again, a new "
                      "conversation opens by itself."}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def window_state(last_inbound_at: Optional[datetime]) -> dict:
    """Whether WhatsApp will still carry a free-form reply.

    Meta enforces this whatever this system believes, so it is shown rather
    than discovered when a message silently fails to arrive.
    """
    if last_inbound_at is None:
        return {"open": False, "detail":
                "This customer has not written yet, so only an approved "
                "template may be sent."}
    closes = last_inbound_at + WHATSAPP_WINDOW
    now = datetime.now(timezone.utc)
    if now >= closes:
        return {"open": False, "closed_at": closes.isoformat(), "detail":
                "More than 24 hours since the customer's last message. "
                "WhatsApp will only carry an approved template now."}
    left = closes - now
    hours = int(left.total_seconds() // 3600)
    return {"open": True, "closes_at": closes.isoformat(),
            "hours_left": hours,
            "detail": f"About {hours}h left to reply freely."}


async def threads(
    session: AsyncSession, *, status: str = "OPEN",
    handling: Optional[str] = None, assigned_to: Optional[UUID] = None,
    limit: int = 50,
) -> list:
    """The inbox."""
    where = ["c.status = :s"]
    params = {"s": (status or "OPEN").upper(), "l": max(1, min(int(limit), 200))}
    if handling:
        where.append("c.handling = :h")
        params["h"] = handling.upper()
    if assigned_to:
        where.append("c.assigned_to = :a")
        params["a"] = str(assigned_to)

    rows = (await session.execute(
        text(f"""
            SELECT c.id, c.channel, c.peer_address, c.display_name,
                   c.handling, c.assigned_to_name, c.status,
                   c.last_inbound_at, c.last_message_at, c.unread_count,
                   cu.id AS customer_id, cu.name AS customer_name,
                   (SELECT m.body FROM conversation_messages m
                     WHERE m.conversation_id = c.id
                     ORDER BY m.created_at DESC LIMIT 1) AS last_body,
                   (SELECT m.author_kind FROM conversation_messages m
                     WHERE m.conversation_id = c.id
                     ORDER BY m.created_at DESC LIMIT 1) AS last_author
              FROM conversations c
         LEFT JOIN customers cu ON cu.id = c.customer_id
             WHERE {' AND '.join(where)}
          ORDER BY c.last_message_at DESC NULLS LAST
             LIMIT :l"""), params)).mappings().all()

    out = []
    for r in rows:
        d = dict(r)
        d["id"] = str(d["id"])
        d["customer_id"] = str(d["customer_id"]) if d["customer_id"] else None
        d["who_is_answering"] = (
            d["assigned_to_name"] if d["handling"] == "HUMAN"
            else "AI agent" if d["handling"] == "AI"
            else "Nobody — waiting for a person")
        d["window"] = window_state(d["last_inbound_at"])
        out.append(d)
    return out


async def thread(session: AsyncSession, *, conversation_id: UUID) -> dict:
    """One conversation: who it is with, who is answering, and everything said."""
    head = (await session.execute(
        text("""SELECT c.*, cu.name AS customer_name
                  FROM conversations c
             LEFT JOIN customers cu ON cu.id = c.customer_id
                 WHERE c.id = :i"""),
        {"i": str(conversation_id)})).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    messages = (await session.execute(
        text("""SELECT id, direction, author_kind, author_name, body,
                       media_url, delivery_status, failed_reason, ai_model,
                       sent_at, created_at
                  FROM conversation_messages
                 WHERE conversation_id = :i
              ORDER BY created_at"""),
        {"i": str(conversation_id)})).mappings().all()

    events = (await session.execute(
        text("""SELECT event, from_handling, to_handling, actor_name, reason,
                       created_at
                  FROM conversation_events
                 WHERE conversation_id = :i
              ORDER BY created_at"""),
        {"i": str(conversation_id)})).mappings().all()

    h = dict(head)
    h["id"] = str(h["id"])
    h["customer_id"] = str(h["customer_id"]) if h["customer_id"] else None
    h["who_is_answering"] = (
        h["assigned_to_name"] if h["handling"] == "HUMAN"
        else "AI agent" if h["handling"] == "AI"
        else "Nobody — waiting for a person")
    h["window"] = window_state(h["last_inbound_at"])
    return {"conversation": h,
            "messages": [dict(m) | {"id": str(m["id"])} for m in messages],
            "events": [dict(e) for e in events]}
