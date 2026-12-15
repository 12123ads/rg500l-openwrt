"""Exercise the stock LuCI upload flow in a private QEMU guest."""
from contextlib import contextmanager
import hashlib
import json
import os
import select
import subprocess

from kernel.mtk import require
from firmware import PRIVATE, check

FLASH = "/cgi-bin/luci/admin/system/flash"
UPLOAD = '[data-name="sysupgrade"] button'


def browser(*args, data=None):
    command = os.environ["ORCA_CLI_COMMAND"]
    result = subprocess.run([command, *args, "--json"], input=data, capture_output=True,
                            timeout=100)
    # Never relay page snapshots or the input to a secret-bearing operation.
    require(result.returncode == 0, f"browser {args[0]} failed")
    reply = json.loads(result.stdout)
    require(reply.get("ok", True) and "result" in reply, f"browser {args[0]} rejected")
    return reply["result"]


@contextmanager
def tunnel(ssh, hosts):
    # The isolated guest has a private, self-signed HTTPS certificate. Forward its
    # loopback HTTP listener through the SSH key pinned during package transfer.
    port = check.port()
    command = ["ssh", *check.ssh_options(hosts, host_key_mode="yes"),
               "-o", "ExitOnForwardFailure=yes", "-p", str(ssh),
               "-L", f"127.0.0.1:{port}:127.0.0.1:80", "root@127.0.0.1",
               "grep -qw rgtest=full /proc/cmdline && printf 1 && cat >/dev/null"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            ready, _, _ = select.select([proc.stdout], [], [], 12)
            require(ready and proc.stdout.read(1) == b"1" and proc.poll() is None,
                    "LuCI tunnel unavailable")
            yield port
        finally:
            if proc.poll() is None:
                proc.terminate()


@contextmanager
def tab(port):
    url = f"http://127.0.0.1:{port}{FLASH}"
    page = browser("tab", "create", "--url", url)["browserPageId"]

    def act(op, *args, data=None):
        return browser(op, "--page", page, *args, data=data)

    try:
        act("wait", "--selector", 'input[name="luci_username"]')
        act("fill", "--selector", 'input[name="luci_username"]', "--value", "root")
        act("fill", "--selector", 'input[type="password"]', "--value-stdin",
            data=(PRIVATE / "admin.pass").read_bytes())
        act("click", "--selector", ".modal .cbi-button-positive", "--expect-url", url)
        act("wait", "--selector", UPLOAD)
        yield act, url
    finally:
        browser("tab", "close", "--page", page)


def exercise(ssh, package, run):
    damaged = package.with_name("damaged.bin")
    data = bytearray(package.read_bytes())
    data[-17] ^= 1
    damaged.write_bytes(data)
    del data
    with tunnel(ssh, package.parent / "transfer-hosts") as port, tab(port) as (act, url):
        for path, accept in ((package, False), (damaged, False), (package, True)):
            act("click", "--selector", UPLOAD, "--expect-url", url)
            act("wait", "--selector", ".modal .left button")
            act("upload", "--selector", '.modal input[type="file"]', "--files", str(path),
                "--expect-url", url)
            act("click", "--selector", ".modal .cbi-button-action.important:enabled",
                "--expect-url", url)
            act("wait", "--selector", "#rg-full-continue", "--timeout", "90000")
            # Read the actual confirmation dialog without changing page state.
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            selector = "#rg-full-continue:" + ("disabled" if path == damaged else "enabled")
            act("wait", "--selector", selector)
            act("wait", "--selector", "#rg-full-keep:checked")
            act("wait", "--text", digest)
            act("wait", "--fn", "document.querySelectorAll('.modal input').length === 1")
            if accept:
                act("click", "--selector", selector, "--expect-url", url)
            else:
                act("click", "--selector", "#rg-full-cancel", "--expect-url", url)
                act("wait", "--selector", "#rg-full-continue", "--state", "hidden")
                run("test ! -e /tmp/firmware.bin && test ! -e /tmp/rg500l-full")
                print("PASS: LuCI", "bad signature blocked" if path == damaged else "cancel",
                      flush=True)
