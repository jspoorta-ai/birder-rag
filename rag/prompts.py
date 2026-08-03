"""Prompt templates for the RAG answer step.

Two variants exist so LLM-as-judge evaluation has something to
compare: CONCISE answers in a few sentences naming species only; DETAILED
walks through how the described field marks match or rule out each
candidate before concluding. Both are grounded-only by design, so the
difference the judge sees is style/reasoning depth, not groundedness.

Deliberately dependency-free (no OpenAI import here) so build_context/
build_messages are testable with plain SearchResult objects, no API key
or network needed - only rag.pipeline.answer_question actually calls out.
"""

from __future__ import annotations

from retrieval.records import SearchResult

_BASE_INSTRUCTIONS = (
    "You are a birding assistant for the Netherlands. Answer the question "
    "using ONLY the CONTEXT below - species accounts and trait data for birds "
    "recorded in the Netherlands. If the context doesn't cover something, say "
    "so instead of guessing. Every species you name must appear in the context."
)

PROMPT_VARIANTS: dict[str, str] = {
    "concise": (
        _BASE_INSTRUCTIONS
        + " Answer in 2-4 sentences. Name the most likely species, or a short "
        "shortlist if the description is ambiguous."
    ),
    "detailed": (
        _BASE_INSTRUCTIONS
        + " Walk through the field marks in the question and how they match or "
        "rule out each candidate species in the context, then give your "
        "conclusion in a short final paragraph."
    ),
}


def build_context(results: list[SearchResult]) -> str:
    """Render retrieved chunks as numbered context blocks for the prompt."""
    return "\n\n".join(f"[{i}] {r.record.text}" for i, r in enumerate(results, start=1))


def build_messages(query: str, results: list[SearchResult], variant: str) -> list[dict]:
    if variant not in PROMPT_VARIANTS:
        raise ValueError(f"Unknown prompt variant {variant!r}; choose one of {list(PROMPT_VARIANTS)}")

    user_content = f"CONTEXT:\n{build_context(results)}\n\nQUESTION:\n{query}"
    return [
        {"role": "system", "content": PROMPT_VARIANTS[variant]},
        {"role": "user", "content": user_content},
    ]
