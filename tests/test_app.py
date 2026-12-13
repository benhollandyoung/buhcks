"""Smoke tests for the Textual UI: it starts at 80x24, shortcut letters type into the
search box, and the sub-screens open and close."""

import asyncio

from textual.widgets import Input

from buhcks.app import BuhcksApp, LibraryScreen, KindleScreen, SettingsScreen
from buhcks.config import Settings


def make_app(tmp_path) -> BuhcksApp:
    cfg = Settings(library_dir=str(tmp_path / "library"))
    return BuhcksApp(cfg, config_path=tmp_path / "config.toml")


def test_starts_at_80_columns_with_footer_keys(tmp_path):
    async def run():
        app = make_app(tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            footer = app.screen.query("Footer")
            assert footer, "footer should list the keys"
            assert app.screen.query_one("#results")

    asyncio.run(run())


def test_shortcut_letters_type_into_search_box(tmp_path):
    async def run():
        app = make_app(tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.press("slash")
            await pilot.press(*"wodehouse")  # includes d, s, l, k, c which are shortcuts
            await pilot.pause()
            assert app.screen.query_one("#query").value == "wodehouse"

    asyncio.run(run())


def test_sub_screens_open_and_escape_returns(tmp_path):
    async def run():
        app = make_app(tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.press("escape")  # leave the search box so letters are shortcuts
            await pilot.press("l")
            await pilot.pause()
            assert isinstance(app.screen, LibraryScreen)
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("k")
            await pilot.pause()
            assert isinstance(app.screen, KindleScreen)
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("c")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, SettingsScreen)

    asyncio.run(run())


def test_send_through_the_app_with_replace_prompt(make_server, tmp_path):
    """End to end: the app's send worker uploads to the SSH server, and asks before replacing."""
    from buhcks.app import ConfirmScreen

    srv = make_server("")
    known = tmp_path / "known_hosts"
    known.write_text("")
    folder = tmp_path / "mnt" / "us" / "books"
    cfg = Settings(
        host="127.0.0.1", port=srv.port, kindle_folder=str(folder),
        library_dir=str(tmp_path / "library"), known_hosts=str(known),
    )
    app = BuhcksApp(cfg, config_path=tmp_path / "config.toml")
    first = tmp_path / "Book.epub"
    first.write_bytes(b"PK" + b"a" * 5000)
    second = tmp_path / "second" / "Book.epub"
    second.parent.mkdir()
    second.write_bytes(b"PK" + b"b" * 6000)

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.send_paths([first])
            await app.workers.wait_for_complete()
            assert (folder / "Book.epub").read_bytes() == first.read_bytes()

            app.send_paths([second])  # same name: should ask first
            for _ in range(100):
                await pilot.pause(0.02)
                if isinstance(app.screen, ConfirmScreen):
                    break
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.press("n")  # decline: the Kindle copy must be untouched
            await app.workers.wait_for_complete()
            assert (folder / "Book.epub").read_bytes() == first.read_bytes()

            app.send_paths([second])
            for _ in range(100):
                await pilot.pause(0.02)
                if isinstance(app.screen, ConfirmScreen):
                    break
            await pilot.press("y")  # accept: replaced
            await app.workers.wait_for_complete()
            assert (folder / "Book.epub").read_bytes() == second.read_bytes()

    asyncio.run(run())


def test_password_prompt_is_used_for_the_session_only(make_server, tmp_path):
    """A Kindle that needs a password: the app asks, uses the answer, and saves nothing."""
    from buhcks.app import PasswordScreen

    srv = make_server("secret")
    known = tmp_path / "known_hosts"
    known.write_text("")
    folder = tmp_path / "books"
    cfg = Settings(
        host="127.0.0.1", port=srv.port, kindle_folder=str(folder),
        library_dir=str(tmp_path / "library"), known_hosts=str(known),
    )
    app = BuhcksApp(cfg, config_path=tmp_path / "config.toml")
    book = tmp_path / "Pw.epub"
    book.write_bytes(b"PK" + b"p" * 100)

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.send_paths([book])
            for _ in range(100):
                await pilot.pause(0.02)
                if isinstance(app.screen, PasswordScreen):
                    break
            assert isinstance(app.screen, PasswordScreen)
            await pilot.press(*"secret")
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            assert (folder / "Pw.epub").read_bytes() == book.read_bytes()

    asyncio.run(run())
    assert not (tmp_path / "config.toml").exists()  # nothing written to config
    assert "secret" not in known.read_text()  # nor the password into known_hosts


def test_kindle_screen_lists_files_from_the_device(make_server, tmp_path):
    from textual.widgets import DataTable
    from buhcks.app import KindleScreen

    srv = make_server("")
    known = tmp_path / "known_hosts"
    known.write_text("")
    folder = tmp_path / "books"
    folder.mkdir()
    (folder / "one.epub").write_bytes(b"x" * 10)
    (folder / "two.azw3").write_bytes(b"y" * 20)
    cfg = Settings(host="127.0.0.1", port=srv.port, kindle_folder=str(folder),
                   library_dir=str(tmp_path / "library"), known_hosts=str(known))
    app = BuhcksApp(cfg, config_path=tmp_path / "config.toml")

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.press("escape")
            await pilot.press("k")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, KindleScreen)
            table = app.screen.query_one("#files", DataTable)
            assert table.row_count == 2
            assert "2 file(s)" in str(app.screen.query_one("#status").render())

    asyncio.run(run())


def test_files_given_at_launch_open_in_the_library_ready_to_send(make_server, tmp_path):
    srv = make_server("")
    known = tmp_path / "known_hosts"
    known.write_text("")
    folder = tmp_path / "books"
    cfg = Settings(host="127.0.0.1", port=srv.port, kindle_folder=str(folder),
                   library_dir=str(tmp_path / "library"), known_hosts=str(known))
    book = tmp_path / "Report.pdf"
    book.write_bytes(b"%PDF-1.4" + b"z" * 2000)
    app = BuhcksApp(cfg, config_path=tmp_path / "config.toml", open_files=[book])

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, LibraryScreen)
            assert app.screen.query_one("#path", Input).value == str(book)
            assert not (folder / "Report.pdf").exists()  # nothing sent until you press Enter
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            await pilot.pause()

    asyncio.run(run())
    assert (folder / "Report.pdf").read_bytes() == book.read_bytes()


def test_library_delete_asks_first_then_removes_the_file(tmp_path):
    from buhcks.app import ConfirmScreen

    lib = tmp_path / "library"
    lib.mkdir()
    dupe = lib / "Author - Title (2).epub"
    keep = lib / "Author - Title.epub"
    dupe.write_bytes(b"PK" + b"d" * 50)
    keep.write_bytes(b"PK" + b"k" * 50)
    app = make_app(tmp_path)
    app.cfg = Settings(library_dir=str(lib))

    async def run():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.press("escape")
            await pilot.press("l")
            await pilot.pause()
            table = app.screen.query_one("#books")
            table.move_cursor(row=[r.key.value for r in table.ordered_rows].index(str(dupe)))
            await pilot.press("x")
            for _ in range(100):
                await pilot.pause(0.02)
                if isinstance(app.screen, ConfirmScreen):
                    break
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.press("n")  # declining keeps the file
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert dupe.exists()
            await pilot.press("x")
            for _ in range(100):
                await pilot.pause(0.02)
                if isinstance(app.screen, ConfirmScreen):
                    break
            await pilot.press("y")
            await app.workers.wait_for_complete()
            await pilot.pause()

    asyncio.run(run())
    assert not dupe.exists()
    assert keep.exists()
