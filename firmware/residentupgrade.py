"""Check, prepare, apply, resume or verify a resident A boot upgrade on the installed root."""
import argparse
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm

from kernel import trial
from kernel.mtk import require
from . import (backup, install, migrate, mtdpolicy, persistusb, resident, residentaccept,
               residentstate, residentusb, upgrade)
from .sim import migration

SOURCE_LABEL = "resident-a-1"
_REQUIRED = {"network", "firewall", "system"}
_DIFFERENT = "resident confirmed, configuration differs"
_HOSTS_LIMIT = 64 << 10
_STATUS = 'Do not retry. Inspect with python3 -Bu -m firmware.resident status "$KEY" "$LABEL"'
_INPUT_ERRORS = (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError,
                 EOFError, zlib.error, struct.error, LookupError, InvalidSignature,
                 UnsupportedAlgorithm, RuntimeError)


class _Rejected(ValueError):
    """A fixed diagnostic safe to print without disclosing private inputs."""


def checked_pair(key):
    """Verify both local packages under the caller's single resident lock."""
    source = residentusb.INITIAL_KEY
    if not isinstance(key, str) or not residentusb.KEY.fullmatch(key) or key == source:
        raise _Rejected("expected a new resident kernel digest")

    # backup.verify prints a partial PASS. External validators can also emit
    # private paths on stderr, independently of Python's redirected streams.
    with open(os.devnull, "w") as quiet, os.fdopen(os.dup(2), "wb") as saved:
        stage = "original recovery materials"
        try:
            os.dup2(quiet.fileno(), 2)
            upgrade.directory(backup.ORIGINAL)
            with redirect_stdout(quiet):
                install.recovery_manifest()

            stage = "verified resident source"
            parent = residentstate.label_dir(source, SOURCE_LABEL)
            directory = residentstate.latest(parent)
            require(directory == parent / "2", "unexpected resident attempt")
            state = residentstate.load(directory, source)
            require(state["phase"] == "verified", "unverified resident attempt")
            # latest checks known_hosts only when present. Never learn a new pin.
            residentusb._pinned(parent / "known_hosts")

            stage = "source package and saved copy"
            old = resident._package(source)
            resident._check_copy(directory, old)
            stage = "target package"
            new = resident._package(key)
            stage = "matching installation and root volume"
            require(old.parts == new.parts and old.volume == new.volume,
                    "resident root or installation changed")
            stage = "matching MTD permissions"
            mtdpolicy.compare(old.policy, new.policy)
        except _INPUT_ERRORS as error:
            raise _Rejected(f"{stage} check failed ({type(error).__name__})") from None
        finally:
            os.dup2(saved.fileno(), 2)

    if old.boot == new.boot:
        raise _Rejected("target boot matches the accepted resident boot")
    return directory, state, old, new


def check(key):
    with resident.exclusive():
        _, _, _, new = checked_pair(key)
        print("PASS: resident boot upgrade")
        print(f"KERNEL_SHA256={new.key}")
        print(f"BOOT_SHA256={hashlib.sha256(new.boot).hexdigest()}")
        print("OFFLINE ONLY")


def _reader(dev, hosts, boot_id):
    require(persistusb.BOOT_ID.fullmatch(boot_id), "invalid config boot ID")
    head = persistusb._head(boot_id)

    def run(script, *, binary=False, timeout=30):
        # Binary SSH preserves the exact export bytes, including line endings.
        result = residentusb.remote(dev, hosts, head + script, timeout=timeout,
                                    data=b"" if binary else None)
        require(result.returncode == 0, "resident USB command failed")
        return result.stdout

    return run


class _ConfigError(ValueError):
    """A successful read found uncommitted, unsafe or missing configuration."""


def _exports(run):
    if run("uci changes") != "":
        raise _ConfigError("uncommitted UCI changes")
    digests = {}
    for name in sorted(migrate.CONFIGS):
        state = run(migration.probe(name)).strip()
        if state == "absent":
            continue
        if state != "file":
            raise _ConfigError("unsafe UCI config")
        data = run(f"uci export {name}", binary=True)
        if not data:
            raise _ConfigError("empty UCI export")
        digests[name] = hashlib.sha256(data).hexdigest()
    if not _REQUIRED <= digests.keys():
        raise _ConfigError("missing required UCI configs")
    return digests


