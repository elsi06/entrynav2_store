"""Answer OpenSSH password prompts from this process.

ssh runs the program named in SSH_ASKPASS for each password prompt. That
program is this installer again: it finds ENTRY_STORE_ASKPASS_PORT in its
environment, asks the running installer over a loopback socket (authenticated
with a random token) and prints the answer. The password stays in the
installer's memory; it is never written to disk or put on a command line."""
from __future__ import annotations

import os
import secrets
import socket
import stat
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

ENV_PORT = "ENTRY_STORE_ASKPASS_PORT"
ENV_TOKEN = "ENTRY_STORE_ASKPASS_TOKEN"


def client_main(argv: list[str]) -> int:
    """Run as SSH_ASKPASS: print the answer for the prompt in argv."""
    prompt = " ".join(argv)[:500].replace("\n", " ")
    try:
        port = int(os.environ[ENV_PORT])
        token = os.environ[ENV_TOKEN]
        with socket.create_connection(("127.0.0.1", port), timeout=600) as sock:
            sock.sendall(f"{token}\n{prompt}\n".encode("utf-8"))
            data = b""
            while True:
                part = sock.recv(4096)
                if not part:
                    break
                data += part
    except (KeyError, ValueError, OSError):
        return 1
    if not data.startswith(b"OK\n"):
        return 1
    # Raw UTF-8 bytes: a text stream would use the ANSI code page on Windows
    # and turn characters such as umlauts into different bytes.
    out = sys.stdout.buffer
    out.write(data[3:] + b"\n")
    out.flush()
    return 0


class Server:
    """Loopback service handing out answers for ssh prompts."""

    def __init__(self, answer: Callable[[str], str | None]):
        self.answer = answer
        self.token = secrets.token_hex(24)
        self.calls = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        self._helper_dir: str | None = None

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self.sock.accept()
            except OSError:
                return
            with connection:
                try:
                    connection.settimeout(10)
                    data = b""
                    while data.count(b"\n") < 2 and len(data) < 2048:
                        part = connection.recv(1024)
                        if not part:
                            break
                        data += part
                    token, _, rest = data.decode("utf-8", "replace").partition("\n")
                    prompt = rest.split("\n", 1)[0]
                    if not secrets.compare_digest(token, self.token):
                        continue
                    self.calls += 1
                    connection.settimeout(None)
                    reply = self.answer(prompt)
                    connection.sendall(b"OK\n" + reply.encode("utf-8") if reply is not None else b"NO\n")
                except OSError:
                    continue

    def helper(self) -> str:
        """Path of an executable that ssh can start as SSH_ASKPASS."""
        if getattr(sys, "frozen", False):
            return sys.executable
        if self._helper_dir is None:
            self._helper_dir = tempfile.mkdtemp(prefix="es-askpass-")
        if sys.argv and sys.argv[0].endswith(".pyz"):
            entry = os.path.abspath(sys.argv[0])  # zip application: its main checks ENV_PORT first
        else:
            entry = str(Path(__file__).resolve().parent / "__main__.py")
        if sys.platform == "win32":
            path = Path(self._helper_dir) / "askpass.cmd"
            path.write_text(f'@"{sys.executable}" "{entry}" %*\r\n', encoding="utf-8")
        else:
            path = Path(self._helper_dir) / "askpass"
            path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{entry}" "$@"\n', encoding="utf-8")
            path.chmod(stat.S_IRWXU)
        return str(path)

    def environment(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update({ENV_PORT: str(self.port), ENV_TOKEN: self.token, "SSH_ASKPASS": self.helper(),
                    "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": os.environ.get("DISPLAY") or "localhost:0"})
        return env

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
        if self._helper_dir:
            for name in os.listdir(self._helper_dir):
                try:
                    os.unlink(os.path.join(self._helper_dir, name))
                except OSError:
                    pass
            try:
                os.rmdir(self._helper_dir)
            except OSError:
                pass
