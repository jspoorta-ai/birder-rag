"""
Ingestion pipeline for the Dutch Birds RAG assistant.

Fetches the list of birds of the Netherlands from Wikipedia, downloads each
species article, splits it into section-level chunks, and writes a single JSON
file that the indexing step consumes.

Run:
    python ingest.py --limit 120 --output data/birds_chunks.json

The output file is committed to the repo so reviewers can run the project
without re-scraping Wikipedia.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path

import requests
from bs4 import BeautifulSoup

WIKI_API = "https://en.wikipedia.org/w/api.php"
LIST_PAGE = "List of birds of the Netherlands"

# Wikipedia's API policy requires a descriptive User-Agent with contact info.
USER_AGENT = "DutchBirdsRAG/1.0 (LLM Zoomcamp capstone project; contact: jspoorta@gmail.com)"

# Sections worth indexing. Everything else (References, External links,
# Gallery, See also, Taxonomy trivia) is noise for identification questions.
KEEP_SECTIONS = {
    "summary",
    "description",
    "identification",
    "appearance",
    "distribution",
    "distribution and habitat",
    "habitat",
    "range",
    "range and habitat",
    "behaviour",
    "behavior",
    "behaviour and ecology",
    "behavior and ecology",
    "ecology",
    "diet",
    "food and feeding",
    "feeding",
    "breeding",
    "nesting",
    "reproduction",
    "voice",
    "vocalisation",
    "vocalization",
    "call",
    "song",
    "status",
    "conservation",
    "conservation status",
    "migration",
}

CHUNK_TARGET_CHARS = 1200
CHUNK_OVERLAP_CHARS = 150
MIN_CHUNK_CHARS = 200


@dataclass
class Chunk:
    id: str
    species: str
    scientific_name: str
    dutch_name: str
    section: str
    text: str
    url: str


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def fetch_species_list(session: requests.Session, include_accidentals: bool) -> list[dict]:
    """Parse the 'List of birds of the Netherlands' page into species records.

    Wikipedia marks rare/vagrant species with '(A)' for accidental and '(I)' for
    introduced. Accidentals are excluded by default: they are birds recorded a
    handful of times ever, so they add corpus noise without helping a birder
    identify what they actually saw.
    """
    params = {
        "action": "parse",
        "format": "json",
        "page": LIST_PAGE,
        "prop": "text",
        "formatversion": "2",
    }
    resp = session.get(WIKI_API, params=params, timeout=30)
    resp.raise_for_status()
    payload = resp.json()

    if "error" in payload:
        raise RuntimeError(f"Wikipedia API error for list page: {payload['error']}")

    html = payload["parse"]["text"]
    soup = BeautifulSoup(html, "html.parser")

    species: list[dict] = []
    seen: set[str] = set()

    for li in soup.select("li"):
        link = li.find("a", href=True)
        if not link:
            continue

        href = link["href"]
        if not href.startswith("/wiki/"):
            continue
        # Skip file/category/help links and citation anchors.
        if ":" in href.split("/wiki/", 1)[1]:
            continue

        title = link.get("title") or link.get_text(strip=True)
        text = li.get_text(" ", strip=True)

        # A species entry looks like: "Common name, Scientific name (A) (status)"
        # The scientific name is italicised binomial after the comma.
        match = re.search(r",\s*([A-Z][a-z]+(?:\s+[a-z-]+){1,2})", text)
        if not match:
            continue

        is_accidental = "(A)" in text
        if is_accidental and not include_accidentals:
            continue

        if title in seen:
            continue
        seen.add(title)

        species.append(
            {
                "title": title,
                "common_name": link.get_text(strip=True),
                "scientific_name": match.group(1),
                "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
                "accidental": is_accidental,
            }
        )

    return species


def fetch_article(session: requests.Session, title: str) -> dict | None:
    """Fetch the plaintext extract of a species article, plus its Dutch name.

    The Dutch common name comes free from the same request via langlinks. Users
    in the Netherlands will often know a bird only as 'koolmees' or 'buizerd',
    so having it in the chunk text makes those queries retrievable.
    """
    params = {
        "action": "query",
        "format": "json",
        "titles": title,
        "prop": "extracts|langlinks",
        "explaintext": "1",
        "redirects": "1",
        "lllang": "nl",
        "lllimit": "1",
        "formatversion": "2",
    }
    resp = session.get(WIKI_API, params=params, timeout=30)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", [])
    if not pages:
        return None
    page = pages[0]
    if page.get("missing"):
        return None

    langlinks = page.get("langlinks") or []
    dutch_name = langlinks[0].get("title", "") if langlinks else ""

    return {"extract": page.get("extract"), "dutch_name": dutch_name}


def split_into_sections(extract: str) -> list[tuple[str, str]]:
    """Split a plaintext Wikipedia extract into (section_name, body) pairs.

    The lead paragraph (before any '== Heading ==') is returned as 'Summary'.
    """
    sections: list[tuple[str, str]] = []
    current_name = "Summary"
    buffer: list[str] = []

    for line in extract.splitlines():
        heading = re.match(r"^(={2,})\s*(.+?)\s*\1$", line.strip())
        if heading:
            if buffer:
                sections.append((current_name, "\n".join(buffer).strip()))
                buffer = []
            current_name = heading.group(2)
        else:
            buffer.append(line)

    if buffer:
        sections.append((current_name, "\n".join(buffer).strip()))

    return [(name, body) for name, body in sections if body]


def chunk_text(text: str) -> list[str]:
    """Split long section bodies on paragraph boundaries into ~CHUNK_TARGET_CHARS pieces."""
    if len(text) <= CHUNK_TARGET_CHARS:
        return [text]

    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    for para in paragraphs:
        if current and len(current) + len(para) + 1 > CHUNK_TARGET_CHARS:
            chunks.append(current.strip())
            # Carry a little overlap so a sentence split across chunks stays findable.
            current = current[-CHUNK_OVERLAP_CHARS:] + " " + para
        else:
            current = f"{current}\n{para}" if current else para

    if current.strip():
        chunks.append(current.strip())

    return chunks


def build_chunks(species: dict, extract: str) -> list[Chunk]:
    chunks: list[Chunk] = []

    for section_name, body in split_into_sections(extract):
        if section_name.lower().strip() not in KEEP_SECTIONS:
            continue

        for i, piece in enumerate(chunk_text(body)):
            if len(piece) < MIN_CHUNK_CHARS:
                continue

            slug = re.sub(r"[^a-z0-9]+", "-", species["title"].lower()).strip("-")
            section_slug = re.sub(r"[^a-z0-9]+", "-", section_name.lower()).strip("-")

            dutch = species.get("dutch_name") or ""
            names = f"{species['common_name']} ({species['scientific_name']}"
            names += f"; Dutch: {dutch})" if dutch else ")"

            chunks.append(
                Chunk(
                    id=f"{slug}--{section_slug}--{i}",
                    species=species["common_name"],
                    scientific_name=species["scientific_name"],
                    dutch_name=dutch,
                    section=section_name,
                    # Prefix species names so a chunk is self-describing even when
                    # retrieved out of context; helps both keyword and vector search.
                    text=f"{names} — {section_name}.\n{piece}",
                    url=species["url"],
                )
            )

    return chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest Dutch bird species from Wikipedia.")
    parser.add_argument("--limit", type=int, default=120, help="Max number of species to ingest.")
    parser.add_argument("--output", type=Path, default=Path("data/birds_chunks.json"))
    parser.add_argument(
        "--include-accidentals",
        action="store_true",
        help="Include vagrant species marked (A). Off by default: they bloat the corpus.",
    )
    parser.add_argument("--sleep", type=float, default=0.2, help="Delay between API calls, seconds.")
    args = parser.parse_args()

    session = make_session()

    print(f"Fetching species list from '{LIST_PAGE}' ...")
    species_list = fetch_species_list(session, args.include_accidentals)
    print(f"  found {len(species_list)} species (accidentals {'included' if args.include_accidentals else 'excluded'})")

    if not species_list:
        print("ERROR: no species parsed. The list page layout may have changed.", file=sys.stderr)
        return 1

    selected = species_list[: args.limit]
    print(f"  ingesting {len(selected)}")

    all_chunks: list[Chunk] = []
    failures: list[str] = []

    for idx, species in enumerate(selected, start=1):
        try:
            article = fetch_article(session, species["title"])
        except requests.RequestException as exc:
            print(f"  [{idx}/{len(selected)}] {species['title']}: request failed ({exc})")
            failures.append(species["title"])
            continue

        if not article or not article.get("extract"):
            print(f"  [{idx}/{len(selected)}] {species['title']}: no extract")
            failures.append(species["title"])
            continue

        species["dutch_name"] = article["dutch_name"]
        chunks = build_chunks(species, article["extract"])
        all_chunks.extend(chunks)
        dutch = f" / {article['dutch_name']}" if article["dutch_name"] else " / (no Dutch name)"
        print(f"  [{idx}/{len(selected)}] {species['common_name']}{dutch}: {len(chunks)} chunks")
        time.sleep(args.sleep)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        json.dump([asdict(c) for c in all_chunks], f, ensure_ascii=False, indent=2)

    species_count = len({c.species for c in all_chunks})
    avg_len = sum(len(c.text) for c in all_chunks) / len(all_chunks) if all_chunks else 0
    with_dutch = len({c.species for c in all_chunks if c.dutch_name})
    section_counts: dict[str, int] = {}
    for c in all_chunks:
        section_counts[c.section] = section_counts.get(c.section, 0) + 1

    print("\nDone.")
    print(f"  species with content : {species_count}")
    print(f"  with Dutch name      : {with_dutch}/{species_count}")
    print(f"  total chunks         : {len(all_chunks)}")
    print(f"  avg chunk length     : {avg_len:.0f} chars")
    print(f"  chunks per species   : {len(all_chunks) / species_count:.1f}" if species_count else "")
    print("  sections            :")
    for name, count in sorted(section_counts.items(), key=lambda kv: -kv[1]):
        print(f"      {name:<28} {count}")
    print(f"  written to           : {args.output}")
    if failures:
        print(f"  failed ({len(failures)}): {', '.join(failures[:10])}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
