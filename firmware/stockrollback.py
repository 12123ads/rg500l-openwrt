"""Valid A-trial state and temporary protection for the confirmed B boot.

This module is offline policy only.  It does not write NAND, create an overlay
on a device, or sign anything.

The Preloader accepts A success ``0`` as an unconfirmed trial.  It boots A for
retry 5, advances to retry 6 on a WDT reset, and then selects B at retry 6.
That valid B state is still dangerous: the B manager's version-2 reconcile
sees A retry 6 and calls ``ab_fault`` (repair), which would copy the old B
kernel and root signature back into A.

The old port's protection for the current B is an init wrapper at
``/etc/init.d/rg-ab`` plus a root-owned marker.  The wrapper is transparent
when the marker is absent; with a valid marker it refuses start, boot, restart
and reload, so the original ``/rom/etc/init.d/rg-ab`` (and its
``download-check --after-boot`` -> ``rg-ab reconcile``) cannot run.  The
wrapper and marker are checked before A is written.  The original ROM service
and the B configuration remain untouched and recoverable.  Recovery must
atomically restore the saved original service over the overlay wrapper before
removing the marker; deleting the wrapper alone would only create a whiteout.

``install_script`` renders the bound, idempotent host-side installation step.
The generated shell writes only the wrapper, marker and saved original service;
it never writes A or any NAND partition image.
"""
import argparse
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import shlex
import stat

from kernel.mtk import require

TRIAL = "0f0500000e000100"
RETRY6 = "0f0600000e000100"
FALLBACK = "0e0600000f000100"
FALLBACK_WDT = "0e0600000f010100"
UPDATE_SLOTS = (3, 7)
B_SUCCESS = 6

ORIGINAL_SERVICE = "/rom/etc/init.d/rg-ab"
WRAPPER_SERVICE = "/etc/init.d/rg-ab"
WRAPPER_UPPER = "/overlay/upper/etc/init.d/rg-ab"
MARKER_PATH = "/overlay/rg500l-protect/active"
MARKER_DIR = str(PurePosixPath(MARKER_PATH).parent)
BACKUP_PATH = MARKER_DIR + "/rg-ab.original"
MARKER_TEXT = "stock-trial-protect v1"
MARKER_BYTES = (MARKER_TEXT + "\n").encode()
MARKER_SHA256 = hashlib.sha256(MARKER_BYTES).hexdigest()
WRAPPER_MODE = 0o755
MARKER_MODE = 0o600
MARKER_DIR_MODE = 0o700
ORIGINAL_MODE = 0o755
OWNER = 0
ORIGINAL_SERVICE_SHA256 = "9b394343c0407c500b7d47c7878c029a99fdef76c4d92ea9aeeabc0d70d0bafc"

TEMPLATE = """#!/bin/sh
# Temporary B boot protection. Generated offline by firmware.stockrollback.
# With no marker this is a transparent fallback to the original ROM service.
ORIGINAL=%(original)s
MARKER=%(marker)s
MARKER_DIR=%(marker_dir)s
OWNER=%(owner)s
MARKER_TEXT=%(marker_text)s

valid_marker() {
    [ ! -L "$MARKER_DIR" ] && [ -d "$MARKER_DIR" ] || return 1
    ls -ldn "$MARKER_DIR" 2>/dev/null |
        awk -v owner="$OWNER" 'NR == 1 && $1 == "drwx------" && $3 == owner { ok = 1 } END { exit !ok }' ||
        return 1
    [ ! -L "$MARKER" ] && [ -f "$MARKER" ] || return 1
    ls -ldn "$MARKER" 2>/dev/null |
        awk -v owner="$OWNER" 'NR == 1 && $1 == "-rw-------" && $3 == owner { ok = 1 } END { exit !ok }' ||
        return 1
    [ "$(cat "$MARKER")" = "$MARKER_TEXT" ]
}

if [ -e "$MARKER" ] || [ -L "$MARKER" ]; then
    valid_marker || {
        echo "RG-AB: invalid B protection marker" >&2
        exit 1
    }
    case "${1:-start}" in
        start|boot|restart|reload)
            echo "RG-AB: protected; automatic reconcile disabled" >&2
            exit 0
            ;;
    esac
fi
exec "$ORIGINAL" "$@"
"""


