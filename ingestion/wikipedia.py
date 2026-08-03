"""
Wikipedia fetch/parse/chunk logic for the Dutch Birds RAG assistant.

Fetches the list of birds of the European Netherlands from Wikipedia,
downloads each species article, and splits it into section-level chunks.

Deliberately dlt-free: this module is plain functions over requests/
BeautifulSoup so it stays unit-testable with stubbed HTTP, independent of
the pipeline glue in ingestion.pipeline.
"""

from __future__ import annotations

import os
import re

import requests
from bs4 import BeautifulSoup

from ingestion.models import Chunk

WIKI_API = "https://en.wikipedia.org/w/api.php"
LIST_PAGE = "List of birds of the European Netherlands"


def _user_agent() -> str:
    # Wikipedia's API policy requires a descriptive User-Agent with contact
    # info. Read from CONTACT_EMAIL (see .env.example).
    email = os.environ.get("CONTACT_EMAIL", "no-email-provided")
    return f"DutchBirdsRAG/1.0 (bird identification RAG assistant; contact: {email})"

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


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": _user_agent()})
    return session


def fetch_species_list(session: requests.Session, include_accidentals: bool) -> list[dict]:
    """Parse the 'List of birds of the European Netherlands' page into species records.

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


def fetch_article_text(session: requests.Session, title: str) -> str | None:
    """Fetch the plaintext extract of a species article."""
    params = {
        "action": "query",
        "format": "json",
        "titles": title,
        "prop": "extracts",
        "explaintext": "1",
        "redirects": "1",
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
    return page.get("extract")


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

            chunks.append(
                Chunk(
                    id=f"{slug}--{section_slug}--{i}",
                    species=species["common_name"],
                    scientific_name=species["scientific_name"],
                    section=section_name,
                    # Prefix species name so a chunk is self-describing even when
                    # retrieved out of context; helps both keyword and vector search.
                    text=f"{species['common_name']} ({species['scientific_name']}) — {section_name}.\n{piece}",
                    url=species["url"],
                )
            )

    return chunks
