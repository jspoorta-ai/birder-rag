"""Postgres sink for the Streamlit app's query log and user feedback - what
the Grafana dashboard reads from.

This is the system of record for query/feedback data (not the OTel traces
in rag/tracing.py): feedback arrives *after* the answer is shown, and a
plain UPDATE is the natural way to attach it back to the right row - traces
are append-only and can't do that.

Run once to create the schema (also called automatically by app.py):
    uv run python -m monitoring.db
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

import psycopg2

SCHEMA = """
CREATE TABLE IF NOT EXISTS query_log (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL,
    query TEXT NOT NULL,
    answer TEXT NOT NULL,
    backend TEXT NOT NULL,
    prompt_variant TEXT NOT NULL,
    model TEXT NOT NULL,
    response_time_ms DOUBLE PRECISION NOT NULL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    cost_usd DOUBLE PRECISION,
    top_score DOUBLE PRECISION,
    feedback TEXT
);
"""


def _connection_kwargs() -> dict:
    return {
        "host": os.environ.get("POSTGRES_HOST", "localhost"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "dbname": os.environ.get("POSTGRES_DB", "birder"),
        "user": os.environ.get("POSTGRES_USER", "birder"),
        "password": os.environ.get("POSTGRES_PASSWORD", "birder"),
    }


@contextmanager
def get_connection() -> Iterator[psycopg2.extensions.connection]:
    conn = psycopg2.connect(**_connection_kwargs())
    try:
        yield conn
    finally:
        conn.close()


def init_schema() -> None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA)
        conn.commit()


def log_query(
    *,
    query: str,
    answer: str,
    backend: str,
    prompt_variant: str,
    model: str,
    response_time_ms: float,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    cost_usd: float | None = None,
    top_score: float | None = None,
) -> int:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO query_log (
                created_at, query, answer, backend, prompt_variant, model,
                response_time_ms, prompt_tokens, completion_tokens, cost_usd, top_score
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                datetime.now(timezone.utc),
                query,
                answer,
                backend,
                prompt_variant,
                model,
                response_time_ms,
                prompt_tokens,
                completion_tokens,
                cost_usd,
                top_score,
            ),
        )
        row_id = cur.fetchone()[0]
        conn.commit()
        return row_id


def log_feedback(query_id: int, feedback: str) -> None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE query_log SET feedback = %s WHERE id = %s", (feedback, query_id))
        conn.commit()


if __name__ == "__main__":
    init_schema()
    print("Schema created (query_log table).")
