"""Command-line entry point. With no subcommand, launches the full-screen TUI."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import posixpath
import sys
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TransferSpeedColumn,
)
from rich.table import Table

from . import __version__, config, kindle, library
from .config import Overrides, Settings
from .sources import (
    fetch_epub,
    make_client,
    merge,
    search_gutenberg,
    search_standard_ebooks,
)
from .sources.base import Book, SourceError

console = Console()
err_console = Console(stderr=True)


def _add_connection_options(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    # Subparsers use SUPPRESS so their absence doesn't clobber options given before the command.
    d = None if defaults else argparse.SUPPRESS
    parser.add_argument("--host", default=d, help="Kindle host for this run only")
    parser.add_argument("--port", type=int, default=d, help="Kindle SSH port for this run only")
    parser.add_argument("--dest", default=d, help="Kindle folder for this run only")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="buhcks",
        description="Find free ebooks (Standard Ebooks, Project Gutenberg) and send them to your Kindle.",
    )
    parser.add_argument("--version", action="version", version=f"buhcks {__version__}")
    _add_connection_options(parser, defaults=True)
    sub = parser.add_subparsers(dest="command")

    p_search = sub.add_parser("search", help="print a table of matching books")
    p_search.add_argument("query")
    p_search.add_argument("--page", type=int, default=1)
    _add_connection_options(p_search, defaults=False)

    p_send = sub.add_parser("send", help="send local files to the Kindle")
    p_send.add_argument("files", nargs="+", type=Path)
    p_send.add_argument("--yes", action="store_true", help="replace existing files without asking")
    _add_connection_options(p_send, defaults=False)

    p_get = sub.add_parser("get", help="download the first search result")
    p_get.add_argument("query")
    p_get.add_argument("--first", action="store_true", help="take the first result (the default)")
    p_get.add_argument("--send", action="store_true", help="also send it to the Kindle")
    _add_connection_options(p_get, defaults=False)
    return parser


def _load(args: argparse.Namespace) -> tuple[Settings, Overrides]:
    overrides = Overrides(
        host=getattr(args, "host", None),
        port=getattr(args, "port", None),
        dest=getattr(args, "dest", None),
    )
    return overrides.apply(config.load()), overrides


# --------------------------------------------------------------------------- search

async def _search(query: str, page: int = 1) -> tuple[list[Book], list[str]]:
    warnings: list[str] = []
    async with make_client() as client:
        results = await asyncio.gather(
            search_standard_ebooks(client, query, page),
            search_gutenberg(client, query, page),
            return_exceptions=True,
        )
    names = ["Standard Ebooks", "Project Gutenberg"]
    books: list[list[Book]] = []
    for name, result in zip(names, results):
        if isinstance(result, SourceError):
            warnings.append(f"{name} {result}. Showing the other source.")
            books.append([])
        elif isinstance(result, BaseException):
            raise result
        else:
            books.append(result.books)
    return merge(books[0], books[1]), warnings


def cmd_search(args: argparse.Namespace) -> int:
    books, warnings = asyncio.run(_search(args.query, args.page))
    for w in warnings:
        err_console.print(f"[yellow]warning:[/] {w}")
    if not books:
        console.print(f"No results for [bold]{args.query}[/].")
        return 1
    table = Table(title=f"Results for “{args.query}”", expand=False)
    table.add_column("Src", style="bold")
    table.add_column("Title")
    table.add_column("Author")
    table.add_column("Lang")
    table.add_column("Downloads", justify="right")
    for b in books:
        table.add_row(
            b.source_label,
            b.title,
            b.authors,
            b.language or "",
            f"{b.downloads:,}" if b.downloads is not None else "",
        )
    console.print(table)
    return 0


# --------------------------------------------------------------------------- kindle helpers

def _ask_password() -> str | None:
    try:
        return getpass.getpass("Kindle password (not saved): ")
    except (EOFError, KeyboardInterrupt):
        return None


def _open_kindle(settings: Settings):
    try:
        return kindle.open_with_prompt(settings, _ask_password)
    except kindle.KindleError as exc:
        err_console.print(f"[red]Kindle:[/] {exc}")
        raise SystemExit(2) from exc


def _confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    return console.input(f"{question} [y/N] ").strip().lower() in {"y", "yes"}


def _send_local(settings: Settings, paths: list[Path], assume_yes: bool) -> int:
    for path in paths:
        if not path.is_file():
            err_console.print(f"[red]Not a file:[/] {path}")
            return 1
    client = _open_kindle(settings)
    failures = 0
    try:
        with Progress(
            TextColumn("[bold]{task.fields[name]}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            console=console,
        ) as progress:
            for path in paths:
                remote = posixpath.join(settings.kindle_folder, path.name)
                if kindle.exists(client, remote) and not (assume_yes or _confirm(
                    f"{path.name} already exists in {settings.kindle_folder}. Replace it?"
                )):
                    console.print(f"Skipped {path.name}.")
                    continue
                task = progress.add_task("", total=path.stat().st_size, name=path.name)
                try:
                    kindle.upload(
                        client,
                        path,
                        settings.kindle_folder,
                        progress=lambda sent, _total, t=task: progress.update(t, completed=sent),
                    )
                except kindle.KindleError as exc:
                    failures += 1
                    err_console.print(f"[red]Failed {path.name}:[/] {exc}")
                    continue
                console.print(f"[green]Sent[/] {path.name}")
    finally:
        client.close()
    if paths:
        console.print(
            f"The book will show up in KOReader's file browser in "
            f"[bold]{settings.kindle_folder}[/]."
        )
    return 1 if failures else 0


def cmd_send(args: argparse.Namespace, settings: Settings) -> int:
    return _send_local(settings, [p.expanduser() for p in args.files], args.yes)


# --------------------------------------------------------------------------- get

async def _download(book: Book) -> bytes:
    async with make_client() as client:
        return await fetch_epub(client, book)


def cmd_get(args: argparse.Namespace, settings: Settings) -> int:
    books, warnings = asyncio.run(_search(args.query))
    for w in warnings:
        err_console.print(f"[yellow]warning:[/] {w}")
    if not books:
        err_console.print(f"No results for “{args.query}”.")
        return 1
    book = books[0]
    console.print(f"Downloading [bold]{book.title}[/] by {book.authors} ({book.source_label})")
    try:
        data = asyncio.run(_download(book))
    except SourceError as exc:
        err_console.print(f"[red]Download failed:[/] {exc}")
        return 1
    path = library.save(data, settings.library_path, book.filename_stem)
    console.print(f"Saved to [bold]{path}[/]")
    if args.send:
        return _send_local(settings, [path], assume_yes=True)
    return 0


# --------------------------------------------------------------------------- main

SUBCOMMANDS = {"search", "send", "get"}


def _flag(argv: Sequence[str], name: str, as_int: bool):
    """Value of --name VALUE or --name=VALUE in argv, or None."""
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            value = argv[i + 1]
        elif arg.startswith(name + "="):
            value = arg.split("=", 1)[1]
        else:
            continue
        return int(value) if as_int else value
    return None


def _book_files_in(argv: Sequence[str]) -> list[Path]:
    """Book files named on the command line (e.g. `buhcks book.pdf`)."""
    return [
        Path(a).expanduser()
        for a in argv
        if not a.startswith("-") and Path(a).suffix.lower() in library.BOOK_EXTENSIONS
    ]


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in SUBCOMMANDS:
        files = _book_files_in(argv)
        if files:
            # `buhcks book.pdf`: open the app with the file ready in the library view.
            missing = [f for f in files if not f.is_file()]
            if missing:
                err_console.print(f"[red]Not a file:[/] {missing[0]}")
                return 1
            overrides = Overrides(host=_flag(argv, "--host", as_int=False),
                                  port=_flag(argv, "--port", as_int=True),
                                  dest=_flag(argv, "--dest", as_int=False))
            from .app import BuhcksApp

            BuhcksApp(config.load(), overrides, open_files=files).run()
            return 0

    parser = build_parser()
    args = parser.parse_args(argv)
    settings, overrides = _load(args)

    if args.command is None:
        from .app import BuhcksApp  # imported lazily so CLI commands start fast

        app = BuhcksApp(config.load(), overrides)
        app.run()
        return 0
    if args.command == "search":
        return cmd_search(args)
    if args.command == "send":
        return cmd_send(args, settings)
    if args.command == "get":
        return cmd_get(args, settings)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
