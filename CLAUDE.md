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
- **dlt** — wraps ingestion as a real pipeline (extract → join → load into a
  duckdb dataset) instead of a bare script. This is what earns the 2/2
  ingestion rubric point rather than 1/2; a plain Python script caps at 1.
  Built and verified 2026-07-26, see Current state.
- **pandas + openpyxl** — reading the three xlsx trait sources (IOC, BIRDBASE,
  AVONET). `openpyxl` had to be added explicitly with `uv add openpyxl`;
  pandas' Excel support doesn't pull it in as a hard dependency.
- **pydantic** — `ingestion/models.py`'s `Chunk`/`SpeciesTraits` are the one
  shared schema definition for the JSON outputs, the dlt resource payloads,
  and (later) whatever the retrieval/indexing step reads. Chosen over plain
  dataclasses because the three joined trait sources are genuinely messy
  (NaN/blank cells, occasional non-numeric markers) and pydantic's
  validate-at-the-boundary behavior is worth it there.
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
- **`ingestion/` package** — replaces the old bare `ingest.py` (deleted
  2026-07-26). A real dlt pipeline, built and run end-to-end against live
  sources, not just against stubs:
  - `models.py` — pydantic `Chunk`, `SpeciesTraits`, `SourceFlags`,
    `MigratoryStatus`. One shared schema for both committed JSON outputs.
  - `wikipedia.py` — fetch/parse/chunk logic, ported from the deleted
    `ingest.py`. `LIST_PAGE` updated to **"List of birds of the European
    Netherlands"** (was "List of birds of the Netherlands" — Wikipedia splits
    European vs Caribbean Netherlands lists; the README's source link uses
    the new title).
  - `traits.py` — loads and joins the three trait sources onto the Wikipedia
    species list by normalized scientific name. Non-fatal join-mismatch
    reporting (see below).
  - `pipeline.py` — dlt orchestration (loads everything into a duckdb
    dataset at `.dlt_pipeline/`, gitignored) + CLI + the two JSON exporters.
- **`tests/`** (replaces the deleted `test_ingest.py`) — 24 offline tests,
  all passing (`test_wikipedia.py`: stubbed HTTP, no network;
  `test_traits.py`: in-memory DataFrame fixtures, no xlsx needed).
- **Verified full run**: `uv run python -m ingestion.pipeline --limit 120` →
  **120 species, 860 chunks** (within the expected 600–900 range) in
  `data/birds_chunks.json`, plus `data/species_traits.json` and
  `data/ingest_report.txt`, all committed.
- `pyproject.toml` + `uv.lock` — resolved and installed, now also including
  `dlt[duckdb]`, `openpyxl`.
- `.env.example`.
- `README.md` — problem statement, why-RAG rationale, limitations, example
  queries, and a "Data Sources" section (all four sources) written. Still
  missing: setup/run instructions and the rubric section mapping (planned
  for Day 3, once there's a full app to document).

Not done: indexing into minsearch/Qdrant, evaluation, RAG, UI, monitoring,
Docker — i.e. the rest of Day 1 onward. Ingestion itself is complete.

**Four data sources now in scope** (README "Data Sources" section is the
source of truth; AVONET was added after the IOC/BIRDBASE decision below):
- **Wikipedia** — species list + per-species article chunks (unchanged
  approach, new page title, see above).
- **IOC Multilingual World Bird List** (worldbirdnames.org, CC BY 3.0) —
  fetched live over HTTP (confirmed reachable, needs a descriptive
  User-Agent header or the host 465s the request). Sheet `"List"`, columns
  `IOC_15.2`/`English`/`Dutch` → scientific/English/Dutch name crosswalk.
  **The IOC master list is deliberately NOT used** — inspected it directly;
  it's a taxonomic outline export (Order/Family/Genus each on sparse
  separate rows), not tidy tabular data, and adds nothing the Multilingual
  file lacks for this project's purposes. Not worth the parsing complexity.
- **BIRDBASE** (Neate-Clegg et al. 2025, Nature Scientific Data, DOI
  10.1038/s41597-025-05615-3) — sheet `"Data"`, **two-row header** (read with
  `header=1`). Fields used: `Average Mass` → body mass (g), `Primary
  Habitat`, `Primary Diet`, `Clutch_Min`/`Clutch_Max` (two columns, not one
  "clutch size"), `Nest_Type` (raw abbreviated code, undecoded — decoding
  table exists in the "Nest Details"/"Legend" sheets but isn't worth the
  time), and five separate migration flag columns (`Mig`/`Alt`/`Irreg`/
  `Disp`/`Sed`) collapsed into one `MigratoryStatus` via priority order.
- **AVONET** (Tobias et al. 2022, Ecology Letters) — added to scope
  2026-07-26, after BIRDBASE. Sheet `"AVONET1_BirdLife"`. **Morphology
  fields only** (`Beak.Length_Culmen`/`Beak.Width`/`Beak.Depth`/
  `Wing.Length`/`Tail.Length`/`Tarsus.Length`) — confirmed with the project
  owner. AVONET's mass/habitat/migration/trophic-niche columns exist but are
  deliberately skipped: BIRDBASE is the single source of truth for those
  concepts, to avoid two disagreeing filterable fields for the same trait.

**BIRDBASE and AVONET are both hosted on figshare and both are unreachable by
any automated HTTP client** — confirmed with curl and a full browser
User-Agent string, both return 202 then 403 from an AWS WAF bot/JS challenge
(`x-amzn-waf-action: challenge`). This is server-side behavioral detection,
not a client-identity check, so no CLI tool (curl, wget, requests, ...) gets
through — the user downloaded both manually in a browser (one-time step).

