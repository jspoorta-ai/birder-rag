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
  queries, "Data Sources", and "Data licensing / attribution" sections
  written. Still missing: setup/run instructions and the rubric section
  mapping (planned for Day 3, once there's a full app to document).
- **`retrieval/` package** — the shared minsearch/Qdrant retrieval layer
  (2026-07-27), built and smoke-tested against the real committed data:
  - `records.py` — `IndexedChunk`/`SearchResult` (pydantic) and
    `merge_chunks_with_traits()`, which joins `birds_chunks.json` chunks and
    `species_traits.json` traits by scientific name (exact match — both were
    derived from the same ingestion run's species list, so unlike
    `ingestion.traits`'s cross-source join, no fuzzy normalization is
    needed here) into one flat record shape. Also synthesizes one extra
    "Traits Summary" record per species from `SpeciesTraits.summary`, so the
    templated trait sentence is itself searchable, not just filterable
    metadata — per the standing architecture decision.
  - `base.py` — `RetrievalIndex` Protocol: `search(query, limit, filters) ->
    list[SearchResult]`. Both backends implement this so Day 2's evaluation
    script can swap between them without touching eval logic.
  - `filters.py` — translates the one shared filter_dict shape (minsearch's
    own format: exact match / list=match-any / `[(">=", v), ("<", v)]`
    range tuples) into a Qdrant `Filter`, so the same filter dict works
    against either backend.
  - `minsearch_index.py`, `qdrant_index.py` — the two backends.
    `QdrantIndex` uses qdrant-client's FastEmbed convenience API
    (`.add()`/`.query()` — deprecated in 1.18.0 in favor of
    `upsert()`/`query_points()` + `models.Document`, but still fully
    working and simpler; noted in a code comment as a future swap if a
    client upgrade ever removes it) and works against either an embedded
    local store (`path=...`, default, no server) or a real server
    (`url=...`) — same class either way.
  - `build.py` — CLI that loads+joins records and builds both indexes, with
    a demo query as a smoke test.
- **Verified run**: `uv run python -m retrieval.build` → 980 records (860
  chunks + 120 trait summaries) loaded; both indexes built; demo query
  ("small brown bird with a rusty red cap in a hedge") returns plausible
  results from both backends. Real hit-rate/MRR evaluation is Day 2's job,
  not checked here beyond "does it return something sane."
- **15 new tests** (`test_records.py`, `test_filters.py`,
  `test_minsearch_index.py`) — 39 total now passing. Qdrant itself isn't
  unit-tested (no lightweight way to stub fastembed/the local store); it's
  covered by the `retrieval.build` smoke run instead.
- `docker-compose.yml` — a `qdrant` service (image, ports, named volume).
  **Written but not verified** — see the Docker gap below.

Not done: evaluation (Day 2), RAG, UI, monitoring — i.e. the rest of Day 1
onward. Ingestion and retrieval-layer construction are both complete for
Day 1's scope, modulo the Docker verification gap immediately below.

**Docker is not available in this environment** (not found via bash or
PowerShell — not installed, or not on PATH). This was flagged to the user
2026-07-27. `docker-compose.yml` exists but has never actually been run;
`QdrantIndex` was built and tested exclusively against the embedded local
store (`path=".qdrant_local"`, gitignored — no server process at all,
qdrant-client's Rust-based local mode). **This is a real gap against the
original Day 1 plan** ("get Docker running today, not on day 3"): the
containerized Qdrant path is unverified, and Day 3's full docker-compose
(app + Qdrant + Postgres + Grafana) depends on Docker actually working on
whatever machine runs it. Whoever has Docker available should run
`docker compose up -d` and re-point `QdrantIndex(url="http://localhost:6333")`
at it to confirm parity with the embedded-mode results before Day 3.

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
11. **Qdrant point IDs must be an unsigned int or a UUID** — an arbitrary
    string like a chunk's own `id` (`"song-thrush--description--0"`) is
    rejected. `QdrantIndex` uses a plain sequential `range(len(records))` as
    the point ID and keeps the real chunk `id` inside the payload/metadata
    instead (round-trips fine — `SearchResult.record` is rebuilt straight
    from `metadata`, the point ID itself is never read back).
12. **First `QdrantIndex` use downloads the fastembed model** (~5 files from
    Hugging Face Hub, one-time, a few seconds to ~10s depending on
    connection) — expect a "Fetching N files" progress bar and a symlinks
    warning on Windows (harmless, just means the HF cache falls back to
    copying instead of symlinking). Not a hang; don't interrupt it.
13. **Windows console (cp1252) mangles non-ASCII chunk text on print**, e.g.
    the em dash in `"{species} ({sci}) — {section}."` shows as a `�` glyph
    in bash/PowerShell output. **This is a display-only artifact, not real
    data corruption** — confirmed the actual stored codepoint in
    `data/birds_chunks.json` is correct (`U+2014`) via
    `sys.stdout.encoding` (`cp1252`) vs the JSON file's UTF-8 bytes. Don't
    "fix" the data because a terminal echo looks wrong.

## Remaining plan

**Day 1: done**, with one open gap. ~~wrap the existing fetch/chunk logic in a
dlt pipeline~~, ~~index into minsearch and Qdrant behind a shared retrieval
interface~~ — both done, see Current state (120 species / 860 chunks / 980
indexed records, `retrieval/` package, 39 tests). ~~Get Docker running
today~~ — **not done, and couldn't be from this environment** (Docker
unavailable here, flagged to the user). `docker-compose.yml` is written but
unverified; Qdrant was only exercised via the embedded local store. Someone
with Docker needs to run `docker compose up -d` and confirm
`QdrantIndex(url="http://localhost:6333")` matches the embedded-mode
results before this is truly closed out — do this before Day 3, not during
it, per the original reasoning (Docker is the most common place to lose an
evening).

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
uv run python -m retrieval.build
uv run pytest tests/
```

No manual steps: `data/raw/birdbase.xlsx` and `data/raw/avonet.xlsx` are
vendored in the repo (see Current state), so a fresh clone gets all four
data sources and both retrieval indexes from the three commands above alone
— `retrieval.build` defaults to the embedded local Qdrant store (no Docker
needed); pass `--qdrant-url http://localhost:6333` once a real Qdrant
container is confirmed working (see the Docker gap in Remaining plan).
