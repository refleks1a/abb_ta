"""Answer a question from one snapshot: screen, retrieve, let the model decide, check.

The question is screened by the moderation check while it is searched; a flagged question
is declined before the answer model sees it. The model then gets the last turns of the
conversation and the top passages, numbered [1]…[n]. If those answer the question it
answers at once. If not, it may use up to two tools: search again with its own query, list
the bank's cards, compare cards, find branches and ATMs, or ask which product is meant.

Whatever it does, the reply is checked before it counts:

- an answer cites passages by number; the numbers are mapped back to passage IDs, and
  numbers that were never sent are dropped. An answer with no valid citation is "not found
  in the uploaded data", and a fixed sentence replaces its text;
- a comparison is checked cell by cell (see `comparison`);
- a "which product?" question is a fixed sentence, and offers only products named in the
  conversation, the question, the sources or the card list;
- a list of branches or ATMs is written in code from the bank's own list (see `places`).
"""

import asyncio
import logging
import re
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from uuid import UUID

from opentelemetry import trace
from opentelemetry.context import Context, get_current
from opentelemetry.trace import Span
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_contracts.base import Contract
from abb_contracts.chat import (
    MAX_COMPARED,
    AnswerRequest,
    AnswerStage,
    AnswerTimings,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    Guardrail,
    Place,
    PlacesEvent,
    ReplyType,
    Source,
    SourcesEvent,
    StatusEvent,
    TokenUsage,
    ToolStep,
)
from abb_contracts.snapshots import CardType, SearchMode
from abb_rag import place_replies, telemetry
from abb_rag.answer_model import AnswerModel, ChatMessage, GenerationError, ToolCall, Usage
from abb_rag.cards import MAIN_LANGUAGE, Card, CardCatalog, key_passages
from abb_rag.comparison import (
    CardEvidence,
    RowReader,
    comparison_prompt,
    gather_evidence,
    table_schema,
)
from abb_rag.embeddings import Embedder, EmbeddingError
from abb_rag.errors import DATABASE_UNAVAILABLE, UNREACHABLE
from abb_rag.guardrails import (
    DECLINED,
    NOT_FOUND,
    WHICH_CARD,
    WHICH_PRODUCT,
    Language,
    ModerationError,
    Moderator,
    language_of,
    shown_language,
)
from abb_rag.place_replies import ASK_WHERE, FEATURE_NAMES, UNKNOWN_PLACE
from abb_rag.places import (
    Feature,
    Position,
    find_area,
    nearest_points,
    offers,
    point_entries,
    snapshot_points,
)
from abb_rag.places import (
    words as place_words,
)
from abb_rag.prompts import (
    ANSWER_PROMPT,
    COMPARISON_PROMPT,
    MAX_TOOL_CALLS,
    PROMPT_VERSION,
    answer_in,
    build_prompt,
    cited_numbers,
    history_text,
    picked_option,
    sources_text,
    tool_schemas,
)
from abb_rag.retrieval import HybridConfig, as_source, hybrid, merged, nearest

log = logging.getLogger(__name__)

