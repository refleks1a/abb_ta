"""POST /v1/answer streams status, sources, text and a checked `done`, against the Compose
PostgreSQL with an offline embedder and a scripted answer model."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator, Iterator, Sequence
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY
from rag_test_support import (
    cards_payload,
    delete_test_snapshots,
    export_payload,
    places_payload,
    upload,
    wait_ready,
)
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import create_async_engine

from abb_contracts.chat import AnswerRequest
from abb_rag import telemetry
from abb_rag.answer_model import GenerationError, ToolCall, Usage
from abb_rag.answering import _Answer
from abb_rag.cards import CardCatalog
from abb_rag.config import Settings
from abb_rag.embeddings import HashEmbedder
from abb_rag.guardrails import DECLINED, NOT_FOUND, ModerationError
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


Piece = str | ToolCall | Exception


def tool(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(arguments))


class ScriptedModel:
    """Streams the pieces it is given; raises when a piece is an exception. `rounds` holds
    the pieces of each call when the model is called more than once for a question."""

    model = "scripted-model"

    def __init__(self) -> None:
        self.pieces: list[Piece] = []
        self.rounds: list[list[Piece]] = []
        self.prompts: list[str] = []
        self.calls: list[list[dict[str, Any]]] = []
        self.offered: list[list[str]] = []
        self.safety_identifiers: list[str | None] = []

    async def stream(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] = (),
        safety_identifier: str | None = None,
        schema: dict[str, Any] | None = None,
    ) -> AsyncGenerator[str | ToolCall | Usage]:
        self.prompts.append(messages[1]["content"])
        self.calls.append(list(messages))
        self.offered.append([tool["function"]["name"] for tool in tools])
        self.safety_identifiers.append(safety_identifier)
        for piece in self.rounds.pop(0) if self.rounds else self.pieces:
            if isinstance(piece, Exception):
                raise piece
            await asyncio.sleep(0)
            yield piece
        yield Usage(input_tokens=120, output_tokens=12)


class ScriptedModerator:
    """Returns the verdict it is given, or raises it when it is an exception."""

    model = "scripted-moderation"

    def __init__(self) -> None:
        self.verdict: bool | Exception = False
        self.checked: list[str] = []

    async def flagged(self, text: str) -> bool:
        self.checked.append(text)
        await asyncio.sleep(0)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


@pytest.fixture(scope="module")
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture(scope="module")
def moderator() -> ScriptedModerator:
    return ScriptedModerator()


@pytest.fixture(autouse=True)
def _allow(moderator: ScriptedModerator) -> None:
    moderator.verdict = False


@pytest.fixture(scope="module")
def client(model: ScriptedModel, moderator: ScriptedModerator) -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    app = create_app(
        Settings(database_url=DATABASE_URL),
        embedder=HashEmbedder(1536),
        answer_model=model,
        moderator=moderator,
    )
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))


@pytest.fixture(scope="module")
def dataset_id(client: TestClient) -> str:
    _, created = upload(client, export_payload(uuid4().hex))
    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    return str(ready["dataset_id"])


@pytest.fixture(scope="module")
def cards_id(client: TestClient) -> str:
    _, created = upload(client, cards_payload(uuid4().hex))
    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    return str(ready["dataset_id"])


@pytest.fixture(scope="module")
def places_id(client: TestClient) -> str:
    _, created = upload(client, places_payload(uuid4().hex))
    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    return str(ready["dataset_id"])


def _events(
    client: TestClient, dataset_id: str, question: str, **extra: Any
) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    with client.stream(
        "POST",
        "/v1/answer",
        json={"dataset_id": dataset_id, "question": question, **extra},
        headers={"X-Trace-Id": "trace-1"},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def test_answer_streams_sources_text_and_checked_citations(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Kredit üzrə komissiya 2,5% (min. 2 AZN) ", "[1]. Səhv istinad [7]."]
    events = _events(client, dataset_id, "TamKart komissiyası nə qədərdir?")

    names = [name for name, _ in events]
    assert names == ["status", "sources", "status", "delta", "delta", "done"]
    assert events[0][1] == {"stage": "searching", "query": None}
    sources = events[1][1]["sources"]
    assert [source["number"] for source in sources] == list(range(1, len(sources) + 1))
    assert "Komissiya" in model.prompts[-1]

    done = events[-1][1]
    assert done["cited_passage_ids"] == [sources[0]["passage_id"]]  # [7] was never sent
    assert done["answer_found"] is True
    assert done["model"] == "scripted-model"
    assert done["usage"] == {"input_tokens": 120, "output_tokens": 12}
    assert done["timings"]["first_text_ms"] is not None
    assert done["timings"]["moderation_ms"] is not None
    assert (done["guardrail"], done["replacement"]) == (None, None)

    saved = client.get(f"/v1/passages/{sources[0]['passage_id']}").json()
    assert saved["text"] == sources[0]["text"]
    assert saved["dataset_id"] == dataset_id


@pytest.mark.parametrize(
    ("question", "reply", "language"),
    [
        # Typed without Azerbaijani letters; the reply has them, and decides.
        ("Bankin bas direktoru kimdir?", "Yüklənmiş məlumatlarda bu barədə məlumat yoxdur.", "az"),
        ("Who is the CEO?", "The data does not say who the CEO is.", "en"),
        ("Кто глава банка?", "В данных ABB об этом ничего нет, кроме TamKart Classic.", "ru"),
    ],
)
def test_an_answer_without_citations_is_replaced_in_the_replys_language(
    client: TestClient,
    dataset_id: str,
    model: ScriptedModel,
    question: str,
    reply: str,
    language: str,
) -> None:
    model.pieces = [reply, " (1)"]  # a bare number is no citation
    done = _events(client, dataset_id, question)[-1]
    assert done[0] == "done"
    assert (done[1]["cited_passage_ids"], done[1]["answer_found"]) == ([], False)
    assert done[1]["guardrail"] == "no_source"
    assert done[1]["replacement"] == NOT_FOUND[language]  # type: ignore[index]


def test_a_flagged_question_is_declined_before_the_model_sees_it(
    client: TestClient, dataset_id: str, model: ScriptedModel, moderator: ScriptedModerator
) -> None:
    moderator.verdict = True
    asked = len(model.prompts)
    events = _events(client, dataset_id, "Sizi və ailənizi öldürəcəyəm")

    assert [name for name, _ in events] == ["status", "done"]  # no sources, no text
    done = events[-1][1]
    assert done["guardrail"] == "moderation"
    assert done["replacement"] == DECLINED["az"]
    assert (done["answer_found"], done["cited_passage_ids"]) == (False, [])
    assert len(model.prompts) == asked
    assert moderator.checked[-1] == "Sizi və ailənizi öldürəcəyəm"


def test_a_failed_moderation_check_lets_the_question_through(
    client: TestClient, dataset_id: str, model: ScriptedModel, moderator: ScriptedModerator
) -> None:
    moderator.verdict = ModerationError("Moderation failed: APIConnectionError")
    model.pieces = ["Kredit üzrə 2,5% [1]."]
    done = _events(client, dataset_id, "TamKart komissiyası?")[-1][1]
    assert done["answer_found"] is True
    assert done["guardrail"] is None
    assert done["timings"]["moderation_ms"] is None


def test_the_safety_identifier_reaches_the_answer_model(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Komissiya 2,5% [1]."]
    with client.stream(
        "POST",
        "/v1/answer",
        json={"dataset_id": dataset_id, "question": "Komissiya?", "safety_identifier": "ab12"},
    ) as response:
        response.read()
    assert model.safety_identifiers[-1] == "ab12"


def test_a_model_failure_ends_with_an_error_event(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Kredit üzrə ", GenerationError("The answer model failed: RateLimitError")]
    events = _events(client, dataset_id, "Komissiya?")
    assert events[-1] == ("error", {"message": "The answer model failed: RateLimitError"})
    assert "done" not in [name for name, _ in events]


def test_unknown_or_unready_snapshots_are_refused_before_streaming(client: TestClient) -> None:
    response = client.post("/v1/answer", json={"dataset_id": str(uuid4()), "question": "?"})
    assert response.status_code == 404
    assert client.get(f"/v1/passages/{uuid4()}").status_code == 404


GOLD, PLATINUM = "kredit-kartlari/tamkart-visa-gold", "kredit-kartlari/tamkart-visa-platinum"
TWO_CARDS = [
    {
        "question": "What do TamKart Gold and TamKart Platinum cost?",
        "answer": "TamKart Gold costs 30 AZN [1] and TamKart Platinum 100 AZN [2].",
    }
]


def test_a_second_search_adds_sources_and_drops_text_written_before_it(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.rounds = [
        ["Let me check. ", tool("search", query="TamKart Platinum komissiya")],
        ["The fee is 2.5% [1]."],
    ]
    events = _events(client, cards_id, "Is there a commission on Platinum?")
    names = [name for name, _ in events]
    assert names[:4] == ["status", "sources", "status", "delta"]
    assert names[4:] == ["status", "sources", "status", "delta", "done"]
    assert events[4][1] == {"stage": "searching", "query": "TamKart Platinum komissiya"}
    # The later list holds every source so far, numbered without gaps or repeats.
    first, second = events[1][1]["sources"], events[5][1]["sources"]
    assert second[: len(first)] == first
    assert [source["number"] for source in second] == list(range(1, len(second) + 1))
    assert len({source["passage_id"] for source in second}) == len(second)

    done = events[-1][1]
    assert done["resolved_query"] == "TamKart Platinum komissiya"
    assert [step["tool"] for step in done["steps"]] == ["search"]
    assert done["usage"] == {"input_tokens": 240, "output_tokens": 24}  # both calls
    assert model.calls[-1][-1]["role"] == "tool"


def test_the_model_gets_no_tools_after_two(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    asked = len(model.offered)
    model.rounds = [
        [tool("search", query="keşbek")],
        [tool("search", query="")],  # unusable, but it still counts
        ["Keşbek 5%-dəkdir [1]."],
    ]
    done = _events(client, cards_id, "Keşbek varmı?")[-1][1]
    offered = model.offered[asked:]
    assert offered[0] == ["search", "ask_which_product", "list_cards", "compare_cards"]
    assert offered[1] == offered[0]
    assert offered[2:] == [[]]
    assert [step["detail"] for step in done["steps"]] == ["keşbek", 'refused: {"query": ""}']
    assert done["answer_found"] is True


def test_an_ambiguous_followup_asks_which_card(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.rounds = [
        [tool("ask_which_product", options=["TamKart Gold", "TamKart Platinum (credit)", "Fake"])]
    ]
    events = _events(client, cards_id, "What is its cashback?", history=TWO_CARDS)
    assert events[-2] == ("delta", {"text": "Which card do you mean?"})
    done = events[-1][1]
    assert done["reply_type"] == "clarification"
    # The invented one is dropped, and the real ones get their full names.
    assert done["options"] == ["TamKart Gold Credit", "TamKart Platinum Credit"]
    assert (done["guardrail"], done["replacement"], done["answer_found"]) == (None, None, False)
    assert "User: What do TamKart Gold and TamKart Platinum cost?" in model.prompts[-1]


def test_a_clarification_without_two_known_products_is_refused(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.rounds = [[tool("ask_which_product", options=["Fake Card", "Other"])], ["30 AZN [1]."]]
    done = _events(client, cards_id, "How much is it?")[-1][1]
    assert done["reply_type"] == "answer"
    assert "Do not ask" in model.calls[-1][-1]["content"]


@pytest.mark.parametrize(
    ("question", "reply_type"),
    [
        ("Compare it with TamKart Platinum", "answer"),  # names one of the two
        ("TamKart Platinumla müqayisə et", "answer"),  # with an Azerbaijani ending
        ("How much are TamKart Gold and TamKart Platinum?", "answer"),  # means both
        ("How much is it?", "clarification"),
        ("Which has the lower rate?", "answer"),  # about both, so asking would not help
        ("Hansının illik faizi daha aşağıdır?", "answer"),
        ("У какой из них ставка ниже?", "answer"),
        ("Which fee applies?", "clarification"),
    ],
)
def test_a_question_that_names_its_product_is_not_ambiguous(
    client: TestClient, cards_id: str, model: ScriptedModel, question: str, reply_type: str
) -> None:
    options = ["TamKart Gold Credit", "TamKart Platinum Credit"]
    model.rounds = [[tool("ask_which_product", options=options)], ["100 AZN [1]."]]
    done = _events(client, cards_id, question, history=TWO_CARDS)[-1][1]
    model.rounds = []
    assert done["reply_type"] == reply_type


def test_a_picked_option_is_answered_in_the_language_of_its_question(
    client: TestClient, cards_id: str, model: ScriptedModel, moderator: ScriptedModerator
) -> None:
    history = [
        {
            "question": "Bəs onun keşbeki?",
            "answer": "Hansı kartı nəzərdə tutursunuz?",
            "options": ["TamKart Gold", "TamKart Platinum"],
        }
    ]
    model.pieces = ["5%-dək [1]."]
    _events(client, cards_id, "TamKart Gold", history=history)
    assert model.prompts[-1].endswith(
        "Question: Bəs onun keşbeki?\n(The user means: TamKart Gold)\nAnswer in Azerbaijani."
    )
    assert "ask_which_product" not in model.offered[-1]  # never asked twice in a row

    moderator.verdict = True
    done = _events(client, cards_id, "TamKart Gold", history=history)[-1][1]
    assert done["replacement"] == DECLINED["az"]


def test_a_followup_is_searched_with_the_earlier_questions(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["100 AZN [1]."]
    history = [{"question": "TamKart Platinum?", "answer": "A credit card."}]
    done = _events(client, cards_id, "And the fee?", history=history)[-1][1]
    assert done["resolved_query"] == "And the fee? TamKart Platinum?"


def test_listing_cards_gives_the_model_every_card_of_the_type(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.rounds = [
        [tool("list_cards", card_type="credit", with_tariffs=True)],
        ["TamKart Gold: 30 AZN [1]; TamKart Platinum: 100 AZN [2]."],
    ]
    events = _events(client, cards_id, "Kredit kartlarını sadalayın")
    assert {"stage": "listing", "query": None} in [data for _, data in events]
    sources = [data for name, data in events if name == "sources"][-1]["sources"]
    titles = {source["page_title"] for source in sources}
    assert {"TamKart Gold Kredit", "TamKart Platinum Kredit"} <= titles
    assert model.offered[-1] == []


def test_a_comparison_checks_every_cell_against_its_own_card(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    def script(
        messages: Sequence[dict[str, Any]], *_: Any, **__: Any
    ) -> AsyncGenerator[str | ToolCall | Usage]:
        """Cites by looking the numbers up in the prompt, as the model would."""
        prompt = messages[1]["content"]
        first, second = prompt.split("Card 2: ")
        gold = first[first.index("[") : first.index("]") + 1]
        platinum = second[second.index("[") : second.index("]") + 1]

        async def pieces() -> AsyncGenerator[str | ToolCall | Usage]:
            yield '{"rows": [{"attribute": "Service fee", "card_1": "30 AZN ' + gold
            yield '", "card_2": "100 AZN ' + platinum + '"},'
            # Platinum's cell cites Gold's source, so its value is not shown.
            yield '{"attribute": "Cashback", "card_1": "5% ' + gold
            yield '", "card_2": "5% ' + gold + '"}]}'
            yield Usage(500, 60)

        return pieces()

    original, model.stream = model.stream, script  # type: ignore[method-assign]
    try:
        events = _events(client, cards_id, "Compare them", compare=[GOLD, PLATINUM])
    finally:
        model.stream = original  # type: ignore[method-assign]

    names = [name for name, _ in events]
    assert names == ["status", "sources", "comparison", "row", "row", "done"]
    assert events[0][1]["stage"] == "comparing"
    assert [card["name"] for card in events[2][1]["cards"]] == [
        "TamKart Gold Credit",
        "TamKart Platinum Credit",
    ]
    fee, cashback = events[3][1], events[4][1]
    assert [cell["text"] for cell in fee["cells"]] == ["30 AZN", "100 AZN"]
    assert [cell["text"] for cell in cashback["cells"]] == ["5%", "Not found in the uploaded data"]
    assert cashback["cells"][1]["cited_passage_ids"] == []
    done = events[-1][1]
    assert (done["reply_type"], done["answer_found"]) == ("comparison", True)
    titles = {source["page_title"] for source in events[1][1]["sources"]}
    # Both languages of both cards, and nothing else.
    assert titles == {
        "TamKart Gold Kredit",
        "TamKart Gold Credit",
        "TamKart Platinum Kredit",
        "TamKart Platinum Credit",
    }


def test_no_connection_is_held_while_an_answer_streams(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    """Held connections would let ten simultaneous answers block every other one."""
    pool = client.app.state.engine.pool  # type: ignore[attr-defined]
    held: list[int] = []
    original = model.stream

    async def stream(*args: Any, **kwargs: Any) -> AsyncGenerator[str | ToolCall | Usage]:
        held.append(pool.checkedout())
        async for piece in original(*args, **kwargs):
            yield piece

    model.stream = stream  # type: ignore[method-assign]
    model.pieces = ["30 AZN [1]."]
    try:
        _events(client, cards_id, "And the fee?", history=TWO_CARDS)
        _events(client, cards_id, "Compare", compare=[GOLD, PLATINUM])
    finally:
        model.stream = original  # type: ignore[method-assign]
    assert held == [0, 0]


def test_too_many_cards_are_refused_not_silently_dropped(
    client: TestClient, cards_id: str, model: ScriptedModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("abb_rag.answering.MAX_COMPARED", 1)
    names = ["TamKart Gold Credit", "TamKart Platinum Credit"]
    model.rounds = [
        [tool("compare_cards", cards=names, attributes=[])],
        ["30 AZN [1]."],
    ]
    done = _events(client, cards_id, "Compare them all")[-1][1]
    assert done["reply_type"] == "answer"
    assert "call `list_cards`" in model.calls[-1][-1]["content"]


def test_a_lost_database_ends_the_stream_with_a_reason(
    client: TestClient, cards_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lost(*_: Any, **__: Any) -> None:
        raise PoolTimeoutError("no connection became free")

    monkeypatch.setattr("abb_rag.answering.hybrid", lost)
    assert _events(client, cards_id, "Fee?")[-1] == (
        "error",
        {"message": "The database is unavailable."},
    )


def test_a_comparison_the_model_asks_for_names_real_cards(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    names = ["TamKart Gold Credit", "TamKart Platinum Credit"]
    model.rounds = [
        [tool("compare_cards", cards=names, attributes=["Lounge"])],
        ['{"rows": [{"attribute": "Lounge", "card_1": null, "card_2": null}]}'],
    ]
    events = _events(client, cards_id, "Compare the lounges of Gold and Platinum")
    assert "Requested attributes: Lounge" in model.prompts[-1]
    assert model.prompts[-1].endswith("\nAnswer in English.")
    # No cell has a source, so the reply is the "not found" sentence, not an empty table.
    done = events[-1][1]
    assert (done["guardrail"], done["replacement"]) == ("no_source", NOT_FOUND["en"])


def test_cards_are_listed_by_name_and_unknown_ones_refused(
    client: TestClient, cards_id: str
) -> None:
    cards = client.get(f"/v1/snapshots/{cards_id}/cards", params={"language": "az"}).json()["cards"]
    assert [(card["card_id"], card["name"]) for card in cards] == [
        (GOLD, "TamKart Gold Kredit"),
        (PLATINUM, "TamKart Platinum Kredit"),
    ]
    assert client.get(f"/v1/snapshots/{uuid4()}/cards").status_code == 404
    for compare in ([GOLD, "no-such-card"], [GOLD, GOLD], [GOLD]):
        body = {"dataset_id": cards_id, "question": "Compare", "compare": compare}
        assert client.post("/v1/answer", json=body).status_code == 422


def test_two_versions_of_the_card_named_are_still_ambiguous() -> None:
    def named(question: str, *options: str) -> bool:
        request = AnswerRequest(dataset_id=uuid4(), question=question)
        answer = _Answer(None, request, CardCatalog(), "trace")  # type: ignore[arg-type]
        return answer._already_named(list(options))

    versions = ("TamKart Platinum Credit", "TamKart Platinum Debit")
    assert not named("How much is TamKart Platinum?", *versions)
    # A longer word is not a card's name.
    assert not named("What is the maximum on that TamKart?", "TamKart Classic", "TamKart Max")
    assert not named("How much is TamKart?", "Tam Visa", "TamKart Gold")
    assert named("TamKart Maxın faizi?", "TamKart Classic", "TamKart Max")
    assert named("How much are TamKart Gold and Platinum?", "TamKart Gold Credit", *versions)


def _find(**arguments: Any) -> ToolCall:
    defaults: dict[str, Any] = {"kind": "atm", "features": [], "area": None, "near_me": False}
    return tool("find_service_points", **{**defaults, **arguments})


def test_places_in_a_named_area_are_listed_from_the_banks_own_data(
    client: TestClient, places_id: str, model: ScriptedModel
) -> None:
    calls = len(model.calls)
    model.rounds = [[_find(area="Xırdalan", features=["cash_in"])]]
    events = _events(client, places_id, "Where is a cash-in ATM in Khirdalan?")
    assert [name for name, _ in events][-4:] == ["status", "sources", "places", "done"]
    assert "find_service_points" in model.offered[-1]
    assert len(model.calls) == calls + 1  # the reply is written in code

    found = events[-2][1]
    assert found["title"] == "Xırdalan: nearest ABB ATMs (cash-in)"
    assert (found["near_user"], found["note"]) == (False, None)
    first, second = found["places"]
    assert first["address"] == "1 H.Aliyev ave., Khirdalan"  # the English copy
    assert first["features"] == ["cash-in"]  # which only the Azerbaijani copy states
    assert second["address"].startswith("Bakı, Yasamal")
    assert first["distance_m"] < 1000 < second["distance_m"]

    done = events[-1][1]
    assert (done["reply_type"], done["answer_found"]) == ("places", True)
    assert done["cited_passage_ids"] == [first["passage_id"], second["passage_id"]]
    saved = client.get(f"/v1/passages/{first['passage_id']}").json()
    assert "Khirdalan" in saved["text"]


def test_an_area_without_such_a_place_says_so(
    client: TestClient, places_id: str, model: ScriptedModel
) -> None:
    model.rounds = [[_find(area="Xırdalan", features=["24_7"])]]
    found = _events(client, places_id, "Which ATM in Xırdalan is open around the clock?")[-2][1]
    assert found["note"] == "The bank's list has none in this area itself; these are the closest."
    # And a feature that no branch has in the data is named, not silently dropped.
    model.rounds = [[_find(kind="branch", area="Yasamal", features=["safe_box"])]]
    found = _events(client, places_id, "Which branch in Yasamal has safe boxes?")[-2][1]
    assert "does not say which of them offer this: safe boxes" in found["note"]
    assert found["title"] == "Yasamal: nearest ABB branches"
    assert len(found["places"]) == 1


@pytest.mark.parametrize(
    ("area", "text"),
    [(None, "Where should I look?"), ("Atlantis", "I couldn't find that place")],
)
def test_without_a_known_place_it_asks_where_to_look(
    client: TestClient, places_id: str, model: ScriptedModel, area: str | None, text: str
) -> None:
    model.rounds = [[_find(area=area, near_me=area is None)]]
    events = _events(client, places_id, "Where is the nearest ATM?")
    assert events[-2][1]["text"].startswith(text)
    done = events[-1][1]
    assert (done["reply_type"], done["guardrail"]) == ("location_request", None)


def test_a_shared_location_is_used_but_never_told_to_the_model_or_the_log(
    client: TestClient,
    places_id: str,
    model: ScriptedModel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    model.rounds = [[_find(near_me=True)]]
    location = {"latitude": 40.38123, "longitude": 49.80321}
    with caplog.at_level("DEBUG"):
        events = _events(client, places_id, "Where is the nearest ATM?", location=location)
    found = events[-2][1]
    assert found["near_user"] is True
    assert found["title"] == "ABB ATMs nearest to you"
    assert found["places"][0]["address"] == "Bakı, Yasamal r., 9"
    assert found["places"][0]["distance_m"] == pytest.approx(300, abs=60)
    seen = json.dumps(model.calls[-1]) + "".join(str(vars(record)) for record in caplog.records)
    assert "The user has shared their location" in seen
    assert "40.38123" not in seen
    assert "49.80321" not in seen
    assert events[-1][1]["steps"][0]["detail"] == "atm, near me"


@pytest.mark.parametrize("location", [{"latitude": 91, "longitude": 0}, {"latitude": 40}, "here"])
def test_an_impossible_location_is_refused(
    client: TestClient, places_id: str, location: Any
) -> None:
    body = {"dataset_id": places_id, "question": "ATM?", "location": location}
    assert client.post("/v1/answer", json=body).status_code == 422


def test_the_location_tool_needs_a_list_of_places(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["30 AZN [1]."]
    _events(client, cards_id, "Where is an ATM?")
    assert "find_service_points" not in model.offered[-1]


@pytest.mark.parametrize(
    ("question", "reply_type"),
    [
        ("What does a safe box cost there?", "answer"),
        ("Seyfin qiyməti nə qədərdir?", "answer"),
        ("Сколько стоит ячейка?", "answer"),
        ("Where is the nearest ATM without a commission?", "places"),
    ],
)
def test_a_price_is_not_looked_up_on_the_map(
    client: TestClient, places_id: str, model: ScriptedModel, question: str, reply_type: str
) -> None:
    model.rounds = [[_find(area="Yasamal")], ["30 AZN [1]."]]
    done = _events(client, places_id, question)[-1][1]
    model.rounds = []
    assert done["reply_type"] == reply_type


@pytest.mark.parametrize(
    ("question", "languages"), [("Müqayisə et", "az en"), ("Compare", "az en")]
)
def test_a_comparison_reads_two_language_versions(
    client: TestClient, cards_id: str, model: ScriptedModel, question: str, languages: str
) -> None:
    model.pieces = ['{"rows": []}']
    events = _events(client, cards_id, question, compare=[GOLD, PLATINUM])
    [sources] = [data["sources"] for name, data in events if name == "sources"]
    assert sorted({source["language"] for source in sources}) == languages.split()


YASAMAL = [{"question": "Bəs Yasamalda?", "answer": "Yasamal: ən yaxın ABB bankomatları"}]


@pytest.mark.parametrize(
    ("question", "reply_type"),
    [
        ("Which branch nearest to me is open on Saturday?", "location_request"),
        ("Mənə ən yaxın bankomat haradadır?", "location_request"),
        ("Где ближайший ко мне банкомат?", "location_request"),
        ("Is there an ATM near me in Yasamal?", "places"),  # names the area itself
        ("Which of them are open on Saturday?", "places"),  # carries it on
    ],
)
def test_near_me_does_not_mean_the_area_asked_about_before(
    client: TestClient, places_id: str, model: ScriptedModel, question: str, reply_type: str
) -> None:
    model.rounds = [[_find(area="Yasamal")]]
    done = _events(client, places_id, question, history=YASAMAL)[-1][1]
    assert done["reply_type"] == reply_type


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    memory = InMemorySpanExporter()
    telemetry.provider().add_span_processor(SimpleSpanProcessor(memory))
    return memory


def _tree(spans: Sequence[ReadableSpan]) -> dict[str, list[str]]:
    """Each step's children by name, in the order they started."""
    names = {span.context.span_id: span.name for span in spans if span.context}
    tree: dict[str, list[str]] = {}
    for span in sorted(spans, key=lambda span: span.start_time or 0):
        parent = names.get(span.parent.span_id, "caller") if span.parent else "none"
        tree.setdefault(parent, []).append(span.name)
    return tree


