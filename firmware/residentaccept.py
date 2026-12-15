"""One-shot A confirmation and configuration acceptance under the resident lock."""
import os
import shlex

from kernel.mtk import require
from . import persistusb, residentstate, residentusb


def _hosts(directory):
    require(directory == residentstate.latest(directory.parent), "stale resident attempt")
    return directory.parent / "known_hosts"


def _link():
    dev = persistusb._usb_link()
    if dev is None:
        raise ConnectionError("resident USB management unavailable")
    return dev


def _once(directory, name):
    # The marker survives an ambiguous SSH result, or a host process dying
    # between issuing the command and publishing its result.
    try:
        os.close(os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        raise ValueError("resident operation already started; do not retry") from None
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _check(state, sample, *, old):
    same = sample["boot_id"] == state["a_boot_id"]
    require(old is None or old == same, "unexpected resident boot, check reboot status")
    require(sample["key"] == state["key"] and sample["boot_id"] != state["b_boot_id"]
            and sample["fs_state"] == "2" and not sample["failed"],
            "resident candidate or overlay mismatch")
    if sample["state"] == "legacy":
        require(not same and state["key"] == residentusb.INITIAL_KEY
                and state["phase"] in ("confirmed", "verified"),
                "first resident boot requires a recorded confirmation and a new boot")
    else:
        require(sample["state"] == ("pending" if same else "confirmed"),
                "resident startup marker mismatch")


def _confirmed(directory, state, sample, publish, *, old=None):
    # The pending startup marker only changes on the next boot. Keep the
    # original boot ID in the journal even when recovering after a disconnect.
    _check(state, sample, old=old)
    require(residentusb.is_confirmed(sample), "A confirmation not established. Do not retry")
    if state["phase"] == "pending":
        state = state | dict(phase="confirmed", ctrl=residentusb.CONFIRMED)
        publish(directory, state)
    return state


def _head(boot_id):
    return persistusb._head(boot_id) + """\
test "$(readlink /overlay/.fs_state)" = 2
test ! -e /tmp/rg500l-confirm-failed
test ! -L /tmp/rg500l-confirm-failed
"""


# Keep the status of uci itself and preserve trailing newlines in substitutions.
CLEAN = """
clean() {
    changes=$(uci changes system && printf .) || exit 1
    test "$changes" = . || return 42
}
"""
GET = "uci get 'system.@system[0].hostname'\n"
GUARD = CLEAN + r"""
guard() {
    current=$(uci get 'system.@system[0].hostname' && printf .) || exit 1
    test "$current" = "$(printf '%s\n.' "$1")" || return 42
    if test "$#" = 2; then
        running=$(cat /proc/sys/kernel/hostname) || exit 1
        test "$running" = "$2" || return 42
    fi
    clean
}
"""


def _target(original):
    require(residentstate.HOST.fullmatch(original), "invalid original system hostname")
    return "RG500L-A1" if original == "RG500L-A" else "RG500L-A"


def _saved(state):
    require(state["phase"] in ("pending", "confirmed") and state["original_hostname"]
            and state["target_hostname"] == _target(state["original_hostname"]),
            "missing resident confirmation record")


def _readback(dev, hosts, boot_id, target, *, runtime=False):
    script = _head(boot_id) + GET
    if runtime:
        script += "cat /proc/sys/kernel/hostname\n"
    result = residentusb.remote(dev, hosts, script)
    require(result.returncode == 0 and result.stdout == (target + "\n") * (2 if runtime else 1),
            "resident hostname mismatch, stopping further changes")


def _change(dev, hosts, boot_id, before, after, *, restore=False):
    # Stage privately. The normal UCI view must still be clean and unchanged
    # immediately before commit, including edits made while we staged our own.
    old, new = shlex.quote(before), shlex.quote(after)
    guard = f"guard {old} {old}\n" if restore else f"guard {old}\n"
    script = _head(boot_id) + GUARD + """\
umask 077
stage=$(mktemp -d /tmp/rg500l-uci.XXXXXXXX)
trap 'rm -f "$stage/system"; rmdir "$stage"' EXIT
"""
    option = shlex.quote("system.@system[0].hostname=" + after)
    script += guard + f'uci -t "$stage" set {option}\n'
    if not restore:
        script += ('read -r uptime idle </proc/uptime\n'
                   f'test "${{uptime%%.*}}" -lt {persistusb.WINDOW}\n')
    script += guard + 'uci -t "$stage" commit system\nsync\n'
    # Only a pre-commit conflict may be reported as a skipped restore.
    if restore:
        script += (f"guard {new} {old} || exit 1\n/etc/init.d/system reload\n"
                   f"guard {new} {new} || exit 1\n")
    else:
        script += f"guard {new} || exit 1\n"
    result = residentusb.remote(dev, hosts, script)
    if restore and result.returncode == 42:
        print("system 配置已被更改，停止恢复主机名，请核对当前配置", flush=True)
        return
    require(result.returncode == 0, "system changed or hostname update failed; do not retry")


def _disconnected(directory, state, hosts, publish):
    """Reconcile once, read-only. Only the operator can request another reboot."""
    try:
        dev = _link()
        sample = residentusb.observe(dev, hosts)
        state = _confirmed(directory, state, sample, publish)
        _readback(dev, hosts, sample["boot_id"], state["target_hostname"])
    except ConnectionError:
        if state["phase"] != "confirmed":
            raise ValueError("confirmation outcome unknown; use status or verify, never retry") from None
    print("已确认，正常重启待核实", flush=True)


def _reboot(directory, state, dev, hosts, publish):
    script = (_head(state["a_boot_id"]) + GUARD
              + f'guard {shlex.quote(state["target_hostname"])}\nreboot\n')
    try:
        result = residentusb.remote(dev, hosts, script)
    except ConnectionError:
        return _disconnected(directory, state, hosts, publish)
    require(result.returncode == 0, "A confirmed but normal reboot failed. Check status")
    print("已确认，已请求正常重启，待 verify 核实", flush=True)


def confirm(directory, state, helper, publish):
    """Consume one pending attempt, with the helper already verified by the caller."""
    hosts = _hosts(directory)
    require(state["phase"] == "pending" and state["ctrl"] in residentusb.PENDING
            and not state["original_hostname"] and not state["target_hostname"],
            "expected an unused pending A boot")
    require(isinstance(helper, bytes) and 0 < len(helper) <= 1 << 20, "missing confirmation helper")
    _once(directory, "confirm-started")
    dev = _link()
    sample = residentusb.observe(dev, hosts)
    _check(state, sample, old=True)
    require(sample["ctrl"] == state["ctrl"] and 0 <= sample["uptime"] < persistusb.WINDOW,
            "pending boot changed or window expired")
    boot_id = state["a_boot_id"]
    result = residentusb.remote(dev, hosts, _head(boot_id) + CLEAN + "clean\n" + GET)
    require(result.returncode == 0 and result.stdout.endswith("\n"),
            "cannot read hostname or system has pending changes")
    original = result.stdout[:-1]
    target = _target(original)
    state = state | dict(original_hostname=original, target_hostname=target)
    publish(directory, state)
    try:
        _change(dev, hosts, boot_id, original, target)
        sample = residentusb.confirm_once(dev, hosts, boot_id, state["key"], state["ctrl"], helper)
    except ConnectionError:
        return _disconnected(directory, state, hosts, publish)
    state = _confirmed(directory, state, sample, publish, old=True)
    _reboot(directory, state, dev, hosts, publish)


def reboot(directory, state, publish):
    """Explicit operator request only, once, on the still-running original A boot."""
    _saved(state)
    hosts = _hosts(directory)
    dev = _link()
    state = _confirmed(directory, state, residentusb.observe(dev, hosts), publish, old=True)
    _once(directory, "reboot-started")
    _reboot(directory, state, dev, hosts, publish)


def verify(directory, state, policy, probe, publish):
    """Accept the new boot before restoring the hostname. Never issue a reboot."""
    _saved(state)
    hosts = _hosts(directory)
    dev, sample = probe(state["key"], policy, directory, confirmed=True)
    state = _confirmed(directory, state, sample, publish, old=False)
    boot_id = sample["boot_id"]
    target = state["target_hostname"]
    _readback(dev, hosts, boot_id, target, runtime=True)
    publish(directory, state | dict(phase="verified"))
    print("常驻验收通过，重启后 A 槽已确认，主机名已保留", flush=True)
    original = state["original_hostname"]
    try:
        _change(dev, hosts, boot_id, target, original, restore=True)
    except ConnectionError:
        # A lost reload reply must never cause another commit or reload.
        dev = _link()
        current = residentusb.observe(dev, hosts)
        _check(state, current, old=False)
        require(current["boot_id"] == boot_id and residentusb.is_confirmed(current),
                "resident boot changed during restore")
        _readback(dev, hosts, boot_id, original, runtime=True)
    return dev, hosts, boot_id
