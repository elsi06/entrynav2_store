"""Run scripts on the head unit through the system OpenSSH client.

OpenSSH ships with Windows 10/11, macOS and Linux. Scripts travel base64-encoded
inside the remote command, so the head unit's shell parses only a fixed,
quote-free wrapper; standard input stays free for archives and secrets."""
from __future__ import annotations

import base64
import dataclasses
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

_TOKEN = re.compile(r"[A-Za-z0-9._:/=+-]{1,200}")


class SshError(Exception):
    pass


@dataclasses.dataclass
class Target:
    host: str
    known_hosts: Path
    alias: str
    user: str = "root"
    port: int = 22
    source: str | None = None
    interface: str | None = None
    identity: Path | None = None
    extra_options: list[str] = dataclasses.field(default_factory=list)
    ssh: str = "ssh"
    multiplex: bool = sys.platform != "win32"  # Windows OpenSSH has no ControlMaster


@dataclasses.dataclass
class Result:
    returncode: int
    values: dict[str, str]
    blocks: dict[str, list[str]]
    lines: list[str]

    def get(self, key: str, default: str = "") -> str:
        return self.values.get(key, default)


def find_ssh(explicit: str | None = None) -> str:
    candidates = [explicit] if explicit else ["ssh"]
    if sys.platform == "win32" and not explicit:
        # Windows' own OpenSSH first: an ssh from Git for Windows or MSYS2 that may
        # come earlier in PATH parses quoted option values differently.
        candidates.insert(0, os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe"))
    for candidate in candidates:
        path = shutil.which(candidate) if candidate else None
        if path:
            return path
    if sys.platform == "win32":
        raise SshError("No OpenSSH client found. Install it under Settings > System > Optional features > "
                       "OpenSSH Client, then open a new terminal.")
    raise SshError("No OpenSSH client found. Install openssh-client with your package manager.")


def remote_command(script: str, args: list[str] = ()) -> str:
    for arg in args:
        if not _TOKEN.fullmatch(arg):
            raise ValueError(f"unsafe remote argument: {arg!r}")
    encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
    return ('sh -c "$(printf %s ' + encoded + ' | openssl base64 -d -A)" entry-store-installer '
            + " ".join(args)).rstrip()


def _quoted(path: Path) -> str:
    # OpenSSH splits option values at blanks unless double-quoted; forward slashes
    # avoid backslash escapes on Windows.
    return '"' + path.as_posix() + '"'


def control_dir() -> Path | None:
    """A short private directory: a Unix socket path must stay below 104 bytes
    on macOS, including the random suffix OpenSSH appends while binding."""
    if not hasattr(os, "getuid"):
        return None
    base = Path("/tmp") / f"es-ssh-{os.getuid()}"
    try:
        base.mkdir(mode=0o700, exist_ok=True)
        info = base.lstat()
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        return None
    return base


def ssh_args(target: Target) -> list[str]:
    target.known_hosts.parent.mkdir(parents=True, exist_ok=True)
    args = [target.ssh, "-T",
            "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=6",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "UserKnownHostsFile=" + _quoted(target.known_hosts),
            "-o", "HostKeyAlias=" + target.alias,
            # The head unit runs OpenSSH 6.2; current clients no longer offer ssh-rsa by default.
            "-o", "HostKeyAlgorithms=+ssh-rsa",
            "-o", "NumberOfPasswordPrompts=1",
            "-p", str(target.port), "-l", target.user]
    if target.identity:
        args += ["-i", str(target.identity), "-o", "IdentitiesOnly=yes"]
    if target.interface and sys.platform == "darwin":
        args += ["-o", "BindInterface=" + target.interface]
    elif target.source:
        args += ["-b", target.source]
    sockets = control_dir() if target.multiplex else None
    if sockets:
        args += ["-o", "ControlMaster=auto", "-o", "ControlPersist=180",
                 "-o", "ControlPath=" + _quoted(sockets / "%C")]
    for option in target.extra_options:
        args += ["-o", option]
    return args


def parse_output(lines: list[str]) -> tuple[dict[str, str], dict[str, list[str]], list[str]]:
    values: dict[str, str] = {}
    blocks: dict[str, list[str]] = {}
    plain: list[str] = []
    current: str | None = None
    for line in lines:
        if line.startswith("@@"):
            body = line[2:]
            if current and body == current + "_end":
                current = None
                continue
            if current is None and body.endswith("_begin") and "=" not in body:
                current = body[:-6]
                blocks[current] = []
                continue
            if current is None and "=" in body:
                key, _, value = body.partition("=")
                values[key] = value
                continue
        if current is not None:
            blocks[current].append(line)
        else:
            plain.append(line)
    return values, blocks, plain


def run(target: Target, script: str, args: list[str] = (), stdin: bytes | None = None,
        echo: Callable[[str], None] | None = None, env: dict[str, str] | None = None) -> Result:
    command = ssh_args(target) + [target.host, remote_command(script, list(args))]
    # Standard input is never a terminal, so ssh asks SSH_ASKPASS for passwords.
    # stderr (ssh's own messages and the unit's) is merged into the output.
    process = subprocess.Popen(command, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    writer = None
    if stdin is not None:
        def feed():
            try:
                process.stdin.write(stdin)
            except (BrokenPipeError, OSError):
                pass
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    pass
        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
    lines: list[str] = []
    in_block = False
    for raw in process.stdout:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        lines.append(line)
        if line.startswith("@@") and line.endswith("_begin"):
            in_block = True
        elif line.startswith("@@") and line.endswith("_end"):
            in_block = False
        elif echo and not in_block and not line.startswith("@@"):
            echo(line)
    process.stdout.close()
    returncode = process.wait()
    if writer:
        writer.join(timeout=5)
    values, blocks, plain = parse_output(lines)
    return Result(returncode, values, blocks, plain)


def close(target: Target) -> None:
    if not target.multiplex or not control_dir():
        return
    subprocess.run(ssh_args(target) + ["-O", "exit", target.host],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
