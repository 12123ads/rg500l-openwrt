"""Pinned USB transport and one-shot confirmation for a signed resident A boot."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

from kernel import trial
from kernel.mtk import require
from . import check, health, live, mtdpolicy, persistusb, upgrade

PENDING = (trial.TRY_A, "0f0600000e000100")
CONFIRMED = "0f0001000e000100"
KEY = re.compile(r"[0-9a-f]{64}")
INITIAL_KEY = "914c73058fea44a6a4999706471fb8f03374978680194813e1b4bfbe1a4ddf04"
INITIAL_PREINIT = "bedae6678e7cca23b50b0570e3944a0679b0d481925114ff71fd428a255d9cf0"


def is_confirmed(sample):
    """Accept nonzero counters only on a later confirmed boot. Writer unresolved."""
    state, ctrl = sample["state"], sample["ctrl"]
    if ctrl == CONFIRMED:
        return state in ("pending", "confirmed")
    return state in ("confirmed", "legacy") and bool(re.fullmatch(r"0f0[1-6]01000e000100", ctrl))


def _ecm(dev):
    active = persistusb._usb_link()  # Includes the gadget identity check.
    if active is None:
        raise ConnectionError("USB management interface unavailable")
    require(active == dev, "USB management interface changed")
    interface = persistusb.SYS / "class/net" / dev / "device"
    require((interface / "bInterfaceClass").read_text().strip() == "02" and
            (interface / "bInterfaceSubClass").read_text().strip() == "06",
            "expected a CDC ECM interface")
    # ssh -B selects the interface's source address. Check the outgoing route too.
    route = subprocess.run(["ip", "-j", "-4", "route", "get", live.USB],
                           capture_output=True, timeout=3)
    if route.returncode:
        raise ConnectionError("USB management route unavailable")
    paths = json.loads(route.stdout)
    require(len(paths) == 1 and paths[0].get("dev") == dev and "gateway" not in paths[0],
            "management address is not directly routed over USB ECM")


def _pinned(hosts):
    info = hosts.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size > 0,
            "expected a private, nonempty USB known_hosts file")


@contextmanager
def _trust(hosts, first):
    mtdpolicy.private_dir(hosts.parent)
    require(re.fullmatch(r"[a-zA-Z0-9_./-]+", str(hosts)), "unsafe known_hosts path")
    if hosts.is_symlink() or hosts.exists() or not first:
        _pinned(hosts)
        yield hosts, "yes"
        return
    # Never replace a pin. Even if login or the first probe fails after key
    # exchange, subsequent attempts on this label must use the learned key.
    with tempfile.NamedTemporaryFile(dir=hosts.parent) as fresh:
        try:
            yield fresh.name, "accept-new"
        finally:
            if os.fstat(fresh.fileno()).st_size:
                os.link(fresh.name, hosts)


def remote(dev, hosts, script, *, timeout=30, first=False, data=None):
    """One SSH invocation. ConnectionError means unavailable or lost transport.
    Trust failures raise ValueError. Check returncode for remote command errors.
    With binary stdin the captured streams are bytes, otherwise they are text.
    """
    hosts = Path(hosts).absolute()
    require(data is None or isinstance(data, bytes), "expected binary SSH input")
    try:
        _ecm(dev)
        with _trust(hosts, first) as (path, mode):
            result = check.ssh(live.USB, 22, script, path, bind=dev, timeout=timeout,
                               stdin=data, host_key_mode=mode)
        if result.returncode == 255 or result.returncode < 0:
            error = (result.stderr if data is None else result.stderr.decode("ascii", "replace")).lower()
            if any(s in error for s in ("host key", "host identification", "permission denied",
                                        "authentication failed", "bad permissions", "load key",
                                        "sign_and_send_pubkey", "too many authentication failures")):
                raise ValueError("USB SSH identity or authentication rejected")
            raise ConnectionError("USB SSH connection unavailable or lost")
        _pinned(hosts)
    except subprocess.TimeoutExpired:
        raise ConnectionError("USB SSH timeout") from None
    except ConnectionError:
        raise
    except (OSError, UnicodeError):
        raise ValueError("cannot validate USB interface, SSH files or response") from None
    # Do not include the shell command (possibly containing boot data) in exceptions.
    result.args = ["ssh"]
    return result


# Preserve the DT string terminators on the wire. Read under the same lock
# as preinit and confirm-a so a sample cannot straddle a control update.
OBSERVE = r"""
set -eu
cat /proc/sys/kernel/random/boot_id
test "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa
awk '{for(i=1;i<=NF;i++) if ($i ~ /^bootslot=/) {n++; slot=$i}}
     END {exit !(n==1 && slot=="bootslot=a")}' /proc/cmdline
cat /proc/device-tree/chosen/rg500l,action
echo
cat /proc/device-tree/chosen/rg500l,kernel-sha256
echo
exec 9</tmp/rg500l-slot.lock
flock -s 9
test -c /dev/mtd3
for block in 0 1 2 3; do
    hexdump -v -s "$((block * 262144 + 2048))" -n 16 -e '16/1 "%02x"' /dev/mtd3
    echo
