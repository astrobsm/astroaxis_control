"""Settling an invoice: by gateway, or by a person who checked the bank.

TWO ROUTES, DELIBERATELY NOT ONE
================================
    PAYSTACK        a signed webhook, re-queried against Paystack's own API
                    before anything changes. No person decides.
    STAFF_VERIFIED  a named member of staff who has looked at the company
                    bank account. No machine decides.

They end in the same place -- an invoice marked paid and a journal entry --
and share nothing else. Keeping them apart is what makes "who decided this
was paid" answerable.

WHAT A WEBHOOK IS ALLOWED TO DO
===============================
Nothing, on its own. `apply_webhook` checks the signature, then asks Paystack
what it holds, and acts on THAT. The amount used is Paystack's, not the
callback's. A forged body that somehow passes the signature check still cannot
invent a transaction Paystack will confirm, and a callback claiming a larger
amount than Paystack recorded settles the smaller one.

Paystack retries, so every event carries a unique id and a repeat is recorded
as DUPLICATE rather than applied twice.

THE MANUAL ROUTE AND THE PROBLEM IT COULD REOPEN
================================================
Every invoice this company issues carries a notice, added earlier this year,
saying cash paid to a marketer is not accepted -- because customers were
paying cash and the money was not reaching the company.

A staff-approved payment route is exactly where that can re-enter wearing a
uniform. Three controls, and the third is the one that works:

  1. the approver may not be the person recorded against the order;
  2. the approval names the company bank account and the reference the
     approver checked -- not "does the evidence look right", which feels like
     the same question and is not;
  3. `unreconciled` lists approvals nobody has matched to a bank credit, which
     surfaces a false approval within weeks whatever was written on the form.

THE LEDGER
==========
Both routes post the same entry, because the accounting fact is the same:

    Dr Bank / Cash      what arrived
    Cr Accounts Receivable   what the customer no longer owes
"""
from __future__ import annotations

import json
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import paystack
from app.services.ledger import Line, money, post_entry
from app.services.messaging import get_setting

# Where the money landed, by how it was taken. Cash leaves the cash account
# and a transfer the bank; booking both against the bank would make the bank
# reconciliation disagree with the ledger by exactly the cash.
ACCOUNT_FOR = {"CASH": "1100"}
DEFAULT_BANK_ACCOUNT = "1200"
RECEIVABLES = "1300"


def _reference() -> str:
    return f"BSM-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(5).upper()}"


