"""Chat: conversations, answer requests, and the server-sent events that stream an answer.

An answer streams as events, RAG → API → browser. The API adds one `message` event first
(the stored message's IDs) and forwards the rest unchanged:

    message → status(searching) → sources → status(writing) → delta… → done | error

Each event is one SSE frame: `event: <name>` and `data: <JSON of the model below>`.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from abb_contracts.base import Contract
from abb_contracts.snapshots import PassageType

# Trimmed before the length check, so a question of only spaces is refused.
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SavedPassage(Contract):
    """A passage as saved in its snapshot: what a citation opens."""

    passage_id: UUID
    dataset_id: UUID
    passage_type: PassageType
    heading_path: list[str]
    text: str
    page_url: str
    page_title: str
    language: str
    collected_at: datetime


class Source(SavedPassage):
    """A passage given to the answer model, numbered as the model cites it: [1], [2], …"""

    number: Annotated[int, Field(ge=1)]
    score: Annotated[
        float,
        Field(description="Higher is closer: cosine similarity (dense) or fused rank (hybrid)"),
    ]


class AnswerRequest(Contract):
    """API → RAG: answer one question from one snapshot. `safety_identifier` is a hash
    that names the asker to OpenAI, so misuse is attributed to them, not to the bank."""

    dataset_id: UUID
    question: Question
    safety_identifier: Annotated[str, Field(max_length=64)] | None = None


class AnswerStage(StrEnum):
    SEARCHING = "searching"
    WRITING = "writing"


class Redaction(StrEnum):
    """Sensitive data the API removed from a question before storing or sending it."""

    CARD_NUMBER = "card_number"
    IBAN = "iban"


class Guardrail(StrEnum):
    """A check that changed the reply. `moderation`: the question was flagged and declined
    without an answer. `no_source`: the answer cited no source and was replaced."""

    MODERATION = "moderation"
    NO_SOURCE = "no_source"


class MessageEvent(Contract):
    """First event from the API: where the question and its answer are stored, and the
    question as stored, with any card numbers or IBANs removed."""

    conversation_id: UUID
    message_id: UUID
    trace_id: str
    question: str
    redactions: list[Redaction] = Field(default_factory=list)


class StatusEvent(Contract):
    stage: AnswerStage


class SourcesEvent(Contract):
    sources: list[Source]


class DeltaEvent(Contract):
    text: str


class TokenUsage(Contract):
    input_tokens: int
    output_tokens: int


class AnswerTimings(Contract):
    retrieval_ms: float
    generation_ms: float
    first_text_ms: float | None = Field(
        description="From the start of generation to the first answer text"
    )
    moderation_ms: float | None = Field(
        default=None, description="The moderation check, run alongside retrieval"
    )


class DoneEvent(Contract):
    """The answer is complete. `cited_passage_ids` are the valid citations, in order of first
    use; `answer_found` is false when the answer cited no source. When a guardrail fired,
    `replacement` is the text to show instead of the streamed text."""

    cited_passage_ids: list[UUID]
    answer_found: bool
    model: str
    prompt_version: str
    usage: TokenUsage | None
    timings: AnswerTimings
    guardrail: Guardrail | None = None
    replacement: str | None = None


class ErrorEvent(Contract):
    message: str


AnswerEventData = MessageEvent | StatusEvent | SourcesEvent | DeltaEvent | DoneEvent | ErrorEvent
EventName = Literal["message", "status", "sources", "delta", "done", "error"]

EVENT_TYPES: dict[str, type[Contract]] = {
    "message": MessageEvent,
    "status": StatusEvent,
    "sources": SourcesEvent,
    "delta": DeltaEvent,
    "done": DoneEvent,
    "error": ErrorEvent,
}
_EVENT_NAMES = {model: name for name, model in EVENT_TYPES.items()}


class AnswerEvent(Contract):
    """One server-sent event of an answer stream (documents the stream in OpenAPI)."""

    event: EventName
    data: AnswerEventData


def encode_event(event: Contract) -> bytes:
    """One SSE frame. JSON has no raw newlines, so `data` fits on one line."""
    return f"event: {_EVENT_NAMES[type(event)]}\ndata: {event.model_dump_json()}\n\n".encode()


def decode_event(name: str, data: str) -> Contract:
    """Parse one SSE frame; raises KeyError for an unknown event, ValidationError for bad data."""
    return EVENT_TYPES[name].model_validate_json(data)


class NewConversation(Contract):
    """Browser → API: start a conversation pinned to a ready snapshot."""

    dataset_id: UUID


class ConversationSummary(Contract):
    conversation_id: UUID
    dataset_id: UUID
    created_at: datetime


class AskRequest(Contract):
    """Browser → API: a question in a conversation."""

    question: Question
