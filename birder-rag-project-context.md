# birder-rag — project context

Working notes for anyone (human or agent) picking this up. 
Created 2026-07-25
Last revised 2026-08-03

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

## Evaluation criteria

See the evaluation criteria in source: https://github.com/DataTalksClub/llm-zoomcamp/blob/main/project.md, downloaded as project_assignment.md.

Target is to use best practices and to achieve 18/18 score.

## Stack, and why

- **uv** (`pyproject.toml` + committed `uv.lock`) — stronger reproducibility
  story than requirements.txt. `uv sync --frozen` for reviewers.
- **requests + BeautifulSoup** — Wikipedia fetch/parse logic.
- **dlt** — wraps ingestion as a real pipeline (extract → join → load into a
  duckdb dataset) instead of a bare script. This is what earns the 2/2
  ingestion rubric point rather than 1/2; a plain Python script caps at 1.
- **pandas + openpyxl** — reading the three xlsx trait sources (IOC, BIRDBASE,
  AVONET). `openpyxl` had to be added explicitly with `uv add openpyxl`;
  pandas' Excel support doesn't pull it in as a hard dependency.
- **pydantic** — the one shared schema definition across ingestion outputs,
  dlt resource payloads, and the retrieval/RAG layers. Chosen over plain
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
  it costs more time. See "Current state" for why this is the system of
  record and OpenTelemetry is additive rather than a replacement.
- **OpenTelemetry + Grafana Tempo** — added later, purely for retrieval-vs-
  generation latency tracing inside the RAG pipeline. Not a replacement for
  the Postgres-backed feedback/monitoring dashboard — see "Current state".

## Current state

The project is complete: ingestion → retrieval (keyword + vector + hybrid) →
evaluation → RAG → Streamlit UI → monitoring → full docker-compose. At last
count: 120 species, 980 indexed records (860 Wikipedia chunks + 120
per-species trait summaries), 42 tests passing. All of it, including the
dockerized stack, has been verified end-to-end from a genuine `git clone`
(not just "works in this working directory") — see `.scratch/verify_clean_clone.sh`.

**Why four data sources, and why two are vendored.** Wikipedia (species list +
article chunks) and IOC's Multilingual World Bird List (Dutch/English name
crosswalk) are both fetched live — IOC needs a descriptive User-Agent header
or worldbirdnames.org 465s the request. IOC's taxonomic *master* list was
deliberately skipped: it's an outline export (Order/Family/Genus on sparse
separate rows), not tidy tabular data, and adds nothing the Multilingual file
lacks. BIRDBASE (body mass, habitat, diet, clutch size, nest type, migratory
status) and AVONET (beak/wing/tail/tarsus morphology) are both figshare-hosted
and **both are blocked from any automated HTTP client** — a server-side AWS
WAF bot/JS challenge, confirmed with curl and a full browser User-Agent
string, so this is a genuine manual-download source, not a solvable
header/retry problem. Both xlsx files are vendored at `data/raw/*.xlsx`
(~9.4MB, both CC BY 4.0, attributed in README) rather than gitignored, so a
fresh clone needs zero manual steps; the pipeline still degrades gracefully
(fields null, non-fatal warning) if either file is deleted locally. AVONET's
own mass/habitat/migration columns are deliberately unused — BIRDBASE is the
single source of truth for those concepts, to avoid two disagreeing
filterable fields for the same trait.

**Why structured traits stay out of the prose chunks.** BIRDBASE/AVONET
fields are indexed as filterable metadata (minsearch `numeric_fields`/
`keyword_fields`, Qdrant payload filters), not flattened into embedded text —
alongside one templated (not LLM-generated, to save budget) summary sentence
per species so the fact pattern is still searchable as prose too. Vector/
keyword search over prose is right for fuzzy "what did I see" matching;
exact trait facts (is it migratory, how heavy, beak length) belong in
filterable fields, or retrieval recall silently misses them whenever a
question is phrased as a direct lookup rather than a description.

**Why Qdrant (vector) is the default retriever.** `eval/retrieval_eval.py`
compared keyword (minsearch), vector (Qdrant), and hybrid (`retrieval/
hybrid.py`, Reciprocal Rank Fusion — the natural fusion method given
minsearch never exposes a raw score, only rank order) against 600 synthetic
ground-truth questions (`eval/ground_truth.py`). Qdrant won outright on both
hit-rate (0.747) and MRR (0.586); hybrid was close but slightly worse
(0.737/0.539), and keyword was clearly weakest (0.632/0.431) — RRF pulling in
minsearch's weaker rankings diluted rather than improved Qdrant's own
ranking. A real result, not forced to fit a narrative — full numbers in
`data/retrieval_eval_report.txt`.

**Why "detailed" is the default prompt variant.** `eval/llm_eval.py`'s
LLM-as-judge compared `concise` vs `detailed` (`rag/prompts.py`) on the same
(winning) retriever, over 30 sampled questions: detailed won 17-9 (4 ties).
Full results in `data/llm_eval_report.txt`.

