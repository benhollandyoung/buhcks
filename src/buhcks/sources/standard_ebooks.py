"""Standard Ebooks: HTML scraping of search results and book pages."""

from __future__ import annotations

import re
from urllib.parse import quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

from .base import STANDARD_EBOOKS, Book, SearchOutcome, clean_text

BASE_URL = "https://standardebooks.org"


def search_url(query: str, page: int = 1) -> str:
    return f"{BASE_URL}/ebooks?query={quote_plus(query)}&page={page}"


def page_url(book_path: str) -> str:
    """Absolute book page URL for an '/ebooks/<author>/<title>[/...]' path."""
    return BASE_URL + book_path if book_path.startswith("/") else book_path


def epub_url(book_path: str, *, advanced: bool = False) -> str:
    """Compatible EPUB URL for a book page.

    Path segments after /ebooks/ are joined with '_' to form the file stem, e.g.
    /ebooks/p-g-wodehouse/right-ho-jeeves ->
    /ebooks/p-g-wodehouse/right-ho-jeeves/downloads/p-g-wodehouse_right-ho-jeeves.epub
    """
    path = urlparse(book_path).path.rstrip("/")
    segments = [s for s in path.split("/") if s][1:]  # drop leading 'ebooks'
    stem = "_".join(segments)
    suffix = "_advanced.epub" if advanced else ".epub"
    return f"{BASE_URL}/ebooks/{'/'.join(segments)}/downloads/{stem}{suffix}"


def download_redirect(html: str) -> str | None:
    """The EPUB URL the site's 'Your Download Has Started!' page sends the browser on to.

    A request for an EPUB gets that page first. Its <meta http-equiv="refresh"> points at
    the real file with a one-time download-token. Only that target is returned, and only if
    it is an EPUB on standardebooks.org. Other links on the page (including the hidden
    /honeypot link, which robots.txt disallows) are never followed.
    """
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"http-equiv": re.compile(r"^refresh$", re.I)})
    if meta is None:
        return None
    match = re.search(r"url\s*=\s*(.+)$", meta.get("content", ""), re.I)
    if match is None:
        return None
    target = urljoin(BASE_URL, match.group(1).strip().strip("'\""))
    parsed = urlparse(target)
    if parsed.scheme != "https" or parsed.netloc != "standardebooks.org":
        return None
    if not (parsed.path.startswith("/ebooks/") and parsed.path.endswith(".epub")):
        return None
    return target


def parse_search(html: str) -> SearchOutcome:
    soup = BeautifulSoup(html, "html.parser")
    books: list[Book] = []
    for item in soup.select('li[typeof="schema:Book"]'):
        path = item.get("about", "")
        title_el = item.select_one("p:not(.author) span[property='schema:name']")
        author_el = item.select_one("p.author span[property='schema:name']")
        if not path or title_el is None:
            continue
        books.append(
            Book(
                title=clean_text(title_el.get_text()),
                authors=clean_text(author_el.get_text()) if author_el else "Unknown",
                source=STANDARD_EBOOKS,
                page_url=page_url(path),
                epub_url=epub_url(path),
            )
        )
    has_next = soup.select_one('nav.pagination a[rel="next"]') is not None
    return SearchOutcome(books=books, has_next=has_next)


def parse_book(html: str, book: Book) -> Book:
    """Enrich a search-result Book from its book page (blurb, language, formats)."""
    soup = BeautifulSoup(html, "html.parser")
    desc_el = soup.select_one("[property='schema:description']")
    if desc_el is not None:
        paragraphs = [clean_text(p.get_text(" ")) for p in desc_el.find_all("p")]
        paragraphs = [p for p in paragraphs if p]
        book.description = "\n\n".join(paragraphs) or clean_text(desc_el.get_text(" ")) or None

    lang = soup.select_one("meta[property='schema:inLanguage']")
    if lang is not None and lang.get("content"):
        book.language = lang["content"]

    formats: list[str] = []
    for link in soup.select("a[property='schema:contentUrl']"):
        href = link.get("href", "")
        if href.endswith("_advanced.epub"):
            label = "advanced epub"
        elif href.endswith(".kepub.epub"):  # check before the generic .epub rule
            label = "kepub"
        elif href.endswith(".epub"):
            label = "compatible epub"
        elif href.endswith(".azw3"):
            label = "azw3"
        else:
            continue
        if label not in formats:
            formats.append(label)
    book.formats = tuple(formats)
    book.details_loaded = True
    return book