MAX_QUERY = 2000
MAX_OPTIONS = 5
MAX_PLACES = 5
MAX_AREA = 100
_TRAILING_NOTE = re.compile(r"\s*\([^()]*\)$")  # "TamKart Platinum (credit card)"
# Words of card names that do not tell one card from another in a question.
_GENERIC_WORDS = set(
    "abb visa mc card kart карта kredit credit кредит debet debit дебет".split()  # noqa: SIM905
)
_COMPARATIVE = re.compile(
    r"\bhans[ıi]\w*\b.*\b(daha|ən|en)\b"
    r"|\bwhich\b.*\b(more|less|better|best|(?:low|high|cheap|long|short|bigg|larg|small)e(?:r|st))\b"
    r"|\b(как|котор)\w+\b.*\b(ниже|выше|дешевле|дороже|лучше|больше|меньше|выгоднее|дольше)\b"
)
_PRICE = re.compile(
    r"\b(cost|price|fee|how much|commission|tariff|limit)"
    r"|\b(qiymət|qiymet|neçəyə|neceye|haqqı|komissiya|tarif)"
    r"|\b(сколько стоит|стоимость|стоит|цена|комисси|тариф|лимит)"
)
_WHERE = re.compile(
    r"\b(where|near|nearest|closest|address|hara|yaxın|yaxin|ünvan|unvan|где|ближайш|рядом|адрес)"
)
_NEAR_ME = re.compile(
    r"\b(?:near(?:est|by|er)?|clos(?:e|est|er)|next|around)\b[^.?!]*\b(?:me|my location|here)\b"
    r"|\b(?:mənə|mene)\b[^.?!]*\b(?:yaxın|yaxin)|\b(?:yaxınlığımda|yaxinligimda|yanımda)"
    r"|\b(?:ближайш|ближе|рядом|недалеко|возле|около)\w*\b[^.?!]*\b(?:мне|мной|меня)\b"
)
_AZ_ENDINGS = re.compile(r"(?:n?[ıiuü]n?|n?d[aə]n?|y?l[aə]|l[aə]r|d[ıiuü]r|y?[aə]|s[ıiuü])*")
# What the model is told when it calls a tool with arguments that cannot be used.
REFUSALS = {
    "search": "The query was empty.",
    "ask_which_product": "Do not ask. Either fewer than two of these products exist, or the "
    "question already names the one it means, or it asks which of them is better in some way: "
    "then compare them all with `compare_cards`. To compare that one with the product under "
    "discussion, call `compare_cards`; otherwise answer now, for "
    "each product and version it names.",
    "find_service_points": "This question is about a price or a limit, not about where something "
    "is. Answer it from the sources, or call `search`.",
    "compare_cards": f"A comparison takes two to {MAX_COMPARED} different cards from the list. "
    "For more, call `list_cards`; for something else, answer from the sources.",
}


@dataclass(frozen=True)
class AnswerService:
    """What answering needs, the same for every question."""

    sessions: async_sessionmaker[AsyncSession]
    embedder: Embedder
    model: AnswerModel
    moderator: Moderator | None = None
    passages: int = 8
    followup_passages: int = 4
    search: HybridConfig = field(default_factory=HybridConfig)
    mode: SearchMode = SearchMode.HYBRID  # dense only in experiments


def reply_language(request: AnswerRequest, cards: CardCatalog) -> Language | None:
    """The language to reply in, when the conversation shows it. A question that does not
    show its own ("TamKart Gold", "cashback?") continues in that of the ones before it."""
    questions = [turn.question for turn in request.history]
    if not picked_option(request.question, request.history):
        # Only names ("Xırdalan"), whose letters say nothing about the language, come last.
        words = cards.without_names(request.question).split()
        only_names = bool(questions) and not any(word[0].islower() for word in words)
        questions.insert(0 if only_names else len(questions), request.question)
    shown = (shown_language(cards.without_names(text)) for text in reversed(questions))
    return next((language for language in shown if language), None)


async def answer_events(
    service: AnswerService,
    request: AnswerRequest,
    cards: CardCatalog,
    trace_id: str,
    has_points: bool = False,
) -> AsyncGenerator[Contract]:
    """The event stream for one answer. Never raises for expected failures: it ends with an
    `error` event instead. Closing it early (the client left) stops the model's stream."""
    async with aclosing(_Answer(service, request, cards, trace_id, has_points).events()) as events:
        async for event in events:
            yield event