done
for attr in ecc_failures corrected_bits bad_blocks; do
    test "$(cat /sys/class/mtd/mtd3/$attr)" = 0
done
marker=/tmp/rg500l-resident-state
test ! -L "$marker"
if test -e "$marker"; then
    test -f "$marker"
    grep -Eq '^(pending|confirmed)$' "$marker"
    cat "$marker"
else
    preinit=/rom/lib/preinit/01_rg500l_trial
    test -f "$preinit"
    test ! -L "$preinit"
    awk '$2=="/rom" {n++; ro=($1=="/dev/ubiblock0_0" && $3=="squashfs" && $4~/^ro(,|$)/)}
         END {exit !(n==1 && ro)}' /proc/mounts
    digest=$(sha256sum "$preinit")
    dmesg | grep -Eq '^(\[[^]]+\][[:space:]]*)*RG-RESIDENT rejected boot state$'
    printf 'rejected %s\n' "${digest%% *}"
fi
read -r uptime idle </proc/uptime
echo "$uptime"
readlink /overlay/.fs_state
if test -e /tmp/rg500l-confirm-failed || test -L /tmp/rg500l-confirm-failed; then echo 1; else echo 0; fi
cat /proc/sys/kernel/random/boot_id
"""


def _sample(result):
    require(result.returncode == 0, "resident command failed; stop and inspect boot state")
    raw = result.stdout
    if isinstance(raw, bytes):
        require(raw.isascii(), "invalid resident response")
        raw = raw.decode("ascii")
    lines = raw.split("\n")
    require(len(lines) == 13 and not lines[-1], "incomplete resident response")
    boot, action, key, *heads, state, uptime, fs, failed, end, _ = lines
    require(persistusb.BOOT_ID.fullmatch(boot) and boot == end, "invalid or changed USB boot")
    require(action == "resident\0" and key.endswith("\0") and KEY.fullmatch(key[:-1]),
            "invalid resident chosen properties")
    require(all(head == heads[0] for head in heads) and heads[0].startswith("00414230ffffffff"),
            "inconsistent or invalid misc headers")
    ctrl = heads[0][16:]
    require(re.fullmatch(r"[0-9]{1,20}(\.[0-9]{1,2})?", uptime) and
            fs in ("0", "1", "2") and failed in ("0", "1"), "invalid resident status")
    uptime = float(uptime)
    if state not in ("pending", "confirmed"):
        # The first signed preinit rejected nonzero confirmed counters. Require
        # its exact rejection evidence and wait out the entire rollback timer.
        require(state == "rejected " + INITIAL_PREINIT and key[:-1] == INITIAL_KEY
                and uptime > 300 and fs == "2" and failed == "0",
                "missing or invalid resident startup marker")
        state = "legacy"
    sample = dict(boot_id=boot, key=key[:-1], ctrl=ctrl, state=state, uptime=uptime,
                  fs_state=fs, failed=failed == "1")
    require((state == "pending" and ctrl in PENDING) or is_confirmed(sample),
            "unexpected resident control or boot state")
    return sample


def observe(dev, hosts, *, first=False, timeout=30):
    """Read the startup marker and current misc independently, without writing."""
    sample = _sample(remote(dev, hosts, OBSERVE, first=first, timeout=timeout))
    if sample["state"] == "legacy":
        print("WARNING: legacy resident A preinit rejected boot state, no startup marker",
              flush=True)
    return sample


def _timeout(deadline):
    remaining = deadline - time.monotonic()
    require(remaining > 0, "resident USB window exhausted")
    return min(remaining, persistusb.SSH_TIMEOUT)


def _pause(deadline):
    time.sleep(min(persistusb.POLL, _timeout(deadline)))


def _wait_boot(hosts, previous, deadline):
    # Only pre-connection failures can be retried. On reboot the old ECM
    # interface may disappear and come back under a different name.
    first = not previous and not hosts.exists()
    while True:
        dev = persistusb._wait_link(deadline)
        try:
            if not previous:
                return dev, observe(dev, hosts, first=first, timeout=_timeout(deadline))
            result = remote(dev, hosts, "cat /proc/sys/kernel/random/boot_id",
                            timeout=_timeout(deadline))
        except ConnectionError:
            first = first and not hosts.exists()
        else:
            require(result.returncode == 0 and result.stdout.endswith("\n") and
                    persistusb.BOOT_ID.fullmatch(result.stdout[:-1]), "invalid USB boot id")
            current = result.stdout[:-1]
            if current != previous:
                break
        _pause(deadline)
    # Once a new ID is visible, never restart acceptance on a later boot.
    sample = observe(dev, hosts, timeout=_timeout(deadline))
    require(sample["boot_id"] == current, "USB boot changed during observation")
    return dev, sample


def _health(dev, hosts, sample, writable, deadline):
    head = persistusb._head(sample["boot_id"])

    def read(script):
        result = remote(dev, hosts, head + script, timeout=_timeout(deadline))
        require(result.returncode == 0, "resident health command failed or boot changed")
        return result.stdout

    # No HASHES here. The signed candidate was verified locally. On target
    # we have chosen + misc + preinit evidence, not a boot partition digest.
    raw = read(health.PROBE.replace("# OPTIONAL_USB_ONLY", "usb_only=1"))
    boot, up, _, report = health.parse(raw.encode("ascii"), None, resident_policy=writable)
    require(boot == sample["boot_id"] and up / 100 >= sample["uptime"], "resident boot changed")
    require(report["slot"] == "a" and report["storage"] == "ubifs_trial",
            "expected the signed trial root on writable A UBIFS")
    for key in persistusb.HARD:
        require(report["checks"][key], f"resident check failed: {key}")
    if sample["state"] == "pending":
        deadline = min(deadline, time.monotonic() + persistusb.WINDOW - up / 100)
    waiting = {k for k in (*persistusb.SOFT, "usb", "modem_services") if not report["checks"][k]}
    if report["modem"]["stage"] != "ready":
        waiting.add("radio")
    while waiting:
        _pause(deadline)
        waiting = health.services_pending(read(health.service_probe(waiting)), waiting)
    fs = sample["fs_state"]
    while fs != "2":
        _pause(deadline)
        value = read("readlink /overlay/.fs_state")
        require(value in ("0\n", "1\n", "2\n"), "invalid fstools state")
        fs = value[0]
    return up / 100, deadline


def probe(key, policy, directory, *, confirmed):
    """Accept one authenticated A boot, excluding the pending boot after reboot."""
    require(isinstance(key, str) and KEY.fullmatch(key) and type(confirmed) is bool,
            "invalid resident probe request")
    writable = {i for i, row in enumerate(mtdpolicy.validate(policy)) if row[3]}
    directory = mtdpolicy.private_dir(directory.absolute())
    hosts = mtdpolicy.private_dir(directory.parent) / "known_hosts"
    previous = None
    if confirmed:
        previous = json.loads(upgrade.read(directory / "state.json", 8192)).get("a_boot_id")
        require(isinstance(previous, str) and persistusb.BOOT_ID.fullmatch(previous),
                "missing pending boot id")
        _pinned(hosts)
    deadline = time.monotonic() + persistusb.WINDOW
    dev, sample = _wait_boot(hosts, previous, deadline)
    state = sample["state"]
    if confirmed:
        valid = state in ("confirmed", "legacy") and is_confirmed(sample)
    else:
        valid = state == "pending" and sample["ctrl"] in PENDING
    require(sample["key"] == key and not sample["failed"] and valid,
            "resident candidate or boot control mismatch")
    if not confirmed:
        deadline = min(deadline, time.monotonic() + persistusb.WINDOW - sample["uptime"])
    uptime, deadline = _health(dev, hosts, sample, writable, deadline)
    _ecm(dev)
    _pinned(hosts)
    _timeout(deadline)
    persistusb._luci(dev, hosts, deadline, boot_id=sample["boot_id"])
    final = observe(dev, hosts, timeout=_timeout(deadline))
    require(all(final[k] == sample[k] for k in ("boot_id", "key", "ctrl", "state")) and
            not final["failed"] and final["fs_state"] == "2" and final["uptime"] >= uptime,
            "resident boot or storage changed during login")
    require(time.monotonic() < deadline and (confirmed or final["uptime"] < persistusb.WINDOW),
            "resident USB window exhausted after login")
    print(f"PASS: resident_{state} signed candidate matches chosen, device signature=unverified",
          flush=True)
    return dev, final


def confirm_once(dev, hosts, boot_id, key, ctrl, helper):
    """Send verified bytes once. On disconnect only a read-only observation is safe."""
    require(isinstance(boot_id, str) and persistusb.BOOT_ID.fullmatch(boot_id) and
            isinstance(key, str) and KEY.fullmatch(key) and isinstance(ctrl, str) and ctrl in PENDING,
            "invalid pending confirmation request")
    require(isinstance(helper, bytes) and 0 < len(helper) <= 1 << 20, "invalid confirmation helper")
    digest = hashlib.sha256(helper).hexdigest()
    script = persistusb._head(boot_id) + f"""
test "$(readlink /overlay/.fs_state)" = 2
test ! -e /tmp/rg500l-confirm-failed
test ! -L /tmp/rg500l-confirm-failed
umask 077
trap '' HUP
(
    dir=$(mktemp -d /tmp/rg500l-confirm.XXXXXXXX)
    trap 'rm -f "$dir/confirm-a"; rmdir "$dir"' EXIT
    cat >"$dir/confirm-a"
    digest=$(sha256sum "$dir/confirm-a")
    test "${{digest%% *}}" = {digest}
    chmod 0700 "$dir/confirm-a"
    reply=$("$dir/confirm-a" {boot_id} {key} {ctrl})
    test "$reply" = 'RG-RESIDENT confirmed'
)
""" + OBSERVE
    sample = _sample(remote(dev, hosts, script, data=helper))
    require(sample["boot_id"] == boot_id and sample["key"] == key and
            sample["ctrl"] == CONFIRMED and sample["state"] == "pending" and
            sample["fs_state"] == "2" and not sample["failed"],
            "resident confirmation readback failed; do not retry")
    return sample
