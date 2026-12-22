"""Traces and metrics of the RAG service.

- Traces (OpenTelemetry) show one answer step by step: moderation, embedding, each search
  branch, every model call and tool; and one snapshot being indexed. They are sent to any
  OTLP receiver when OTEL_EXPORTER_OTLP_ENDPOINT is set. They carry counts, names and
  timings, never what was asked or answered, nor where a user is.
- Metrics (Prometheus) add the same steps up over all answers. They are served on their own
  port, which is not published.
"""

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Status, StatusCode
from prometheus_client import Counter, Histogram, start_http_server
from starlette.types import Scope

type Attribute = str | int | float | bool

STAGE_SECONDS = Histogram(
    "abb_stage_seconds",
    "Time per step of an answer, or of indexing a snapshot",
    ["stage"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 120, 600),
)
STAGE_ERRORS = Counter("abb_stage_errors_total", "Steps that failed", ["stage"])
MODEL_TOKENS = Counter("abb_model_tokens_total", "Answer model tokens", ["model", "direction"])
TOOLS_USED = Counter("abb_tools_total", "Tools the answer model used", ["tool"])
INDEXING_RUNS = Counter("abb_indexing_runs_total", "Snapshots by how indexing ended", ["result"])
REFRESHES = Counter("abb_refreshes_total", "Refreshes by how they ended", ["result"])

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
        _provider = TracerProvider(resource=Resource.create({"service.name": "abb-rag"}))
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(_provider)
    return _provider


def instrument(app: FastAPI) -> None:
    """A span per request, joined to the caller's trace. Not one per streamed chunk."""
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
    if port:
        start_http_server(port)


@contextmanager
def step(name: str, parent: Context | None = None, **attributes: Attribute) -> Iterator[Span]:
    """Time one step as a span and in the metrics. The span does not become the current one,
    so this may surround the `yield`s of a stream, which resume in other contexts."""
    span = _tracer().start_span(name, context=parent, attributes=attributes)
    started = time.perf_counter()
    try:
        yield span
    except Exception as exc:
        _failed(span, name, exc)
        raise
    finally:
        STAGE_SECONDS.labels(name).observe(time.perf_counter() - started)
        span.end()


@contextmanager
def scope(name: str, parent: Context | None = None, **attributes: Attribute) -> Iterator[Span]:
    """Like `step`, and steps inside become its children. Not for use around a `yield`."""
    with step(name, parent, **attributes) as span, trace.use_span(span, record_exception=False):
        yield span


def _failed(span: Span, name: str, exc: Exception) -> None:
    """The kind of failure only: a message could quote the question."""
    STAGE_ERRORS.labels(name).inc()
    span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
    span.set_attribute("error.type", type(exc).__name__)


def _tracer() -> trace.Tracer:
    return provider().get_tracer("abb_rag")
