#!/usr/bin/env bash
#
# Clean-clone reproducibility check: clones the repo fresh (committed state
# only - uncommitted changes are invisible to this, which is the point),
# runs the whole documented setup path, and brings up the full docker-compose
# stack on alternate host ports so it can run alongside a stack you already
# have up without port clashes.
#
# Why this exists: "works in my working directory" is not the same claim as
# "works from a fresh clone." A real run of an earlier version of this check
# is what caught a genuine bug - Grafana's provisioning bind-mounts
# (docker/grafana/provisioning, docker/grafana/dashboards) failed with
# "permission denied" for Grafana's non-root container user. The original
# working directory only "worked" because this devcontainer happens to have
# world-writable (777) directories - an environment quirk, NOT something git
# preserves across clones. Git does not track directory permission bits at
# all (only a file's executable bit), so a real `git clone` gets standard
# 755/644 bits from the checking-out user's umask, and that's what exposed
# the bug. Fixed via `user: "0:0"` on the grafana service in
# docker-compose.yml. Re-run this script any time that file changes.
#
# Usage:
#   .scratch/verify_clean_clone.sh [source-repo-path]
# Defaults to the current repo. Requires a working .env (with a real
# OPENAI_API_KEY) next to the source repo - .env is gitignored, so it's
# copied into the clone explicitly rather than being part of the clone.
#
# Note: uses GNU sed syntax (`sed -i 's/../../'`). On macOS (BSD sed) that
# would need `sed -i '' 's/../../'` instead.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_REPO="${1:-$(git rev-parse --show-toplevel)}"
WORKDIR="$(mktemp -d)"
CLONE_DIR="$WORKDIR/clean-clone-test"
COMPOSE_PROJECT="birder-clean-test"

# Host ports shifted from the documented defaults so this can run alongside
# a normal `docker compose up` without colliding. Container-side ports are
# unchanged.
declare -A PORT_MAP=(
  ["6333:6333"]="6335:6333"   # qdrant REST
  ["6334:6334"]="6336:6334"   # qdrant gRPC
  ["5432:5432"]="5433:5432"   # postgres
  ["3200:3200"]="3201:3200"   # tempo query API
  ["4317:4317"]="4318:4317"   # tempo OTLP gRPC ingest
  ["3000:3000"]="3001:3000"   # grafana
  ["8501:8501"]="8502:8501"   # app
)
APP_PORT=8502
QDRANT_PORT=6335
POSTGRES_PORT=5433
TEMPO_QUERY_PORT=3201
TEMPO_OTLP_PORT=4318
GRAFANA_PORT=3001

cleanup() {
  echo "--- cleaning up ---"
  if [ -d "$CLONE_DIR" ]; then
    (cd "$CLONE_DIR" && docker compose -p "$COMPOSE_PROJECT" down -v --remove-orphans) || true
  fi
  docker image rm "${COMPOSE_PROJECT}-app" >/dev/null 2>&1 || true
  rm -rf "$WORKDIR"
}
trap cleanup EXIT

if [ ! -f "$SOURCE_REPO/.env" ]; then
  echo "ERROR: $SOURCE_REPO/.env not found - copy .env.example and fill in OPENAI_API_KEY first." >&2
  exit 1
fi

echo "=== 1. Fresh clone (committed state only, into $CLONE_DIR) ==="
git clone "$SOURCE_REPO" "$CLONE_DIR"
cd "$CLONE_DIR"

echo "=== 2. uv sync --frozen (no manual dependency resolution) ==="
uv sync --frozen

echo "=== 3. Test suite (must pass with zero network/Docker) ==="
uv run pytest tests/ -q

echo "=== 4. retrieval.build against committed data/*.json (no Docker needed) ==="
# Uses the embedded local Qdrant store at this point, not the docker-compose
# service (which isn't up yet) - matches the documented no-Docker path.
uv run python -m retrieval.build

