"""Kindle transfer over SSH (KOReader's Dropbear server).

Dropbear has no SFTP subsystem, so every operation is an exec channel. Uploads
stream the file into `cat > <path>` on stdin. Stdin is closed on every other
command so nothing waits for input.
"""

from __future__ import annotations

import posixpath
import shlex
import socket
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import paramiko

from .config import Settings

CHUNK = 64 * 1024
CONNECT_TIMEOUT = 10.0


class KindleError(Exception):
    """Base class for user-facing Kindle problems."""


class KindleOffline(KindleError):
    """Kindle did not answer: usually asleep, off Wi-Fi, or not on Tailscale."""


class KindleNeedsPassword(KindleError):
    """Key/agent and empty-password logins failed; a password is required."""


class KindleWrongPassword(KindleError):
    """A password was supplied and rejected."""


class HostKeyChanged(KindleError):
    """The server's host key differs from the one in known_hosts."""

    def __init__(self, host: str, port: int) -> None:
        self.host, self.port = host, port
        super().__init__(
            f"The Kindle's SSH host key has changed. If you reinstalled KOReader or "
            f"changed networks this is expected; otherwise it could be an impostor. "
            f"To accept the new key run: ssh-keygen -R '[{host}]:{port}'"
        )


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int


class _TrustOnFirstUse(paramiko.MissingHostKeyPolicy):
    """Accept an unknown host key and remember it. A *changed* key is rejected by paramiko."""

    def __init__(self) -> None:
        self.new_key: paramiko.PKey | None = None

    def missing_host_key(self, client, hostname, key) -> None:
        self.new_key = key


def _known_hosts_path(settings: Settings) -> Path:
    return Path(settings.known_hosts).expanduser() if settings.known_hosts else Path("~/.ssh/known_hosts").expanduser()


def _remember_host_key(path: Path, host: str, port: int, key: paramiko.PKey) -> None:
    """Append the key in OpenSSH known_hosts format, as `ssh` does on first connect."""
    entry_host = host if port == 22 else f"[{host}]:{port}"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"{entry_host} {key.get_name()} {key.get_base64()}\n")


def _connect(settings: Settings, password: str | None) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    known = _known_hosts_path(settings)
    if known.exists():
        client.load_host_keys(str(known))
    policy = _TrustOnFirstUse()
    client.set_missing_host_key_policy(policy)
    client.connect(
        settings.host,
        port=settings.port,
        username=settings.user,
        password=password,
        timeout=CONNECT_TIMEOUT,
        banner_timeout=CONNECT_TIMEOUT,
        auth_timeout=CONNECT_TIMEOUT,
        allow_agent=True,
        look_for_keys=True,
    )
    if policy.new_key is not None:
        _remember_host_key(known, settings.host, settings.port, policy.new_key)
    return client


def open_session(settings: Settings, password: str | None = None) -> paramiko.SSHClient:
    """Connect using keys/agent, then an empty password, then the given password.

    Raises KindleNeedsPassword if only a password could work and none was given.
    """
    try:
        return _open_attempt(settings, None)
    except _AuthFailed:
        pass
    try:
        return _open_attempt(settings, "")  # Dropbear 'login without password'
    except _AuthFailed:
        pass
    if password is None:
        raise KindleNeedsPassword("The Kindle asks for a password.")
    try:
        return _open_attempt(settings, password)
    except _AuthFailed as exc:
        raise KindleWrongPassword("The Kindle rejected that password.") from exc


class _AuthFailed(Exception):
    pass


