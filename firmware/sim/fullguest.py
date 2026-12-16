"""Guest-only checks for the isolated full sysupgrade rehearsal."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import re
import subprocess
import tempfile
import time

from firmware import WORK, check, residentupgrade
from firmware.sim import fullweb, persistent
from kernel.mtk import require


_GUARD = r"""
set -eu
grep -qw rgtest=full /proc/cmdline
grep -qw rdinit=/fullinit /proc/cmdline
grep -qw nandsim.overridesize=12 /proc/cmdline
test "$(cat /proc/device-tree/model)" = linux,dummy-virt
test "$(cat /tmp/sysinfo/board_name)" = linux,dummy-virt
for i in 0 1 2 3; do
    p=/sys/class/mtd/mtd$i
    test "$(cat "$p/name")" = "NAND simulator partition $i"
    test "$(cat "$p/writesize")" = 4096
    test "$(cat "$p/erasesize")" = 262144
    test "$(cat "$p/ecc_failures")" = 0
    test "$(cat "$p/corrected_bits")" = 0
done
test ! -e /sys/class/mtd/mtd4
test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 0
test "$(cat /sys/class/ubi/ubi0/ro_mode)" = 0
test "$(cat /sys/class/ubi/ubi0_0/name)" = rootfs
test "$(cat /sys/class/ubi/ubi0_1/name)" = rootfs_data
grep -q '^/dev/ubiblock0_0 /rom squashfs ro,' /proc/mounts
grep -q '^/dev/ubi0_1 /overlay ubifs rw,' /proc/mounts
grep -q '^overlayfs:/overlay / overlay rw,.*lowerdir=/,upperdir=/overlay/upper,workdir=/overlay/work' /proc/mounts
test "$(readlink /overlay/.fs_state)" = 2
for p in /rom/etc/rg500l-trial /etc/rg500l-trial /etc/rg500l-restore /etc/rg500l-restore.failed /etc/rg500l-restore.running /sysupgrade.tgz /overlay/sysupgrade.tgz; do
    test ! -e "$p"
    test ! -L "$p"
done
"""

_NO_OLD_FILES = """
test ! -e /etc/rg-full-old
test ! -L /etc/rg-full-old
test ! -e /overlay/upper/etc/rg500l-test-version
test ! -L /overlay/upper/etc/rg500l-test-version
"""

_CLEAN = """
if uci -q get network.wan.apn || uci -q get firewall.rgtest; then exit 1; fi
if nft list table inet fw4 | grep -Fq RG-PERSIST; then exit 1; fi
"""

_CUSTOM = """
test "$(uci get network.lan.ipaddr)" = 192.168.78.9
test "$(uci get network.wan.apn)" = persist.invalid
test "$(uci get firewall.rgtest.dest_port)" = 65432
test "$(uci get system.@system[0].hostname)" = rg-full-custom
"""

_IDENTITY = r"""
set -eu
cd /etc/dropbear
test -s authorized_keys
sha256sum authorized_keys
for key in dropbear_*_host_key; do
    test -f "$key"
    test ! -L "$key"
    dropbearkey -y -f "$key" >/dev/null 2>&1
    sha256sum "$key"
done
hash=$(awk -F: '$1=="root" {n++; print $2} END {if(n!=1) exit 1}' /etc/shadow)
case "$hash" in '$'*) ;; *) exit 1;; esac
printf '%s' "$hash" | sha256sum
"""


@dataclass(frozen=True)
class _State:
    boot: str
    exports: dict
    defaults: dict
    auth: str
    hosts: tuple
    root: str


@dataclass
class _Saved:
    default: _State
    custom: _State
    first: dict = field(default_factory=dict)


@contextmanager
def _guest(port, https, version, address):
    require(all(type(p) is int and 0 < p < 65536 for p in (port, https))
            and port != https, "invalid QEMU forwards")
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        hosts = Path(folder) / "known_hosts"

        def run(command, *, binary=False):
            result = check.ssh("127.0.0.1", port, command, hosts,
                               host_key_mode="yes", stdin=b"" if binary else None)
            require(result.returncode == 0, "full guest command failed")
            return result.stdout

        deadline = time.monotonic() + 135
        while time.monotonic() < deadline:
            try:
                ready = check.ssh("127.0.0.1", port,
                                  'pidof rpcd && pidof uhttpd && pidof dnsmasq && '
                                  'test -s /etc/uhttpd.crt && test "$(readlink /overlay/.fs_state)" = 2',
                                  hosts, host_key_mode="accept-new", timeout=6)
                if ready.returncode == 0:
                    break
            except subprocess.TimeoutExpired:
                pass
            time.sleep(1)
        else:
            raise TimeoutError("full guest services or writable overlay unavailable")
        run(_GUARD + f"""