def _uci_bytes(exports):
    return (json.dumps(exports, sort_keys=True, separators=(",", ":")) + "\n").encode()


def capture_config(dev, hosts, boot_id, directory):
    """Keep raw files only in a temporary subdirectory of the private stage."""
    run = _reader(dev, hosts, boot_id)
    bundle = directory / "config.tar.gz"
    with tempfile.TemporaryDirectory(dir=mtdpolicy.private_dir(directory)) as tmp:
        configs = Path(tmp)
        try:
            before = _exports(run)
            names = migration.collect(run, configs)
            require(set(names) == before.keys() and _exports(run) == before,
                    "configuration changed during capture")
        except _ConfigError as error:
            raise _Rejected(str(error)) from None
        except _INPUT_ERRORS as error:
            # The collector may include arbitrary remote probe output in its error.
            raise _Rejected(f"configuration capture failed ({type(error).__name__})") from None
        migrate.backup(configs, bundle)
        require(migration.load_bundle(bundle) == migrate.collect(configs),
                "configuration backup differs from staged files")
    migrate.write_output(directory / "uci.json", _uci_bytes(before))
    return before


def _paths(key, label):
    parent = residentstate.label_dir(key, label)
    require(label != SOURCE_LABEL, "cannot reuse the source label")
    return parent, resident.RESIDENT / ("upgrade-" + label)


def _hosts(path):
    residentusb._pinned(path)
    return upgrade.read(path, _HOSTS_LIMIT)


def _ready(stage):
    rows = []
    for name, limit in ((upgrade.BOOT, upgrade.LIMITS[upgrade.BOOT] - 1),
                        ("config.tar.gz", migrate.MAX_ARCHIVE), ("uci.json", 4096),
                        ("known_hosts", _HOSTS_LIMIT)):
        with upgrade.regular(stage / name, limit) as stream:
            info = os.fstat(stream.fileno())
            require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                    "unsafe upgrade stage file permissions")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        rows.append(f"{digest}  {name}\n")
    return "".join(rows).encode("ascii")


def load_prepared(key, label):
    """Revalidate a complete stage under the caller's lock, without contacting USB."""
    source, state, old, new = checked_pair(key)
    _, stage = _paths(key, label)
    resident._check_copy(mtdpolicy.private_dir(stage), new)
    ready = _ready(stage)
    require(upgrade.read(stage / "ready", len(ready)) == ready, "upgrade stage changed")
    pin = _hosts(source.parent / "known_hosts")
    require(_hosts(stage / "known_hosts") == pin, "prepared SSH pin changed")
    files = migration.load_bundle(stage / "config.tar.gz")
    raw = upgrade.read(stage / "uci.json", 4096)
    exports = json.loads(raw)
    require(type(exports) is dict and _REQUIRED <= exports.keys()
            and {migration.config_name(name) for name in exports} == files.keys()
            and all(type(value) is str and residentusb.KEY.fullmatch(value)
                    for value in exports.values())
            and _uci_bytes(exports) == raw, "invalid prepared UCI digests")
    return state, old, new, pin, exports


def _source_boot(dev, hosts, state):
    sample = residentusb.observe(dev, hosts)
    residentaccept._check(state, sample, old=False)
    require(residentusb.is_confirmed(sample), "expected confirmed source A")
    return sample["boot_id"], sample["key"], sample["ctrl"]


# The signed root has BusyBox ls but no stat. Pair the directory inode with
# the tmpfs mount ID and refuse mounts hiding the directory or its contents.
_UPLOAD_TMP = r"""
set -f
dir=/tmp/rg500l-upgrade
file=boot-verified.img
test ! -L /tmp
mount_id=$(awk -v dir="$dir" '
    $5 == "/tmp" { n++; if ($(NF-2) == "tmpfs") id = $1 }
    $5 == dir || index($5, dir "/") == 1 { bad = 1 }
    END { if (n != 1 || !id || bad) exit 1; print id }
' /proc/self/mountinfo)
"""

