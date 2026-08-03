"""Streamlit UI for the Dutch Birds RAG assistant.

Run:
    uv run streamlit run app.py
"""

from __future__ import annotations

import os

import streamlit as st
from dotenv import load_dotenv

from monitoring.db import init_schema, log_feedback, log_query
from monitoring.tracing import init_tracing
from rag.pipeline import DEFAULT_MODEL, DEFAULT_PROMPT_VARIANT, answer_question
from rag.prompts import PROMPT_VARIANTS
from retrieval.build import load_records
from retrieval.qdrant_index import QdrantIndex

load_dotenv()
init_tracing()


@st.cache_resource
def get_index() -> QdrantIndex:
    records = load_records()
    qdrant_url = os.environ.get("QDRANT_URL")
    index = QdrantIndex(url=qdrant_url, path=".qdrant_local")
    index.build(records)
    return index


@st.cache_resource
def ensure_schema() -> bool:
    init_schema()
    return True


st.set_page_config(page_title="Dutch Birds RAG", page_icon="\U0001f426")
st.title("Dutch Birds RAG")
st.caption("Describe what you saw, or ask about a species found in the Netherlands.")

ensure_schema()
index = get_index()

if "last_query_id" not in st.session_state:
    st.session_state.last_query_id = None
    st.session_state.last_feedback = None

variants = list(PROMPT_VARIANTS)
variant = st.selectbox("Answer style", variants, index=variants.index(DEFAULT_PROMPT_VARIANT))

with st.form("query_form"):
    query = st.text_area(
        "Your question",
        placeholder="Small brown bird with a rusty red cap, hopping under a hedge in a city park...",
    )
    submitted = st.form_submit_button("Ask")

if submitted and query.strip():
    with st.spinner("Retrieving and generating an answer..."):
        result = answer_question(query, index, prompt_variant=variant, model=DEFAULT_MODEL)

    st.markdown(result.answer)
    if result.sources:
        st.markdown("**Sources:**")
        for url in result.sources:
            st.markdown(f"- {url}")

    query_id = log_query(
        query=query,
        answer=result.answer,
        backend="qdrant",
        prompt_variant=variant,
        model=result.model,
        response_time_ms=result.response_time_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        top_score=result.top_score,
    )
    st.session_state.last_query_id = query_id
    st.session_state.last_feedback = None

if st.session_state.last_query_id is not None:
    st.write("Was this answer helpful?")
    col1, col2 = st.columns(2)
    feedback_given = st.session_state.last_feedback is not None

    if col1.button("\U0001f44d", key="thumbs_up", disabled=feedback_given):
        log_feedback(st.session_state.last_query_id, "up")
        st.session_state.last_feedback = "up"
        st.rerun()

    if col2.button("\U0001f44e", key="thumbs_down", disabled=feedback_given):
        log_feedback(st.session_state.last_query_id, "down")
        st.session_state.last_feedback = "down"
        st.rerun()

    if st.session_state.last_feedback:
        st.success(f"Thanks for the feedback! ({st.session_state.last_feedback})")
