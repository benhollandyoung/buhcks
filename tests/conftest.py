"""Shared fixtures: saved HTML/JSON from the live sites, and a local Dropbear-like SSH server."""

from __future__ import annotations

import socket
import subprocess
import threading
from pathlib import Path

import paramiko
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def host_key() -> paramiko.PKey:
    return paramiko.RSAKey.generate(2048)


class _ExecServer(paramiko.ServerInterface):
    """Accepts the password chosen by the test (empty by default, like KOReader's Dropbear).

    Exec requests run through /bin/sh, so `cat > file`, `wc -c < file` and friends
    behave as they would on the device.
    """

    def __init__(self, password: str) -> None:
        self.password = password

    def get_allowed_auths(self, username: str) -> str:
        return "password"

    def check_auth_password(self, username: str, password: str) -> int:
        if username == "root" and password == self.password:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command: bytes) -> bool:
        threading.Thread(target=_run_exec, args=(channel, command.decode()), daemon=True).start()
        return True


def _run_exec(channel, command: str) -> None:
    proc = subprocess.Popen(
        ["/bin/sh", "-c", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    def feed_stdin() -> None:
        try:
            while data := channel.recv(65536):
                proc.stdin.write(data)
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    threading.Thread(target=feed_stdin, daemon=True).start()
    out = proc.stdout.read()
    err = proc.stderr.read()
    status = proc.wait()
    channel.sendall(out)
    channel.sendall_stderr(err)
    channel.send_exit_status(status)
    channel.close()


class ExecServer:
    def __init__(self, host_key: paramiko.PKey, password: str) -> None:
        self.host_key = host_key
        self.password = password
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        transport = paramiko.Transport(conn)
        transport.add_server_key(self.host_key)
        transport.start_server(server=_ExecServer(self.password))
        transport.join(timeout=60)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def make_server(host_key):
    servers: list[ExecServer] = []

    def factory(password: str = "") -> ExecServer:
        server = ExecServer(host_key, password)
        servers.append(server)
        return server

    yield factory
    for s in servers:
        s.close()


@pytest.fixture
def server(make_server) -> ExecServer:
    """A passwordless server, like a Kindle with 'login without password' turned on."""
    return make_server("")


@pytest.fixture
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