_UPLOAD_ENTER = r"""
test ! -L "$dir"
cd "$dir"
test . -ef "$dir"
meta=$(ls -ildn .)
set -- $meta
test "$2" = drwx------
test "$4" = 0
identity=$mount_id:$1
"""

_UPLOAD_CREATE = "# rg500l-upload-create\n" + _UPLOAD_TMP + r"""
space=$(df -Pk /tmp)
printf '%s\n' "$space" | awk '
    $6 == "/tmp" && $4 ~ /^[0-9]+$/ && $4 + 0 > 49152 { ok = 1 }
    END { if (!ok) exit 1 }
'
umask 077
mkdir -m 0700 "$dir"
""" + _UPLOAD_ENTER + 'printf "%s\\n" "$identity"\n'

_UPLOAD_INSPECT = _UPLOAD_TMP + _UPLOAD_ENTER + r"""
test "$identity" = "$expected"
test ! -L "$file"
size=
if test -e "$file"; then
    test -f "$file"
    meta=$(ls -ildn "$file")
    set -- $meta
    case "$2" in -*) ;; *) exit 1 ;; esac
    test "$3" = 1
    size=$6
fi
"""

_UPLOAD_POLL = r"""
if test -z "$size"; then
    echo absent
elif test "$size" = "$want"; then
    sum=$(sha256sum "$file")
    test "$(ls -ildn "$file")" = "$meta"
    printf 'file %s %s\n' "$size" "${sum%% *}"
else
    printf 'file %s\n' "$size"
fi
"""

# Unlink only relative to the checked working directory. Never follow a
# replacement path, recurse, or remove other entries in the upload directory.
_UPLOAD_CLEANUP = r"""
if test -n "$size"; then
    test "$(ls -ildn "$file")" = "$meta"
    test ! -L "$dir"
    test . -ef "$dir"
    rm "$file"
fi
test ! -L "$dir"
test . -ef "$dir"
rmdir "$dir"
"""


def _upload(dev, hosts, boot_id, boot):
    size = len(boot)
    require(0 < size < 32 << 20, "invalid resident boot size")
    match = f"file {size} {hashlib.sha256(boot).hexdigest()}\n"
    run = _reader(dev, hosts, boot_id)
    identity = run(_UPLOAD_CREATE)
    require(re.fullmatch(r"[1-9][0-9]{0,9}:[1-9][0-9]{0,19}\n", identity),
            "invalid upload directory identity")
    inspect = "expected=" + identity + _UPLOAD_INSPECT
    poll = "# rg500l-upload-poll\n" + inspect + f"want={size}\n" + _UPLOAD_POLL
    cleanup = "# rg500l-upload-cleanup\n" + inspect + _UPLOAD_CLEANUP
    try:
        deadline = time.monotonic() + 300
        print("请进入 LuCI 的 RG500L 常驻升级页面，刷新并上传本次签名镜像。", flush=True)
        while (remaining := deadline - time.monotonic()) > 0:
            reply = run(poll, timeout=min(30, remaining))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if reply == match:
                return
            if reply != "absent\n":
                partial = re.fullmatch(r"file (0|[1-9][0-9]{0,19})\n", reply)
                if not partial or int(partial[1]) >= size:
                    raise _Rejected("LuCI upload size or SHA-256 mismatch")
            time.sleep(min(3, remaining))
        raise _Rejected("LuCI upload timed out")
    finally:
        require(run(cleanup) == "", "unexpected upload cleanup response")


def prepare(key, label, *, from_luci=False):
    with resident.exclusive():
        source, state, _, new = checked_pair(key)
        parent, stage = _paths(key, label)
        require(not os.path.lexists(parent), "upgrade label already used")
        original = source.parent / "known_hosts"
        pin = _hosts(original)
        stage.mkdir(mode=0o700)
        resident._pin(mtdpolicy.private_dir(stage), new)
        hosts = stage / "known_hosts"
        migrate.write_output(hosts, pin)

        dev = residentaccept._link()
        require(_hosts(original) == pin == _hosts(hosts), "source SSH pin changed")
        before = _source_boot(dev, hosts, state)
        if from_luci:
            _upload(dev, hosts, before[0], new.boot)
            require(_hosts(original) == pin == _hosts(hosts), "source SSH pin changed")
        capture_config(dev, hosts, before[0], stage)
        require(_source_boot(dev, hosts, state) == before, "source A changed during preparation")
        require(_hosts(original) == pin == _hosts(hosts), "source SSH pin changed")
        require(not os.path.lexists(parent), "upgrade label already used")
        migrate.write_output(stage / "ready", _ready(stage))
        print("PREPARED: configuration saved, no flash write")


