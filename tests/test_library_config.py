import os

from buhcks import config, library
from buhcks.config import Overrides, Settings


def test_safe_filename_strips_path_characters():
    assert library.safe_filename("Author/Name - Title: A*Book?") == "Author_Name - Title_ A_Book_.epub"


def test_safe_filename_caps_length_and_defaults():
    name = library.safe_filename("x" * 500)
    assert len(name) <= library.MAX_STEM + len(".epub")
    assert library.safe_filename("...") == "book.epub"


def test_save_never_overwrites(tmp_path):
    first = library.save(b"one", tmp_path, "P. G. Wodehouse - Mike")
    second = library.save(b"two", tmp_path, "P. G. Wodehouse - Mike")
    assert first.name == "P. G. Wodehouse - Mike.epub"
    assert second.name == "P. G. Wodehouse - Mike (2).epub"
    assert first.read_bytes() == b"one"


def test_list_books_filters_extensions(tmp_path):
    for name in ["a.epub", "b.PDF", "notes.docx", "c.azw3"]:
        (tmp_path / name).write_bytes(b"x")
    names = [b.name for b in library.list_books(tmp_path)]
    assert names == ["a.epub", "b.PDF", "c.azw3"]


def test_list_books_missing_folder_is_empty(tmp_path):
    assert library.list_books(tmp_path / "nope") == []


def test_parse_path_input_handles_drag_and_drop_escapes():
    assert library.parse_path_input(r"/Users/me/My\ Book.epub") == [library.Path("/Users/me/My Book.epub")]
    assert library.parse_path_input("'/Users/me/My Book.epub'") == [library.Path("/Users/me/My Book.epub")]
    assert library.parse_path_input('"/a/b.epub" "/c/d.pdf"') == [library.Path("/a/b.epub"), library.Path("/c/d.pdf")]
    assert library.parse_path_input("   ") == []


def test_parse_path_input_expands_home():
    (first,) = library.parse_path_input("~/Books/x.epub")
    assert str(first).startswith(os.path.expanduser("~"))


def test_config_defaults_when_file_missing(tmp_path):
    s = config.load(tmp_path / "missing.toml")
    assert (s.host, s.port, s.user, s.kindle_folder) == ("100.65.206.55", 2222, "root", "/mnt/us/books")
    assert s.preferred_format == "compatible epub"


def test_config_round_trip(tmp_path):
    path = tmp_path / "config.toml"
    original = Settings(host="kindle.example", port=2200, kindle_folder='/mnt/us/"books"', library_dir="~/Lib")
    config.save(original, path)
    loaded = config.load(path)
    assert loaded == Settings(host="kindle.example", port=2200, kindle_folder='/mnt/us/"books"', library_dir="~/Lib")


def test_config_ignores_unknown_keys(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('host = "h"\nmystery = 1\n', encoding="utf-8")
    assert config.load(path).host == "h"


def test_overrides_apply_for_one_run_only():
    base = Settings()
    o = Overrides(host="10.0.0.2", port=2300, dest="/mnt/us/other")
    applied = o.apply(base)
    assert (applied.host, applied.port, applied.kindle_folder) == ("10.0.0.2", 2300, "/mnt/us/other")
    assert base.host == "100.65.206.55"  # the base settings are untouched
    assert o.overridden_keys == {"host", "port", "kindle_folder"}