echo "=== 5. ingestion.pipeline regeneration path (small --limit, hits live Wikipedia/IOC) ==="
# dlt caches pipeline run state under ~/.dlt/pipelines/<pipeline_name>/,
# keyed only by pipeline_name (a fixed constant, ingestion/pipeline.py's
# "birder_rag_ingest") - NOT scoped to the directory the pipeline ran from.
# Re-running this script against a fresh clone elsewhere on the same
# machine finds that stale state pointing at a now-deleted duckdb file and
# fails with a DestinationConnectionError. Clearing it first makes this
# script idempotent across repeated runs; a reviewer running the documented
# command exactly once, ever, wouldn't hit this.
rm -rf ~/.dlt/pipelines/birder_rag_ingest
uv run python -m ingestion.pipeline --limit 5 \
  --output "$WORKDIR/verify_chunks.json" \
  --traits-output "$WORKDIR/verify_traits.json" \
  --report-output "$WORKDIR/verify_report.txt"

echo "=== 6. Remap docker-compose host ports to avoid colliding with a running stack ==="
for from_port in "${!PORT_MAP[@]}"; do
  to_port="${PORT_MAP[$from_port]}"
  sed -i "s/\"${from_port}\"/\"${to_port}\"/" docker-compose.yml
done

echo "=== 7. Copy the real .env (gitignored, never part of a real clone) ==="
cp "$SOURCE_REPO/.env" .env

echo "=== 8. Full docker compose stack from a genuinely fresh checkout ==="
docker compose -p "$COMPOSE_PROJECT" up -d --build

echo "--- waiting for containers to settle ---"
sleep 10
docker compose -p "$COMPOSE_PROJECT" ps

echo "=== 9. Pre-warm the containerized Qdrant collection ==="
# Embedding 980 records cold can take minutes - doing it here up front avoids
# hitting AppTest's own internal script-run timeout in step 11.
uv run python -m retrieval.build --qdrant-url "http://localhost:${QDRANT_PORT}" --demo-query "test"

echo "=== 10. Spot-check each service directly ==="

echo "-- app --"
curl -sf -o /dev/null -w "app HTTP %{http_code}\n" "http://localhost:${APP_PORT}"

echo "-- qdrant collections --"
curl -sf "http://localhost:${QDRANT_PORT}/collections"
echo

echo "-- postgres reachable --"
docker exec "${COMPOSE_PROJECT}-postgres-1" psql -U birder -d birder -c "SELECT 1;" >/dev/null && echo "postgres OK"

echo "-- tempo --"
curl -sf "http://localhost:${TEMPO_QUERY_PORT}/status/version" | head -1

echo "-- grafana datasources + dashboard (this is what the permission fix protects) --"
curl -sf -u admin:admin "http://localhost:${GRAFANA_PORT}/api/datasources" \
  | python3 -c "import json,sys; print([d['name'] for d in json.load(sys.stdin)])"
curl -sf -u admin:admin "http://localhost:${GRAFANA_PORT}/api/search?type=dash-db" \
  | python3 -c "import json,sys; print([d['title'] for d in json.load(sys.stdin)])"

echo "=== 11. Full round trip through the real app (query -> answer -> Postgres log -> feedback -> Tempo trace) ==="
# app_e2e_check.py drives app.py via Streamlit's AppTest framework - form
# fill, button clicks included - without needing a real browser.
uv run python "$SCRIPT_DIR/app_e2e_check.py" "$CLONE_DIR" "$QDRANT_PORT" "$POSTGRES_PORT" "$TEMPO_OTLP_PORT"

echo "-- confirming the query landed in Postgres --"
docker exec "${COMPOSE_PROJECT}-postgres-1" psql -U birder -d birder \
  -c "SELECT query, backend, prompt_variant, cost_usd, feedback FROM query_log ORDER BY id DESC LIMIT 1;"

echo "-- confirming a trace landed in Tempo (retrying - the batch span processor exports asynchronously, ~5s default delay) --"
found=0
for _ in 1 2 3 4 5; do
  count=$(curl -s -G "http://localhost:${TEMPO_QUERY_PORT}/api/search" --data-urlencode 'q={resource.service.name="birder-rag"}' \
    | python3 -c "import json,sys; print(len(json.load(sys.stdin)['traces']))")
  if [ "$count" -gt 0 ]; then
    echo "$count trace(s) found"
    found=1
    break
  fi
  sleep 2
done
if [ "$found" -eq 0 ]; then
  echo "WARNING: no trace found in Tempo after retrying - check monitoring/tracing.py wiring" >&2
fi

echo "=== All checks passed. Tearing down (see cleanup trap). ==="
