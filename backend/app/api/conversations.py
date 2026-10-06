"""The shared inbox: reading threads, and taking the wheel from the agent.

Every route here is for staff. The provider webhook that feeds messages IN
lives elsewhere and is unauthenticated by necessity; nothing in this file is.

Taking over is NOT admin-only. The whole point is that whichever rep is
watching when a customer gets annoyed can step in that second, and a
permission check that sends them to find an administrator first defeats it.
It is recorded against their name instead, which is the control that
actually matters here.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.api.auth import require_distribution_access
from app.models import User
from app.services import conversations as svc

router = APIRouter(prefix='/api/conversations', tags=['Conversations'])


class ReasonIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class SendIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=4000)


class IdentifyIn(BaseModel):
    customer_id: UUID


@router.get('')
async def list_threads(
    status: str = Query('OPEN'),
    handling: Optional[str] = Query(None),
    mine: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """The inbox, newest activity first."""
    return await svc.threads(
        session, status=status, handling=handling,
        assigned_to=user.id if mine else None, limit=limit)


@router.get('/{conversation_id}')
async def read_thread(
    conversation_id: UUID,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """One conversation in full, including who was answering it and when."""
    return await svc.thread(session, conversation_id=conversation_id)


@router.post('/{conversation_id}/send')
async def send(
    conversation_id: UUID, payload: SendIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Reply as yourself. Takes the thread over if the agent was holding it.

    The message is committed to the transcript BEFORE it is handed to
    WhatsApp, so a provider failure leaves a visible undelivered message
    rather than one the customer received and this system never recorded.
    """
    result = await svc.send_as_staff(
        session, conversation_id=conversation_id, body=payload.body,
        actor=user)
    await session.commit()

    delivery = await svc.deliver(session, message_id=result["message_id"])
    await session.commit()
    return result | {"delivery": delivery}


@router.post('/{conversation_id}/take-over')
async def take_over(
    conversation_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Stop the agent and hold this conversation yourself, from this moment."""
    result = await svc.take_over(
        session, conversation_id=conversation_id, actor=user,
        reason=payload.reason)
    await session.commit()
    return result


@router.post('/{conversation_id}/hand-back')
async def hand_back(
    conversation_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Give the thread back to the agent. Nothing does this on a timer."""
    result = await svc.hand_back(
        session, conversation_id=conversation_id, actor=user,
        reason=payload.reason)
    await session.commit()
    return result


@router.post('/{conversation_id}/pause')
async def pause(
    conversation_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Park the thread: nobody answers automatically until somebody decides."""
    result = await svc.pause(
        session, conversation_id=conversation_id, actor=user,
        reason=payload.reason)
    await session.commit()
    return result


@router.post('/{conversation_id}/identify')
async def identify(
    conversation_id: UUID, payload: IdentifyIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Say which customer this number belongs to."""
    result = await svc.identify_as(
        session, conversation_id=conversation_id,
        customer_id=payload.customer_id, actor=user)
    await session.commit()
    return result


@router.post('/{conversation_id}/close')
async def close(
    conversation_id: UUID, payload: ReasonIn,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_distribution_access),
):
    """Close the thread. A new message from the customer opens a fresh one."""
    result = await svc.close(
        session, conversation_id=conversation_id, actor=user,
        reason=payload.reason)
    await session.commit()
    return result