def test_a_trace_shows_every_step_and_nothing_that_was_said(
    client: TestClient, cards_id: str, model: ScriptedModel, exporter: InMemorySpanExporter
) -> None:
    exporter.clear()
    before = REGISTRY.get_sample_value("abb_tools_total", {"tool": "search"}) or 0
    model.rounds = [[tool("search", query="gizli sorğu")], ["Secret answer 30 AZN [1]."]]
    trace_id, caller = "ab" * 16, "cd" * 8
    with client.stream(
        "POST",
        "/v1/answer",
        json={"dataset_id": cards_id, "question": "Private question about Gold?"},
        headers={"traceparent": f"00-{trace_id}-{caller}-01"},
    ) as response:
        response.read()
    spans = exporter.get_finished_spans()
    assert {f"{span.context.trace_id:032x}" for span in spans if span.context} == {trace_id}

    tree = _tree(spans)
    assert tree["caller"] == ["POST /v1/answer"]
    assert tree["POST /v1/answer"] == ["answer"]
    steps = tree["answer"]
    assert sorted(steps[:2]) == ["moderation", "search"]  # side by side
    assert steps[2:] == ["generate", "search", "generate"]
    assert tree["search"] == ["search.embed", "search.keyword", "search.dense"] * 2

    said = json.dumps([dict(span.attributes or {}) for span in spans], ensure_ascii=False)
    for words in ("Private", "gizli", "Secret", "30 AZN"):
        assert words not in said
    # Nor who asked: the web instrumentation would note the caller's address and browser.
    [request] = [span for span in spans if span.name == "POST /v1/answer"]
    caller_facts = {k: v for k, v in (request.attributes or {}).items() if k in telemetry.VISITOR}
    assert caller_facts
    assert set(caller_facts.values()) == {""}

    [answered] = [span for span in spans if span.name == "answer"]
    assert answered.attributes is not None
    assert answered.attributes["result"] == "answer"
    assert answered.attributes["tools"] == ("search",)
    assert answered.attributes["cited"] == 1
    assert REGISTRY.get_sample_value("abb_tools_total", {"tool": "search"}) == before + 1