class _Answer:
    """One question on its way to a reply."""

    def __init__(
        self,
        service: AnswerService,
        request: AnswerRequest,
        cards: CardCatalog,
        trace_id: str,
        has_points: bool = False,
    ) -> None:
        self.service = service
        self.has_points = has_points
        self.request = request
        self.cards = cards
        self.shown_language = reply_language(request, cards)
        self.language: Language = self.shown_language or "en"
        self.log_fields: dict[str, object] = {
            "trace_id": trace_id,
            "dataset_id": str(request.dataset_id),
        }
        self.sources: list[Source] = []
        self.steps: list[ToolStep] = []
        # Every step's parent, passed on by hand: a stream's `yield`s leave the context.
        self.context: Context = get_current()
        self.resolved_query: str | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.counted_usage = False
        self.started = time.perf_counter()
        self.generation_started: float | None = None
        self.first_text_ms: float | None = None
        self.retrieval_ms = 0.0
        self.moderation_ms: float | None = None

    async def events(self) -> AsyncGenerator[Contract]:
        with telemetry.step("answer", self.context, snapshot=str(self.request.dataset_id)) as span:
            self.context = trace.set_span_in_context(span, self.context)
            async with aclosing(self._told()) as events:
                async for event in events:
                    if isinstance(event, DoneEvent):
                        _describe(span, event, len(self.sources))
                    elif isinstance(event, ErrorEvent):
                        span.set_attribute("result", "error")
                    yield event

    async def _told(self) -> AsyncGenerator[Contract]:
        """The events, with every expected failure told as an `error` event."""
        finished = False
        try:
            async with aclosing(self._events()) as events:
                async for event in events:
                    # Set first: a reader may stop as soon as it has the last event.
                    finished = isinstance(event, DoneEvent | ErrorEvent)
                    yield event
        except UNREACHABLE as exc:
            finished = True
            log.warning(
                "database unavailable while answering",
                extra={"fields": {**self.log_fields, "error_type": type(exc).__name__}},
            )
            yield ErrorEvent(message=DATABASE_UNAVAILABLE)
        except (EmbeddingError, GenerationError) as exc:
            finished = True
            log.warning("answer failed", extra={"fields": {**self.log_fields, "error": str(exc)}})
            yield ErrorEvent(message=str(exc))
        finally:
            if not finished:
                log.info("answer stopped before it finished", extra={"fields": self.log_fields})

    async def _events(self) -> AsyncGenerator[Contract]:
        picked = [card for id_ in self.request.compare or [] if (card := self.cards.by_id(id_))]
        yield StatusEvent(stage=AnswerStage.COMPARING if picked else AnswerStage.SEARCHING)
        moderator = self.service.moderator
        screening = asyncio.create_task(self._screen(moderator)) if moderator else None
        evidence: CardEvidence | None = None
        try:
            if picked:
                evidence = await self._card_evidence(picked, [])
            else:
                self.sources = await self._first_search()
            self.retrieval_ms = (time.perf_counter() - self.started) * 1000
            flagged = await screening if screening else False
        finally:
            if screening and not screening.done():
                screening.cancel()
        if flagged:
            log.info("question declined by moderation", extra={"fields": self.log_fields})
            yield self._done(guardrail=Guardrail.MODERATION, replacement=DECLINED[self.language])
            return

        self.generation_started = time.perf_counter()
        reply = self._compare(evidence, []) if evidence else self._reply()
        async with aclosing(reply) as events:
            async for event in events:
                yield event

    async def _screen(self, moderator: Moderator) -> bool:
        """Whether the question is flagged. A failed check lets the question through:
        blocking every question during an outage would hurt more."""
        started = time.perf_counter()
        try:
            with telemetry.scope("moderation", self.context):
                flagged = await moderator.flagged(self.request.question)
        except ModerationError as exc:
            log.warning(
                "moderation unavailable; answering anyway",
                extra={"fields": {**self.log_fields, "error": str(exc)}},
            )
            return False
        self.moderation_ms = (time.perf_counter() - started) * 1000
        return flagged

    # Retrieval

    async def _first_search(self) -> list[Source]:
        """The question's passages. A follow-up is also searched joined to the earlier
        questions, which name the product it leaves out ("and the grace period?")."""
        question, earlier = self.request.question, self.request.history
        if not earlier or not self.service.followup_passages:
            self.resolved_query = question
            return await self._search(question, self.service.passages)
        joined = " ".join([question, *(turn.question for turn in reversed(earlier))])[:MAX_QUERY]
        self.resolved_query = joined
        [alone, in_context] = await asyncio.gather(
            self._search(question, self.service.passages),
            self._search(joined, self.service.followup_passages),
        )
        return merged(alone, in_context)

    async def _search(self, query: str, limit: int) -> list[Source]:
        mode = self.service.mode
        with telemetry.scope("search", self.context, mode=mode, limit=limit) as span:
            with telemetry.scope("search.embed"):
                [vector] = await self.service.embedder.embed([query])
            async with self.service.sessions() as session:
                if mode is SearchMode.DENSE:
                    return await nearest(session, self.request.dataset_id, vector, limit)
                found = await hybrid(
                    session,
                    self.request.dataset_id,
                    query,
                    vector,
                    limit,
                    language_of(self.cards.without_names(query)),
                    self.service.search,
                )
            span.set_attribute("passages", [str(source.passage_id) for source in found])
            return found

    async def _card_evidence(self, cards: list[Card], attributes: list[str]) -> CardEvidence:
        query = "; ".join(attributes)[:MAX_QUERY] or self.request.question
        with telemetry.scope("search.cards", self.context, cards=len(cards)):
            [vector] = await self.service.embedder.embed([query])
            async with self.service.sessions() as session:
                return await gather_evidence(
                    session, self.request.dataset_id, cards, vector, self.language
                )

    # The reply

    async def _reply(self) -> AsyncGenerator[Contract]:
        """Text, with up to `MAX_TOOL_CALLS` tools before it."""
        yield SourcesEvent(sources=self.sources)
        yield StatusEvent(stage=AnswerStage.WRITING)
        request = self.request
        # Never ask twice in a row: after "which card?", the next reply is an answer.
        may_ask = not (request.history and request.history[-1].options)
        tools = tool_schemas(self.cards.names(self.language), may_ask, self.has_points)
        messages: list[ChatMessage] = [
            {"role": "system", "content": ANSWER_PROMPT},
            {
                "role": "user",
                "content": build_prompt(
                    request.question,
                    self.sources,
                    request.history,
                    self.shown_language,
                    request.location is not None,
                ),
            },
        ]
        text = ""
        for tools_left in range(MAX_TOOL_CALLS, -1, -1):
            text, call = "", None
            stream = self.service.model.stream(
                messages, tools if tools_left else (), request.safety_identifier
            )
            with telemetry.step("generate", self.context, tools_left=tools_left) as span:
                async with aclosing(stream) as pieces:
                    async for piece in pieces:
                        if isinstance(piece, Usage):
                            self._count(piece, span)
                        elif isinstance(piece, ToolCall):
                            call = piece
                            span.set_attribute("tool", piece.name)
                        else:
                            self._first_text()
                            text += piece
                            yield DeltaEvent(text=piece)
            if call is None:
                break

            self.first_text_ms = None  # a status event discards text written before a tool
            log.info(
                "answer model used a tool",
                extra={"fields": {**self.log_fields, "tool": call.name}},
            )
            ending = self._ending(call)
            if ending is not None:
                async with aclosing(ending) as events:
                    async for event in events:
                        yield event
                return
            if call.name == "search":
                query = _query(call)
                yield StatusEvent(stage=AnswerStage.SEARCHING, query=query or None)
            elif call.name == "list_cards":
                yield StatusEvent(stage=AnswerStage.LISTING)
            result = await self._look_up(call)
            messages += [
                call.as_message(),
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": f"{result}\n\n{answer_in(self.shown_language)}",
                },
            ]
            yield SourcesEvent(sources=self.sources)
            yield StatusEvent(stage=AnswerStage.WRITING)
            if call.name == "list_cards":  # every card is there now; answer from them
                tools = []

        numbers = cited_numbers(text, len(self.sources))
        if numbers:
            yield self._done(cited=[self.sources[number - 1].passage_id for number in numbers])
        else:
            # The reply's language, not the question's: people often type Azerbaijani
            # without its special letters, but the model writes them.
            language = shown_language(self.cards.without_names(text)) or self.language
            yield self._done(guardrail=Guardrail.NO_SOURCE, replacement=NOT_FOUND[language])

    def _ending(self, call: ToolCall) -> AsyncGenerator[Contract] | None:
        """The rest of the reply, for a tool that ends it. None when the tool only looks
        something up, or was called with too few usable products."""
        arguments = call.parsed()
        if call.name == "ask_which_product":
            options = self._valid_options(arguments.get("options"))
            if len(options) < 2 or self._already_named(options) or _chooses(self.request.question):
                return None
            return self._clarify(options)
        if (
            call.name == "find_service_points"
            and self.has_points
            and not _asks_price(self.request.question)
        ):
            return self._find_places(call)
        if call.name == "compare_cards":
            cards = self._named_cards(arguments.get("cards"))
            attributes = _strings(arguments.get("attributes"))
            if 2 <= len(cards) <= MAX_COMPARED:
                return self._compare_named(cards, attributes)
        return None

    async def _clarify(self, options: list[str]) -> AsyncGenerator[Contract]:
        """Ask which product is meant, in a fixed sentence, with the products as choices."""
        self._step("ask_which_product", " / ".join(options), time.perf_counter())
        only_cards = all(self.cards.like(option) for option in options)
        sentences = WHICH_CARD if only_cards else WHICH_PRODUCT
        self._first_text()
        yield DeltaEvent(text=sentences[self.language])
        yield self._done(reply_type=ReplyType.CLARIFICATION, options=options)

    async def _find_places(self, call: ToolCall) -> AsyncGenerator[Contract]:
        """The nearest places, written in code from the bank's own list, or a question where
        to look."""
        yield StatusEvent(stage=AnswerStage.LOCATING)
        started = time.perf_counter()
        arguments = call.parsed()
        kind = str(arguments.get("kind"))
        kinds = {"atm": {"atm"}, "payment_terminal": {"payment_terminal"}}.get(
            kind, {"branch", "department"}
        )
        kind = kind if kind in ("atm", "payment_terminal") else "branch"
        asked = [Feature(f) for f in _strings(arguments.get("features")) if f in set(Feature)]
        named = str(arguments.get("area") or "").strip()[:MAX_AREA]
        if _asks_near_me(self.request.question) and not self._names_area(named):
            named = ""  # an area of an earlier question; this one is about the user
        location = self.request.location
        use_location = location is not None and (bool(arguments.get("near_me")) or not named)
        # What was looked for, never where the user is.
        self._step(call.name, ", ".join([kind, *asked, "near me" if use_location else named]), 0)

        async with self.service.sessions() as session:
            points = await snapshot_points(session, self.request.dataset_id)
            # Off the event loop: a whole city takes about 0.1 s, and other answers stream.
            area = (
                None
                if use_location or not named
                else await asyncio.to_thread(find_area, named, points)
            )
            if location is not None and use_location:
                origin = Position(location.latitude, location.longitude)
            elif area is not None:
                origin = area.center
            else:
                self._first_text()
                ask = UNKNOWN_PLACE if named else ASK_WHERE
                yield DeltaEvent(text=ask[self.language])
                yield self._done(reply_type=ReplyType.LOCATION_REQUEST)
                return
            of_kind = [point for point in points if point.kind in kinds]
            unknown = [f for f in asked if not any(offers(point, [f]) for point in of_kind)]
            features = [feature for feature in asked if feature not in unknown]
            fitting = [point for point in of_kind if offers(point, features)]
            found = nearest_points(fitting, origin, MAX_PLACES, area)
            entries = await point_entries(
                session,
                self.request.dataset_id,
                [spot.points[0].point_id for spot in found],
                self.language,
            )
        none_inside = (
            area is not None
            and area.is_place
            and not any(point.point_id in area.members for point in fitting)
        )
        shown = [
            (spot, entries[id_]) for spot in found if (id_ := spot.points[0].point_id) in entries
        ]
        self.sources = [
            as_source(entry.passage, entry.page, number, 1.0)
            for number, (_, entry) in enumerate(shown, 1)
        ]
        self.steps[-1] = self.steps[-1].model_copy(
            update={"duration_ms": round((time.perf_counter() - started) * 1000, 1)}
        )
        self._first_text()
        yield SourcesEvent(sources=self.sources)
        yield PlacesEvent(
            title=place_replies.title(self.language, kind, features, named if area else None),
            note=place_replies.note(self.language, unknown, none_inside),
            near_user=area is None,
            places=[
                Place(
                    passage_id=entry.passage.id,
                    name=entry.point.name,
                    address=entry.point.address,
                    distance_m=round(spot.distance),
                    count=len(spot.points),
                    features=[FEATURE_NAMES[self.language][f] for f in spot.features],
                    opening_hours=entry.hours,
                    hours_note=entry.hours_note,
                    phones=list(entry.point.phones),
                    latitude=spot.points[0].position.latitude,
                    longitude=spot.points[0].position.longitude,
                )
                for spot, entry in shown
            ],
        )
        yield self._done(
            reply_type=ReplyType.PLACES, cited=[source.passage_id for source in self.sources]
        )

    def _names_area(self, area: str) -> bool:
        """Whether the question itself names the area, and not only an earlier one."""
        asked = place_words(self.request.question)
        return any(
            word.startswith(part) or part.startswith(word)
            for part in place_words(area)
            for word in asked
            if len(word) > 3
        )

    async def _compare_named(
        self, cards: list[Card], attributes: list[str]
    ) -> AsyncGenerator[Contract]:
        yield StatusEvent(stage=AnswerStage.COMPARING)
        started = time.perf_counter()
        evidence = await self._card_evidence(cards, attributes)
        names = " / ".join(card.name(self.language) for card in cards)
        self._step("compare_cards", names, started)
        async with aclosing(self._compare(evidence, attributes)) as events:
            async for event in events:
                yield event

    async def _compare(
        self, evidence: CardEvidence, attributes: list[str]
    ) -> AsyncGenerator[Contract]:
        """A table, one row at a time."""
        self.sources = evidence.sources
        yield SourcesEvent(sources=self.sources)
        yield evidence.opening(self.language)
        prompt = comparison_prompt(
            self.request.question, attributes, evidence, self.language, self.shown_language
        )
        messages: list[ChatMessage] = [
            {"role": "system", "content": COMPARISON_PROMPT},
            {"role": "user", "content": prompt},
        ]
        reader = RowReader(evidence, self.language, skip_unknown=not attributes)
        cited: list[UUID] = []
        stream = self.service.model.stream(
            messages, (), self.request.safety_identifier, table_schema(len(evidence.cards))
        )
        with telemetry.step("generate", self.context, table=True) as span:
            async with aclosing(stream) as pieces:
                async for piece in pieces:
                    if isinstance(piece, Usage):
                        self._count(piece, span)
                    elif isinstance(piece, str):
                        for row in reader.feed(piece):
                            self._first_text()
                            cited += [id_ for cell in row.cells for id_ in cell.cited_passage_ids]
                            yield row
        if cited:
            yield self._done(reply_type=ReplyType.COMPARISON, cited=list(dict.fromkeys(cited)))
        else:
            yield self._done(guardrail=Guardrail.NO_SOURCE, replacement=NOT_FOUND[self.language])

    # Tools

    async def _look_up(self, call: ToolCall) -> str:
        """Run a tool that finds more sources; what the model is told about the result."""
        started = time.perf_counter()
        if call.name == "search" and (query := _query(call)):
            self.resolved_query = query
            result = self._add(await self._search(query, self.service.passages))
            self._step(call.name, query, started)
            return result
        if call.name == "list_cards":
            arguments = call.parsed()
            kind = str(arguments.get("card_type"))
            result = self._add(await self._listed(kind, bool(arguments.get("with_tariffs"))))
            self._step(call.name, kind, started)
            count = len(self.cards.of_type(_card_type(kind)))
            return (
                f"{result}\n\nThese are all {count} of the bank's cards of this type. Name every "
                "one that fits the question, each followed by its own [n]."
            )
        self._step(call.name, f"refused: {call.arguments[:200]}", started)
        return REFUSALS.get(call.name, "This tool does not exist.")

    def _add(self, found: list[Source]) -> str:
        """Add passages to the sources; what the model is told about them."""
        before = len(self.sources)
        self.sources = merged(self.sources, found)
        new = self.sources[before:]
        if not new:
            return "Nothing new was found; the sources above are all there is."
        return f"More sources:\n\n{sources_text(new)}"

    async def _listed(self, kind: str, with_tariffs: bool) -> list[Source]:
        """Each card's summary, and its tariffs when asked for, from its page in the reply's
        language, or the Azerbaijani one."""
        cards = self.cards.of_type(_card_type(kind))
        pages = [card.page_ids((self.language, MAIN_LANGUAGE))[:1] for card in cards]
        async with self.service.sessions() as session:
            found = await key_passages(
                session, [id_ for ids in pages for id_ in ids], 2 if with_tariffs else 1
            )
        return [
            as_source(passage, page, 1, 1.0)
            for ids in pages
            for id_ in ids
            for passage, page in found.get(id_, [])
        ]

    def _named_cards(self, names: object) -> list[Card]:
        found = (self.cards.by_name(name, self.language) for name in _strings(names))
        cards = {card.card_id: card for card in found if card}
        return list(cards.values())

    def _already_named(self, options: list[str]) -> bool:
        """Whether the question itself names what it is about: "compare it with TamKart
        Platinum" after a turn about Gold, or "how much are Gold and Platinum?". It is still
        open when every option is a version of the one card named (Platinum credit or debit).
        """
        words = _words(self.request.question)
        names = {frozenset(_words(option) - _GENERIC_WORDS) for option in options}
        named = any(
            name and all(any(_is_form_of(word, part) for word in words) for part in name)
            for name in names
        )
        return named and len(names) > 1

    def _valid_options(self, options: object) -> list[str]:
        """The offered products that are really named somewhere, so that no invented name
        reaches the user under the bank's. One that fits a single card gets its full name."""
        known = " ".join(
            [
                self.request.question,
                history_text(self.request.history),
                *(f"{source.page_title} {source.text}" for source in self.sources),
            ]
        ).casefold()
        offered = [_TRAILING_NOTE.sub("", option) for option in _strings(options)]
        named = [
            found[0].name(self.language) if len(found := self.cards.like(option)) == 1 else option
            for option in offered
            if len(self.cards.like(option)) == 1
            or any(" ".join(option.split()).casefold() in name for name in self.cards.all_names())
            or " ".join(option.split()).casefold() in known
        ]
        return list(dict.fromkeys(named))[:MAX_OPTIONS]

    # Bookkeeping

    def _count(self, usage: Usage, span: Span) -> None:
        model = self.service.model.model
        # OpenTelemetry's names for model calls, which receivers read costs from.
        span.set_attribute("gen_ai.request.model", model)
        for direction, tokens in (("input", usage.input_tokens), ("output", usage.output_tokens)):
            telemetry.MODEL_TOKENS.labels(model, direction).inc(tokens)
            span.set_attribute(f"gen_ai.usage.{direction}_tokens", tokens)
        self.counted_usage = True
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens

    def _first_text(self) -> None:
        if self.first_text_ms is None and self.generation_started is not None:
            self.first_text_ms = (time.perf_counter() - self.generation_started) * 1000

    def _step(self, tool: str, detail: str, started: float) -> None:
        duration = round((time.perf_counter() - started) * 1000, 1)
        self.steps.append(ToolStep(tool=tool, detail=detail, duration_ms=duration))
        telemetry.TOOLS_USED.labels(tool).inc()

    def _done(
        self,
        cited: list[UUID] | None = None,
        guardrail: Guardrail | None = None,
        replacement: str | None = None,
        reply_type: ReplyType = ReplyType.ANSWER,
        options: list[str] | None = None,
    ) -> DoneEvent:
        generation_ms = (
            (time.perf_counter() - self.generation_started) * 1000
            if self.generation_started
            else 0.0
        )
        timings = AnswerTimings(
            retrieval_ms=round(self.retrieval_ms, 1),
            generation_ms=round(generation_ms, 1),
            first_text_ms=_rounded(self.first_text_ms),
            moderation_ms=_rounded(self.moderation_ms),
        )
        usage = (
            TokenUsage(input_tokens=self.input_tokens, output_tokens=self.output_tokens)
            if self.counted_usage
            else None
        )
        done = DoneEvent(
            cited_passage_ids=cited or [],
            answer_found=bool(cited),
            model=self.service.model.model,
            prompt_version=PROMPT_VERSION,
            usage=usage,
            timings=timings,
            guardrail=guardrail,
            replacement=replacement,
            reply_type=reply_type,
            options=options or [],
            steps=self.steps,
            resolved_query=self.resolved_query,
        )
        log.info(
            "answer completed",
            extra={
                "fields": {
                    **self.log_fields,
                    "model": done.model,
                    "reply_type": done.reply_type,
                    "guardrail": done.guardrail,
                    "tools": [step.tool for step in self.steps],
                    "passages": len(self.sources),
                    "cited": len(done.cited_passage_ids),
                    **timings.model_dump(),
                    **(usage.model_dump() if usage else {}),
                }
            },
        )
        return done