def parse(control):
    """Return the eight slot bytes of a lower-case hexadecimal control string."""
    require(type(control) is str and re.fullmatch(r"[0-9a-f]{16}", control),
            "invalid control string")
    return tuple(bytes.fromhex(control))


def _common(fields):
    require(fields[UPDATE_SLOTS[0]] == 0 and fields[UPDATE_SLOTS[1]] == 0,
            "preloader update bytes must stay zero")
    require(fields[B_SUCCESS] == 1, "B success must stay set")


def check_trial(control=TRIAL):
    """The valid host-written state for one unconfirmed A trial."""
    fields = parse(control)
    require(fields == (15, 5, 0, 0, 14, 0, 1, 0), "unexpected trial control")
    _common(fields)


def check_retry6(control=RETRY6):
    """A retry-5 WDT reset selects A again and advances it to retry 6."""
    fields = parse(control)
    require(fields == (15, 6, 0, 0, 14, 0, 1, 0), "unexpected retry-6 control")
    _common(fields)


def check_fallback(control=FALLBACK):
    """A reset at A retry 6 selects B with the valid B success bit."""
    fields = parse(control)
    require(fields[0] == 14 and fields[1] == 6 and fields[2] == 0,
            "unexpected fallback A slot")
    require(fields[4] == 15 and 0 <= fields[5] <= 6,
            "unexpected fallback B slot")
    _common(fields)


def wrapper(original=ORIGINAL_SERVICE, marker=MARKER_PATH, owner=OWNER):
    """Generate the temporary B init wrapper for the given absolute paths."""
    require(isinstance(original, str) and original.startswith("/")
            and isinstance(marker, str) and marker.startswith("/")
            and ".." not in PurePosixPath(original).parts
            and ".." not in PurePosixPath(marker).parts,
            "invalid protection paths")
    require(type(owner) is int and 0 <= owner <= 0xffffffff, "invalid owner")
    marker_dir = str(PurePosixPath(marker).parent)
    require(marker_dir != "/", "marker must be below root")
    return (TEMPLATE % {
        "original": shlex.quote(original),
        "marker": shlex.quote(marker),
        "marker_dir": shlex.quote(marker_dir),
        "owner": owner,
        "marker_text": shlex.quote(MARKER_TEXT),
    }).encode()


WRAPPER_BYTES = wrapper()
WRAPPER_SHA256 = hashlib.sha256(WRAPPER_BYTES).hexdigest()


def check_b_protection(wrapper_data=WRAPPER_BYTES, marker_data=MARKER_BYTES,
                       original_data=None):
    """Verify the exact wrapper, marker and original ROM service before A write."""
    require(type(wrapper_data) is bytes and type(marker_data) is bytes,
            "invalid protection data")
    require(hashlib.sha256(wrapper_data).hexdigest() == WRAPPER_SHA256,
            "unexpected B protection wrapper")
    require(marker_data == MARKER_BYTES, "unexpected B protection marker")
    require(type(original_data) is bytes, "original B service is required")
    require(hashlib.sha256(original_data).hexdigest() == ORIGINAL_SERVICE_SHA256,
            "unexpected original B service")


def _regular(path, mode, owner):
    info = os.lstat(path)
    require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode)
            and info.st_nlink == 1 and info.st_uid == owner
            and stat.S_IMODE(info.st_mode) == mode, f"unsafe protection file: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(stream.fileno())
        require(os.path.samestat(info, actual) and 0 < actual.st_size <= 8192,
                f"changed protection file: {path}")
        return stream.read(8192)


def check_b_files(wrapper_path=WRAPPER_SERVICE, marker_path=MARKER_PATH,
                  original_path=ORIGINAL_SERVICE, *, owner=OWNER):
    """Check the installed files, ownership and modes, then their exact bytes."""
    marker_dir = PurePosixPath(marker_path).parent
    info = os.lstat(marker_dir)
    require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
            and info.st_uid == owner and stat.S_IMODE(info.st_mode) == MARKER_DIR_MODE,
            "unsafe B protection marker directory")
    wrapper_data = _regular(wrapper_path, WRAPPER_MODE, owner)
    marker_data = _regular(marker_path, MARKER_MODE, owner)
    original_data = _regular(original_path, ORIGINAL_MODE, owner)
    check_b_protection(wrapper_data, marker_data, original_data)



