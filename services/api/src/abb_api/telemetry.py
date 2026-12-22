"""Traces and metrics of the application API. See the RAG service's module of the same name;
a trace starts here and continues there."""

import os

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span
from prometheus_client import Counter, Histogram, start_http_server
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECONDS = (0.25, 0.5, 1, 1.5, 2, 3, 4, 6, 8, 12, 20, 40)
ANSWERS = Counter("abb_answers_total", "Questions by how they ended", ["outcome"])
FIRST_TEXT = Histogram(
    "abb_answer_first_text_seconds", "From the question to the first words", buckets=SECONDS
)
ANSWER_SECONDS = Histogram(
    "abb_answer_seconds", "From the question to the end of the answer", buckets=SECONDS
)
LIMITED = Counter("abb_limited_total", "Requests refused by a usage limit", ["limit"])
REQUESTS = Counter("abb_http_requests_total", "Requests", ["method", "route", "status"])

# What the web instrumentation records about a visitor, under its old and new names.
VISITOR = (
    "net.peer.ip",
    "net.peer.port",
    "http.user_agent",
    "client.address",
    "client.port",
    "user_agent.original",
)

_provider: TracerProvider | None = None


def provider() -> TracerProvider:
    """The process's tracer provider; it sends spans only when an endpoint is configured."""
    global _provider
    if _provider is None:
        _provider = TracerProvider(resource=Resource.create({"service.name": "abb-api"}))
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(_provider)
        # Calls to the RAG service carry the trace on; they are the API's only httpx calls
        # besides fetching Google's public keys.
        HTTPXClientInstrumentor().instrument(tracer_provider=_provider)
    return _provider


def instrument(app: FastAPI) -> None:
    app.add_middleware(CountRequests)
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider(),
        excluded_urls="healthz,readyz",
        exclude_spans=["receive", "send"],
        server_request_hook=_forget_visitor,
    )


def _forget_visitor(span: Span, scope: Scope) -> None:
    """The instrumentation notes each caller's address and browser. A span cannot drop an
    attribute, so they are emptied."""
    if span.is_recording():
        for name in VISITOR:
            if name in getattr(span, "attributes", {}):
                span.set_attribute(name, "")


def serve_metrics(port: int | None) -> None:
    """On a port of its own, which is not published: counts are for the operator."""
    if port:
        start_http_server(port)


def current_trace_id() -> str | None:
    """The trace of this request, so a stored question leads to its trace."""
    context = trace.get_current_span().get_span_context()
    return trace.format_trace_id(context.trace_id) if context.is_valid else None


class CountRequests:
    """Counts requests by route pattern, never by the path, whose IDs would make a new series
    for every conversation."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def counted(message: Message) -> None:
            if message["type"] == "http.response.start":
                REQUESTS.labels(scope["method"], _route(scope), message["status"]).inc()
            await send(message)

        await self.app(scope, receive, counted)


def _route(scope: Scope) -> str:
    """The pattern that matched, such as `/api/conversations/{conversation_id}`. FastAPI leaves
    out the prefix a router was included with, so that comes from the path. Anything outside
    the API (the page's files, unknown paths) is "other"."""
    pattern: str | None = getattr(scope.get("route"), "path", None)
    if not pattern or ":path}" in pattern:
        return "other"
    segments = str(scope["path"]).split("/")
    prefix = segments[: len(segments) - pattern.count("/")]
    return "/".join(prefix) + pattern