def _describe(span: Span, done: DoneEvent, sources: int) -> None:
    """What came out, for the trace: kinds and counts, no text."""
    span.set_attributes(
        {
            "result": done.reply_type,
            "answer_found": done.answer_found,
            "guardrail": done.guardrail or "none",
            "tools": [step.tool for step in done.steps],
            "sources": sources,
            "cited": len(done.cited_passage_ids),
            "prompt_version": done.prompt_version,
        }
    )


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _query(call: ToolCall) -> str:
    return str(call.parsed().get("query") or "").strip()[:MAX_QUERY]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


def _card_type(kind: str) -> CardType | None:
    """The type the model asked for; None for "all"."""
    return CardType(kind) if kind in set(CardType) else None


def _asks_price(question: str) -> bool:
    """Whether the question is about a price or limit and not also about where to go: "what
    does a safe box cost there?"."""
    text = question.casefold()
    return _PRICE.search(text) is not None and _WHERE.search(text) is None


def _asks_near_me(question: str) -> bool:
    return _NEAR_ME.search(question.casefold()) is not None


def _chooses(question: str) -> bool:
    """Whether the question asks which product has more or less of something: it is then
    about all of them, and "which one do you mean?" would be no answer."""
    return _COMPARATIVE.search(question.casefold()) is not None


def _is_form_of(word: str, name: str) -> bool:
    """Whether `word` is `name`, or it with Azerbaijani endings: "Platinumla", "Goldun". Not
    any longer word: "maximum" does not name TamKart Max, nor "TamKart" the card Tam Visa."""
    return word.startswith(name) and _AZ_ENDINGS.fullmatch(word[len(name) :]) is not None


def _strings(value: object) -> list[str]:
    """The non-empty strings of a tool argument that should be a list of them."""
    items = value if isinstance(value, list) else []
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]
