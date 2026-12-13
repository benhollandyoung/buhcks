"""Shared book model and source errors."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

STANDARD_EBOOKS = "standard-ebooks"
GUTENBERG = "gutenberg"
SOURCE_LABELS = {STANDARD_EBOOKS: "SE", GUTENBERG: "PG"}


class SourceError(Exception):
    """A source could not be reached or returned something unusable."""


@dataclass
class Book:
    title: str
    authors: str
    source: str
    page_url: str
    epub_url: str | None = None
    language: str | None = None
    downloads: int | None = None
    subjects: tuple[str, ...] = ()
    description: str | None = None
    formats: tuple[str, ...] = ()
    details_loaded: bool = False

    @property
    def key(self) -> str:
        return f"{self.source}:{self.page_url}"

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def filename_stem(self) -> str:
        return f"{self.authors} - {self.title}"


@dataclass
class SearchOutcome:
    books: list[Book] = field(default_factory=list)
    has_next: bool = False
    warning: str | None = None


_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def clean_text(text: str) -> str:
    return _WS.sub(" ", text).strip()


def normalise(text: str) -> str:
    """Lower-case, strip accents and punctuation, collapse spaces.

    Used to decide whether two records describe the same book.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    return _NON_ALNUM.sub(" ", ascii_only).strip()