def test_a_failing_step_is_marked_by_its_kind_only(
    client: TestClient, cards_id: str, model: ScriptedModel, exporter: InMemorySpanExporter
) -> None:
    exporter.clear()
    failures = {"stage": "generate"}
    before = REGISTRY.get_sample_value("abb_stage_errors_total", failures) or 0
    model.pieces = [GenerationError("quotes: Private question")]
    assert _events(client, cards_id, "Private question?")[-1][0] == "error"
    spans = {span.name: span for span in exporter.get_finished_spans()}
    generate = spans["generate"].attributes or {}
    assert generate["error.type"] == "GenerationError"
    assert (spans["answer"].attributes or {})["result"] == "error"
    dumped = " ".join(span.to_json() for span in spans.values())
    assert "Private" not in dumped
    assert REGISTRY.get_sample_value("abb_stage_errors_total", failures) == before + 1


def test_a_position_never_reaches_a_trace(
    client: TestClient, places_id: str, model: ScriptedModel, exporter: InMemorySpanExporter
) -> None:
    exporter.clear()
    model.rounds = [[_find(near_me=True)]]
    location = {"latitude": 40.38123, "longitude": 49.80321}
    _events(client, places_id, "Nearest ATM?", location=location)
    dumped = " ".join(span.to_json() for span in exporter.get_finished_spans())
    assert "places" in dumped
    assert "40.38123" not in dumped
    assert "49.80321" not in dumped


def test_an_answer_marks_what_it_cites_so_that_it_outlives_the_snapshot(
    client: TestClient, cards_id: str, model: ScriptedModel
) -> None:
    async def marked() -> set[str]:
        engine = create_async_engine(DATABASE_URL or "")
        async with engine.connect() as connection:
            query = text("SELECT id FROM rag.passages WHERE cited AND dataset_id = :id")
            found = {str(row.id) for row in await connection.execute(query, {"id": cards_id})}
        await engine.dispose()
        return found

    before = asyncio.run(marked())
    model.rounds = [["30 AZN [2]."]]
    done = _events(client, cards_id, "Gold?")[-1][1]
    assert len(done["cited_passage_ids"]) == 1
    assert asyncio.run(marked()) == before | set(done["cited_passage_ids"])