**Why monitoring is Postgres-first, with OpenTelemetry additive rather than
a replacement.** OpenTelemetry ("the standard") was considered as the whole
monitoring backbone, but feedback capture (👍/👎 arriving *after* the answer
is shown) needs to attach back to a specific earlier query — a plain SQL
`UPDATE`. Traces/metrics/logs are append-only; retrofitting delayed feedback
onto an already-emitted span means a second, separately-correlated event —
solvable, but real added complexity for the one interaction that matters
most here. Postgres (`monitoring/db.py`) stays the system of record for the
query log and feedback that the required 5-panel Grafana dashboard reads
from; OTel (`monitoring/tracing.py`, instrumented in `rag/pipeline.py`) is
purely additive — it traces retrieval-vs-generation latency inside one
`answer_question()` call, exported to Grafana Tempo, viewable via Grafana's
Explore view, and never touches feedback.

**Scratch conventions:** `.inspect/` = throwaway *data* (gitignored
wholesale); `.scratch/` = throwaway *code* (tracked, survives across
sessions) — `inspect_xlsx.py` (xlsx sheet/column inspection helper),
`verify_clean_clone.sh` + `app_e2e_check.py` (full clean-clone reproducibility
check: fresh `git clone` → `uv sync` → tests → retrieval build → ingestion
regeneration → dockerized full stack → a real query round-trip through the
actual app via Streamlit's `AppTest` framework, no browser needed). Re-run
the latter after any change to `docker-compose.yml`, `Dockerfile`, or the
Grafana/Tempo provisioning files — an earlier run of it is what caught
Gotchas #14 and #15 below.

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
    everything non-browser regardless of headers** (AWS WAF challenge) — this
    one has no workaround, it's a manual-download source.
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
14. **Grafana/Tempo's official images run as non-root, and their bind-mounted
    host directories must actually be readable by that uid.** Grafana's
    provisioning/dashboards bind mounts failed with `permission denied` when
    tested against a genuinely fresh `git clone` — the *original* working
    directory happened to have world-writable (777) directories (an artifact
    of this specific devcontainer, not something git preserves), which masked
    the bug completely until a real clean-clone test exposed it. **Git does
    not track directory permission bits at all** — only a file's own
    executable bit — so a fresh clone's directory permissions depend entirely
    on the checking-out user's umask, never on anything committed. Fixed via
    `user: "0:0"` on the `grafana` service in `docker-compose.yml` (root
    bypasses the host-side permission check regardless of umask).
15. **Tempo's OTLP receivers bind to `127.0.0.1` by default inside its own
    container**, not `0.0.0.0`. Docker's port-forwarding delivers packets to
    the container's external interface, so a loopback-only listener is
    unreachable from outside the container (symptom: "connection reset by
    peer," not "connection refused"). Fixed with explicit
    `endpoint: 0.0.0.0:4317` / `0.0.0.0:4318` under the `otlp` receiver in
    `docker/tempo.yaml`.
16. **dlt caches pipeline run state under `~/.dlt/pipelines/<pipeline_name>/`,
    keyed only by the pipeline_name constant** (`"birder_rag_ingest"` in
    `ingestion/pipeline.py`) — not scoped to the directory the pipeline ran
    from. Running `ingestion.pipeline` again from a *different* clone/checkout
    than a previous run reuses that stale state (pointing at a
    since-deleted duckdb file) and fails with a `DestinationConnectionError`.
    Irrelevant for a reviewer running the documented command once; matters
    for repeated local testing across throwaway clones on the same machine —
    `.scratch/verify_clean_clone.sh` clears `~/.dlt/pipelines/birder_rag_ingest`
    first specifically so repeated runs stay reliable.
17. **Tempo's trace storage is `tmpfs`** (`/tmp/tempo` in `docker-compose.yml`)
    — traces do not survive a container restart. Deliberate: traces are
    additive observability here, not the system of record (Postgres is, for
    feedback/query logs — see "Current state").
18. **Grafana's Postgres data source needs the database name inside
    `jsonData.database`, not just the top-level `database:` field** — a
    provisioning YAML with only the top-level field connects fine (raw
    queries via `/api/ds/query` succeed) but every actual dashboard panel
    fails with "you do not currently have a default database configured for
    this data source." Fixed by adding `database: birder` under `jsonData`
    in `docker/grafana/provisioning/datasources/datasources.yaml`. Also:
    datasource provisioning is only read at Grafana startup (unlike
    dashboards, which reload periodically) — a change here needs
    `docker compose up -d --force-recreate grafana`, not just a page reload.

## Commands

Full reference lives in README.md's "Setup and running" section (setup,
docker-compose stack, evaluation, individual pieces). Quick local-dev loop,
no Docker needed:

```bash
uv sync --frozen
uv run pytest tests/
uv run python -m retrieval.build
uv run python -m rag.pipeline "your question"
```
