"""Private, ordered resident attempts. Call under resident.exclusive()."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from kernel import trial
from kernel.mtk import require
from . import WORK, mtdpolicy, persistusb, residentusb, upgrade

FIELDS = {"key", "b_boot_id", "a_boot_id", "b_ctrl", "ctrl",
          "original_hostname", "target_hostname", "phase"}
PHASES = ("prepared", "pending", "confirmed", "verified")
LABEL = re.compile("[a-z0-9][a-z0-9-]{0,47}")
_HOST_LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
HOST = re.compile(rf"(?=.{{1,64}}\Z){_HOST_LABEL}(?:\.{_HOST_LABEL})*")


def label_dir(key, label):
    require(residentusb.KEY.fullmatch(key) and LABEL.fullmatch(label),
            "invalid kernel digest or label")
    return mtdpolicy.private_dir(WORK / "log") / label


def latest(parent):
    entries = list(mtdpolicy.private_dir(parent).iterdir())
    hosts = parent / "known_hosts"
    if hosts in entries:
        residentusb._pinned(hosts)
        entries.remove(hosts)
    require(entries and {p.name for p in entries} == {str(i + 1) for i in range(len(entries))},
            "missing or unexpected resident attempt")
    for path in entries:
        mtdpolicy.private_dir(path)
    return parent / str(len(entries))


def create(parent, previous=None):
    if previous is None:
        parent.mkdir(mode=0o700)
        number = 1
    else:
        require(previous == latest(parent), "resident attempt changed")
        number = int(previous.name) + 1
    directory = mtdpolicy.private_dir(parent) / str(number)
    directory.mkdir(mode=0o700)
    return mtdpolicy.private_dir(directory)


def check(state, key):
    require(type(state) is dict and state.keys() == FIELDS
            and all(type(v) is str for v in state.values())
            and state["key"] == key and residentusb.KEY.fullmatch(key)
            and state["phase"] in PHASES and trial.is_confirmed_b(state["b_ctrl"])
            and persistusb.BOOT_ID.fullmatch(state["b_boot_id"]), "invalid resident state")
    phase = state["phase"]
    original, target = state["original_hostname"], state["target_hostname"]
    if phase == "prepared":
        require(not (state["a_boot_id"] or original or target) and state["ctrl"] == trial.TRY_A,
                "invalid prepared state")
        return
    require(persistusb.BOOT_ID.fullmatch(state["a_boot_id"])
            and state["a_boot_id"] != state["b_boot_id"], "invalid resident A boot")
    if phase == "pending":
        require(state["ctrl"] in residentusb.PENDING, "invalid pending control")
        if not original and not target:
            return
    else:
        require(state["ctrl"] == residentusb.CONFIRMED, "invalid confirmed control")
    require(HOST.fullmatch(original)
            and target == ("RG500L-A1" if original == "RG500L-A" else "RG500L-A"),
            "invalid saved hostname pair")


def _state_object(pairs):
    require(len(pairs) == len(FIELDS), "invalid resident state fields")
    return dict(pairs)


def load(directory, key):
    path = mtdpolicy.private_dir(directory) / "state.json"
    with upgrade.regular(path, 4096) as stream:
        info = os.fstat(stream.fileno())
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                "unsafe resident state permissions")
        state = json.load(stream, object_pairs_hook=_state_object)
    check(state, key)
    return state


def publish(directory, state):
    """Only advance a completed phase, or save the pending hostname pair once."""
    check(state, state["key"])
    path = mtdpolicy.private_dir(directory) / "state.json"
    if state["phase"] == "prepared":
        require(not os.path.lexists(path), "resident attempt already prepared")
    else:
        old = load(directory, state["key"])
        if old["phase"] == "prepared":
            changes = dict(phase="pending", a_boot_id=state["a_boot_id"], ctrl=state["ctrl"])
        elif old["phase"] == "pending" and not old["original_hostname"]:
            require(state["original_hostname"], "missing hostname before confirmation")
            changes = dict(original_hostname=state["original_hostname"],
                           target_hostname=state["target_hostname"])
        elif old["phase"] == "pending":
            changes = dict(phase="confirmed", ctrl=residentusb.CONFIRMED)
        else:
            require(old["phase"] == "confirmed", "resident attempt already verified")
            changes = dict(phase="verified")
        require(state == old | changes, "out-of-order resident state")
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        tmp = Path(folder) / path.name
        with tmp.open("x") as out:
            json.dump(state, out, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def reason(error):
    # Transport exceptions can include commands, remote output or device IDs.
    if type(error) is not ValueError:
        return type(error).__name__
    message = str(error)
    if message.startswith(("device command failed:", "boot control mirrors:")):
        return message.partition(":")[0]
    return message


@contextmanager
def record_failure(directory, command):
    try:
        yield
    except BaseException as error:
        if command == "status":
            print("UNKNOWN: could not establish resident or fallback state", flush=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix="failure-" + command + "-",
                                         mode="w", delete=False) as out:
            out.write(reason(error) + "\n")
        raise
