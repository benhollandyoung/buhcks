"""Kindle transfer tests against a local paramiko server that runs exec commands via /bin/sh.

The server has an empty password, like KOReader's Dropbear with login-without-password.
"""

import os
import posixpath

import paramiko
import pytest

from buhcks import kindle
from buhcks.config import Settings


@pytest.fixture
def settings(server, tmp_path) -> Settings:
    known = tmp_path / "known_hosts"
    known.write_text("")
    return Settings(
        host="127.0.0.1",
        port=server.port,
        user="root",
        kindle_folder=str(tmp_path / "mnt" / "us" / "books"),
        known_hosts=str(known),
    )


@pytest.fixture
def client(settings):
    c = kindle.open_session(settings)
    yield c
    c.close()


def test_empty_password_login_works(settings):
    c = kindle.open_session(settings)  # keys/agent fail, then the empty password succeeds
    try:
        assert kindle.ping(c) == "buhcks-ok"
    finally:
        c.close()


def test_password_required_is_reported(make_server, settings):
    srv = make_server("secret")
    settings = Settings(**{**settings.__dict__, "port": srv.port})
    with pytest.raises(kindle.KindleNeedsPassword):
        kindle.open_session(settings)


def test_correct_password_is_accepted(make_server, settings):
    srv = make_server("secret")
    settings = Settings(**{**settings.__dict__, "port": srv.port})
    c = kindle.open_session(settings, "secret")
    try:
        assert kindle.ping(c) == "buhcks-ok"
    finally:
        c.close()


def test_wrong_password_is_reported(make_server, settings):
    srv = make_server("secret")
    settings = Settings(**{**settings.__dict__, "port": srv.port})
    with pytest.raises(kindle.KindleWrongPassword):
        kindle.open_session(settings, "nope")


def test_open_with_prompt_retries_after_wrong_password(make_server, settings):
    srv = make_server("secret")
    settings = Settings(**{**settings.__dict__, "port": srv.port})
    answers = iter(["nope", "secret"])
    c = kindle.open_with_prompt(settings, lambda: next(answers))
    try:
        assert kindle.ping(c) == "buhcks-ok"
    finally:
        c.close()


def test_open_with_prompt_cancel_raises(make_server, settings):
    srv = make_server("secret")
    settings = Settings(**{**settings.__dict__, "port": srv.port})
    with pytest.raises(kindle.KindleError, match="Cancelled"):
        kindle.open_with_prompt(settings, lambda: None)


def test_offline_kindle_gives_a_clear_error(settings, free_port):
    settings = Settings(**{**settings.__dict__, "port": free_port})
    with pytest.raises(kindle.KindleOffline, match="awake"):
        kindle.open_session(settings)


def test_changed_host_key_is_detected(server, settings, tmp_path):
    other = paramiko.RSAKey.generate(2048)
    known = tmp_path / "known_hosts_changed"
    known.write_text(f"[127.0.0.1]:{server.port} {other.get_name()} {other.get_base64()}\n")
    settings = Settings(**{**settings.__dict__, "known_hosts": str(known)})
    with pytest.raises(kindle.HostKeyChanged, match=r"ssh-keygen -R '\[127.0.0.1\]:"):
        kindle.open_session(settings)


def test_upload_streams_file_and_verifies_size(client, settings, tmp_path):
    payload = os.urandom(300 * 1024 + 17)  # several chunks, not a multiple of the chunk size
    local = tmp_path / "Author - Title.epub"
    local.write_bytes(payload)
    seen = []
    remote = kindle.upload(client, local, settings.kindle_folder, progress=lambda s, t: seen.append((s, t)))

    assert remote == posixpath.join(settings.kindle_folder, "Author - Title.epub")
    with open(remote, "rb") as fh:
        assert fh.read() == payload
    assert seen[-1] == (len(payload), len(payload))
    assert kindle.remote_size(client, remote) == len(payload)


def test_upload_creates_missing_folder(client, settings, tmp_path):
    local = tmp_path / "x.epub"
    local.write_bytes(b"PKdata")
    assert not os.path.exists(settings.kindle_folder)
    kindle.upload(client, local, settings.kindle_folder)
    assert os.path.isdir(settings.kindle_folder)


def test_exists_and_size_checks(client, settings, tmp_path):
    folder = settings.kindle_folder
    kindle.mkdir(client, folder)
    target = posixpath.join(folder, "a.epub")
    assert kindle.exists(client, target) is False
    with open(target, "wb") as fh:
        fh.write(b"12345")
    assert kindle.exists(client, target) is True
    assert kindle.remote_size(client, target) == 5


def test_list_files_shows_files_only_sorted(client, settings):
    folder = settings.kindle_folder
    kindle.mkdir(client, folder)
    for name, body in [("b.epub", b"22"), ("A.pdf", b"1"), ("c.azw3", b"333")]:
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(body)
    os.mkdir(os.path.join(folder, "subdir"))
    files = kindle.list_files(client, folder)
    assert [(f.name, f.size) for f in files] == [("A.pdf", 1), ("b.epub", 2), ("c.azw3", 3)]


def test_list_files_missing_folder_is_empty(client, settings):
    assert kindle.list_files(client, settings.kindle_folder + "/nope") == []


def test_delete_and_rename(client, settings):
    folder = settings.kindle_folder
    kindle.mkdir(client, folder)
    old = posixpath.join(folder, "old.epub")
    new = posixpath.join(folder, "new.epub")
    with open(old, "wb") as fh:
        fh.write(b"data")
    kindle.rename(client, old, new)
    assert not os.path.exists(old) and os.path.exists(new)
    kindle.delete(client, new)
    assert not os.path.exists(new)


def test_upload_failure_is_a_kindle_error(client, settings, tmp_path):
    blocker = tmp_path / "file-not-dir"
    blocker.write_bytes(b"x")
    local = tmp_path / "y.epub"
    local.write_bytes(b"PK")
    with pytest.raises(kindle.KindleError):
        kindle.upload(client, local, str(blocker / "sub"))


def test_upload_quotes_names_with_spaces_and_quotes(client, settings, tmp_path):
    local = tmp_path / "Mr. O'Brien's \"Book\".epub"
    local.write_bytes(b"PK" + b"z" * 10)
    remote = kindle.upload(client, local, settings.kindle_folder)
    assert os.path.exists(remote)
    assert kindle.remote_size(client, remote) == 12


def test_first_connection_remembers_host_key_once(server, tmp_path):
    known = tmp_path / "known_hosts_new"  # does not exist yet
    settings = Settings(host="127.0.0.1", port=server.port, known_hosts=str(known))
    kindle.open_session(settings).close()
    saved = known.read_text()
    assert saved.startswith(f"[127.0.0.1]:{server.port} ssh-rsa ")

    kindle.open_session(settings).close()  # now known: no second entry
    assert known.read_text() == saved