def _install_script(boot_id, release_sha256, misc_sha256, *, root="", wrapper_data=WRAPPER_BYTES,
                    owner=OWNER):
    """Render the fixture-testable installation script; production uses defaults."""
    require(type(boot_id) is str and re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", boot_id),
        "invalid boot id")
    require(all(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in (release_sha256, misc_sha256)), "invalid binding hash")
    require(type(wrapper_data) is bytes and wrapper_data.endswith(b"\n")
            and b"RG_STOCKROLLBACK_WRAPPER_EOF" not in wrapper_data,
            "invalid protection wrapper")
    require(type(owner) is int and 0 <= owner <= 0xffffffff, "invalid owner")
    if root in ("", "/"):
        root = ""
    else:
        require(root.startswith("/") and ".." not in PurePosixPath(root).parts,
                "invalid install root")
        root = root.rstrip("/")

    def path(value):
        return root + value

    original = path(ORIGINAL_SERVICE)
    wrapper_path = path(WRAPPER_SERVICE)
    upper = path(WRAPPER_UPPER)
    marker_dir = path(MARKER_DIR)
    marker_path = path(MARKER_PATH)
    backup = path(BACKUP_PATH)
    lock = path("/tmp/rg500l-slot.lock")
    misc = path("/dev/mtd3ro")
    boot = path("/proc/sys/kernel/random/boot_id")
    mounts = path("/proc/mounts")
    overlay = path("/overlay")
    release = path("/rom/etc/rg500l/release")
    wrapper_sha = hashlib.sha256(wrapper_data).hexdigest()
    marker_text = MARKER_BYTES.decode("ascii")
    quote = lambda value: shlex.quote(value)

    lines = [
        "#!/bin/sh",
        "set -eu",
        "umask 077",
        f"BOOTID={quote(boot)}",
        f"RELEASE={quote(release)}",
        f"MISC={quote(misc)}",
        f"MOUNTS={quote(mounts)}",
        f"OVERLAY={quote(overlay)}",
        f"ORIGINAL={quote(original)}",
        f"WRAPPER={quote(wrapper_path)}",
        f"UPPER={quote(upper)}",
        f"MARKER_DIR={quote(marker_dir)}",
        f"MARKER={quote(marker_path)}",
        f"BACKUP={quote(backup)}",
        f"LOCK={quote(lock)}",
        f"OWNER={owner}",
        f"BOOT_ID={quote(boot_id)}",
        f"RELEASE_SHA={quote(release_sha256)}",
        f"MISC_SHA={quote(misc_sha256)}",
        f"ORIGINAL_SHA={quote(ORIGINAL_SERVICE_SHA256)}",
        f"WRAPPER_SHA={quote(wrapper_sha)}",
        f"MARKER_SHA={quote(hashlib.sha256(MARKER_BYTES).hexdigest())}",
        'TMP_BACKUP="$MARKER_DIR/.rg-ab.original.$$"',
        'TMP_WRAPPER="$WRAPPER.new.$$"',
        'TMP_MARKER="$MARKER_DIR/.active.$$"',
        "trap 'rm -f \"$TMP_BACKUP\" \"$TMP_WRAPPER\" \"$TMP_MARKER\"' EXIT",
        "",
        "check_file() {",
        '    p="$1"; mode="$2"',
        '    test -f "$p" && test ! -L "$p" || return 1',
        '    ls -ldn "$p" 2>/dev/null | awk -v mode="$mode" -v owner="$OWNER" '
        "'NR == 1 && $1 == mode && $2 == 1 && $3 == owner { ok = 1 } END { exit !ok }'",
        "}",
        "check_dir() {",
        '    p="$1"',
        '    test -d "$p" && test ! -L "$p" || return 1',
        '    ls -ldn "$p" 2>/dev/null | awk -v owner="$OWNER" '
        "'NR == 1 && $1 == \"drwx------\" && $3 == owner { ok = 1 } END { exit !ok }'",
        "}",
        "check_sha() {",
        '    test "$(sha256sum "$1" 2>/dev/null | awk \'{ print $1 }\')" = "$2"',
        "}",
        "check_binding() {",
        '    test "$(cat "$BOOTID")" = "$BOOT_ID"',
        '    check_sha "$MISC" "$MISC_SHA"',
        '    check_sha "$RELEASE" "$RELEASE_SHA"',
        '    test "$(sed -n \'1p\' "$RELEASE")" = 15',
        '    test "$(sed -n \'3p\' "$RELEASE")" = b',
        '    test "$(wc -l < "$RELEASE" | tr -d \' \')" = 3',
        "}",
        "",
        'test "$(id -u)" = "$OWNER"',
        'test -f "$LOCK"',
        'test ! -L "$LOCK"',
        'exec 9<"$LOCK"',
        "flock -n 9",
        "check_binding",
        'test -d "$OVERLAY" && test ! -L "$OVERLAY"',
        "awk '$2 == \"/overlay\" && $3 == \"ubifs\" { split($4, o, \",\"); for (i in o) if (o[i] == \"rw\") ok = 1 } END { exit !ok }' \"$MOUNTS\"",
        'check_file "$ORIGINAL" -rwxr-xr-x',
        'check_sha "$ORIGINAL" "$ORIGINAL_SHA"',
        'effective=$(sha256sum "$WRAPPER" 2>/dev/null | awk \'{ print $1 }\')',
        "",
        'if [ "$effective" = "$WRAPPER_SHA" ]; then',
        "    # Already installed: verify every file and return without a write.",
        '    check_dir "$MARKER_DIR"',
        '    check_file "$MARKER" -rw-------',
        '    check_sha "$MARKER" "$MARKER_SHA"',
        '    check_file "$BACKUP" -rwxr-xr-x',
        '    check_sha "$BACKUP" "$ORIGINAL_SHA"',
        '    check_file "$WRAPPER" -rwxr-xr-x',
        '    check_sha "$WRAPPER" "$WRAPPER_SHA"',
        '    check_file "$UPPER" -rwxr-xr-x',
        '    check_sha "$UPPER" "$WRAPPER_SHA"',
        "    check_binding",
        "    echo RG-STOCKROLLBACK already installed",
        "    exit 0",
        'elif [ "$effective" = "$ORIGINAL_SHA" ]; then',
        "    # Untouched: the effective service must be the known ROM service.",
        '    test ! -e "$MARKER" && test ! -L "$MARKER"',
        '    test ! -e "$BACKUP" && test ! -L "$BACKUP"',
        '    for p in "$WRAPPER".new.* "$MARKER_DIR"/.active.* "$MARKER_DIR"/.rg-ab.original.*; do',
        '        test ! -e "$p" && test ! -L "$p" || exit 1',
        '    done',
        '    if [ -e "$MARKER_DIR" ] || [ -L "$MARKER_DIR" ]; then check_dir "$MARKER_DIR"; fi',
        '    if [ -e "$UPPER" ] || [ -L "$UPPER" ]; then',
        '        check_file "$UPPER" -rwxr-xr-x',
        '        check_sha "$UPPER" "$ORIGINAL_SHA"',
        "    fi",
        '    check_file "$WRAPPER" -rwxr-xr-x',
        '    check_sha "$WRAPPER" "$ORIGINAL_SHA"',
        "else",
        "    exit 1",
        "fi",
        "",
        'if [ ! -e "$MARKER_DIR" ]; then',
        '    mkdir -m 0700 "$MARKER_DIR"',
        "    sync",
        "fi",
        'check_dir "$MARKER_DIR"',
        "",
        'cat "$WRAPPER" > "$TMP_BACKUP"',
        'chmod 0755 "$TMP_BACKUP"',
        "sync",
        'check_file "$TMP_BACKUP" -rwxr-xr-x',
        'check_sha "$TMP_BACKUP" "$ORIGINAL_SHA"',
        'test ! -e "$BACKUP" && test ! -L "$BACKUP"',
        'mv "$TMP_BACKUP" "$BACKUP"',
        "sync",
        'check_file "$BACKUP" -rwxr-xr-x',
        'check_sha "$BACKUP" "$ORIGINAL_SHA"',
        "",
        'test ! -e "$TMP_WRAPPER" && test ! -L "$TMP_WRAPPER"',
        "cat >\"$TMP_WRAPPER\" <<'RG_STOCKROLLBACK_WRAPPER_EOF'",
        wrapper_data.decode("ascii")[:-1],
        "RG_STOCKROLLBACK_WRAPPER_EOF",
        'chmod 0755 "$TMP_WRAPPER"',
        "sync",
        'check_file "$TMP_WRAPPER" -rwxr-xr-x',
        'check_sha "$TMP_WRAPPER" "$WRAPPER_SHA"',
        'mv "$TMP_WRAPPER" "$WRAPPER"',
        "sync",
        'check_file "$WRAPPER" -rwxr-xr-x',
        'check_sha "$WRAPPER" "$WRAPPER_SHA"',
        'check_file "$UPPER" -rwxr-xr-x',
        'check_sha "$UPPER" "$WRAPPER_SHA"',
        "",
        'test ! -e "$TMP_MARKER" && test ! -L "$TMP_MARKER"',
        "cat >\"$TMP_MARKER\" <<'RG_STOCKROLLBACK_MARKER_EOF'",
        marker_text[:-1],
        "RG_STOCKROLLBACK_MARKER_EOF",
        'chmod 0600 "$TMP_MARKER"',
        "sync",
        'check_file "$TMP_MARKER" -rw-------',
        'check_sha "$TMP_MARKER" "$MARKER_SHA"',
        'mv "$TMP_MARKER" "$MARKER"',
        "sync",
        'check_file "$MARKER" -rw-------',
        'check_sha "$MARKER" "$MARKER_SHA"',
        "",
        "check_binding",
        'test -d "$OVERLAY" && test ! -L "$OVERLAY"',
        "awk '$2 == \"/overlay\" && $3 == \"ubifs\" { split($4, o, \",\"); for (i in o) if (o[i] == \"rw\") ok = 1 } END { exit !ok }' \"$MOUNTS\"",
        'check_sha "$ORIGINAL" "$ORIGINAL_SHA"',
        "echo RG-STOCKROLLBACK installed",
    ]
    return ("\n".join(lines) + "\n").encode()


