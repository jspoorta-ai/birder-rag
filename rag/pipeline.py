"""RAG answer generation: retrieve grounded context, then ask an LLM.

Retrieval and prompt-building are plain functions (retrieval.base,
rag.prompts) so they stay unit-testable without an OpenAI call; only
answer_question() below actually hits the API.

Run:
    uv run python -m rag.pipeline "small brown bird with a rusty red cap in a hedge"
"""

from __future__ import annotations

import argparse
import os
import time

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel

from monitoring.tracing import get_tracer
from rag.prompts import PROMPT_VARIANTS, build_messages
from retrieval.base import RetrievalIndex

DEFAULT_MODEL = "gpt-4o-mini"
# "detailed" beat "concise" 17-9 (4 ties) in eval/llm_eval.py's LLM-as-judge
# comparison - see data/llm_eval_report.txt.
DEFAULT_PROMPT_VARIANT = "detailed"

# USD per 1M tokens, gpt-4o-mini only (the one model this project uses) -
# approximate, for the Grafana cost-per-query panel, not billing-accurate.
_PRICE_PER_1M_TOKENS = {"gpt-4o-mini": (0.15, 0.60)}


class RAGAnswer(BaseModel):
    query: str
    answer: str
    sources: list[str]
    prompt_variant: str
    model: str
    response_time_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    top_score: float | None = None


def _estimate_cost_usd(model: str, prompt_tokens: int | None, completion_tokens: int | None) -> float | None:
    prices = _PRICE_PER_1M_TOKENS.get(model)
    if not prices or prompt_tokens is None or completion_tokens is None:
        return None
    input_price, output_price = prices
    return (prompt_tokens * input_price + completion_tokens * output_price) / 1_000_000


def answer_question(
    query: str,
    index: RetrievalIndex,
    *,
    limit: int = 5,
    filters: dict | None = None,
    prompt_variant: str = DEFAULT_PROMPT_VARIANT,
    model: str = DEFAULT_MODEL,
    client: OpenAI | None = None,
) -> RAGAnswer:
    start = time.perf_counter()
    tracer = get_tracer()

    with tracer.start_as_current_span("answer_question") as span:
        span.set_attribute("prompt_variant", prompt_variant)
        span.set_attribute("model", model)

        with tracer.start_as_current_span("retrieval"):
            results = index.search(query, limit=limit, filters=filters)

        messages = build_messages(query, results, prompt_variant)

        client = client or OpenAI()
        with tracer.start_as_current_span("generation"):
            response = client.chat.completions.create(model=model, messages=messages, temperature=0.2)

        span.set_attribute("result_count", len(results))

    elapsed_ms = (time.perf_counter() - start) * 1000

    sources: list[str] = []
    for r in results:
        if r.record.url and r.record.url not in sources:
            sources.append(r.record.url)

    usage = response.usage
    prompt_tokens = usage.prompt_tokens if usage else None
    completion_tokens = usage.completion_tokens if usage else None

    return RAGAnswer(
        query=query,
        answer=response.choices[0].message.content,
        sources=sources,
        prompt_variant=prompt_variant,
        model=model,
        response_time_ms=elapsed_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=_estimate_cost_usd(model, prompt_tokens, completion_tokens),
        top_score=results[0].score if results else None,
    )


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Ask the Dutch Birds RAG assistant a question.")
    parser.add_argument("query", type=str)
    parser.add_argument("--backend", choices=["minsearch", "qdrant"], default="minsearch")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--variant", choices=list(PROMPT_VARIANTS), default=DEFAULT_PROMPT_VARIANT)
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    args = parser.parse_args()

    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is not set (check your .env).")

    from retrieval.build import load_records
    from retrieval.minsearch_index import MinsearchIndex
    from retrieval.qdrant_index import QdrantIndex

    records = load_records()
    if args.backend == "minsearch":
        index = MinsearchIndex(records)
    else:
        index = QdrantIndex()
        index.build(records)

    result = answer_question(args.query, index, limit=args.limit, prompt_variant=args.variant, model=args.model)

    print(f"Q: {result.query}")
    print(f"A ({result.prompt_variant}):\n{result.answer}\n")
    print("Sources:")
    for url in result.sources:
        print(f"  {url}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
