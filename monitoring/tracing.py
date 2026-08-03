"""OpenTelemetry tracing for the RAG pipeline - additive to the Postgres/
Grafana query log in monitoring/db.py, purely for internal retrieval-vs-
generation latency breakdown (viewed via Tempo/Grafana Explore).

Deliberately not the system of record for query/feedback data: traces are
append-only, so they can't hold the later-arriving user feedback the way a
Postgres row can (see the docstring in monitoring/db.py). This module only
answers "where did the time go inside one answer_question() call."

No-op until init_tracing() is called with OTEL_EXPORTER_OTLP_ENDPOINT set -
safe to import from tests/CLI usage without a Tempo collector running.
"""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_initialized = False


def init_tracing(service_name: str = "birder-rag") -> None:
    """Wire up the OTLP exporter if OTEL_EXPORTER_OTLP_ENDPOINT is set; a no-op
    otherwise, so tracing is opt-in and never blocks running without Tempo."""
    global _initialized
    if _initialized:
        return

    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:
        return

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    _initialized = True


def get_tracer():
    return trace.get_tracer("birder-rag")