async def _invoice(session: AsyncSession, invoice_id: UUID, *, lock=False):
    row = (await session.execute(
        text(f"""SELECT i.id, i.invoice_number, i.customer_id, i.total_amount,
                        COALESCE(i.paid_amount, 0) AS paid, i.status,
                        c.name AS customer_name, c.email
                   FROM invoices i
              LEFT JOIN customers c ON c.id = i.customer_id
                  WHERE i.id = :i{' FOR UPDATE OF i' if lock else ''}"""),
        {"i": str(invoice_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    return row


async def _settle(
    session: AsyncSession, *, invoice, amount: Decimal, route: str,
    account_code: str, description: str, reference: str,
    actor_id: Optional[UUID] = None, entry_date: Optional[date] = None,
) -> Optional[UUID]:
    """Mark the invoice and post the entry. Used by both routes."""
    paid_before = money(invoice["paid"])
    total = money(invoice["total_amount"])
    paid_after = money(paid_before + amount)

    status = ("paid" if paid_after >= total
              else "partial" if paid_after > 0 else invoice["status"])

    await session.execute(
        text("""UPDATE invoices
                   SET paid_amount = :p, status = :s
                 WHERE id = :i"""),
        {"p": str(paid_after), "s": status, "i": str(invoice["id"])})

    entry_id = await post_entry(
        session,
        entry_date=entry_date or datetime.now(timezone.utc).date(),
        description=description,
        source_module="payments",
        source_reference=reference,
        lines=[
            Line(account_code, debit=amount, description=description),
            Line(RECEIVABLES, credit=amount,
                 description=f"Settled {invoice['invoice_number']}"),
        ],
        created_by=actor_id,
    )
    return entry_id


# ---------------------------------------------------------------------------
# Paystack
# ---------------------------------------------------------------------------

async def create_payment_link(
    session: AsyncSession, *, invoice_id: UUID, email: Optional[str] = None,
    actor=None,
) -> dict:
    """Ask Paystack for a checkout link for what is still owed."""
    if not await get_setting(session, "PAYSTACK_ENABLED", False):
        raise HTTPException(
            status_code=400,
            detail=("Paystack payment links are switched off. Turn "
                    "PAYSTACK_ENABLED on once the business is activated and "
                    "the flow has been tested."))

    invoice = await _invoice(session, invoice_id, lock=True)
    outstanding = money(invoice["total_amount"]) - money(invoice["paid"])
    if outstanding <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"{invoice['invoice_number']} is already settled.")

    to = (email or invoice["email"] or "").strip()
    if not to:
        raise HTTPException(
            status_code=400,
            detail=("Paystack needs an email address for the receipt. Add one "
                    "to the customer, or supply one for this payment."))

    # Refuse a second live link rather than issuing one somebody else may also
    # be holding: two links for one invoice is how it gets paid twice.
    existing = (await session.execute(
        text("""SELECT reference, authorization_url FROM payment_intents
                 WHERE invoice_id = :i AND status = 'PENDING'
                   AND (expires_at IS NULL OR expires_at > NOW())
                 ORDER BY created_at DESC LIMIT 1"""),
        {"i": str(invoice_id)})).mappings().first()
    if existing:
        return {
            "reference": existing["reference"],
            "authorization_url": existing["authorization_url"],
            "reused": True,
            "note": ("A payment link for this invoice is already open. The "
                     "same one is returned rather than a second being issued."),
        }

    reference = _reference()
    amount_kobo = paystack.to_kobo(outstanding)

    result = await paystack.initialise(
        reference=reference, amount_kobo=amount_kobo, email=to,
        metadata={"invoice_number": invoice["invoice_number"],
                  "customer": invoice["customer_name"]})

    hours = await get_setting(session, "PAYMENT_LINK_VALID_HOURS", 72)
    expires = datetime.now(timezone.utc) + timedelta(hours=int(hours))

    await session.execute(
        text("""INSERT INTO payment_intents
                    (reference, invoice_id, customer_id, amount_kobo, status,
                     authorization_url, access_code, expires_at, created_by,
                     created_by_name)
                VALUES (:r, :i, :c, :a, 'PENDING', :u, :ac, :e, :by, :byn)"""),
        {"r": reference, "i": str(invoice_id),
         "c": str(invoice["customer_id"]) if invoice["customer_id"] else None,
         "a": amount_kobo, "u": result["authorization_url"],
         "ac": result["access_code"], "e": expires,
         "by": str(actor.id) if actor is not None else None,
         "byn": ((getattr(actor, "full_name", None)
                  or getattr(actor, "username", None)) if actor else None)})

    return {
        "reference": reference,
        "authorization_url": result["authorization_url"],
        "amount": float(outstanding),
        "expires_at": expires.isoformat(),
        "mode": "test" if paystack.is_test_key() else "live",
        "reused": False,
        "note": ("Test mode: this link runs the whole flow with Paystack's "
                 "test cards and moves no real money."
                 if paystack.is_test_key() else
                 "LIVE: a payment made on this link is real."),
    }


async def apply_webhook(
    session: AsyncSession, *, payload: dict, raw_body: bytes,
    signature: Optional[str], source_ip: Optional[str] = None,
) -> dict:
    """Record the callback, then decide using what Paystack itself holds.

    Every path through this function writes a `paystack_events` row first, so
    a refused or malformed callback is visible rather than silently dropped.
    """
    event_type = payload.get("event")
    data = payload.get("data") or {}
    reference = data.get("reference")
    # Paystack does not always send an id; the reference plus event type is a
    # workable key when it does not, and a repeat still lands as DUPLICATE.
    event_id = str(data.get("id") or f"{event_type}:{reference}")

    async def record(outcome: str, detail: str, *, signature_valid=False,
                     verified=False) -> dict:
        """Write the event row, inside a SAVEPOINT.

        The savepoint is not incidental. A unique-violation on `event_id` is
        the idempotency guarantee working, but in PostgreSQL a failed
        statement poisons the WHOLE transaction -- so catching it and calling
        `session.rollback()` would undo the settlement this function may have
        just made. `begin_nested` confines the failure to this insert.

        The same mistake, with the same consequence, is documented in
        `services/portal.py::_credit_position`.
        """
        try:
            async with session.begin_nested():
                await session.execute(
                    text("""INSERT INTO paystack_events
                                (event_id, event_type, reference,
                                 signature_valid, verified_with_api, outcome,
                                 detail, payload, source_ip)
                            VALUES (:e, :t, :r, :sv, :v, :o, :d,
                                    CAST(:p AS jsonb), :ip)"""),
                    {"e": event_id, "t": event_type, "r": reference,
                     "sv": signature_valid, "v": verified, "o": outcome,
                     "d": detail, "p": json.dumps(payload)[:200000],
                     "ip": source_ip})
        except IntegrityError:
            # Only a constraint violation means "seen before". Any other
            # failure is a real fault and must not be disguised as a replay.
            return {"outcome": "DUPLICATE",
                    "detail": "This event has already been processed."}
        return {"outcome": outcome, "detail": detail}

    if not paystack.verify_signature(raw_body, signature):
        return await record(
            "REFUSED", "Signature did not match. Nothing was changed.")

    if event_type != "charge.success":
        return await record(
            "IGNORED", f"Event {event_type} needs no action.",
            signature_valid=True)

    if not reference:
        return await record("ERROR", "No reference on the callback.",
                            signature_valid=True)

    intent = (await session.execute(
        text("""SELECT id, invoice_id, amount_kobo, status
                  FROM payment_intents WHERE reference = :r FOR UPDATE"""),
        {"r": reference})).mappings().first()
    if intent is None:
        # A reference this system never issued. Recorded, never acted on --
        # the same stance the telephony webhook takes on an unknown session.
        return await record(
            "REFUSED",
            "No payment was ever requested under that reference.",
            signature_valid=True)
    if intent["status"] == "PAID":
        return await record("DUPLICATE", "That payment is already settled.",
                            signature_valid=True)

    # THE RULE. What Paystack holds, not what the callback claims.
    confirmed = await paystack.verify(reference)
    if confirmed["status"] != "success":
        await session.execute(
            text("""UPDATE payment_intents
                       SET status = 'FAILED', failure_reason = :why
                     WHERE id = :i"""),
            {"why": confirmed.get("gateway_response") or confirmed["status"],
             "i": str(intent["id"])})
        return await record(
            "IGNORED",
            f"Paystack reports the transaction as {confirmed['status']}.",
            signature_valid=True, verified=True)

    # The verified amount wins. A callback claiming more than Paystack
    # recorded settles what Paystack recorded.
    amount = paystack.to_naira(min(int(confirmed["amount_kobo"]),
                                   int(intent["amount_kobo"])))

    invoice = await _invoice(session, intent["invoice_id"], lock=True)
    entry_id = await _settle(
        session, invoice=invoice, amount=amount, route="PAYSTACK",
        account_code=DEFAULT_BANK_ACCOUNT,
        description=f"Paystack payment {reference}",
        reference=reference)

    await session.execute(
        text("""UPDATE payment_intents
                   SET status = 'PAID', route = 'PAYSTACK', paid_at = NOW(),
                       gateway_reference = :gr
                 WHERE id = :i"""),
        {"gr": confirmed.get("reference"), "i": str(intent["id"])})

    result = await record(
        "APPLIED",
        f"Settled {invoice['invoice_number']} with {amount} verified "
        f"against Paystack.",
        signature_valid=True, verified=True)
    result["invoice_number"] = invoice["invoice_number"]
    result["amount"] = float(amount)
    result["journal_entry_id"] = str(entry_id) if entry_id else None
    return result


# ---------------------------------------------------------------------------
# The staff-verified route
# ---------------------------------------------------------------------------

async def approve_manual_payment(
    session: AsyncSession, *, invoice_id: UUID, amount, bank_account: str,
    bank_reference: str, value_date: date, method: str = "BANK_TRANSFER",
    evidence_url: Optional[str] = None, note: Optional[str] = None,
    actor=None,
) -> dict:
    """Record that a person checked the bank and the money is there.

    The form this backs does not ask "does the evidence look right". It asks
    for the amount and reference AS THEY APPEAR IN THE COMPANY BANK ACCOUNT,
    because those two questions feel identical and are completely different in
    effect.
    """
    if actor is None:
        raise HTTPException(
            status_code=400,
            detail="A manual payment approval has to be made by a named person.")

    amount = money(amount)
    if amount <= 0:
        raise HTTPException(status_code=400,
                            detail="Enter the amount that reached the account.")
    for field, value in (("bank account", bank_account),
                         ("bank reference", bank_reference)):
        if len((value or "").strip()) < 3:
            raise HTTPException(
                status_code=400,
                detail=(f"Name the {field} the money landed in. An approval "
                        f"that cannot name one is not an approval."))

    invoice = await _invoice(session, invoice_id, lock=True)
    outstanding = money(invoice["total_amount"]) - money(invoice["paid"])
    if outstanding <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"{invoice['invoice_number']} is already settled.")
    if amount > outstanding:
        raise HTTPException(
            status_code=400,
            detail=(f"That is more than the {outstanding} outstanding on "
                    f"{invoice['invoice_number']}. Record the amount actually "
                    f"received against this invoice."))

    # Separation of duties. The simplest version of the fraud this company
    # already has a problem with is the person who took the order also
    # confirming it was paid.
    if await get_setting(session, "MANUAL_PAYMENT_SEPARATION_OF_DUTIES", True):
        taker = (await session.execute(
            text("""SELECT so.created_by
                      FROM invoices i
                 LEFT JOIN sales_orders so ON so.id = i.sales_order_id
                     WHERE i.id = :i"""),
            {"i": str(invoice_id)})).scalar()
        if taker is not None and str(taker) == str(actor.id):
            raise HTTPException(
                status_code=403,
                detail=("You took this order, so you cannot also confirm it "
                        "was paid. Ask a colleague who can see the bank "
                        "account to approve it."))

    account_code = ACCOUNT_FOR.get((method or "").upper(), DEFAULT_BANK_ACCOUNT)
    name = (getattr(actor, "full_name", None)
            or getattr(actor, "username", None) or "Unknown")

    entry_id = await _settle(
        session, invoice=invoice, amount=amount, route="STAFF_VERIFIED",
        account_code=account_code,
        description=(f"Payment for {invoice['invoice_number']} confirmed by "
                     f"{name} against {bank_account}"),
        reference=bank_reference, actor_id=actor.id, entry_date=value_date)

    row = (await session.execute(
        text("""INSERT INTO manual_payment_approvals
                    (invoice_id, amount, bank_account, bank_reference,
                     value_date, evidence_url, note, approved_by,
                     approved_by_name, journal_entry_id)
                VALUES (:i, :a, :ba, :br, :vd, :ev, :n, :by, :byn, :je)
                RETURNING id"""),
        {"i": str(invoice_id), "a": str(amount),
         "ba": bank_account.strip(), "br": bank_reference.strip(),
         "vd": value_date, "ev": evidence_url, "n": note,
         "by": str(actor.id), "byn": name,
         "je": str(entry_id) if entry_id else None})).mappings().first()

    return {
        "approval_id": str(row["id"]),
        "invoice_number": invoice["invoice_number"],
        "amount": float(amount),
        "approved_by": name,
        "journal_entry_id": str(entry_id) if entry_id else None,
        "note": ("Recorded against your name permanently. It will appear on "
                 "the unreconciled report until somebody matches it to a "
                 "credit on the bank statement."),
    }


async def unreconciled(session: AsyncSession, *, days: int = 90) -> dict:
    """Manual approvals nobody has matched to a bank credit.

    The control that actually works. The separation of duties and the
    compulsory bank reference are paperwork; this is what surfaces a false
    approval, within weeks, whatever anybody wrote on the form.
    """
    rows = (await session.execute(
        text("""SELECT a.id, a.amount, a.bank_account, a.bank_reference,
                       a.value_date, a.approved_by_name, a.created_at,
                       i.invoice_number, c.name AS customer
                  FROM manual_payment_approvals a
                  JOIN invoices i ON i.id = a.invoice_id
             LEFT JOIN customers c ON c.id = i.customer_id
                 WHERE a.reconciled_at IS NULL
                   AND a.value_date >= CURRENT_DATE - CAST(:d || ' days' AS interval)
                 ORDER BY a.value_date"""),
        {"d": str(int(days))})).mappings().all()

    total = money(sum((money(r["amount"]) for r in rows), Decimal("0.00")))
    return {
        "approvals": [{
            "approval_id": str(r["id"]), "invoice": r["invoice_number"],
            "customer": r["customer"], "amount": float(money(r["amount"])),
            "bank_account": r["bank_account"],
            "bank_reference": r["bank_reference"],
            "value_date": str(r["value_date"]),
            "approved_by": r["approved_by_name"],
            "days_waiting": (date.today() - r["value_date"]).days,
        } for r in rows],
        "count": len(rows),
        "total": float(total),
        "note": ("Each of these is money a member of staff said arrived. "
                 "Matching them against the bank statement is what turns that "
                 "into a fact. An approval that stays here with no matching "
                 "credit is the thing worth asking about."),
    }


async def mark_reconciled(
    session: AsyncSession, *, approval_id: UUID, actor=None,
) -> dict:
    """Confirm an approval matches a credit on the bank statement."""
    row = (await session.execute(
        text("""SELECT id, reconciled_at FROM manual_payment_approvals
                 WHERE id = :i FOR UPDATE"""),
        {"i": str(approval_id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Approval not found.")
    if row["reconciled_at"] is not None:
        raise HTTPException(status_code=400,
                            detail="That approval is already reconciled.")

    name = ((getattr(actor, "full_name", None)
             or getattr(actor, "username", None)) if actor else None)
    await session.execute(
        text("""UPDATE manual_payment_approvals
                   SET reconciled_at = NOW(), reconciled_by_name = :n
                 WHERE id = :i"""),
        {"n": name, "i": str(approval_id)})
    return {"approval_id": str(approval_id), "reconciled_by": name}