def _unused(parent):
    if os.path.lexists(parent):
        raise _Rejected("Upgrade label already in use. " + _STATUS)


_RETURNB_STARTED = "returnb-started"
_RETURNB_VERIFIED = "returnb-verified"
_RETURNB_CTRL = "0e0101000f000100"


def _returnb_marks():
    marks = set()
    for stage in resident.RESIDENT.iterdir():
        if stage.name.startswith("upgrade-"):
            for entry in mtdpolicy.private_dir(stage).iterdir():
                if entry.name in (_RETURNB_STARTED, _RETURNB_VERIFIED):
                    marks.add(entry)
    return marks


def _returnb_digest(key, label, start, ctrl):
    # LK may advance only the active B counter. Keep A's count and both success bits.
    require(persistusb.BOOT_ID.fullmatch(start.decode("ascii")) and trial.is_confirmed_b(ctrl)
            and ctrl[:8] == _RETURNB_CTRL[:8], "unexpected maintenance boot")
    return hashlib.sha256(b"returnb-v1\0" + b"\0".join(
        (key.encode(), label.encode(), start, ctrl.encode()))).digest()


def _check_record(path, size):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == size,
            "invalid maintenance record")


def _returnb_record(stage):
    marks = _returnb_marks()
    if not marks:
        return None
    started, verified = stage / _RETURNB_STARTED, stage / _RETURNB_VERIFIED
    if marks != {started, verified}:
        raise _Rejected("Missing or conflicting return-to-B evidence. Do not retry.")
    _check_record(started, 0)
    _check_record(verified, 32)
    return upgrade.read(verified, 32)


def apply(key, label, *, write=False):
    """Require a separately confirmed B boot. Never switch to B here."""
    with resident.exclusive():
        state, old, new, pin, _ = load_prepared(key, label)
        parent, stage = _paths(key, label)
        _unused(parent)
        evidence = _returnb_record(stage)
        try:
            # The installed A still has the source boot and a used data volume.
            checked = resident._preflight(old, state)
            require(_returnb_record(stage) == evidence, "maintenance evidence changed")
            if evidence is not None:
                require(evidence == _returnb_digest(key, label, *checked[:2]),
                        "different maintenance boot")
        except _INPUT_ERRORS as error:
            raise _Rejected(f"confirmed B and installed A preflight failed "
                            f"({type(error).__name__})") from None
        _unused(parent)
        if not write:
            print("READY: upgrade preflight only")
            return

        step = "creating the upgrade attempt"
        try:
            directory = residentstate.create(parent)
            with residentstate.record_failure(directory, "upgrade"):
                step = "pinning the SSH identity and candidate"
                hosts = parent / "known_hosts"
                migrate.write_output(hosts, pin)
                resident._pin(directory, new)
                require(_hosts(hosts) == pin, "upgrade SSH pin changed")
                step = "updating boot A or verifying the pending boot"
                try:
                    resident._launch(directory, new, checked, reuse=False)
                except ValueError:
                    # Keep device responses out of the saved failure record too.
                    raise ValueError("resident upgrade launch failed") from None
        except (*_INPUT_ERRORS, KeyboardInterrupt) as error:
            raise _Rejected(f"Stopped while {step} ({type(error).__name__}). " + _STATUS) from None


_RESUME = "upgrade-resume"


