"""Book sources and the async search/download orchestration around them."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx

from . import gutenberg, standard_ebooks
from .base import STANDARD_EBOOKS, Book, SearchOutcome, SourceError, normalise

USER_AGENT = "buhcks/0.1 (personal ebook finder; respectful low-rate client)"
SE_TIMEOUT = 15.0
GUTENDEX_TIMEOUT = 20.0
MIN_REQUEST_INTERVAL = 1.0  # seconds between requests to the same source


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


class _Throttle:
    """Keep requests to one host at least MIN_REQUEST_INTERVAL apart."""

    def __init__(self, interval: float = MIN_REQUEST_INTERVAL) -> None:
        self._interval = interval
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            delay = self._last + self._interval - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = loop.time()


_throttles: dict[str, _Throttle] = {}


def _throttle(host: str) -> _Throttle:
    return _throttles.setdefault(host, _Throttle())


SERVER_RETRY_DELAY = 3.0  # seconds to wait before retrying a 5xx once


async def _get(client: httpx.AsyncClient, url: str, *, timeout: float, **kwargs) -> httpx.Response:
    """GET with one retry after a server error (5xx). Errors are worded for the user."""
    for attempt in (1, 2):
        await _throttle(httpx.URL(url).host).wait()
        try:
            response = await client.get(url, timeout=timeout, **kwargs)
        except httpx.TimeoutException as exc:
            raise SourceError(f"timed out after {timeout:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise SourceError("can't be reached right now") from exc
        if response.status_code >= 500:
            if attempt == 1:
                await asyncio.sleep(SERVER_RETRY_DELAY)
                continue
            raise SourceError(f"is temporarily unavailable (HTTP {response.status_code})")
        if response.status_code >= 400:
            raise SourceError(f"returned HTTP {response.status_code}")
        return response
    raise AssertionError("unreachable")


async def search_standard_ebooks(client: httpx.AsyncClient, query: str, page: int = 1) -> SearchOutcome:
    response = await _get(client, standard_ebooks.search_url(query, page), timeout=SE_TIMEOUT)
    return standard_ebooks.parse_search(response.text)


async def search_gutenberg(client: httpx.AsyncClient, query: str, page: int = 1) -> SearchOutcome:
    response = await _get(
        client, gutenberg.API_URL, timeout=GUTENDEX_TIMEOUT, params={"search": query, "page": page}
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise SourceError("returned invalid JSON") from exc
    return gutenberg.parse_search(data)


async def load_details(client: httpx.AsyncClient, book: Book) -> Book:
    """Fill in blurb/language/formats for a Standard Ebooks result (one page fetch)."""
    if book.details_loaded or book.source != STANDARD_EBOOKS:
        return book
    response = await _get(client, book.page_url, timeout=SE_TIMEOUT)
    return standard_ebooks.parse_book(response.text, book)


async def _download_bytes(
    client: httpx.AsyncClient, url: str, on_progress: Callable[[int, int | None], None] | None
) -> bytes:
    await _throttle(httpx.URL(url).host).wait()
    try:
        async with client.stream("GET", url, timeout=60.0) as response:
            if response.status_code >= 400:
                raise SourceError(f"HTTP {response.status_code}")
            total = int(response.headers.get("content-length") or 0) or None
            chunks: list[bytes] = []
            done = 0
            async for chunk in response.aiter_bytes():
                chunks.append(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    except httpx.TimeoutException as exc:
        raise SourceError("download timed out") from exc
    except httpx.HTTPError as exc:
        raise SourceError(f"download failed ({exc.__class__.__name__})") from exc
    return b"".join(chunks)


async def fetch_epub(
    client: httpx.AsyncClient, book: Book, on_progress: Callable[[int, int | None], None] | None = None
) -> bytes:
    """Download an EPUB and verify it really is a zip archive.

    Standard Ebooks answers with a 'download has started' page whose meta refresh points at
    the file, so that one hop is followed. Anything else that isn't a zip is rejected.
    """
    if not book.epub_url:
        raise SourceError("no EPUB available")
    data = await _download_bytes(client, book.epub_url, on_progress)
    if not data.startswith(b"PK") and book.source == STANDARD_EBOOKS:
        target = standard_ebooks.download_redirect(data.decode("utf-8", "replace"))
        if target and target != book.epub_url:
            data = await _download_bytes(client, target, on_progress)
    if not data.startswith(b"PK"):
        raise SourceError("download is not a valid EPUB (not a zip archive)")
    return data


def merge(standard: list[Book], gutenberg_books: list[Book]) -> list[Book]:
    """Standard Ebooks first; hide Gutenberg copies of the same title and author."""
    seen = {(normalise(b.title), normalise(b.authors)) for b in standard}
    extra = [b for b in gutenberg_books if (normalise(b.title), normalise(b.authors)) not in seen]
    return [*standard, *extra]
