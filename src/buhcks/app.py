"""The full-screen Textual interface."""

from __future__ import annotations

import asyncio
import posixpath
from dataclasses import replace
from pathlib import Path

import httpx
import paramiko
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.theme import Theme
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    Label,
    ProgressBar,
    Select,
    Static,
)

from . import config, kindle, library
from .config import DEFAULT_CONFIG_PATH, Overrides, Settings
from .sources import (
    fetch_epub,
    make_client,
    merge,
    search_gutenberg,
    search_standard_ebooks,
)
from .sources import load_details as fetch_details
from .sources.base import STANDARD_EBOOKS, Book, SearchOutcome, SourceError

AMBER = "#f2a33a"
THEME = Theme(
    name="buhcks",
    primary=AMBER,
    secondary="#c98a2e",
    accent="#ffb84d",
    warning="#f2a33a",
    error="#e5604f",
    success="#9cc77a",
    foreground="#eadfc8",
    background="#15120e",
    surface="#1d1914",
    panel="#261f18",
    dark=True,
)

CSS = """
Screen { background: $background; }

#brand {
    height: 1;
    padding: 0 1;
    background: $panel;
    color: $primary;
    text-style: bold;
}
#query { margin: 0 1; border: round $primary-darken-2; }
#query:focus { border: round $primary; }

DataTable {
    height: 1fr;
    margin: 0 1;
    background: $background;
}
DataTable > .datatable--header { background: $panel; color: $primary; text-style: bold; }
DataTable > .datatable--cursor { background: $primary 30%; color: $foreground; }

#detail {
    height: 10;
    margin: 0 1;
    padding: 0 1;
    border-top: solid $primary-darken-2;
}
#detail-title { color: $primary; text-style: bold; height: 1; }
#detail-meta { color: $text-muted; height: 1; }
#detail-scroll { height: 1fr; }
#detail-body { height: auto; }

#status { height: 1; padding: 0 1; color: $text-muted; }

TransferBar { height: 1; display: none; padding: 0 1; }
TransferBar.visible { display: block; }
TransferBar Horizontal { height: 1; }
TransferBar #bar-label { width: 1fr; height: 1; color: $accent; }
TransferBar ProgressBar { width: 34; }

.heading { color: $primary; text-style: bold; margin: 0 0 1 0; }
.muted { color: $text-muted; }

ModalScreen { align: center middle; background: $background 60%; }
#dialog {
    width: 64;
    height: auto;
    padding: 1 2;
    border: round $primary;
    background: $panel;
}
#dialog Button { margin: 1 1 0 0; }
#dialog-buttons { height: auto; margin-top: 1; }

#settings-form { padding: 0 1; height: 1fr; }
#settings-form Label { color: $text-muted; margin-top: 1; }
#settings-actions { height: auto; margin: 1 1 0 1; }
#settings-status { margin: 0 1; height: auto; min-height: 1; }
"""


# --------------------------------------------------------------------------- formatting

def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    size = n / 1024
    for unit in ("KB", "MB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_count(n: int | None) -> str:
    if n is None:
        return ""
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


# --------------------------------------------------------------------------- widgets

class TransferBar(Vertical):
    """A one-line progress strip; hidden until a download or upload starts."""

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Static("", id="bar-label")
            yield ProgressBar(total=None, show_eta=False, show_percentage=False, id="bar")

    def show(self, label: str, total: int | None) -> None:
        self.add_class("visible")
        self.query_one("#bar-label", Static).update(label)
        self.query_one("#bar", ProgressBar).update(total=total, progress=0)

    def set(self, label: str | None = None, done: int | None = None, total: int | None = None) -> None:
        if label is not None:
            self.query_one("#bar-label", Static).update(label)
        if done is not None or total is not None:
            self.query_one("#bar", ProgressBar).update(total=total, progress=done or 0)

    def hide(self) -> None:
        self.remove_class("visible")


class PasswordScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, target: str) -> None:
        super().__init__()
        self.target = target

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(f"The Kindle at {self.target} wants a password.", classes="heading")
            yield Label("Used for this session only and never saved.", classes="muted")
            yield Input(password=True, placeholder="password", id="pw")
            with Horizontal(id="dialog-buttons"):
                yield Button("Connect", variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#pw", Input).focus()

    @on(Input.Submitted, "#pw")
    @on(Button.Pressed, "#ok")
    def _submit(self) -> None:
        self.dismiss(self.query_one("#pw", Input).value)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "yes", "Yes"),
        Binding("n", "no", "No"),
        Binding("escape", "no", "No"),
    ]

    def __init__(self, question: str, yes_label: str = "Yes") -> None:
        super().__init__()
        self.question = question
        self.yes_label = yes_label

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.question, classes="heading")
            with Horizontal(id="dialog-buttons"):
                yield Button(self.yes_label, variant="warning", id="yes")
                yield Button("No", variant="primary", id="no")

    @on(Button.Pressed, "#yes")
    def action_yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def action_no(self) -> None:
        self.dismiss(False)


class PromptScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, value: str) -> None:
        super().__init__()
        self.title_text = title
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.title_text, classes="heading")
            yield Input(value=self.value, id="value")
            with Horizontal(id="dialog-buttons"):
                yield Button("OK", variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#value", Input).focus()

    @on(Input.Submitted, "#value")
    @on(Button.Pressed, "#ok")
    def _submit(self) -> None:
        self.dismiss(self.query_one("#value", Input).value.strip())

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


# --------------------------------------------------------------------------- main screen

class MainScreen(Screen):
    BINDINGS = [
        Binding("/", "focus_search", "Find"),
        Binding("enter", "open_details", "Details", show=False),
        Binding("space", "toggle_mark", "Mark"),
        Binding("d", "download", "Save"),
        Binding("s", "send", "Send"),
        Binding("n", "next_page", "More", show=False),
        Binding("l", "open_library", "Library"),
        Binding("k", "open_kindle", "Kindle"),
        Binding("c", "open_settings", "Settings"),
        Binding("escape", "escape", "Cancel search", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.se_books: list[Book] = []
        self.pg_books: list[Book] = []
        self.by_key: dict[str, Book] = {}
        self.marked: set[str] = set()
        self.query_text = ""
        self.se_page = 0
        self.pg_page = 0
        self.se_more = False
        self.pg_more = False
        self.searching = False
        self.source_notes: dict[str, str] = {}
        self.pending: set[str] = set()  # sources we are still waiting on

    # layout ---------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Static("buhcks  ·  free ebooks for your Kindle", id="brand")
        yield Input(placeholder="Search Standard Ebooks and Project Gutenberg  (press /)", id="query")
        yield DataTable(id="results", cursor_type="row", zebra_stripes=True)
        with Vertical(id="detail"):
            yield Static("", id="detail-title")
            yield Static("", id="detail-meta")
            with VerticalScroll(id="detail-scroll"):
                yield Static("Search for a book, then press Enter on a result for details.", id="detail-body")
        yield TransferBar(id="transfer")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column(" ", width=1, key="mark")
        table.add_column("Title", width=27, key="title")
        table.add_column("Author", width=18, key="author")
        table.add_column("Src", width=3, key="src")
        table.add_column("Lang", width=5, key="lang")
        table.add_column("Downloads", width=9, key="downloads")
        table.focus()
        self._set_status("Type / to search. Standard Ebooks is ranked first.")

    # search ---------------------------------------------------------------
    def action_focus_search(self) -> None:
        self.query_one("#query", Input).focus()

    @on(Input.Submitted, "#query")
    def _on_query(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        self.query_text = text
        self.se_books, self.pg_books, self.by_key, self.marked = [], [], {}, set()
        self.se_page = self.pg_page = 1
        self.run_search(text, first=True)
        self.query_one(DataTable).focus()

    def action_next_page(self) -> None:
        if self.searching or not self.query_text:
            return
        if not (self.se_more or self.pg_more):
            self._set_status("No more results.")
            return
        self.run_search(self.query_text, first=False)

    def action_escape(self) -> None:
        if self.searching:
            self.workers.cancel_group(self, "search")
            self.searching = False
            self._set_status("Search cancelled.")
            self.app.notify("Search cancelled.")
        elif isinstance(self.focused, Input):
            self.query_one(DataTable).focus()

    @work(exclusive=True, group="search")
    async def run_search(self, query: str, first: bool) -> None:
        self.searching = True
        self.source_notes = {}
        self.pending = {"Standard Ebooks", "Project Gutenberg"}
        self._render_results()
        http = self.app.http
        assert http is not None
        se_page = 1 if first else self.se_page + 1
        pg_page = 1 if first else self.pg_page + 1

        async def one(name: str, fn, page: int) -> None:
            try:
                outcome: SearchOutcome = await fn(http, query, page)
            except SourceError as exc:
                self.source_notes[name] = f"{name} {exc}"
                self.app.notify(f"{name} {exc}. Showing the other source.", title="Search warning", severity="warning", timeout=8)
                self._set_source_result(name, None, page)
                return
            except Exception as exc:  # unexpected page layout etc.; keep the UI alive
                self.app.notify(f"{name}: unexpected error ({exc.__class__.__name__})", severity="error")
                self._set_source_result(name, None, page)
                return
            self._set_source_result(name, outcome, page)

        try:
            await asyncio.gather(
                one("Standard Ebooks", search_standard_ebooks, se_page),
                one("Project Gutenberg", search_gutenberg, pg_page),
            )
        finally:
            self.searching = False
            self.pending = set()
            self._render_results()

    def _set_source_result(self, name: str, outcome: SearchOutcome | None, page: int) -> None:
        self.pending.discard(name)
        if name == "Standard Ebooks":
            self.se_page = page
            if outcome is not None:
                self.se_books.extend(b for b in outcome.books if b.key not in self.by_key)
                self.se_more = outcome.has_next
        else:
            self.pg_page = page
            if outcome is not None:
                self.pg_books.extend(b for b in outcome.books if b.key not in self.by_key)
                self.pg_more = outcome.has_next
        for b in (*self.se_books, *self.pg_books):
            self.by_key[b.key] = b
        self._render_results()

    def _render_results(self) -> None:
        table = self.query_one(DataTable)
        current = self._cursor_key()
        table.clear()
        merged = merge(self.se_books, self.pg_books)
        for book in merged:
            mark = Text("●", style=f"bold {AMBER}") if book.key in self.marked else Text(" ")
            src = Text(f" {book.source_label} ", style="bold black on #f2a33a") if book.source == STANDARD_EBOOKS \
                else Text(f" {book.source_label} ", style="bold black on #7fb3a8")
            table.add_row(
                mark,
                fit(book.title, 27),
                fit(book.authors, 18),
                src,
                book.language or "",
                human_count(book.downloads),
                key=book.key,
            )
        if current is not None and table.row_count:
            for index, row in enumerate(table.ordered_rows):
                if row.key.value == current:
                    table.move_cursor(row=index)
                    break
        self._set_status(self._status_text(bool(merged)))
        self._show_detail(self._cursor_book())

    def _status_text(self, has_results: bool) -> str:
        """One line: what is still loading, what was found, and any source problems."""
        parts: list[str] = []
        if self.pending:
            parts.append("Searching " + " and ".join(sorted(self.pending)) + "…")
        if has_results:
            parts.append(f"{len(self.se_books)} Standard Ebooks")
            parts.append(f"{len(self.pg_books)} Gutenberg")
            if self.se_more or self.pg_more:
                parts.append("n for more")
            if self.marked:
                parts.append(f"{len(self.marked)} marked")
        elif not self.pending:
            parts.append(f"No results for “{self.query_text}”.")
        parts.extend(self.source_notes.values())
        return " · ".join(parts)

    def _cursor_key(self) -> str | None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        try:
            return table.ordered_rows[table.cursor_row].key.value
        except IndexError:
            return None

    def _cursor_book(self) -> Book | None:
        key = self._cursor_key()
        return self.by_key.get(key) if key else None

    # selection & details -----------------------------------------------------
    @on(DataTable.RowHighlighted, "#results")
    def _on_highlight(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key and event.row_key.value:
            self._show_detail(self.by_key.get(event.row_key.value))

    def action_toggle_mark(self) -> None:
        book = self._cursor_book()
        if book is None:
            return
        if book.key in self.marked:
            self.marked.discard(book.key)
        else:
            self.marked.add(book.key)
        self._render_results()
        self.query_one(DataTable).action_cursor_down()

    @on(DataTable.RowSelected, "#results")
    def _on_row_selected(self) -> None:
        self.action_open_details()

    def action_open_details(self) -> None:
        book = self._cursor_book()
        if book is not None:
            self.load_details(book)

    @work(exclusive=True, group="details")
    async def load_details(self, book: Book) -> None:
        self._show_detail(book, loading=True)
        try:
            await fetch_details(self.app.http, book)  # type: ignore[arg-type]
        except SourceError as exc:
            self.app.notify(f"Couldn't load details: {exc}", severity="warning")
        self._show_detail(book)

    def _show_detail(self, book: Book | None, loading: bool = False) -> None:
        title = self.query_one("#detail-title", Static)
        meta = self.query_one("#detail-meta", Static)
        body = self.query_one("#detail-body", Static)
        if book is None:
            title.update("")
            meta.update("")
            body.update("No book selected.")
            return
        title.update(Text(book.title, style=f"bold {AMBER}"))
        bits = [f"by {book.authors}", book.source_label]
        if book.language:
            bits.append(book.language)
        if book.downloads is not None:
            bits.append(f"{book.downloads:,} downloads")
        if book.formats:
            short = {"compatible epub": "epub", "advanced epub": "epub (adv)"}
            bits.append("formats: " + ", ".join(short.get(f, f) for f in book.formats))
        meta.update(Text(" · ".join(bits), style="#b7a993"))
        if loading:
            text = "Loading details…"
        elif book.description:
            text = book.description
        elif book.subjects:
            text = "Subjects: " + "; ".join(book.subjects)
        elif book.source == STANDARD_EBOOKS and not book.details_loaded:
            text = "Press Enter to load the description."
        else:
            text = "No description available."
        body.update(Text(text))

    # transfers --------------------------------------------------------------
    def _targets(self) -> list[Book]:
        if self.marked:
            return [b for b in merge(self.se_books, self.pg_books) if b.key in self.marked]
        book = self._cursor_book()
        return [book] if book else []

    def action_download(self) -> None:
        self._start_transfer(send=False)

    def action_send(self) -> None:
        self._start_transfer(send=True)

    def _start_transfer(self, send: bool) -> None:
        targets = self._targets()
        if not targets:
            self.app.notify("Nothing selected.", severity="warning")
            return
        self.app.transfer_books(targets, send)
        self.marked.clear()
        self._render_results()

    def _set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    # navigation ---------------------------------------------------------------
    def action_open_library(self) -> None:
        self.app.push_screen("library")

    def action_open_kindle(self) -> None:
        self.app.push_screen("kindle")

    def action_open_settings(self) -> None:
        self.app.push_screen("settings")

    _TYPING_ACTIONS = frozenset({
        "toggle_mark", "download", "send", "next_page", "open_library",
        "open_kindle", "open_settings", "open_details",
    })

    def check_action(self, action: str, parameters) -> bool | None:
        # While the search box has focus, letter keys belong to the text, not to shortcuts.
        if action in self._TYPING_ACTIONS and isinstance(self.focused, Input):
            return False
        return True


# --------------------------------------------------------------------------- library screen

class LibraryScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("s", "send_selected", "Send"),
        Binding("x", "delete_selected", "Delete"),
        Binding("f", "refresh", "Refresh"),
    ]

    def compose(self) -> ComposeResult:
        yield Static("Local library", id="brand")
        yield Input(
            placeholder="Type a path, or drag a file in here, then Enter to send it",
            id="path",
        )
        yield DataTable(id="books", cursor_type="row", zebra_stripes=True)
        yield TransferBar(id="transfer")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column("File", width=44, key="name")
        table.add_column("Size", width=10, key="size")
        table.add_column("Modified", width=18, key="modified")

    def on_screen_resume(self) -> None:
        if self.app.open_files:  # opened with `buhcks file.pdf`: prefill, don't send
            import shlex
            names = [p.name for p in self.app.open_files]
            self.query_one("#path", Input).value = " ".join(
                shlex.quote(str(p)) for p in self.app.open_files)
            self.app.open_files = []
            self.action_refresh()
            self.query_one("#path", Input).focus()  # Enter sends the file
            self.query_one("#status", Static).update(
                f"Ready to send {', '.join(names)}. Press Enter to send to the Kindle, Esc to go back.")
            return
        self.action_refresh()
        self.query_one("#books", DataTable).focus()  # so s / x / f act on the list

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_refresh(self) -> None:
        cfg = self.app.cfg
        books = library.list_books(cfg.library_path)
        table = self.query_one(DataTable)
        table.clear()
        for b in books:
            table.add_row(
                fit(b.name, 44),
                human_size(b.size),
                b.modified.strftime("%Y-%m-%d %H:%M"),
                key=str(b.path),
            )
        self.query_one("#status", Static).update(
            f"{len(books)} book(s) in {cfg.library_path}"
            if books else f"Nothing in {cfg.library_path} yet. Download books from the main screen."
        )

    def action_send_selected(self) -> None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return
        key = table.ordered_rows[table.cursor_row].key.value
        self.app.send_paths([Path(key)])

    @on(DataTable.RowSelected, "#books")
    def _row_selected(self) -> None:
        self.action_send_selected()

    def action_delete_selected(self) -> None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return
        path = Path(table.ordered_rows[table.cursor_row].key.value)
        self.confirm_delete(path)

    @work(group="library-delete")
    async def confirm_delete(self, path: Path) -> None:
        ok = await self.app.push_screen(
            ConfirmScreen(f"Delete {path.name} from your local library? This can't be undone.",
                          yes_label="Delete"),
            wait_for_dismiss=True,
        )
        if not ok:
            return
        try:
            path.unlink()
        except OSError as exc:
            self.app.notify(f"Couldn't delete {path.name}: {exc}", severity="error")
            return
        self.app.notify(f"Deleted {path.name}.")
        self.action_refresh()

    @on(Input.Submitted, "#path")
    def _path_submitted(self, event: Input.Submitted) -> None:
        paths = library.parse_path_input(event.value)
        event.input.value = ""
        if not paths:
            return
        missing = [p for p in paths if not p.is_file()]
        if missing:
            self.app.notify(f"Not a file: {missing[0]}", severity="error")
            return
        self.app.send_paths(paths)

    def transfer_bar(self) -> TransferBar:
        return self.query_one(TransferBar)


# --------------------------------------------------------------------------- kindle screen

class KindleScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("x", "delete", "Delete"),
        Binding("r", "rename", "Rename"),
        Binding("f", "refresh", "Refresh"),
    ]

    def compose(self) -> ComposeResult:
        yield Static("Kindle", id="brand")
        yield Static("", id="kindle-where", classes="muted")
        yield DataTable(id="files", cursor_type="row", zebra_stripes=True)
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column("File", width=44, key="name")
        table.add_column("Size", width=10, key="size")

    def on_screen_resume(self) -> None:
        self.action_refresh()

    def _selected(self) -> str | None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        return table.ordered_rows[table.cursor_row].key.value

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_refresh(self) -> None:
        self.query_one("#kindle-where", Static).update(
            f"{self.app.cfg.user}@{self.app.cfg.host}:{self.app.cfg.port}  →  {self.app.cfg.kindle_folder}"
        )
        self.app.kindle_list(self)

    def populate(self, files: list[kindle.RemoteFile] | None, note: str) -> None:
        table = self.query_one(DataTable)
        table.clear()
        for f in files or []:
            table.add_row(fit(f.name, 44), human_size(f.size), key=f.name)
        self.query_one("#status", Static).update(note)

    def action_delete(self) -> None:
        name = self._selected()
        if name:
            self.app.kindle_delete(self, name)

    def action_rename(self) -> None:
        name = self._selected()
        if name:
            self.app.kindle_rename(self, name)


# --------------------------------------------------------------------------- settings screen

class SettingsScreen(Screen):
    BINDINGS = [Binding("escape", "back", "Back")]

    def compose(self) -> ComposeResult:
        yield Static("Settings", id="brand")
        with VerticalScroll(id="settings-form"):
            yield Label("Kindle host (Tailscale address)")
            yield Input(id="host")
            yield Label("SSH port (KOReader's Dropbear server)")
            yield Input(id="port")
            yield Label("SSH user")
            yield Input(id="user")
            yield Label("Kindle folder for books")
            yield Input(id="folder")
            yield Label("Local library folder")
            yield Input(id="library")
            yield Label("Preferred Standard Ebooks format")
            yield Select(
                [("Compatible epub (all devices and apps except Kindles and Kobos)", "compatible epub"),
                 ("Advanced epub", "advanced epub")],
                value="compatible epub",
                allow_blank=False,
                id="format",
            )
        with Horizontal(id="settings-actions"):
            yield Button("Save", variant="primary", id="save")
            yield Button("Test connection", id="test")
            yield Button("Cancel", id="cancel")
        yield Static("", id="settings-status")
        yield Footer()

    def on_mount(self) -> None:
        cfg = self.app.cfg
        self.query_one("#host", Input).value = cfg.host
        self.query_one("#port", Input).value = str(cfg.port)
        self.query_one("#user", Input).value = cfg.user
        self.query_one("#folder", Input).value = cfg.kindle_folder
        self.query_one("#library", Input).value = cfg.library_dir
        self.query_one("#format", Select).value = cfg.preferred_format
        self.query_one("#settings-status", Static).update(
            "CLI overrides (--host/--port/--dest) are active for this run and are not saved."
            if self.app.overrides.overridden_keys else ""
        )

    def action_back(self) -> None:
        self.app.pop_screen()

    def _candidate(self) -> Settings | None:
        try:
            port = int(self.query_one("#port", Input).value)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self._status("Port must be a number between 1 and 65535.", error=True)
            return None
        host = self.query_one("#host", Input).value.strip()
        folder = self.query_one("#folder", Input).value.strip()
        if not host or not folder.startswith("/"):
            self._status("Host is required, and the Kindle folder must be an absolute path.", error=True)
            return None
        base = self.app.cfg_file
        return Settings(
            host=host,
            port=port,
            user=self.query_one("#user", Input).value.strip() or "root",
            kindle_folder=folder,
            library_dir=self.query_one("#library", Input).value.strip() or base.library_dir,
            preferred_format=str(self.query_one("#format", Select).value),
            known_hosts=base.known_hosts,
        )

    def _status(self, text: str, error: bool = False) -> None:
        self.query_one("#settings-status", Static).update(
            Text(text, style="#e5604f" if error else "#9cc77a")
        )

    @on(Button.Pressed, "#save")
    def _save(self) -> None:
        candidate = self._candidate()
        if candidate is None:
            return
        # Overridden CLI values are not persisted: keep the file's own values for them.
        base = self.app.cfg_file
        overridden = self.app.overrides.overridden_keys
        to_save = replace(candidate, **{k: getattr(base, k) for k in overridden})
        try:
            config.save(to_save, self.app.config_path)
        except OSError as exc:
            self._status(f"Couldn't save settings: {exc}", error=True)
            return
        self.app.cfg_file = to_save
        self.app.cfg = self.app.overrides.apply(to_save)
        self.app.notify(f"Saved to {self.app.config_path}")
        self.app.pop_screen()

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.app.pop_screen()

    @on(Button.Pressed, "#test")
    def _test(self) -> None:
        candidate = self._candidate()
        if candidate is None:
            return
        self._run_test(candidate)

    @work(exclusive=True, group="test")
    async def _run_test(self, candidate: Settings) -> None:
        self._status("Testing connection…")
        client = await self.app.connect_kindle(candidate)
        if client is None:
            self._status("Couldn't connect. See the notification for details.", error=True)
            return
        try:
            answer = await asyncio.to_thread(kindle.ping, client)
            folder_ok = await asyncio.to_thread(kindle.exists, client, candidate.kindle_folder)
        except kindle.KindleError as exc:
            self._status(str(exc), error=True)
            return
        finally:
            client.close()
        folder_note = "folder exists" if folder_ok else "folder will be created on first send"
        self._status(f"Connected ({answer}). {folder_note}.")


# --------------------------------------------------------------------------- app

class BuhcksApp(App):
    TITLE = "buhcks"
    CSS = CSS
    ENABLE_COMMAND_PALETTE = False  # keeps the footer for our own keys
    BINDINGS = [Binding("q", "quit", "Quit")]
    SCREENS = {"library": LibraryScreen, "kindle": KindleScreen, "settings": SettingsScreen}

    def __init__(self, cfg_file: Settings | None = None, overrides: Overrides | None = None,
                 config_path: Path = DEFAULT_CONFIG_PATH, open_files: list[Path] | None = None) -> None:
        super().__init__()
        self.open_files = list(open_files or [])  # shown in the library view, ready to send
        self.cfg_file = cfg_file or config.load(config_path)
        self.overrides = overrides or Overrides()
        self.config_path = config_path
        self.cfg = self.overrides.apply(self.cfg_file)
        self.http: httpx.AsyncClient | None = None

    def on_mount(self) -> None:
        self.register_theme(THEME)
        self.theme = "buhcks"
        self.http = make_client()
        self.main_screen = MainScreen()
        self.push_screen(self.main_screen)
        if self.open_files:
            self.push_screen("library")  # LibraryScreen fills in the path box

    async def on_unmount(self) -> None:
        if self.http is not None:
            await self.http.aclose()

    # shared helpers -----------------------------------------------------------
    def _bar(self) -> TransferBar | None:
        """The progress strip on the visible screen, falling back to the main screen's."""
        for screen in (self.screen, self.main_screen):
            bars = list(screen.query(TransferBar))
            if bars:
                return bars[0]
        return None

    def _kindle_error(self, exc: Exception) -> None:
        severity = "error"
        timeout = 12 if isinstance(exc, kindle.HostKeyChanged) else 8
        self.notify(str(exc), title="Kindle", severity=severity, timeout=timeout)

    async def connect_kindle(self, cfg: Settings | None = None) -> paramiko.SSHClient | None:
        """Connect with keys, then an empty password, then ask the user (modal)."""
        cfg = cfg or self.cfg
        try:
            return await asyncio.to_thread(kindle.open_session, cfg)
        except kindle.KindleNeedsPassword:
            pass
        except kindle.KindleError as exc:
            self._kindle_error(exc)
            return None
        for _ in range(kindle.MAX_PASSWORD_ATTEMPTS):
            password = await self.push_screen(PasswordScreen(cfg.host), wait_for_dismiss=True)
            if password is None:
                self.notify("Cancelled.")
                return None
            try:
                return await asyncio.to_thread(kindle.open_session, cfg, password)
            except kindle.KindleWrongPassword:
                self.notify("The Kindle rejected that password.", severity="error")
            except kindle.KindleError as exc:
                self._kindle_error(exc)
                return None
        return None

    # transfers ----------------------------------------------------------------
    @work(group="transfer")
    async def transfer_books(self, books: list[Book], send: bool) -> None:
        http = self.http
        assert http is not None
        lib_dir = self.cfg.library_path
        bar = self._bar()
        saved: list[Path] = []
        total = len(books)
        for index, book in enumerate(books, 1):
            label = f"Downloading {index}/{total}: {book.title}"
            if bar:
                bar.show(label, total=None)

            def progress(done: int, size: int | None) -> None:
                if bar:
                    bar.set(done=done, total=size)

            try:
                data = await fetch_epub(http, book, on_progress=progress)
            except SourceError as exc:
                self.notify(f"Couldn't download “{book.title}”: {exc}", severity="error", timeout=8)
                continue
            path = library.save(data, lib_dir, book.filename_stem)
            saved.append(path)
            self.notify(f"Saved {path.name}", title="Downloaded")
        if bar:
            bar.hide()
        if send and saved:
            await self._send_paths_now(saved)

    @work(group="transfer")
    async def send_paths(self, paths: list[Path]) -> None:
        await self._send_paths_now(paths)

    async def _send_paths_now(self, paths: list[Path]) -> None:
        cfg = self.cfg
        client = await self.connect_kindle()
        if client is None:
            return
        bar = self._bar()
        loop = asyncio.get_running_loop()
        try:
            for path in paths:
                remote = posixpath.join(cfg.kindle_folder, path.name)
                exists = await asyncio.to_thread(kindle.exists, client, remote)
                if exists:
                    replace = await self.push_screen(
                        ConfirmScreen(f"{path.name} is already in {cfg.kindle_folder}. Replace it?",
                                      yes_label="Replace"),
                        wait_for_dismiss=True,
                    )
                    if not replace:
                        self.notify(f"Skipped {path.name}.")
                        continue
                size = path.stat().st_size
                if bar:
                    bar.show(f"Sending {path.name}", total=size)

                def progress(sent: int, total: int) -> None:
                    # Called from the upload thread; hop back onto the UI loop.
                    loop.call_soon_threadsafe(_update_bar, bar, sent, total)

                try:
                    await asyncio.to_thread(kindle.upload, client, path, cfg.kindle_folder, progress)
                except kindle.KindleError as exc:
                    self._kindle_error(exc)
                    break
                finally:
                    if bar:
                        bar.hide()
                self.notify(
                    f"Sent {path.name}. It will show up in KOReader's file browser in {cfg.kindle_folder}.",
                    title="Sent to Kindle",
                    timeout=10,
                )
        finally:
            client.close()
            if bar:
                bar.hide()

    # kindle screen actions -----------------------------------------------------
    @work(exclusive=True, group="kindle-list")
    async def kindle_list(self, screen: KindleScreen) -> None:
        client = await self.connect_kindle()
        if client is None:
            screen.populate(None, "Not connected. Press f to try again.")
            return
        try:
            files = await asyncio.to_thread(kindle.list_files, client, self.cfg.kindle_folder)
        except kindle.KindleError as exc:
            self._kindle_error(exc)
            screen.populate(None, str(exc))
            return
        finally:
            client.close()
        note = (
            f"{len(files)} file(s). Enter sends nothing here; x deletes, r renames, f refreshes."
            if files else "This folder is empty or doesn't exist yet."
        )
        screen.populate(files, note)

    @work(group="kindle-op")
    async def kindle_delete(self, screen: KindleScreen, name: str) -> None:
        ok = await self.push_screen(
            ConfirmScreen(f"Delete {name} from the Kindle? This can't be undone.", yes_label="Delete"),
            wait_for_dismiss=True,
        )
        if not ok:
            return
        client = await self.connect_kindle()
        if client is None:
            return
        try:
            await asyncio.to_thread(kindle.delete, client, posixpath.join(self.cfg.kindle_folder, name))
        except kindle.KindleError as exc:
            self._kindle_error(exc)
            return
        finally:
            client.close()
        self.notify(f"Deleted {name}.")
        screen.action_refresh()

    @work(group="kindle-op")
    async def kindle_rename(self, screen: KindleScreen, name: str) -> None:
        new_name = await self.push_screen(PromptScreen("Rename to:", name), wait_for_dismiss=True)
        if not new_name or new_name == name:
            return
        if "/" in new_name or new_name in {".", ".."}:
            self.notify("A name can't contain “/”.", severity="error")
            return
        client = await self.connect_kindle()
        if client is None:
            return
        old_path = posixpath.join(self.cfg.kindle_folder, name)
        new_path = posixpath.join(self.cfg.kindle_folder, new_name)
        try:
            if await asyncio.to_thread(kindle.exists, client, new_path):
                self.notify(f"{new_name} already exists on the Kindle.", severity="error")
                return
            await asyncio.to_thread(kindle.rename, client, old_path, new_path)
        except kindle.KindleError as exc:
            self._kindle_error(exc)
            return
        finally:
            client.close()
        self.notify(f"Renamed to {new_name}.")
        screen.action_refresh()


def _update_bar(bar: TransferBar | None, sent: int, total: int) -> None:
    if bar is not None:
        bar.set(done=sent, total=total)


def run() -> None:
    BuhcksApp().run()


if __name__ == "__main__":
    run()