def install_script(boot_id, release_sha256, misc_sha256):
    """Return the uploadable installation script for the bound B state."""
    return _install_script(boot_id, release_sha256, misc_sha256)


def state():
    """Return the valid controls and the temporary B protection contract."""
    check_trial()
    check_retry6()
    check_fallback()
    check_fallback(FALLBACK_WDT)
    return {
        "trial": TRIAL,
        "retry6": RETRY6,
        "fallback": FALLBACK,
        "fallback_after_wdt": FALLBACK_WDT,
        "update_bytes": 0,
        "b_success": 1,
        "entry_reset": {
            "normal": "A retry 5 runs once; a later WDT advances to retry 6",
            "wdt": "A retry 6 runs as the first A boot",
        },
        "return_reset": {
            "retry5": "WDT only; a normal reset selects A again without increment",
            "retry6": "normal or WDT selects B",
        },
        "manager_repair": (
            "the valid fallback has A retry 6 and B success 1; "
            "v2 reconcile calls ab_fault and would repair A if unprotected"
        ),
        "b_protection": {
            "wrapper": WRAPPER_SERVICE,
            "wrapper_upper": WRAPPER_UPPER,
            "original": ORIGINAL_SERVICE,
            "wrapper_sha256": WRAPPER_SHA256,
            "wrapper_mode": WRAPPER_MODE,
            "original_sha256": ORIGINAL_SERVICE_SHA256,
            "marker": MARKER_PATH,
            "marker_text": MARKER_TEXT,
            "marker_sha256": MARKER_SHA256,
            "marker_mode": MARKER_MODE,
            "owner": OWNER,
            "without_marker": "exec /rom/etc/init.d/rg-ab unchanged",
            "with_marker": "start, boot, restart and reload return without executing the original",
            "recovery": "with no A write started, atomically restore the verified /overlay/rg500l-protect/rg-ab.original or /rom original bytes with mode 0755 uid 0 over the overlay wrapper, then remove the marker; never delete the wrapper alone",
            "backup": "the effective original service is saved at /overlay/rg500l-protect/rg-ab.original before replacement",
            "persistent_storage": "wrapper and marker must be on persistent B rootfs_data; tmpfs loses them at reboot",
        },
    }


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    print(json.dumps(state(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
