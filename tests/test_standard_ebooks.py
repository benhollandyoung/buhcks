from buhcks.sources import standard_ebooks as se
from buhcks.sources.base import STANDARD_EBOOKS, Book

from conftest import fixture_text

RIGHT_HO = "/ebooks/p-g-wodehouse/right-ho-jeeves"


def test_search_url_encodes_query_and_page():
    assert se.search_url("p g wodehouse", 2) == (
        "https://standardebooks.org/ebooks?query=p+g+wodehouse&page=2"
    )


def test_epub_url_for_simple_book():
    assert se.epub_url(RIGHT_HO) == (
        "https://standardebooks.org/ebooks/p-g-wodehouse/right-ho-jeeves/downloads/"
        "p-g-wodehouse_right-ho-jeeves.epub"
    )


def test_epub_url_joins_translator_segments_with_underscores():
    url = se.epub_url("/ebooks/anton-chekhov/the-cherry-orchard/constance-garnett")
    assert url == (
        "https://standardebooks.org/ebooks/anton-chekhov/the-cherry-orchard/constance-garnett/"
        "downloads/anton-chekhov_the-cherry-orchard_constance-garnett.epub"
    )


def test_epub_url_advanced_variant():
    assert se.epub_url(RIGHT_HO, advanced=True).endswith("p-g-wodehouse_right-ho-jeeves_advanced.epub")


def test_parse_search_fixture():
    outcome = se.parse_search(fixture_text("standardebooks_search.html"))
    assert len(outcome.books) == 12
    assert outcome.has_next is True
    first = outcome.books[0]
    assert first.title == "The Adventures of Sally"
    assert first.authors == "P. G. Wodehouse"
    assert first.source == STANDARD_EBOOKS
    assert first.page_url == "https://standardebooks.org/ebooks/p-g-wodehouse/the-adventures-of-sally"
    assert first.epub_url.endswith("/downloads/p-g-wodehouse_the-adventures-of-sally.epub")
    assert all(b.epub_url and b.epub_url.endswith(".epub") for b in outcome.books)
    assert len({b.page_url for b in outcome.books}) == 12  # no duplicates


def test_parse_search_empty_page():
    outcome = se.parse_search("<html><body><ol class='ebooks-list grid'></ol></body></html>")
    assert outcome.books == []
    assert outcome.has_next is False


def test_parse_book_fixture_enriches_book():
    book = Book("Right Ho, Jeeves", "P. G. Wodehouse", STANDARD_EBOOKS, "https://standardebooks.org" + RIGHT_HO)
    se.parse_book(fixture_text("standardebooks_book.html"), book)
    assert book.details_loaded
    assert book.language == "en-GB"
    assert book.description.startswith("Right Ho, Jeeves is the second novel")
    assert "Bertie Wooster" in book.description
    assert "\n\n" in book.description  # paragraphs kept apart
    assert "compatible epub" in book.formats
    assert "advanced epub" in book.formats
    assert "azw3" in book.formats
    assert "kepub" in book.formats
    assert "compatible epub" == book.formats[0]


def test_built_epub_url_matches_the_link_on_the_book_page():
    """The URL we build must be the same file the site links to as its compatible epub."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(fixture_text("standardebooks_book.html"), "html.parser")
    link = soup.select_one("a[property='schema:contentUrl'].epub")
    assert link is not None
    assert "https://standardebooks.org" + link["href"] == se.epub_url(RIGHT_HO)


def test_download_redirect_follows_the_interstitial_fixture():
    """Standard Ebooks answers an EPUB request with a 'Download Has Started!' page first."""
    target = se.download_redirect(fixture_text("standardebooks_download_interstitial.html"))
    assert target is not None
    assert target.startswith(
        "https://standardebooks.org/ebooks/p-g-wodehouse/right-ho-jeeves/downloads/"
        "p-g-wodehouse_right-ho-jeeves.epub?download-token="
    )
    assert "honeypot" not in target


def test_download_redirect_refuses_honeypot_foreign_hosts_and_non_epubs():
    assert se.download_redirect('<meta http-equiv="refresh" content="0; url=/honeypot">') is None
    assert se.download_redirect('<meta http-equiv="refresh" content="0; url=https://evil.example/x.epub">') is None
    assert se.download_redirect('<meta http-equiv="refresh" content="0; url=/ebooks/a/b">') is None
    assert se.download_redirect("<html>no refresh here</html>") is None