def _resume_origin(key, label, new, pin):
    """Bind the unused first pending boot to its own maintenance B, never the next B."""
    parent, stage = _paths(key, label)
    first = parent / "1"
    state = residentstate.load(first, key)
    require(state["phase"] == "pending" and not state["original_hostname"]
            and not state["target_hostname"]
            and not any(os.path.lexists(first / name) for name in ("confirm-started", "reboot-started"))
            and not any(p.name.startswith(("failure-confirm-", "failure-reboot-"))
                        for p in first.iterdir()), "first upgrade attempt already consumed")
    resident._check_copy(first, new)
    require(_hosts(parent / "known_hosts") == pin, "upgrade SSH pin changed")
    evidence = _returnb_record(stage)
    if evidence is not None:
        require(evidence == _returnb_digest(key, label, state["b_boot_id"].encode(), state["b_ctrl"]),
                "different original maintenance boot")
    ready = upgrade.read(stage / "ready", 4096)
    origin = hashlib.sha256(b"upgrade-resume-v1\0" + b"\0".join((
        label.encode(), json.dumps(state, sort_keys=True).encode(), ready, evidence or b""))).digest()
    return state, origin


def _fallback_boot(previous, boot_id, ctrl):
    require(persistusb.BOOT_ID.fullmatch(boot_id)
            and boot_id not in (previous["b_boot_id"], previous["a_boot_id"])
            and trial.is_confirmed_b(ctrl) and ctrl[4:6] == "00",
            "expected a new confirmed B boot with unconfirmed A")


def _resume_digest(previous, origin, state):
    # The A control changes at confirmation. Both trial boot IDs and B control are immutable.
    _fallback_boot(previous, state["b_boot_id"], state["b_ctrl"])
    require(state["a_boot_id"] and state["a_boot_id"] not in
            (previous["a_boot_id"], previous["b_boot_id"]), "reused upgrade boot ID")
    return hashlib.sha256(origin + b"\0".join(state[name].encode() for name in
                          ("b_boot_id", "b_ctrl", "a_boot_id"))).digest()


def resume(key, label):
    """Start exactly one new trial of the installed upgrade, without writing firmware."""
    with resident.exclusive():
        parent, _ = _paths(key, label)
        first = parent / "1"
        require(residentstate.latest(parent) == first, "upgrade already resumed")
        prepared = load_prepared(key, label)
        _, _, new, pin, _ = prepared
        previous, origin = _resume_origin(key, label, new, pin)
        checked = resident._preflight(new, previous)
        _fallback_boot(previous, checked[0].decode("ascii"), checked[1])
        require(load_prepared(key, label) == prepared
                and _resume_origin(key, label, new, pin) == (previous, origin),
                "upgrade records changed during preflight")

        directory = residentstate.create(parent, first)
        with residentstate.record_failure(directory, "upgrade-resume"):
            try:
                resident._pin(directory, new)
                require(_hosts(parent / "known_hosts") == pin, "upgrade SSH pin changed")
                # Only announce READY after the new pending boot has its own durable receipt.
                with redirect_stdout(StringIO()) as output:
                    resident._launch(directory, new, checked, reuse=True)
                state = residentstate.load(directory, key)
                require(state["phase"] == "pending" and not state["original_hostname"]
                        and (state["b_boot_id"].encode(), state["b_ctrl"]) == checked[:2]
                        and _hosts(parent / "known_hosts") == pin,
                        "resumed upgrade boot changed")
                migrate.write_output(directory / _RESUME, _resume_digest(previous, origin, state))
            except (*_INPUT_ERRORS, KeyboardInterrupt) as error:
                raise _Rejected(f"Stopped during upgrade resume ({type(error).__name__}). "
                                + _STATUS) from None
        print(output.getvalue(), end="", flush=True)


def _verify_config(dev, hosts, boot_id, original, expected):
    try:
        residentaccept._readback(dev, hosts, boot_id, original, runtime=True)
    except ValueError as error:
        # A rejected SSH identity is also a ValueError, not a config comparison.
        if str(error) != "resident hostname mismatch, stopping further changes":
            raise
        raise _Rejected(_DIFFERENT) from None
    run = _reader(dev, hosts, boot_id)
    try:
        current = _exports(run)
    except _ConfigError:
        raise _Rejected(_DIFFERENT) from None
    if current != expected or run("uci changes") != "":
        raise _Rejected(_DIFFERENT)


