"""Chat: conversations, answer requests, and the server-sent events that stream an answer.

An answer streams as events, RAG → API → browser. The API adds one `message` event first
(the stored message's IDs) and forwards the rest unchanged:

    message → status(searching) → sources → status(writing) → delta… → done | error

The answer model may use up to two tools before it answers. Each adds a `status` naming
the step, and new `sources` when it found more. A `status` other than `writing` discards
any text streamed before it. A comparison sends `comparison` and then one `row` per
attribute instead of text:

    … → status(comparing) → sources → comparison → row… → done | error

A location question sends one `places` event instead of text.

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


MAX_TURNS = 3
MAX_TURN_ANSWER = 2000
MAX_COMPARED = 5  # the bank has five credit cards
# A question may grow past 2,000 characters when markers replace the card numbers in it.
MAX_STORED_QUESTION = 4000

CardIds = Annotated[list[str], Field(min_length=2, max_length=MAX_COMPARED)]


class Location(Contract):
    """Where the user is, when they chose to share it. It is used for one question and never
    stored, logged or sent to OpenAI."""

    latitude: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
    longitude: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


class PastTurn(Contract):
    """An earlier question of the conversation and the reply shown for it. `options` are
    the choices offered when the reply asked which product was meant."""

    question: Annotated[str, Field(max_length=MAX_STORED_QUESTION)]
    answer: Annotated[str, Field(max_length=MAX_TURN_ANSWER)]
    options: list[str] = Field(default_factory=list)


class AnswerRequest(Contract):
    """API → RAG: answer one question from one snapshot. `history` holds the latest turns,
    oldest first. `compare` names the cards picked on the page, which are then compared
    without the model having to choose. `safety_identifier` is a hash that names the asker
    to OpenAI, so misuse is attributed to them, not to the bank."""

    dataset_id: UUID
    question: Annotated[str, Field(min_length=1, max_length=MAX_STORED_QUESTION)]
    history: Annotated[list[PastTurn], Field(max_length=MAX_TURNS)] = Field(default_factory=list)
    compare: CardIds | None = None
    location: Location | None = None
    safety_identifier: Annotated[str, Field(max_length=64)] | None = None


class AnswerStage(StrEnum):
    SEARCHING = "searching"
    LISTING = "listing"
    COMPARING = "comparing"
    LOCATING = "locating"
    WRITING = "writing"


class ReplyType(StrEnum):
    """`clarification`: the reply asks which product was meant, and offers `options`.
    `comparison`: the reply is a table, sent as `comparison` and `row` events. `places`: a
    list of branches, ATMs or terminals, sent as one `places` event. `location_request`: the
    reply asks for an area or the user's position."""

    ANSWER = "answer"
    CLARIFICATION = "clarification"
    COMPARISON = "comparison"
    PLACES = "places"
    LOCATION_REQUEST = "location_request"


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
    """The step being worked on. `query` is the model's own query when it searches again."""

    stage: AnswerStage
    query: str | None = None


class SourcesEvent(Contract):
    """Every source given to the model so far; a later event replaces an earlier one."""

    sources: list[Source]


class DeltaEvent(Contract):
    text: str


class ComparedCard(Contract):
    card_id: str
    name: str


class ComparisonEvent(Contract):
    """A comparison table opens: its columns, in order. Its rows follow."""

    cards: list[ComparedCard]


class ComparisonCell(Contract):
    """One card's value. Without `cited_passage_ids`, `text` is the fixed sentence saying the
    uploaded data does not state it."""

    text: str
    cited_passage_ids: list[UUID]


class RowEvent(Contract):
    """One attribute of a comparison, with one cell per card."""

    attribute: str
    cells: list[ComparisonCell]


class Comparison(ComparisonEvent):
    """A whole comparison, as stored with its message."""

    rows: list[RowEvent]


class Place(Contract):
    """One spot with a branch, ATM or terminal, as the bank lists it. `count` is how many of
    them stand there; `passage_id` is the saved entry. `hours_note` says when the bank's
    language versions give different hours."""

    passage_id: UUID
    name: str
    address: str | None
    distance_m: int
    count: int
    features: list[str]
    opening_hours: list[str]
    hours_note: str | None = None
    phones: list[str]
    latitude: float
    longitude: float


class PlacesEvent(Contract):
    """Places by distance from a named area's middle, or from the user (`near_user`). The
    second list would give the user's position away, so it is shown and never stored."""

    title: str
    note: str | None
    near_user: bool
    places: list[Place]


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


class ToolStep(Contract):
    """One tool the answer model used, and what it asked for."""

    tool: str
    detail: str
    duration_ms: float


class DoneEvent(Contract):
    """The answer is complete. `cited_passage_ids` are the valid citations, in order of first
    use; `answer_found` is false when the answer cited no source. When a guardrail fired,
    `replacement` is the text to show instead of the streamed text. A clarification lists its
    `options`; it states no facts, so it cites nothing and no guardrail applies.
    `resolved_query` is the last search made for the question."""

    cited_passage_ids: list[UUID]
    answer_found: bool
    model: str
    prompt_version: str
    usage: TokenUsage | None
    timings: AnswerTimings
    guardrail: Guardrail | None = None
    replacement: str | None = None
    reply_type: ReplyType = ReplyType.ANSWER
    options: list[str] = Field(default_factory=list)
    steps: list[ToolStep] = Field(default_factory=list)
    resolved_query: str | None = None


class ErrorEvent(Contract):
    message: str


AnswerEventData = (
    MessageEvent
    | StatusEvent
    | SourcesEvent
    | DeltaEvent
    | ComparisonEvent
    | RowEvent
    | PlacesEvent
    | DoneEvent
    | ErrorEvent
)
EventName = Literal[
    "message", "status", "sources", "delta", "comparison", "row", "places", "done", "error"
]

EVENT_TYPES: dict[str, type[Contract]] = {
    "message": MessageEvent,
    "status": StatusEvent,
    "sources": SourcesEvent,
    "delta": DeltaEvent,
    "comparison": ComparisonEvent,
    "row": RowEvent,
    "places": PlacesEvent,
    "done": DoneEvent,
    "error": ErrorEvent,
}
_LINE_BREAKS = {code: f"\\u{code:04x}" for code in (0x85, 0x2028, 0x2029)}
_EVENT_NAMES = {model: name for name, model in EVENT_TYPES.items()}


class AnswerEvent(Contract):
    """One server-sent event of an answer stream (documents the stream in OpenAPI)."""

    event: EventName
    data: AnswerEventData


def encode_event(event: Contract) -> bytes:
    """One SSE frame. JSON has no raw newlines, so `data` fits on one line. The other
    characters that readers may take for a line break (httpx does) are escaped; scraped text
    holds some, and one would cut the event short."""
    data = event.model_dump_json().translate(_LINE_BREAKS)
    return f"event: {_EVENT_NAMES[type(event)]}\ndata: {data}\n\n".encode()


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
    """Browser → API: a question in a conversation. `compare` holds the IDs of the cards
    chosen in the card pickers; `location` is sent when the user shares it."""

    question: Question
    compare: CardIds | None = None
    location: Location | None = None
