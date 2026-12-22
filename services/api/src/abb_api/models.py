"""Tables in the `app` schema. The application API is the only writer.

`dataset_id` refers to a snapshot owned by the RAG service. There is no cross-schema foreign
key: the services share a database server, not tables, and the RAG service validates IDs.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, MetaData, Text, Uuid, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "app"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class Conversation(Base):
    """A chat pinned to one snapshot for its whole life."""

    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID]
    title: Mapped[str | None] = mapped_column(Text)
    # "user:<account ID>" or "guest:<hash>"; null for one from before accounts.
    owner: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ClaimedGuest(Base):
    """A guest whose conversations moved to an account; the guest ID is spent."""

    __tablename__ = "claimed_guests"

    owner: Mapped[str] = mapped_column(Text, primary_key=True)
    claimed_by: Mapped[str] = mapped_column(Text)
    claimed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Usage(Base):
    """How often something was used in one hour or day, for the usage limits."""

    __tablename__ = "usage"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True)
    count: Mapped[int]


class Message(Base):
    """One exchange: the user's question and the assistant's answer, with timings.

    `status` separates completed answers from interrupted or failed streams so analytics
    never count a partial answer as a success. `answer_found` is false when the answer
    reported that the uploaded data lacked the information.
    """

    __tablename__ = "messages"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    interaction_type: Mapped[str] = mapped_column(Text)
    question: Mapped[str] = mapped_column(Text)
    resolved_query: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    cited_passage_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), default=list)
    status: Mapped[str] = mapped_column(Text)
    answer_found: Mapped[bool | None]
    asked_at: Mapped[datetime] = mapped_column(server_default=func.now())
    first_event_at: Mapped[datetime | None]
    first_token_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    timings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    trace_id: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)
    # Card numbers or IBANs removed from the question before it was stored.
    redactions: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    # The guardrail that changed the reply, and the model's own text when it was replaced.
    guardrail: Mapped[str | None] = mapped_column(Text)
    model_answer: Mapped[str | None] = mapped_column(Text)
    # How the reply was given: an answer, a "which product?" question with its options, or a
    # comparison table. Null until the reply is complete.
    reply_type: Mapped[str | None] = mapped_column(Text)
    options: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    comparison: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
