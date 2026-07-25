"""Offline tests for the ingestion logic. No network calls.

Run:  python -m pytest test_ingest.py -q     (or simply: python test_ingest.py)
"""

from ingest import (
    build_chunks,
    chunk_text,
    fetch_species_list,
    split_into_sections,
    CHUNK_TARGET_CHARS,
)

# Mirrors the real markup of "List of birds of the Netherlands": each species is
# a list item with a link, a comma, the italicised binomial, and optional
# status codes -- (A) accidental, (I) introduced.
SAMPLE_LIST_HTML = """
<div class="mw-parser-output">
  <ul>
    <li><a href="/wiki/Great_tit" title="Great tit">Great tit</a>, <i>Parus major</i></li>
    <li><a href="/wiki/Eurasian_blue_tit" title="Eurasian blue tit">Eurasian blue tit</a>, <i>Cyanistes caeruleus</i></li>
    <li><a href="/wiki/Sandhill_crane" title="Sandhill crane">Sandhill crane</a>, <i>Antigone canadensis</i> (A)</li>
    <li><a href="/wiki/Ring-necked_pheasant" title="Ring-necked pheasant">Ring-necked pheasant</a>, <i>Phasianus colchicus</i> (I)</li>
    <li><a href="/wiki/File:Some_image.jpg" title="File">an image link, Not Aspecies</a></li>
    <li><a href="/wiki/Great_tit" title="Great tit">Great tit</a>, <i>Parus major</i></li>
  </ul>
</div>
"""

SAMPLE_EXTRACT = """The great tit is a passerine bird with a distinctive black head and white cheeks.
It is a widespread and common species throughout Europe.


== Description ==
The great tit is 12.5 to 14.0 cm long with a striking glossy blue-black crown.
The cheeks are bright white and a black stripe runs down the yellow underparts.
Males have a broader black stripe than females.


== Habitat ==
It is found in woodland, parks and gardens across the Netherlands all year round.


== References ==
Some citation noise that should never be indexed.


== External links ==
More noise.
"""


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class FakeSession:
    """Stands in for requests.Session so the parser can be tested without network."""

    def __init__(self, payload):
        self._payload = payload
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return FakeResponse(self._payload)


def test_species_list_excludes_accidentals_by_default():
    session = FakeSession({"parse": {"text": SAMPLE_LIST_HTML}})
    species = fetch_species_list(session, include_accidentals=False)
    names = [s["common_name"] for s in species]

    assert "Great tit" in names
    assert "Eurasian blue tit" in names
    assert "Sandhill crane" not in names, "accidental (A) species should be filtered out"
    assert "Ring-necked pheasant" in names, "introduced (I) species should be kept"


def test_species_list_includes_accidentals_when_requested():
    session = FakeSession({"parse": {"text": SAMPLE_LIST_HTML}})
    species = fetch_species_list(session, include_accidentals=True)
    assert "Sandhill crane" in [s["common_name"] for s in species]


def test_species_list_deduplicates_and_skips_file_links():
    session = FakeSession({"parse": {"text": SAMPLE_LIST_HTML}})
    species = fetch_species_list(session, include_accidentals=True)
    titles = [s["title"] for s in species]

    assert len(titles) == len(set(titles)), "duplicate species entries should collapse"
    assert not any("File:" in t for t in titles), "file links must be skipped"


def test_scientific_name_parsed():
    session = FakeSession({"parse": {"text": SAMPLE_LIST_HTML}})
    species = {s["common_name"]: s for s in fetch_species_list(session, False)}
    assert species["Great tit"]["scientific_name"] == "Parus major"
    assert species["Great tit"]["url"] == "https://en.wikipedia.org/wiki/Great_tit"


def test_sections_split_with_lead_as_summary():
    sections = dict(split_into_sections(SAMPLE_EXTRACT))
    assert "Summary" in sections
    assert "passerine bird" in sections["Summary"]
    assert "Description" in sections
    assert "Habitat" in sections


def test_noise_sections_are_dropped():
    species = {
        "title": "Great tit",
        "common_name": "Great tit",
        "scientific_name": "Parus major",
        "url": "https://en.wikipedia.org/wiki/Great_tit",
    }
    chunks = build_chunks(species, SAMPLE_EXTRACT)
    sections = {c.section for c in chunks}

    assert "References" not in sections
    assert "External links" not in sections
    assert "Description" in sections


def test_chunks_are_self_describing():
    species = {
        "title": "Great tit",
        "common_name": "Great tit",
        "scientific_name": "Parus major",
        "url": "https://en.wikipedia.org/wiki/Great_tit",
    }
    chunks = build_chunks(species, SAMPLE_EXTRACT)
    assert chunks, "expected at least one chunk"

    for chunk in chunks:
        # Retrieval returns chunks without surrounding context, so the species
        # name must appear inside the text itself.
        assert "Great tit" in chunk.text
        assert "Parus major" in chunk.text
        assert chunk.id and chunk.url


def test_long_sections_are_split():
    long_text = "\n".join(f"Paragraph {i}. " + "word " * 60 for i in range(20))
    pieces = chunk_text(long_text)

    assert len(pieces) > 1, "long text should split into multiple chunks"
    # Allow modest overrun from the overlap carry-over.
    assert all(len(p) < CHUNK_TARGET_CHARS * 1.6 for p in pieces)


def test_short_text_stays_single_chunk():
    assert len(chunk_text("A short description of a bird.")) == 1


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
                passed += 1
            except AssertionError as exc:
                print(f"FAIL  {name}: {exc}")
                failed += 1
    print(f"\n{passed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
