# buhcks

*Pronounced "books".*

Find free, legally downloadable ebooks and send them to a Kindle running
[KOReader](https://koreader.rocks/). A full-screen terminal app, with a
command-line mode for quick grabs.

![buhcks main screen](docs/screenshot-main.png)

## Sources

Only these two, and nothing else:

- **Standard Ebooks** (shown first; the best formatting). Results come from
  standardebooks.org's public search pages, and EPUBs from their free download links.
- **Project Gutenberg** via [Gutendex](https://gutendex.com/). Gutendex can be
  slow, so searches time out after 20 seconds and the other source still shows.

A Gutenberg copy is hidden when Standard Ebooks has the same title and author.
Requests are identified with a `buhcks` User-Agent and kept at about one per second per site.

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install .          # from a checkout of this repository
buhcks                     # opens the full-screen app
```

To develop, `uv sync` and `uv run buhcks`, and `uv run pytest` for the tests.

## Keys

| Key       | Action                                                     |
|-----------|------------------------------------------------------------|
| `/`       | focus the search box                                       |
| Enter     | search (in the box) / show details (in the table)          |
| Space     | mark or unmark a book for a batch                          |
| `d`       | save to the local library (marked books, or the highlighted one) |
| `s`       | save and send to the Kindle                                |
| `n`       | load more results                                          |
| Esc       | cancel a running search, or leave the search box           |
| `l`       | local library: send any book, or type or drag in a file path |
| `k`       | Kindle: list files, `x` to delete, `r` to rename, `f` to refresh |
| `c`       | settings, with **Test connection**                         |
| `q`       | quit                                                       |

## Sending to the Kindle

The Kindle runs KOReader's SSH server (Dropbear) on port 2222 as `root`, reached over
Tailscale. Books are streamed into `cat > <file>` over an SSH exec channel, since
Dropbear has no SFTP. Each upload is checked by comparing file sizes.

Logins are tried in this order: your keys or SSH agent, then an empty password (the
Kindle's "login without password" setting), and only then a password prompt. A
password you type is used for the session and never saved.

- A new file replaces an existing one only after you confirm.
- If the Kindle is asleep or off Tailscale, you get a clear "can't reach the Kindle" message.
- If the host key has changed, you are told to run `ssh-keygen -R '[host]:port'`.
- After sending, the book appears in KOReader's file browser in the Kindle folder.

**Host keys:** the first successful connection records the Kindle's key in
`~/.ssh/known_hosts` (or the `known_hosts` setting), as `ssh` does. Later connections
refuse a different key.

## Configuration

Settings live in `~/.config/buhcks/config.toml`. They can be edited in the settings
screen (`c`), which also has **Test connection**.

```toml
host = "192.0.2.10"  # your Kindle's address
port = 2222
user = "root"
kindle_folder = "/mnt/us/books"
library_dir = "~/Books/buhcks"
preferred_format = "compatible epub"   # or "advanced epub"
```

## Command line

```sh
buhcks search "wodehouse"                 # table of results
buhcks send ~/Downloads/some-book.epub    # rich progress bar; asks before replacing
buhcks get "right ho jeeves" --first --send
```

`--host`, `--port` and `--dest` (the Kindle folder) apply to one run without changing the
config. They can come before or after the subcommand.

## Library

Downloads are saved to `~/Books/buhcks/` as `Author - Title.epub`. Names that already
exist get ` (2)`, ` (3)`, and so on; nothing is overwritten.

## Tests

```sh
uv run pytest
```

- Standard Ebooks parsing and URL building use saved pages in `tests/fixtures/`, and
  Gutendex parsing uses a saved JSON response. One test checks that the URL we build
  matches the link on the real book page.
- Kindle transfer runs against a local paramiko server that executes commands through
  `/bin/sh` and accepts an empty password. It covers upload, size verification, listing,
  delete and rename, login fallbacks, offline and changed-host-key errors, and
  known_hosts persistence.
- Smoke tests start the TUI at 80×24.

`docs/screenshot-main.svg` and `.png` are a live capture of the main screen.

## Legal

buhcks does not download from any source other than the two listed above, and it only
fetches books those sites offer for free. Check the licence of anything you download.
