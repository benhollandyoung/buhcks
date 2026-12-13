import asyncio
import json

import httpx
import pytest

from buhcks import sources
from buhcks.sources import gutenberg, standard_ebooks
from buhcks.sources.base import GUTENBERG, STANDARD_EBOOKS, Book, SourceError, normalise

from conftest import fixture_text


@pytest.fixture
def gutendex_data() -> dict:
    return json.loads(fixture_text("gutendex_search.json"))


def test_parse_drops_results_without_an_epub(gutendex_data):
    raw = gutendex_data["results"]
    with_epub = [r for r in raw if r["formats"].get("application/epub+zip")]
    outcome = gutenberg.parse_search(gutendex_data)
    assert len(outcome.books) == len(with_epub) == 29
    assert all(b.epub_url for b in outcome.books)
    assert outcome.has_next is True


def test_parse_maps_fields(gutendex_data):
    first = gutenberg.parse_search(gutendex_data).books[0]
    assert first.source == GUTENBERG
    assert first.title == "My man Jeeves"
    assert first.authors == "P. G. Wodehouse"
    assert first.language == "en"
    assert first.downloads == 2631
    assert first.page_url == "https://www.gutenberg.org/ebooks/8164"
    assert first.epub_url == "https://www.gutenberg.org/ebooks/8164.epub3.images"
    assert "epub" in first.formats and "html" in first.formats
    assert first.subjects  # Gutendex supplies subjects


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Wodehouse, P. G. (Pelham Grenville)", "P. G. Wodehouse"),
        ("Carroll, Lewis", "Lewis Carroll"),
        ("Anonymous", "Anonymous"),
    ],
)
def test_author_name_display(raw, expected):
    assert gutenberg._display_name(raw) == expected


def test_normalise_ignores_accents_case_and_punctuation():
    assert normalise("Café, Déjà-Vu!") == normalise("cafe deja vu")


def test_merge_hides_gutenberg_copy_of_a_standard_ebooks_title(gutendex_data):
    se_book = Book("Right Ho, Jeeves", "P. G. Wodehouse", STANDARD_EBOOKS, "https://x/se", "https://x/se.epub")
    pg_books = gutenberg.parse_search(gutendex_data).books
    merged = sources.merge([se_book], pg_books)
    titles = [b.title for b in merged]
    assert merged[0] is se_book  # Standard Ebooks ranked first
    assert titles.count("Right Ho, Jeeves") == 1
    assert len(merged) == 1 + len(pg_books) - 1


def test_merge_keeps_same_title_by_a_different_author():
    se_book = Book("Emma", "Jane Austen", STANDARD_EBOOKS, "https://x/se")
    other = Book("Emma", "Someone Else", GUTENBERG, "https://x/pg", epub_url="https://x/pg.epub")
    assert sources.merge([se_book], [other]) == [se_book, other]


def test_search_se_fixture_through_mock_transport():
    html = fixture_text("standardebooks_search.html")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "standardebooks.org"
        assert "User-Agent" in request.headers
        return httpx.Response(200, text=html)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sources.search_standard_ebooks(client, "wodehouse")

    outcome = asyncio.run(run())
    assert len(outcome.books) == 12


def test_source_failure_is_a_source_error_not_a_crash():
    def handler(request):
        return httpx.Response(503)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.search_gutenberg(client, "x")

    with pytest.raises(SourceError, match="HTTP 503"):
        asyncio.run(run())


def test_timeout_becomes_a_graceful_source_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.search_gutenberg(client, "x")

    with pytest.raises(SourceError, match="timed out after 20s"):
        asyncio.run(run())


def test_invalid_json_is_a_source_error():
    def handler(request):
        return httpx.Response(200, text="<html>not json</html>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.search_gutenberg(client, "x")

    with pytest.raises(SourceError, match="invalid JSON"):
        asyncio.run(run())


@pytest.fixture
def no_throttle(monkeypatch):
    monkeypatch.setattr(sources, "_throttle", lambda host: sources._Throttle(0.0))


def test_fetch_epub_accepts_zip_and_rejects_html(no_throttle):
    book = Book("T", "A", GUTENBERG, "https://www.gutenberg.org/ebooks/1", "https://www.gutenberg.org/ebooks/1.epub")
    good = b"PK\x03\x04" + b"0" * 100
    bodies = {"ok": good, "html": b"<html>Gone</html>"}

    def make(kind):
        def handler(request):
            return httpx.Response(200, content=bodies[kind])
        return handler

    async def run(kind):
        async with httpx.AsyncClient(transport=httpx.MockTransport(make(kind))) as client:
            return await sources.fetch_epub(client, book)

    assert asyncio.run(run("ok")) == good
    with pytest.raises(SourceError, match="not a valid EPUB"):
        asyncio.run(run("html"))


def test_standard_ebooks_detail_fetch_is_skipped_when_loaded():
    book = Book("T", "A", STANDARD_EBOOKS, "https://standardebooks.org/x", details_loaded=True)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: 1 / 0)) as client:
            return await sources.load_details(client, book)

    assert asyncio.run(run()) is book


def test_fetch_epub_follows_standard_ebooks_interstitial_exactly_once(no_throttle):
    book = Book("Right Ho, Jeeves", "P. G. Wodehouse", STANDARD_EBOOKS,
                "https://standardebooks.org/ebooks/p-g-wodehouse/right-ho-jeeves",
                standard_ebooks.epub_url("/ebooks/p-g-wodehouse/right-ho-jeeves"))
    interstitial = fixture_text("standardebooks_download_interstitial.html")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "download-token=" in str(request.url):
            return httpx.Response(200, content=b"PK\x03\x04" + b"book" * 10)
        return httpx.Response(200, text=interstitial, headers={"content-type": "application/xhtml+xml"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sources.fetch_epub(client, book)

    assert asyncio.run(run()).startswith(b"PK")
    assert len(seen) == 2
    assert seen[0] == book.epub_url
    assert "download-token=" in seen[1]
    assert not any("honeypot" in url for url in seen)


def test_fetch_epub_does_not_loop_on_repeated_interstitials(no_throttle):
    book = Book("Right Ho, Jeeves", "P. G. Wodehouse", STANDARD_EBOOKS, "https://standardebooks.org/x",
                standard_ebooks.epub_url("/ebooks/p-g-wodehouse/right-ho-jeeves"))
    interstitial = fixture_text("standardebooks_download_interstitial.html")
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, text=interstitial)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.fetch_epub(client, book)

    with pytest.raises(SourceError, match="not a valid EPUB"):
        asyncio.run(run())
    assert len(calls) == 2


def test_server_error_is_retried_once_then_plainly_reported(monkeypatch):
    monkeypatch.setattr(sources, "SERVER_RETRY_DELAY", 0.0)
    monkeypatch.setattr(sources, "_throttle", lambda host: sources._Throttle(0.0))
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await sources.search_gutenberg(client, "x")

    with pytest.raises(SourceError, match="is temporarily unavailable \\(HTTP 503\\)"):
        asyncio.run(run())
    assert len(calls) == 2


def test_server_error_then_success_recovers(monkeypatch):
    monkeypatch.setattr(sources, "SERVER_RETRY_DELAY", 0.0)
    monkeypatch.setattr(sources, "_throttle", lambda host: sources._Throttle(0.0))
    body = fixture_text("gutendex_search.json")
    responses = iter([httpx.Response(503), httpx.Response(200, text=body)])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: next(responses))) as client:
            return await sources.search_gutenberg(client, "x")

    assert len(asyncio.run(run()).books) == 29
