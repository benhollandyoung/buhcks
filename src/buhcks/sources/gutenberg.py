"""Project Gutenberg via the Gutendex JSON API."""

from __future__ import annotations

import re

from .base import GUTENBERG, Book, SearchOutcome, clean_text

API_URL = "https://gutendex.com/books/"
EPUB_MIME = "application/epub+zip"
_FORMAT_LABELS = {
    "text/html": "html",
    "text/plain": "txt",
    "application/pdf": "pdf",
}
_PAREN = re.compile(r"\s*\([^)]*\)")


def _display_name(name: str) -> str:
    """Gutendex gives 'Wodehouse, P. G. (Pelham Grenville)'; turn it into 'P. G. Wodehouse'."""
    name = _PAREN.sub("", name).strip()
    if "," in name:
        last, _, first = name.partition(",")
        name = f"{first.strip()} {last.strip()}"
    return clean_text(name)


def parse_search(data: dict) -> SearchOutcome:
    books: list[Book] = []
    for item in data.get("results", []):
        formats = item.get("formats", {}) or {}
        epub = formats.get(EPUB_MIME)
        if not epub:
            continue  # only books we can actually send to the Kindle
        authors = ", ".join(_display_name(a["name"]) for a in item.get("authors", []) if a.get("name"))
        languages = item.get("languages") or []
        labels = []
        for mime, label in _FORMAT_LABELS.items():
            if any(k.startswith(mime) for k in formats):
                labels.append(label)
        books.append(
            Book(
                title=clean_text(item.get("title", "Untitled")),
                authors=authors or "Unknown",
                source=GUTENBERG,
                page_url=f"https://www.gutenberg.org/ebooks/{item['id']}",
                epub_url=epub,
                language=languages[0] if languages else None,
                downloads=item.get("download_count"),
                subjects=tuple(item.get("subjects") or ()),
                formats=("epub", *labels),
                details_loaded=True,
            )
        )
    return SearchOutcome(books=books, has_next=bool(data.get("next")))
