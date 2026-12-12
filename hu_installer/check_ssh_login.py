"""End-to-end check of the password login: the system's OpenSSH client logs in
to a local test server, and the installer's SSH_ASKPASS helper supplies the
password, both for "password" and for "keyboard-interactive" authentication.

Usage: python -m hu_installer.check_ssh_login [HELPER]
HELPER is a built installer executable to use as SSH_ASKPASS (as in a frozen
build); without it the helper script from this checkout is used. Needs asyncssh."""
import asyncio
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import asyncssh

from hu_installer import askpass, remote

HELPER = sys.argv[1] if len(sys.argv) > 1 else None

PASSWORD = "Test0?Pw!1 x\"%^&"
received = []


class Server(asyncssh.SSHServer):
    def __init__(self, kbd):
        self.kbd = kbd

    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return not self.kbd

    def validate_password(self, username, password):
        received.append(("password", password))
        return password == PASSWORD

    def kbdint_auth_supported(self):
        return self.kbd

    def get_kbdint_challenge(self, username, lang, submethods):
        return "", "", "", [("Password: ", False)]

    def validate_kbdint_response(self, username, responses):
        received.append(("kbdint", responses[0] if responses else None))
        return list(responses) == [PASSWORD]


async def handle(process):
    process.stdout.write("@@uid=0\n")
    process.exit(0)


def serve(kbd, ready, holder):
    async def main():
        key = asyncssh.generate_private_key("ssh-rsa", 2048)
        server = await asyncssh.create_server(lambda: Server(kbd), "127.0.0.1", 0, server_host_keys=[key],
                                              process_factory=handle)
        holder["port"] = server.sockets[0].getsockname()[1]
        ready.set()
        await asyncio.sleep(3600)
    asyncio.run(main())


def attempt(kbd):
    ready, holder = threading.Event(), {}
    threading.Thread(target=serve, args=(kbd, ready, holder), daemon=True).start()
    ready.wait(30)
    received.clear()
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        return PASSWORD if "password" in prompt.lower() else None
    server = askpass.Server(answer)
    tmp = Path(tempfile.mkdtemp())
    target = remote.Target(host="127.0.0.1", port=holder["port"], known_hosts=tmp / "known_hosts",
                           alias="e2e", ssh=remote.find_ssh(), multiplex=False,
                           extra_options=["PubkeyAuthentication=no", "LogLevel=ERROR"])
    env = server.environment()
    if HELPER:
        env["SSH_ASKPASS"] = HELPER
    result = remote.run(target, "id -u", env=env)
    server.close()
    mode = "keyboard-interactive" if kbd else "password"
    ok = result.returncode == 0 and result.get("uid") == "0"
    print(f"{mode}: {'PASS' if ok else 'FAIL'} rc={result.returncode} prompts={prompts} "
          f"received={[(m, p == PASSWORD) for m, p in received]} lines={result.lines[-5:]}", flush=True)
    return ok


ssh = remote.find_ssh()
version = subprocess.run([ssh, "-V"], capture_output=True, text=True)
print("ssh:", ssh, (version.stderr or version.stdout).strip(), "| helper:", HELPER or "(checkout)", flush=True)
results = [attempt(False), attempt(True)]
sys.exit(0 if all(results) else 1)
