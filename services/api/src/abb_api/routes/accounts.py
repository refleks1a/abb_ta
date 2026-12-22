"""The deployment's public settings, the caller, their conversations, and the handover of a
guest's conversations to an account."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from abb_api.config import Settings
from abb_api.db import SessionDep
from abb_api.identity import GUEST_HEADER, IdentityDep, guest_owner
from abb_api.models import ClaimedGuest, Conversation, Message
from abb_api.routes.analytics import recent
from abb_contracts.accounts import (
    AppConfig,
    ClaimResult,
    ConversationDetail,
    ConversationItem,
    ConversationList,
    FirebaseConfig,
    Me,
)

router = APIRouter(tags=["accounts"])

MAX_CONVERSATIONS = 100


@router.get("/config")
async def config(request: Request) -> AppConfig:
    """What the page needs to know about this deployment. Nothing here is secret."""
    settings: Settings = request.app.state.settings
    auth = None
    if settings.accounts_enabled:
        auth = FirebaseConfig(
            api_key=settings.firebase_api_key or "",
            auth_domain=settings.firebase_auth_domain or "",
            project_id=settings.firebase_project_id or "",
            app_id=settings.firebase_app_id or "",
        )
    return AppConfig(auth=auth)


@router.get("/me")
async def me(identity: IdentityDep) -> Me:
    return Me(user_id=identity.user_id, operator=identity.operator)


@router.post("/me/claim")
async def claim(identity: IdentityDep, request: Request, session: SessionDep) -> ClaimResult:
    """Move the guest's conversations to the account that is signed in. A guest ID can be
    handed over once; after that it owns nothing and can start nothing."""
    if identity.user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to keep your conversations.")
    guest = guest_owner(request.headers.get(GUEST_HEADER))
    if guest is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No guest ID was sent.")
    claimed = await session.execute(
        insert(ClaimedGuest)
        .values(owner=guest, claimed_by=identity.owner)
        .on_conflict_do_nothing()
        .returning(ClaimedGuest.owner)
    )
    if claimed.first() is None:
        return ClaimResult(moved=0)
    moved = await session.execute(
        update(Conversation)
        .where(Conversation.owner == guest)
        .values(owner=identity.owner)
        .returning(Conversation.id)
    )
    count = len(moved.all())
    await session.commit()
    return ClaimResult(moved=count)


@router.get("/conversations")
async def my_conversations(identity: IdentityDep, session: SessionDep) -> ConversationList:
    """The caller's own conversations with at least one question, latest first."""
    if identity.owner is None:
        return ConversationList(conversations=[])
    last = func.max(Message.asked_at)
    rows = await session.execute(
        select(Conversation, last, func.count(Message.id))
        .join(Message, Message.conversation_id == Conversation.id)
        .where(Conversation.owner == identity.owner)
        .group_by(Conversation.id)
        .order_by(last.desc(), Conversation.id)
        .limit(MAX_CONVERSATIONS)
    )
    return ConversationList(
        conversations=[
            ConversationItem(
                conversation_id=conversation.id,
                dataset_id=conversation.dataset_id,
                title=conversation.title or "",
                last_asked_at=asked_at,
                questions=count,
            )
            for conversation, asked_at, count in rows
        ]
    )


@router.get("/conversations/{conversation_id}")
async def my_conversation(
    conversation_id: UUID, identity: IdentityDep, session: SessionDep
) -> ConversationDetail:
    """One of the caller's conversations, to read again. Another person's does not exist."""
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or not identity.may_use(conversation):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such conversation.")
    messages = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.asked_at, Message.id)
    )
    return ConversationDetail(
        conversation_id=conversation.id,
        dataset_id=conversation.dataset_id,
        messages=[recent(message) for message in messages],
    )
