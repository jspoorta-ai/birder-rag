# birder-rag — project context

Working notes for anyone (human or agent) picking this up. Written 2026-07-25.

## What this is

LLM Zoomcamp capstone: a RAG assistant for birders in the Netherlands. The user
describes what they saw (size, colours, markings, behaviour, location) and gets
grounded identification help and species facts, retrieved from Wikipedia species
accounts.

Scope is currently **non-agentic** (no tool calls). An agentic version with a
live eBird sightings lookup was considered and cut for time; this is now
written up in the README as a "Planned extension."

The README's problem statement is written and covers the honest limitation
(no visual ID from a photo, text descriptions only) without overpromising.

## Hard constraint driving every decision

Total budget is **3 days x 3-4 hours = 9-12 hours**. The governing principle:
*a clean 18/18 that runs beats a broken 22 that doesn't.* When in doubt, cut
scope rather than accept a half-finished component.

## Rubric mapping (max 18 core points)

See the evaluation criteria in source: https://github.com/DataTalksClub/llm-zoomcamp/blob/main/project.md, downloaded as project_assignment.md.

Target is a genuine 18/18 (not 17, see dlt note above) plus 1 best-practice
bonus point for hybrid search — cheap to add since minsearch and Qdrant are
already being built side by side behind a shared retrieval interface.

## Stack, and why

Every choice below was cross-checked by actually resolving and installing the
dependency set, not assumed.

- **uv** (`pyproject.toml` + committed `uv.lock`) — stronger reproducibility
  story than requirements.txt. `uv sync --frozen` for reviewers.
- **requests + BeautifulSoup** — Wikipedia fetch/parse logic.
- **dlt** — wraps that fetch/parse logic as a pipeline (extract → chunk →
  load) instead of a bare script. This is what earns the 2/2 ingestion rubric
  point rather than 1/2; a plain Python script caps at 1.
- **minsearch** — keyword baseline. In-memory, no extra service.
- **Qdrant** — vector store. Course-native, `fastembed` plugs straight in.
- **fastembed** (not sentence-transformers) — this is the load-bearing choice:
  the resolved lock has **no torch and no nvidia-\*** packages, using
  `onnxruntime` instead. Keeps the image in the hundreds of MB rather than ~2GB.
  Do not casually swap in sentence-transformers; it will blow up build time.
- **OpenAI gpt-4o-mini** — generation and LLM-as-judge. Cheap, fast, reliable.
- **Streamlit** — interface.
- **Postgres + Grafana** — monitoring. Chosen over a cheaper Streamlit-page +
  SQLite dashboard for learning value and reviewer familiarity, accepting that
  it costs more time.

Resolved versions at time of writing: minsearch 0.2.0, qdrant-client 1.18.0,
fastembed 0.8.0, openai 2.48.0, streamlit 1.60.0, psycopg2-binary 2.9.12.

## Current state

Done:
- `ingest.py` — fetches the species list from Wikipedia's
  "List of birds of the Netherlands", pulls each species article via the
  MediaWiki API, splits into section-level chunks, writes
  `data/birds_chunks.json`.
- `test_ingest.py` — 9 offline tests (stubbed HTTP, no network). All passing.
- `pyproject.toml` + `uv.lock` — resolved and installed successfully.
- `.env.example`.
- `README.md` — problem statement, why-RAG rationale, limitations, and example
  queries written. Still missing: setup/run instructions and the rubric
  section mapping (planned for Day 3, once there's a full app to document).

Not done: everything else (indexing, evaluation, RAG, UI, monitoring, Docker).

**`ingest.py` has never been run against the live Wikipedia API.** The tests use
stubbed responses. First real run is unverified.

**`ingest.py`'s fetch/chunk logic still needs to move into a dlt pipeline**
(decided 2026-07-25, not yet built). The current module is a bare script —
fine for the offline tests, but it needs a dlt resource/pipeline wrapper
before it counts as automated ingestion for the rubric.

## Gotchas

1. **minsearch is 0.2.0, not the 0.0.x used in the course videos.** API is
   `Index(text_fields=..., keyword_fields=...)` then `.fit()` / `.search()`.
   If a lecture snippet errors, this is why.
2. **The Wikipedia list parser depends on current page markup.** If
   `fetch_species_list` returns zero species, the regex in that function is the
   first place to look, not the API call.
3. **Accidentals are filtered out by default.** Wikipedia marks vagrants with
   `(A)` — species recorded a handful of times ever. Excluding them roughly
   halves the corpus and improves answer quality, since a Dutch birder is never
   identifying a Daurian Starling. `--include-accidentals` overrides.
   Introduced species `(I)` are kept.
4. **There may be a stale Linux `.venv` in this folder**, created from a Linux
   sandbox. Delete it (`rmdir /s /q .venv`) before running uv on Windows.
5. Chunks are **self-describing** — each one is prefixed with species and
   scientific name, because retrieval returns chunks without surrounding
   context. Keep this property in any re-chunking.

## Remaining plan

**Day 1 (rest):** wrap the existing fetch/chunk logic in a dlt pipeline, run it
(`--limit 120`), sanity-check chunk counts (expect ~120 species, 600-900
chunks), then index into minsearch and Qdrant behind a shared retrieval
interface so approaches can be swapped for evaluation. Get Docker running
today, not on day 3 — it's the most common place to lose an evening.

**Day 2:** evaluation. Generate synthetic ground-truth Q&A per chunk with an
LLM, compute hit-rate and MRR for keyword vs vector vs hybrid (score-fusion
across both, added to the shared retrieval interface), pick a winner and
document the comparison. Then the RAG pipeline with two prompt variants judged
against each other. This is the substantive part of the course and the part
peer reviewers poke at — worth driving personally rather than delegating
wholesale.

**Day 3:** Streamlit UI with feedback capture to Postgres, Grafana dashboard
(5+ panels: feedback split, queries over time, avg response time, token/cost per
query, relevance distribution), full docker-compose, README mapping sections to
the rubric, then a clean-clone verification run. **Leave the last hour empty.**


## Commands

```bash
uv sync
uv run python ingest.py --limit 120
uv run python test_ingest.py
```