def verify(key, label):
    with resident.exclusive():
        _, _, new, pin, exports = load_prepared(key, label)
        parent = residentstate.label_dir(key, label)
        hosts = parent / "known_hosts"
        with resident._attempt(key, label, "upgrade-verify") as (directory, state, package):
            require(package == new and _hosts(hosts) == pin,
                    "upgrade candidate or SSH identity changed")
            if directory != parent / "1":
                require(directory == parent / "2", "unexpected upgrade attempt")
                previous, origin = _resume_origin(key, label, new, pin)
                receipt = directory / _RESUME
                _check_record(receipt, 32)
                require(upgrade.read(receipt, 32) == _resume_digest(previous, origin, state),
                        "upgrade resume evidence changed")
                _check_record(directory / "confirm-started", 0)
            phase = state["phase"]
            if phase == "verified":
                # The journal advances before hostname restoration. Never repeat it.
                dev = residentaccept._link()
                sample = residentusb.observe(dev, hosts)
                boot_id = sample["boot_id"]
            elif phase == "confirmed" or (phase == "pending" and state["original_hostname"]
                                          and state["target_hostname"]):
                dev, used, boot_id = residentaccept.verify(
                    directory, state, package.policy, resident.probe, residentstate.publish)
                require(used == hosts and _hosts(hosts) == pin, "upgrade SSH identity changed")
                sample = residentusb.observe(dev, hosts)
            else:
                raise _Rejected("No recorded manual confirmation. " + _STATUS)

            residentaccept._check(state, sample, old=False)
            require(sample["boot_id"] == boot_id and sample["key"] == key
                    and sample["state"] == "confirmed" and residentusb.is_confirmed(sample),
                    "expected the same confirmed upgrade boot")
            _verify_config(dev, hosts, boot_id, state["original_hostname"], exports)
            require(_hosts(hosts) == pin, "upgrade SSH identity changed")
        print("PASS: resident upgrade verified, configuration preserved")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("check", allow_abbrev=False, help="verify a boot upgrade offline")
    sub.add_argument("key", metavar="KEY")
    sub = commands.add_parser("prepare", allow_abbrev=False, help="save source A configuration")
    sub.add_argument("key", metavar="KEY")
    sub.add_argument("label", metavar="LABEL")
    sub.add_argument("--from-luci", action="store_true", help="wait for a matching LuCI upload")
    sub = commands.add_parser("apply", allow_abbrev=False,
                              help="preflight from confirmed B with independent recovery available")
    sub.add_argument("key", metavar="KEY")
    sub.add_argument("label", metavar="LABEL")
    sub.add_argument("--write-boot-and-reboot", action="store_true",
                     help="write only boot A and reboot once for manual confirmation")
    sub = commands.add_parser("resume", allow_abbrev=False,
                              help="retry the installed pending upgrade once after fallback to B")
    sub.add_argument("key", metavar="KEY")
    sub.add_argument("label", metavar="LABEL")
    sub.add_argument("--reuse-boot-and-reboot", action="store_true", required=True,
                     help="reuse boot A and reboot once for separate manual confirmation")
    sub = commands.add_parser("verify", allow_abbrev=False,
                              help="verify the confirmed reboot and preserved configuration")
    sub.add_argument("key", metavar="KEY")
    sub.add_argument("label", metavar="LABEL")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            check(args.key)
        elif args.command == "prepare":
            prepare(args.key, args.label, from_luci=args.from_luci)
        elif args.command == "apply":
            apply(args.key, args.label, write=args.write_boot_and_reboot)
        elif args.command == "resume":
            resume(args.key, args.label)
        else:
            verify(args.key, args.label)
    except (*_INPUT_ERRORS, KeyboardInterrupt) as error:
        if isinstance(error, _Rejected):
            reason = str(error)
        else:
            step = {"check": "offline package verification",
                    "prepare": "source A identity or configuration preparation",
                    "apply": "prepared upgrade record verification",
                    "resume": "upgrade records or confirmed B reuse preflight",
                    "verify": "upgrade attempt, confirmed boot or configuration check"}[args.command]
            reason = f"{step} failed ({type(error).__name__})"
            if args.command == "verify":
                reason += ". " + _STATUS
        print("STOP: " + reason, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
