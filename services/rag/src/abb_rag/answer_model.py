"""The chat model that writes answers: streamed text, tool calls and token usage."""

import json
import logging
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

import openai
from openai import AsyncOpenAI, AsyncStream
from openai.types.chat import ChatCompletionChunk

log = logging.getLogger(__name__)

type ChatMessage = dict[str, Any]
type ToolSchema = dict[str, Any]
type JsonSchema = dict[str, Any]


class GenerationError(Exception):
    """The answer model failed; the message is safe to show the user."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ToolCall:
    """A tool the model asked for. `arguments` is the JSON text it wrote."""

    id: str
    name: str
    arguments: str

    def parsed(self) -> dict[str, Any]:
        """The arguments, or an empty dict when the JSON was cut off or is no object."""
        try:
            value = json.loads(self.arguments)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def as_message(self) -> ChatMessage:
        function = {"name": self.name, "arguments": self.arguments}
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": self.id, "type": "function", "function": function}],
        }


class AnswerModel(Protocol):
    """Streams answer text, at most one tool call, then (optionally) the token usage. With a
    `schema`, the text is one JSON value that matches it."""

    model: str

    def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSchema] = (),
        safety_identifier: str | None = None,
        schema: JsonSchema | None = None,
    ) -> AsyncGenerator[str | ToolCall | Usage]: ...


class OpenAIAnswerModel:
    """`reasoning_effort` is `none` by default: with tools, Chat Completions refuses any
    other effort for gpt-6-luna. Pass None for a model without that setting."""

    def __init__(
        self, api_key: str, model: str, max_output_tokens: int, reasoning_effort: str | None
    ) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.reasoning_effort = reasoning_effort
        self._client = AsyncOpenAI(api_key=api_key, max_retries=2, timeout=60)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSchema] = (),
        safety_identifier: str | None = None,
        schema: JsonSchema | None = None,
    ) -> AsyncGenerator[str | ToolCall | Usage]:
        """`safety_identifier` names the end user to OpenAI (a hash, never personal data), so
        any misuse is attributed to that user rather than to the whole organization."""
        options: dict[str, Any] = {}
        if self.reasoning_effort:
            options["reasoning_effort"] = self.reasoning_effort
        if tools:
            options |= {"tools": list(tools), "parallel_tool_calls": False}
        if schema:
            json_schema = {"name": "reply", "strict": True, "schema": schema}
            options["response_format"] = {"type": "json_schema", "json_schema": json_schema}
        request: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "max_completion_tokens": self.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            "safety_identifier": safety_identifier,
            **options,
        }
        call_id, name, arguments = "", "", ""
        try:
            response = cast(
                AsyncStream[ChatCompletionChunk],
                await self._client.chat.completions.create(**request),
            )
            async with response:  # closing it closes the connection to OpenAI
                async for chunk in response:
                    if chunk.choices and chunk.choices[0].finish_reason == "length":
                        log.warning(
                            "the reply was cut off at the token limit",
                            extra={"fields": {"limit": self.max_output_tokens}},
                        )
                    if chunk.choices:
                        delta = chunk.choices[0].delta
                        if delta.content:
                            yield delta.content
                        for part in delta.tool_calls or []:
                            call_id = part.id or call_id
                            if part.function:
                                name = part.function.name or name
                                arguments += part.function.arguments or ""
                    if chunk.usage:
                        yield Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens)
        except openai.OpenAIError as exc:
            code = getattr(exc, "code", None)
            raise GenerationError(
                f"The answer model failed: {type(exc).__name__}" + (f" ({code})" if code else "")
            ) from exc
        if name:
            yield ToolCall(call_id, name, arguments)
