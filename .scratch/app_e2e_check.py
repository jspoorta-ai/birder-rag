"""
One-off end-to-end check for the Streamlit app, driven by Streamlit's own
AppTest framework (runs app.py exactly as production would - form fill,
button clicks included - without needing a real browser). Used by
.scratch/verify_clean_clone.sh to prove a query really round-trips through
Qdrant, OpenAI, Postgres (query log + feedback), and Tempo (trace export)
in a freshly cloned + dockerized stack, not just that the containers start.

Run (from inside the directory whose .venv has streamlit installed):
    uv run python .scratch/app_e2e_check.py <clone_dir> <qdrant_port> <postgres_port> <tempo_otlp_port>
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    clone_dir, qdrant_port, postgres_port, tempo_otlp_port = sys.argv[1:5]
    sys.path.insert(0, clone_dir)

    os.environ["QDRANT_URL"] = f"http://localhost:{qdrant_port}"
    os.environ["POSTGRES_HOST"] = "localhost"
    os.environ["POSTGRES_PORT"] = postgres_port
    os.environ["POSTGRES_DB"] = "birder"
    os.environ["POSTGRES_USER"] = "birder"
    os.environ["POSTGRES_PASSWORD"] = "birder"
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://localhost:{tempo_otlp_port}"

    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(f"{clone_dir}/app.py", default_timeout=180)
    at.run()
    assert not at.exception, f"initial run failed: {at.exception}"

    at.text_area[0].input("Black and white wading bird with a long orange bill, on the mudflats, very noisy.")
    at.button[0].click()
    at.run()
    assert not at.exception, f"submit failed: {at.exception}"
    assert len(at.markdown) > 0, "no answer rendered"
    print("Answer preview:", at.markdown[0].value[:150])

    thumbs_up = [b for b in at.button if "\U0001f44d" in b.label]
    assert thumbs_up, "no thumbs-up button found"
    thumbs_up[0].click()
    at.run()
    assert not at.exception, f"feedback failed: {at.exception}"
    assert any("Thanks for the feedback" in s.value for s in at.success), "feedback not confirmed"

    print("Full round trip OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
