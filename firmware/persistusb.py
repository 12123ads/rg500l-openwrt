"""Host-only checks for one time-limited A-slot persistence trial over USB.

Nothing here writes the trial boot, changes the boot slot, reboots, confirms a
slot or probes the Internet.  The only remote write is one new UCI package with
a fixed, non-sensitive marker, and only in the ``save`` phase.
"""
import hashlib
import re
import select
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from kernel.mtk import require
from . import check, health, install, live, ubi

# An unconfirmed A trial returns to B after roughly 300 seconds.  Keep a
# minute of margin for the final command and host-side teardown.
WINDOW = 240
POLL = 3
SSH_TIMEOUT = 30

USB_IDS = ("1d6b", "0104")
USB_PRODUCT = "RG500L-EU USB management"
SYS = Path("/sys")

CONFIG = "rgpersist"
SECTION = "trial"
MARKER = "rg500l-persist-trial-v1"
CONTENT = f"config {CONFIG} '{SECTION}'\n\toption marker '{MARKER}'\n"
SHOW = f"{CONFIG}.{SECTION}={CONFIG}\n{CONFIG}.{SECTION}.marker='{MARKER}'"
CONTENT_DIGEST = hashlib.sha256(CONTENT.encode("ascii")).hexdigest()

PHASES = ("observe", "save", "check", "clean")
# A platform, signature, protection or layout mismatch cannot heal by waiting.
HARD = ("platform", "protection", "ecc", "layout", "kernel_no_oops")
# Management, firewall, watchdog and baseband can still be starting after SSH.
SOFT = ("management", "firewall", "watchdog")
BOOT_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def _reference(boot, parts):
    require(isinstance(boot, bytes) and boot, "expected trial boot bytes")
    require(isinstance(parts, dict) and set(parts) == {27, 28, 29},
            "expected exactly the three signed A artifacts")
    require(all(isinstance(parts[i], bytes) and parts[i] for i in (27, 28, 29)),
            "invalid installation package")
    return (install.padded_digest(boot, 32 << 20),
            install.padded_digest(parts[28], 1 << 20),
            hashlib.sha256(ubi.root_volume(parts[29], fresh=True)).hexdigest())


def _private(directory):
    require(isinstance(directory, Path), "expected a private log directory")
    if not directory.is_symlink() and not directory.exists():
        directory.mkdir(parents=True, mode=0o700)
    require(directory.is_dir() and not directory.is_symlink(),
            "unsafe private log directory")
    require(stat.S_IMODE(directory.stat().st_mode) & 0o077 == 0,
            "private log directory is accessible by other users")
    return directory