test "$(cat /rom/etc/rg500l-test-version)" = {version}
test "$(cat /etc/rg500l-test-version)" = {version}
case "$(uname -r)" in *-rg-{version}*) ;; *) exit 1;; esac
""")
        check.service_checks(run, lan_ip=address)
        check.login(https)
        run.hosts = hosts
        yield run


def _snapshot(run):
    boot = run("cat /proc/sys/kernel/random/boot_id").strip()
    require(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot),
            "invalid guest boot ID")
    # 12_network-generate-ula chooses a fresh /48 on each factory boot.
    defaults = {}

    def capture(command, *, binary=False):
        data = run(command, binary=binary)
        if command == "uci export network":
            normalized = re.sub(
                rb"(?m)^\toption ula_prefix 'fd[0-9a-f]{2}:[0-9a-f]{1,4}:[0-9a-f]{1,4}::/48'$",
                b"\toption ula_prefix 'auto'", data, count=1)
            defaults["network"] = hashlib.sha256(normalized).hexdigest()
        return data

    exports = residentupgrade._exports(capture)
    lines = run(_IDENTITY).splitlines()
    require(len(lines) >= 3 and all(re.fullmatch(r"[0-9a-f]{64}  \S+", line)
                                    for line in lines), "invalid identity digests")
    return _State(boot, exports, exports | defaults, lines[0], tuple(lines[1:-1]), lines[-1])


def configure(port, https):
    """Customize the running old guest without reloading LAN or changing login keys."""
    with _guest(port, https, "old", persistent.DEFAULT) as run:
        run(_GUARD + _NO_OLD_FILES + _CLEAN + """
test "$(cat /proc/sys/kernel/hostname)" = RG500L
test ! -e /etc/rg500l-restore.done
""")
        default = _snapshot(run)
        run(_GUARD + persistent.CONFIGURE + """
uci set system.@system[0].hostname=rg-full-custom
uci commit system
sed -i '1s/$/ rg-full-custom/' /etc/dropbear/authorized_keys
chmod 600 /etc/dropbear/authorized_keys
echo old-only >/etc/rg-full-old
echo stale >/etc/rg500l-test-version
sync
""" + _CUSTOM + """
test "$(cat /etc/rg-full-old)" = old-only
test "$(cat /etc/rg500l-test-version)" = stale
test "$(cat /rom/etc/rg500l-test-version)" = old
""")
        custom = _snapshot(run)
        require(default.boot == custom.boot and default.hosts == custom.hosts
                and default.root == custom.root and default.auth != custom.auth
                and all(default.exports[name] != custom.exports[name]
                        for name in ("network", "system", "firewall")),
                "guest customization incomplete")
        check.login(https)
        return _Saved(default, custom)


def accept(port, https, saved, keep, again=False):
    """Check the new guest and bind its subsequent normal boot to the first."""
    require(again == (keep in saved.first), "unexpected guest boot sequence")
    address = persistent.CHANGED if keep else persistent.DEFAULT
    with _guest(port, https, "new", address) as run:
        run(_GUARD + _NO_OLD_FILES + (_CUSTOM + """
test "$(cat /proc/sys/kernel/hostname)" = rg-full-custom
test "$(cat /etc/rg500l-restore.done)" = 'RG-FULL restore ok'
nft list table inet fw4 | grep -Fq RG-PERSIST
""" if keep else _CLEAN + """
test "$(cat /proc/sys/kernel/hostname)" = RG500L
test ! -e /etc/rg500l-restore.done
"""))
        actual = _snapshot(run)
        expected = saved.custom if keep else saved.default
        require(actual.boot != saved.custom.boot, "old guest still running")
        require(actual.exports == expected.exports if keep else actual.defaults == expected.defaults,
                "unexpected guest UCI exports")
        require(actual.auth == expected.auth and actual.root == expected.root,
                "unexpected administrator identity")
        if keep:
            require(actual.hosts == expected.hosts, "lost SSH host identity")
        if again:
            first = saved.first[keep]
            require(actual.exports == first.exports, "configuration changed on normal reboot")
            require(actual.boot != first.boot and actual.hosts == first.hosts,
                    "missing normal reboot or changed host identity")
        else:
            fullweb.check_panel(port, run.hosts, "rg-full-custom" if keep else "RG500L")
            saved.first[keep] = actual
