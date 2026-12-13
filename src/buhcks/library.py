"""Local library: file naming, saving downloads, listing, and path-input parsing."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

BOOK_EXTENSIONS = {".epub", ".azw3", ".mobi", ".pdf", ".fb2", ".txt", ".cbz"}
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SPACES = re.compile(r"\s+")
MAX_STEM = 180


def safe_filename(stem: str, extension: str = ".epub") -> str:
    cleaned = _SPACES.sub(" ", _UNSAFE.sub("_", stem)).strip(" .")
    return f"{cleaned[:MAX_STEM] or 'book'}{extension}"


def unique_path(directory: Path, filename: str) -> Path:
    """Return directory/filename, adding ' (2)', ' (3)'... rather than overwriting."""
    candidate = directory / filename
    stem, suffix = candidate.stem, candidate.suffix
    n = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def save(data: bytes, directory: Path, stem: str, extension: str = ".epub") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, safe_filename(stem, extension))
    path.write_bytes(data)
    return path


@dataclass(frozen=True)
class LocalBook:
    path: Path
    size: int
    modified: datetime

    @property
    def name(self) -> str:
        return self.path.name


def list_books(directory: Path) -> list[LocalBook]:
    if not directory.is_dir():
        return []
    items = [
        LocalBook(p, st.st_size, datetime.fromtimestamp(st.st_mtime))
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in BOOK_EXTENSIONS
        for st in [p.stat()]
    ]
    return sorted(items, key=lambda b: b.name.lower())


def parse_path_input(text: str) -> list[Path]:
    """Turn typed or drag-and-dropped paths into Paths.

    Terminals insert dragged files as shell-escaped paths (e.g. `/a/My\\ Book.epub`
    or `'/a/My Book.epub'`), so split the way a shell would. Falls back to the
    raw text if it is not valid shell syntax.
    """
    text = text.strip()
    if not text:
        return []
    try:
        parts = shlex.split(text)
    except ValueError:
        parts = [text]
    return [Path(p).expanduser() for p in parts if p]