def _open_attempt(settings: Settings, password: str | None) -> paramiko.SSHClient:
    try:
        return _connect(settings, password)
    except paramiko.BadHostKeyException as exc:
        raise HostKeyChanged(settings.host, settings.port) from exc
    except paramiko.AuthenticationException as exc:
        raise _AuthFailed() from exc
    except paramiko.SSHException as exc:
        if "No authentication methods" in str(exc):
            raise _AuthFailed() from exc
        raise KindleError(f"The Kindle answered, but not as an SSH server ({exc}).") from exc
    except (socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
        raise KindleOffline(
            f"Can't reach the Kindle at {settings.host}:{settings.port}. "
            "Check that it is awake, on Wi-Fi, and connected to Tailscale."
        ) from exc


@contextmanager
def session(settings: Settings, password: str | None = None) -> Iterator[paramiko.SSHClient]:
    client = open_session(settings, password)
    try:
        yield client
    finally:
        client.close()


def run(client: paramiko.SSHClient, command: str) -> tuple[int, str, str]:
    """Run a command with stdin closed. Returns (exit_status, stdout, stderr)."""
    chan = client.get_transport().open_session()
    chan.set_combine_stderr(False)
    chan.exec_command(command)
    chan.shutdown_write()  # no stdin for this command
    out = _read_all(chan)
    err = _read_all(chan, stderr=True)
    status = chan.recv_exit_status()
    chan.close()
    return status, out, err


def _read_all(chan, stderr: bool = False) -> str:
    buf = bytearray()
    while True:
        data = chan.recv_stderr(CHUNK) if stderr else chan.recv(CHUNK)
        if not data:
            break
        buf.extend(data)
    return buf.decode("utf-8", "replace")


def _check(status: int, err: str, what: str) -> None:
    if status != 0:
        detail = err.strip() or f"exit status {status}"
        raise KindleError(f"{what} failed on the Kindle: {detail}")


def ping(client: paramiko.SSHClient) -> str:
    status, out, err = run(client, "echo buhcks-ok")
    _check(status, err, "Test command")
    return out.strip()


def exists(client: paramiko.SSHClient, remote_path: str) -> bool:
    status, _, _ = run(client, f"[ -e {shlex.quote(remote_path)} ]")
    return status == 0


def remote_size(client: paramiko.SSHClient, remote_path: str) -> int:
    status, out, err = run(client, f"wc -c < {shlex.quote(remote_path)}")
    _check(status, err, "Size check")
    return int(out.strip())


def list_files(client: paramiko.SSHClient, folder: str) -> list[RemoteFile]:
    """List regular files in a folder (non-recursive). Missing folder gives an empty list."""
    q = shlex.quote(folder)
    script = (
        f"cd {q} 2>/dev/null || exit 3; "
        'for f in ./*; do [ -f "$f" ] || continue; '
        's=$(wc -c < "$f"); printf "%s\\t%s\\n" "$s" "${f#./}"; done'
    )
    status, out, err = run(client, f"sh -c {shlex.quote(script)}")
    if status == 3:
        return []
    _check(status, err, "Listing")
    files = []
    for line in out.splitlines():
        size, _, name = line.partition("\t")
        if name:
            files.append(RemoteFile(name=name, size=int(size.strip() or 0)))
    return sorted(files, key=lambda f: f.name.lower())


def delete(client: paramiko.SSHClient, remote_path: str) -> None:
    status, _, err = run(client, f"rm -- {shlex.quote(remote_path)}")
    _check(status, err, "Delete")


def rename(client: paramiko.SSHClient, old_path: str, new_path: str) -> None:
    status, _, err = run(client, f"mv -- {shlex.quote(old_path)} {shlex.quote(new_path)}")
    _check(status, err, "Rename")


def mkdir(client: paramiko.SSHClient, folder: str) -> None:
    status, _, err = run(client, f"mkdir -p {shlex.quote(folder)}")
    _check(status, err, "Creating the folder")


def upload(
    client: paramiko.SSHClient,
    local: Path,
    remote_dir: str,
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """Stream a local file to remote_dir/<name> and verify its size. Returns the remote path."""
    name = local.name
    remote_path = posixpath.join(remote_dir, name)
    mkdir(client, remote_dir)

    total = local.stat().st_size
    chan = client.get_transport().open_session()
    chan.exec_command(f"cat > {shlex.quote(remote_path)}")
    sent = 0
    try:
        with local.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                chan.sendall(chunk)
                sent += len(chunk)
                if progress:
                    progress(sent, total)
    except OSError as exc:
        chan.close()
        raise KindleError(f"The connection to the Kindle dropped while sending ({exc}).") from exc
    chan.shutdown_write()
    err = _read_all(chan, stderr=True)
    status = chan.recv_exit_status()
    chan.close()
    _check(status, err, "Upload")

    actual = remote_size(client, remote_path)
    if actual != total:
        raise KindleError(f"Upload incomplete: the Kindle has {actual} of {total} bytes.")
    return remote_path


MAX_PASSWORD_ATTEMPTS = 3


def open_with_prompt(
    settings: Settings, ask_password: Callable[[], str | None]
) -> paramiko.SSHClient:
    """Open a session, asking for a password only if keys and an empty password fail.

    ask_password returns None to cancel. The password is held in memory only.
    """
    try:
        return open_session(settings)
    except KindleNeedsPassword:
        pass
    for _ in range(MAX_PASSWORD_ATTEMPTS):
        password = ask_password()
        if password is None:
            raise KindleError("Cancelled.")
        try:
            return open_session(settings, password)
        except KindleWrongPassword:
            continue
    raise KindleWrongPassword("The Kindle rejected the password too many times.")