**Decision (2026-07-26, revised from the original "gitignore data/raw/"
call): both xlsx files are now vendored in the repo** at
`data/raw/birdbase.xlsx` / `data/raw/avonet.xlsx` (~9.4MB combined,
committed — `git add` already staged, not yet committed), rather than
gitignored. Reasoning: the project owner wants the pipeline maximally
automated and reproducible, and since figshare can never be fetched
automatically, gitignoring these files would mean *every* fresh clone hits
the same manual-browser-download wall forever. Vendoring trades ~9.4MB of
repo size for zero manual steps on a fresh clone. **License caveat
resolved (2026-07-26): both confirmed CC BY 4.0.** Attribution (author,
DOI, license link, note that only a column subset is used) added to
README.md's "Data licensing / attribution" section, satisfying CC BY 4.0's
credit + indicate-changes requirements. IOC (CC BY 3.0) and Wikipedia
(CC BY-SA 4.0) attributed there too, for the same reason.

The pipeline reads them as local files and still skips them gracefully with
a warning if absent (e.g. if someone deletes them locally), so
`uv run python -m ingestion.pipeline` works either way — but on a normal
fresh clone, no manual step is needed at all anymore: `uv sync` +
`uv run python -m ingestion.pipeline --limit 120` is the complete path from
nothing to all four sources joined.

**Real join-miss rate at `--limit 120`** (from `data/ingest_report.txt`):
3 IOC misses, 4 BIRDBASE misses, 6 AVONET misses, 0 Wikipedia fetch
failures. Small and expected — different taxonomic authorities (IOC v15.2
vs BIRDBASE's BirdLife-first hierarchy vs AVONET's BirdLife taxonomy vs
Wikipedia's own species boundaries) sometimes disagree. Non-fatal by design.

**Architecture decision (2026-07-26): stays RAG, do not flatten structured data
into prose-only chunks.** Use BIRDBASE/AVONET fields as filterable metadata
(minsearch `numeric_fields`/`keyword_fields`, Qdrant payload filters) alongside
one short natural-language summary line per species (`SpeciesTraits.summary`,
templated string formatting, deliberately **not** an LLM call — keeps the
OpenAI budget for Day 2/3) — not as the only channel. Vector/keyword search
over prose is right for the fuzzy "what did I see" matching; exact trait
facts (is it migratory, how heavy, beak length) belong in filterable fields,
not embedded prose, or retrieval recall silently misses them.

**Scratch conventions set this session:** `.inspect/` = throwaway *data*
(gitignored wholesale — currently the two downloaded IOC xlsx files, kept as
a local cache); `.scratch/` = throwaway *code* (tracked, so it survives
across sessions — currently `inspect_xlsx.py`, a reusable "show me the real
sheet names/columns/sample rows of this xlsx" helper; reach for it before
writing a new loader against any spreadsheet source rather than guessing
column names).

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
6. **`nan or default` silently keeps the NaN** — a pandas left-join miss
   produces `float('nan')`, and NaN is truthy in Python, so
   `row.get("x") or default` returns `nan`, not `default`. Bit us in
   `traits.merge_species_traits` (a `MigratoryStatus(nan)` crash) before the
   `_clean()` helper was added to NaN-check before every fallback. Watch for
   this pattern anywhere pandas output feeds plain Python logic.
7. **pydantic v2 does not coerce float→str** (unlike v1) — a raw NaN landing
   in a `str | None` field raises a `ValidationError` instead of becoming the
   string `"nan"`. `traits.merge_species_traits` scrubs every column to real
   `None` before constructing `SpeciesTraits`, for this reason.
8. **dlt + duckdb: the dataset name can't match the database filename's
   catalog name.** `birder_rag.duckdb` → catalog `birder_rag`; a
   `dataset_name="birder_rag"` makes every query ambiguous
   (`"birder_rag.birder_rag"`). `ingestion/pipeline.py` uses
   `dataset_name="ingest"` instead. Also: dlt does not create the destination
   duckdb file's parent directory itself — `.dlt_pipeline/` must exist before
   `pipeline.run()`.
9. **`openpyxl` is a required runtime dependency**, not just a dev/inspection
   tool — pandas' Excel reading needs it but doesn't declare it as a hard
   dependency, so `pd.read_excel(...)` fails at runtime if it's missing even
   though pandas itself imports fine. Already in `pyproject.toml`; don't drop
   it in a dependency cleanup.
10. **worldbirdnames.org (IOC) rejects requests without a descriptive
    User-Agent** — pandas' default urllib UA gets HTTP 465. Fetch with
    `requests` + a UA header into an in-memory buffer, not a bare URL string
    handed to `pd.read_excel`. **figshare (BIRDBASE, AVONET) rejects
    everything non-browser regardless of headers** (AWS WAF challenge) — see
    Current state, this one has no workaround, it's a manual-download source.

## Remaining plan

**Day 1 (rest):** ~~wrap the existing fetch/chunk logic in a dlt pipeline, run
it (`--limit 120`), sanity-check chunk counts~~ **done** — 120 species, 860
chunks, see Current state. Remaining for today: index `data/birds_chunks.json`
+ `data/species_traits.json` into minsearch and Qdrant behind a shared
retrieval interface so approaches can be swapped for evaluation (traits as
minsearch `numeric_fields`/`keyword_fields` and Qdrant payload filters, per
the architecture decision above — not flattened into prose). Get Docker
running today, not on day 3 — it's the most common place to lose an evening.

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
uv run python -m ingestion.pipeline --limit 120
uv run pytest tests/
```

No manual steps: `data/raw/birdbase.xlsx` and `data/raw/avonet.xlsx` are
vendored in the repo (see Current state), so a fresh clone gets all four
data sources from the two commands above alone.
