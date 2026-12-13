from buhcks.cli import build_parser


def test_connection_flags_before_or_after_subcommand():
    p = build_parser()
    before = p.parse_args(["--host", "10.0.0.2", "send", "book.epub"])
    after = p.parse_args(["send", "book.epub", "--port", "2300", "--dest", "/mnt/us/x"])
    assert before.host == "10.0.0.2" and before.port is None
    assert after.port == 2300 and after.dest == "/mnt/us/x"
    assert after.host is None  # unset flags stay None, so config values apply


def test_get_first_send():
    args = build_parser().parse_args(["get", "wodehouse", "--first", "--send"])
    assert args.command == "get" and args.first and args.send


def test_no_subcommand_means_tui():
    assert build_parser().parse_args([]).command is None


def test_book_files_on_the_command_line_open_the_app(monkeypatch, tmp_path):
    import buhcks.app as app_module
    from buhcks import cli

    book = tmp_path / "Doc.pdf"
    book.write_bytes(b"%PDF-1.4 test")
    opened = {}

    class FakeApp:
        def __init__(self, cfg, overrides=None, open_files=None, **kw):
            opened["files"] = open_files
            opened["port"] = overrides.port

        def run(self):
            opened["ran"] = True

    monkeypatch.setattr(app_module, "BuhcksApp", FakeApp)
    assert cli.main([str(book), "--port", "2300"]) == 0
    assert opened == {"files": [book], "port": 2300, "ran": True}


def test_missing_book_file_is_reported(tmp_path, capsys):
    from buhcks import cli

    assert cli.main([str(tmp_path / "nope.epub")]) == 1