def _identity(dev):
    """Require this interface's sysfs chain to be the RG500L USB gadget."""
    require(isinstance(dev, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", dev),
            "invalid management interface")
    base = SYS.resolve()
    node = SYS / "class/net" / dev
    require(node.exists(), "missing management interface")
    require(node.resolve().is_relative_to(base), "management interface outside sysfs")
    device = node / "device"
    require(device.exists(), "management interface is not a USB device")
    current = device.resolve()
    require(current.is_relative_to(base), "USB device outside sysfs")
    while current.is_relative_to(base):
        vendor = current / "idVendor"
        product = current / "idProduct"
        if vendor.is_file() and product.is_file():
            require(vendor.read_text().strip() == USB_IDS[0] and
                    product.read_text().strip() == USB_IDS[1],
                    "not the RG500L-EU USB management device")
            label = current / "product"
            require(label.is_file() and label.read_text().strip() == USB_PRODUCT,
                    "wrong USB management product")
            return
        require(current != base, "missing USB vendor identity")
        current = current.parent
    raise ValueError("missing USB vendor identity")


def _usb_link():
    try:
        routes = live.routes()
    except (OSError, subprocess.SubprocessError):
        raise ValueError("cannot inspect host interfaces") from None
    dev = routes.get(live.USB)
    if dev is None:
        return None
    if not (SYS / "class/net" / dev).exists():
        return None
    _identity(dev)
    return dev


def _wait_link(deadline):
    while time.monotonic() < deadline:
        dev = _usb_link()
        if dev is not None:
            return dev
        time.sleep(min(POLL, max(0, deadline - time.monotonic())))
    raise ValueError("USB management interface did not appear")


def _probe(dev, hosts, expected, deadline):
    script = health.PROBE.replace("# OPTIONAL_HASHES", health.HASHES)
    while time.monotonic() < deadline:
        timeout = max(1, min(SSH_TIMEOUT, int(deadline - time.monotonic())))
        try:
            result = check.ssh(live.USB, 22, script, hosts, bind=dev, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None:
            require(result.returncode != 42, "wrong board")
            if result.returncode == 0:
                raw = result.stdout
                if isinstance(raw, str):
                    raw = raw.encode("ascii")
                try:
                    return health.parse(raw, expected)
                except ValueError:
                    raise ValueError("invalid trial probe") from None
        time.sleep(min(POLL, max(0, deadline - time.monotonic())))
    raise ValueError("SSH did not become ready inside the trial window")


def _hard(report):
    require(report["slot"] == "a", "not an A-slot trial")
    require(report["storage"] == "ubifs_trial", "not a writable trial root")
    require(report["signature"] == "matched", "boot, signature or root volume differs")
    for key in HARD:
        require(report["checks"][key], f"trial check failed: {key}")


def _ready(report):
    return (all(report["checks"][key] for key in SOFT) and
            report["modem"]["stage"] == "ready" and report["modem"]["self_check"])


def _luci(dev, hosts, deadline, *, boot_id=None):
    https = check.port()
    pinned = boot_id is not None
    options = check.ssh_options(hosts, host_key_mode="yes" if pinned else None)
    command = ["ssh", *options, "-B", dev]
    if not pinned:
        command.append("-N")
    command.extend(("-o", "ExitOnForwardFailure=yes", "-L",
                    f"127.0.0.1:{https}:127.0.0.1:443", "root@" + live.USB))
    if pinned:
        require(BOOT_ID.fullmatch(boot_id), "invalid LuCI boot id")
        # Do not give a local listener the password until this tunnel has
        # authenticated, bound its port and proved which boot it reaches.
        command.append(_head(boot_id) + "printf 1; cat >/dev/null")
    stream = subprocess.PIPE if pinned else subprocess.DEVNULL
    with subprocess.Popen(command, stdin=stream, stdout=stream, stderr=subprocess.DEVNULL) as tunnel:
        try:
            if pinned:
                ready, _, _ = select.select([tunnel.stdout], [], [], max(0, deadline - time.monotonic()))
                require(ready and tunnel.stdout.read(1) == b"1" and tunnel.poll() is None,
                        "pinned LuCI tunnel did not authenticate on this boot")
                remaining = deadline - time.monotonic()
                require(remaining > 0, "LuCI window exhausted")
                check.login(https, timeout=min(7, remaining))
                return
            while time.monotonic() < deadline:
                require(tunnel.poll() is None, "LuCI tunnel closed")
                try:
                    check.login(https)
                    return
                except ConnectionRefusedError:
                    time.sleep(0.4)
            raise ValueError("LuCI login did not become ready")
        finally:
            if tunnel.poll() is None:
                tunnel.terminate()
                try:
                    tunnel.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    tunnel.kill()
                    tunnel.wait()


def _inspect(dev, hosts, expected, deadline):
    while time.monotonic() < deadline:
        boot, _, _, report = _probe(dev, hosts, expected, deadline)
        _hard(report)
        if _ready(report):
            _luci(dev, hosts, deadline)
            return boot
        time.sleep(min(POLL, max(0, deadline - time.monotonic())))
    raise ValueError("trial services did not become ready")


def _head(boot_id):
    return ("set -eu\n"
            f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id}\n'
            'test "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa\n')


def _marker():
    return (f'test -f /etc/config/{CONFIG}\n'
            f'test ! -L /etc/config/{CONFIG}\n'
            f'test "$(sha256sum /etc/config/{CONFIG})" = '
            f'"{CONTENT_DIGEST}  /etc/config/{CONFIG}"\n'
            f'test "$(uci -q show {CONFIG})" = "{SHOW}"\n')


def marker_script(phase, boot_id):
    """Return the fixed marker shell for save/check/clean on one boot."""
    require(phase in ("save", "check", "clean"), "unknown marker phase")
    require(isinstance(boot_id, str) and BOOT_ID.fullmatch(boot_id),
            "invalid boot id")
    head = _head(boot_id)
    if phase == "check":
        return head + _marker()
    if phase == "clean":
        return (head + _marker() +
                f"rm -f -- /etc/config/{CONFIG}\n"
                "sync\n"
                f"test ! -e /etc/config/{CONFIG}\n"
                f"test ! -L /etc/config/{CONFIG}\n"
                f"! uci -q show {CONFIG} >/dev/null 2>&1\n")
    # uci set does not create a missing package.  Noclobber also fails on a
    # dangling symlink, so a pre-existing path is never replaced.
    return (head +
            f"test ! -e /etc/config/{CONFIG}\n"
            f"test ! -L /etc/config/{CONFIG}\n"
            f"! uci -q show {CONFIG} >/dev/null 2>&1\n"
            f"test ! -e /tmp/.uci/{CONFIG}\n"
            "set -C\n"
            f"cat > /etc/config/{CONFIG} <<'RGEOF'\n"
            f"{CONTENT}"
            "RGEOF\n"
            "sync\n" + _marker())


def _run(dev, hosts, script, deadline):
    # Mutating commands are attempted once.  A lost connection after a write
    # is ambiguous, so it stops the phase instead of being retried blindly.
    require(time.monotonic() < deadline, "trial window exhausted")
    try:
        result = check.ssh(live.USB, 22, script, hosts, bind=dev,
                           timeout=max(1, min(SSH_TIMEOUT, int(deadline - time.monotonic()))))
    except (OSError, subprocess.SubprocessError):
        raise ValueError("USB SSH operation failed") from None
    require(result.returncode == 0, "USB SSH operation failed")


def _save(dev, hosts, boot_id, deadline):
    _run(dev, hosts, marker_script("save", boot_id), deadline)


def _check(dev, hosts, boot_id, deadline):
    _run(dev, hosts, marker_script("check", boot_id), deadline)


def _clean(dev, hosts, boot_id, deadline):
    _run(dev, hosts, marker_script("clean", boot_id), deadline)


def exercise(boot, parts, directory, phase):
    """Run one bounded USB-only phase of the time-limited persistence trial."""
    require(phase in PHASES, "unknown persistence phase")
    expected = _reference(boot, parts)
    folder = _private(directory)
    deadline = time.monotonic() + WINDOW
    with tempfile.TemporaryDirectory(prefix="persistusb-", dir=folder) as tmp:
        hosts = Path(tmp) / "known_hosts"
        hosts.touch()
        hosts.chmod(0o600)
        dev = _wait_link(deadline)
        current = _inspect(dev, hosts, expected, deadline)
        if phase == "save":
            _save(dev, hosts, current, deadline)
        elif phase == "check":
            _check(dev, hosts, current, deadline)
        elif phase == "clean":
            _clean(dev, hosts, current, deadline)
    return None
