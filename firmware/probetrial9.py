"""One fixed PPE sample per unconfirmed A boot from serial 9 B recovery.

No arguments inspect the next round without uploading anything. --offline authenticates
the archived inputs and builds the helper without opening USB. --commit learn (then,
on the verified return boot, --commit learn-vlan) requires the B --boot-id printed
by preflight. Each commit includes one normal reboot, one sample and the timed return.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import json
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess
import tempfile
import time
from types import SimpleNamespace

from kernel import mtk, pack, trial
from kernel.mtk import require
from . import (PRIVATE, WORK, abaccept, abbuild, abentry, abfield, abrelease, backup,
               fullimage, image, install, mtdpolicy, ppe, ramcheck, resident, returnb,
               ubi, upgrade)
from .full import inputs

PORT = "1-1.4"
SERIAL = 9
BATCH = "b60ac5f9a2b26ae495d6428d3f5c831b"
RELEASE = "101ae81f43f68b43f68ed81a16628906d8ceb3f38ef5c8d8ccda314113fd1452"
PUBLIC = PRIVATE / "ab-release/release.pub"
KEY = "4f6cf17a4f9377a1e243526168e7168604a88c9f948e61b162122933af7c5df6"
ARCHIVE = WORK / "log/ab9-modem-5YXCLZx9"
CANDIDATE = WORK / "ppe-vlan-comparison-hX5Gmy" / upgrade.BOOT
ORIGINAL = WORK / "ppe-early-ra-syMYPA" / upgrade.BOOT
PROBE = "709544c44550cdae6cfac1f867c232eafdc5a8100aa9cc7ae31f251a454b1d5d"
EARLIER = "d3295aa650ca0ad413eceeda479431b4e2a2018c851ba76d639899d9dc11ec0e"
# GNU vmlinux build ID of the signed comparison kernel (the vDSO has its own ID).
BUILD_ID = "75d4d8f69a177dc5031dddca437a9568e5bb5540"
RECOVERY = "0e0600000f010100"
BOOTED_A = "0f0600000e000100"
MODES = {"learn": "install", "learn-vlan": "reuse"}
ATTR = "/sys/class/net/eth0/device/rg_ppe_probe"
ROM_KEY = "/rom/etc/rg500l/maintenance.pub"
HELPER = "rg-abprobe9"
JOURNAL = WORK / "log/probetrial9"
STAGES = ("started", "selected", "sampling", "sample", "returned")
COPIES = abaccept.CONTROLS.replace("/dev/mtd3\n", "/dev/mtd3ro\n")
SHA = fullimage.sha
DONE = b"RG_PROBETRIAL9_OK\n"


@dataclass
class Assets:
    slot: dict
    public: bytes
    kernel: str
    media: dict
    previous: str
    candidate: str

    def helper(self, folder):
        # The serial-9 signed manifest supplies the region bindings. _unit reads
        # the separately pinned factory boot from the same unit's original backup.
        pins = {r["name"]: r["sha256"] for r in self.slot["regions"] if r["kind"] == "pinned"}
        refs = (self.media, self.slot["root_sha256"], self.slot["kernel"])
        abbuild.headers(folder, pins, refs, backup.ORIGINAL, RELEASE)
        binary = abbuild.manager(folder, "abprobe9.c", sources=("abboard.c", "abtxn.c", "abcache.c"))
        return SHA(binary)


def _ram(path, pin, profile):
    require(abrelease._read(path.parent / "SHA256SUMS", 256) ==
            f"{pin}  {upgrade.BOOT}\n".encode(), "wrong archived RAM receipt")
    kernel = ramcheck.check(path, pin, profile)
    raw = abrelease._read(path, pack.BOOT_SIZE)
    require(SHA(raw) == pin, "archived RAM image changed")
    return kernel, install.padded_digest(raw, pack.BOOT_SIZE)


def recovery_assets():
    public = abrelease._read(PUBLIC, 4096)
    require(SHA(public) == KEY and abrelease._read(ARCHIVE / "release.pin", 128) ==
            (RELEASE + "\n").encode(), "wrong serial-9 trust anchor")
    _, data, pair = abrelease.authenticate(ARCHIVE / "release", PUBLIC, RELEASE)
    require(data["serial"] == SERIAL and data["batch"] == BATCH, "wrong archived release")
    desc, b = data["slots"]["b"], pair[1]
    volume = ubi.root_volume(b.media)
    ubi.verify_original(volume, b.signature, desc["root_sha256"])
    require(SHA(image.validated(b.boot, mtk.boot_tree(b.boot))) == desc["kernel"],
            "archived B kernel mismatch")
    with upgrade.memory(ubi.payload(volume)) as fd:
        require(inputs._read(fd, "etc/rg500l/maintenance.pub", 4096) == public and
                inputs._read(fd, "etc/rg500l/release", 128) == abrelease.marker(SERIAL, BATCH, "b"),
                "wrong archived B ROM identity")
    media = {40: install.padded_digest(b.boot, pack.BOOT_SIZE),
             41: install.padded_digest(b.signature, 1 << 20), 49: trial.PMT}
    return SimpleNamespace(slot=desc, public=public, media=media)


def assets():
    recovery = recovery_assets()
    _, old = _ram(ORIGINAL, EARLIER, "ppe-forward")
    kernel, candidate = _ram(CANDIDATE, PROBE, "ppe-probe")
    return Assets(recovery.slot, recovery.public, kernel, recovery.media, old, candidate)


BOARD = SimpleNamespace(port=PORT, backup=backup.ORIGINAL)
# Explicit local server and transport ID, even when a network ADB server is configured.
ADB = ("adb", "-H", "127.0.0.1", "-P", "5037")


USB_REMOVED = (errno.ENOENT, errno.ENODEV, errno.ENXIO)


class _Enumerating(RuntimeError):
    """Transient observation. Only the new-boot waiter may retry it."""


def _transport(waiting=False, *, previous=None, timeout=10):
    trial.check_host()
    try:
        listing = abaccept._run([*ADB, "devices", "-l"], timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise _Enumerating(f"ADB transport listing timed out on {PORT}") from error
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"ADB transport listing on {PORT}: {error}") from error
    if not waiting:
        return abaccept._transport(listing, PORT)
    rows = [line.split() for line in listing.splitlines() if line.strip()]
    require(rows and rows[0] == ["List", "of", "devices", "attached"], "invalid ADB listing")
    entries = []
    for row in rows[1:]:
        require(len(row) >= 2 and row[1] in ("device", "offline"), "unexpected ADB transport state")
        ports = [x for x in row[2:] if x.startswith("usb:")]
        ids = [x for x in row[2:] if x.startswith("transport_id:")]
        # An offline row may lack its USB attribute. It can delay discovery but
        # can never supply the ID for a command. With two rows only the known
        # departing transport may lack its path.
        unbound = not ports and row[1] == "offline" and (
            ids == [f"transport_id:{previous}"] or len(rows) == 2)
        require(ports == ["usb:" + PORT] or unbound,
                f"foreign or unbound ADB transport; expected USB {PORT}")
        require(len(ids) == 1 and re.fullmatch(r"transport_id:[1-9][0-9]*", ids[0]),
                "missing or ambiguous ADB transport ID")
        entries.append((ids[0].split(":")[1], row[1]))
    if len(entries) > 1:
        require(len(entries) == 2 and len({tid for tid, _ in entries}) == 2 and
                previous in {tid for tid, _ in entries} and any(state == "offline" for _, state in entries),
                "multiple ADB transports during new-boot enumeration")
        return None
    if not entries or entries[0][1] == "offline":
        return None
    return entries[0][0]


def _physical():
    # Enforce the field tool's single-board topology even when adbd is absent.
    modes = {("1d6b", "0104"), ("2c7c", "7003"), ("0e8d", "0003"), ("0e8d", "2000")}
    selected = None
    for dev in abaccept.USB.iterdir():
        if ":" in dev.name:
            continue
        try:
            vid = (dev / "idVendor").read_text().strip()
            pid = (dev / "idProduct").read_text().strip()
        except OSError as error:
            if error.errno not in USB_REMOVED:
                raise
            continue
        if not vid or not pid:
            continue
        if (vid, pid) in modes:
            require(dev.name == PORT, f"competing USB device on {dev.name}; expected only {PORT}")
            selected = vid, pid
        elif dev.name == PORT:
            raise ValueError(f"unexpected USB identity {vid}:{pid} on {PORT}")
    if selected is None or selected[0] == "0e8d":
        raise _Enumerating(f"USB {PORT}: waiting for the management gadget")
    require(selected == ("1d6b", "0104"), f"wrong USB mode on {PORT}")
    try:
        physical = (abaccept.USB / PORT).resolve(strict=True)
    except FileNotFoundError as error:
        raise _Enumerating(f"USB {PORT} disappeared while resolving its physical path") from error
    require(physical.name == PORT and not any(part.startswith(("dummy_hcd", "vhci_hcd"))
            for part in physical.parts), "indirect or virtual USB controller")
    return physical


def _link(tid, *, physical=None, timeout=5):
    if "RG500L_TRIAL_SECRET" in os.environ:
        abaccept._secret()
    try:
        root = _physical() if physical is None else physical
        interfaces = [p for p in abaccept.NET.iterdir() if (p / "device").resolve().parent == root]
        if not interfaces:
            raise _Enumerating(f"ECM interface on USB {PORT} has not appeared")
        require(len(interfaces) == 1, f"multiple network interfaces on USB {PORT}")
        iface = interfaces[0]
        driver = (iface / "device/driver").resolve(strict=True)
        require(driver.name == "cdc_ether" and re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", iface.name),
                f"wrong ECM interface or driver on USB {PORT}")
        require((root / "product").read_text().strip() == "RG500L-EU USB management",
                f"unexpected management product on USB {PORT}")
        number = (root / "devnum").read_text().strip()
        require(re.fullmatch(r"[1-9][0-9]*", number), f"invalid USB device number on {PORT}")
    except OSError as error:
        if error.errno not in USB_REMOVED:
            raise
        raise _Enumerating(f"USB/ECM sysfs entry not ready: {error.filename}") from error
    # An ECM driver can be bound while the host still routes the management IP
    # via its default gateway. No device command may use that observation.
    try:
        result = subprocess.run(["ip", "-j", "-4", "route", "get", abaccept.dr.HOST],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise _Enumerating(f"ECM route query timed out for {iface.name}") from error
    if result.returncode:
        raise _Enumerating(f"ECM route to {abaccept.dr.HOST} unavailable (ip exit {result.returncode})")
    try:
        routes = json.loads(result.stdout)
    except ValueError as error:
        raise ValueError(f"invalid ECM route response for {iface.name}") from error
    require(isinstance(routes, list) and len(routes) <= 1 and all(isinstance(r, dict) for r in routes),
            f"ambiguous or invalid ECM management route for {iface.name}")
    if not routes or routes[0].get("dev") != iface.name or "gateway" in routes[0] or "nexthops" in routes[0]:
        raise _Enumerating(f"waiting for direct ECM route to {abaccept.dr.HOST} on {iface.name}")
    return tid, iface.name, number


class Device:
    def __init__(self, link, *, boot=None):
        self.link = link
        if boot is not None:
            require(isinstance(boot, str) and re.fullmatch(abentry.ID, boot), "invalid bound boot ID")
        self.boot = abentry._id(self.read) if boot is None else boot

    def adb(self):
        require(_link(_transport()) == self.link, "physical USB transport changed")
        return [*ADB, "-t", self.link[0]]

    def read(self, script, timeout=90, *, before_dispatch=None):
        guard = ""
        if hasattr(self, "boot"):
            guard = f'test "$({trial.BOOT_ID})" = {self.boot}\n'
        cmd = ("sh -ec " + shlex.quote(guard + script + "\n" + guard) +
               " && printf 'RG_PROBETRIAL9_OK\\n'")
        require(len(cmd.encode()) + len(b"exec:\0") <= 4096, "oversized USB command")
        args = [*self.adb(), "exec-out", cmd]
        if before_dispatch is not None:
            before_dispatch()
        raw = subprocess.check_output(args, timeout=timeout)
        if not raw.endswith(DONE):
            stopped = re.search(rb"(RG-ABPROBE9|RG-AB IO) stopped at line ([0-9]+); do not retry", raw)
            if stopped:
                raise ValueError(stopped[0].decode("ascii"))
            raise ValueError("device command failed or acknowledgement lost")
        return raw[:-len(DONE)]

    def push(self, source, target):
        subprocess.run([*self.adb(), "push", str(source), target], check=True, timeout=120,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


# exec-out on the serial-9 daemon does not propagate the shell exit status.
READ_BOOT_ID = "sh -ec " + shlex.quote(trial.BOOT_ID + "\nprintf 'RG_PROBETRIAL9_OK\\n'")


def _new_boot(previous, deadline):
    # Recheck both ends around a UUID read. Only discovery and that one
    # read-only command may be repeated, never commit, reboot or the PPE frame.
    def remaining(cap):
        left = deadline - time.monotonic()
        if left <= 0:
            raise _Enumerating("new-boot observation deadline expired")
        return min(left, cap)

    last = "waiting for the previous transport to leave"
    while time.monotonic() < deadline:
        try:
            tid = _transport(True, previous=previous.link[0], timeout=remaining(5))
            physical = _physical()
            if not tid or tid == previous.link[0]:
                raise _Enumerating("previous ADB transport departing or new transport offline")
            link = _link(tid, physical=physical, timeout=remaining(5))
            if link[2] == previous.link[2]:
                raise _Enumerating("previous USB device number still present")
            try:
                reply = subprocess.run([*ADB, "-t", tid, "exec-out", READ_BOOT_ID],
                                       stdin=subprocess.DEVNULL, capture_output=True, timeout=remaining(5))
            except subprocess.TimeoutExpired as error:
                raise _Enumerating(f"boot ID read timed out on transport {tid}") from error
            if reply.returncode or not reply.stdout.endswith(DONE) or reply.stdout == DONE:
                raise _Enumerating(f"boot ID read not acknowledged on transport {tid} (adb exit {reply.returncode})")
            match = re.fullmatch(rb"(" + abentry.ID.encode() + rb")\n", reply.stdout[:-len(DONE)])
            require(match, f"malformed boot ID on ADB transport {tid}")
            boot = match[1].decode("ascii")
            if boot == previous.boot:
                raise _Enumerating(f"transport {tid} still reports the previous boot ID")
            if _transport(True, previous=previous.link[0], timeout=remaining(5)) != tid:
                raise _Enumerating("ADB transport changed while reading boot ID")
            if _link(tid, timeout=remaining(5)) != link:
                raise _Enumerating("USB/ECM binding changed while reading boot ID")
            remaining(1)
            return Device(link, boot=boot)
        except _Enumerating as error:
            last = str(error)
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise TimeoutError(f"no fresh verified boot on USB {PORT}: {last}")


def _heads(raw, expected):
    copies = raw.decode("ascii").splitlines()
    require(len(copies) == 4 and len(set(copies)) == 1 and
            re.fullmatch("00414230ffffffff" + expected + "[0-9a-f]{32}", copies[0]),
            "conflicting or unexpected boot control records")
    return copies[0]


def _logs(dev, baseline):
    rows = dev.read(abfield._LOGS).decode("ascii").splitlines()
    # A fault can be called stale only when an earlier observation actually contains it.
    abfield._check_logs(rows, dev.boot, baseline if baseline is not None else ["absent"] * 5)
    return rows


def _uptime(dev):
    raw = dev.read("cut -d. -f1 /proc/uptime")
    require(re.fullmatch(rb"[0-9]{1,10}\n", raw), "invalid uptime")
    return int(raw)


def _status(raw):
    status = json.loads(raw, object_pairs_hook=abrelease._unique)
    expected = dict(result="ok", active="b", serial=SERIAL, model=8, batch=BATCH, state="recovery",
                    phase="complete", control=RECOVERY, trust="verified", reason="incomplete",
                    evidence="receipt", matched_pairs=None, pair=None)
    require(isinstance(status, dict) and expected.keys() <= status.keys() and
            all(status[k] == v for k, v in expected.items()) and
            status.get("online_upgrade") is False, "unexpected serial-9 B recovery status")


def _hashes(dev, paths):
    raw = dev.read("sha256sum " + " ".join(paths)).decode("ascii")
    require(raw == "".join(f"{digest}  {path}\n" for path, digest in paths.items()),
            "media, PMT or signed release identity changed")


def inspect_b(dev, a, old_a, baseline=None):
    dev.read('test "$(id -u)" = 0\ntest -f /tmp/rg500l/management-ready\n'
             'test "$(cat /tmp/rg500l-resident-state)" = recovery\n'
             'test "$(cat /sys/class/ubi/ubi*/mtd_num)" = 42\n'
             'test ! -e /tmp/rg-probetrial9.started\ntest ! -L /tmp/rg-probetrial9.started\n' +
             returnb._TMP + returnb._ECC + """
awk '$5=="/" || $5=="/overlay" {
    if ($6 !~ /(^|,)(ro|noatime)(,|$)/) exit 1
    count[$5]++
} END {if (count["/"]!=1 || count["/overlay"]!=1) exit 1}' /proc/self/mountinfo
""")
    up = _uptime(dev)
    require(up > 300, "B recovery has not settled")
    abentry._unit(BOARD, dev.read)
    header = _heads(dev.read(COPIES), RECOVERY)
    require(dev.read("cat " + ROM_KEY) == a.public, "different B ROM maintenance key")
    require(dev.read("cat /rom/etc/rg500l/release") == abrelease.marker(SERIAL, BATCH, "b"),
            "wrong ROM release")
    pins = {f"/dev/mtd{i}ro": digest for i, digest in a.media.items()}
    pins.update({"/dev/ubi0_0": a.slot["root_sha256"],
                 "/overlay/rg-ab/current/manifest.json": RELEASE})
    if old_a is not None:
        pins["/dev/mtd27ro"] = old_a
    _hashes(dev, pins)
    _status(dev.read("/rom/usr/sbin/rg-ab status"))
    seed = dev.read("/rom/usr/sbin/rg-ab check-seed").decode("ascii")
    match = re.fullmatch(f"installed {BATCH} ([0-9a-f]{{64}})\n", seed)
    require(match, "missing installed same-unit seed")
    logs = _logs(dev, baseline)
    dev.read(returnb._ECC)
    require(_heads(dev.read(COPIES), RECOVERY) == header, "B changed during preflight")
    return dict(boot_id=dev.boot, usb_devnum=dev.link[2], transport_id=dev.link[0], header=header,
                uptime=up, seed_config=match[1], rom_key=SHA(a.public), boot_a=old_a,
                root_b=a.slot["root_sha256"], logs=logs)


# adb push addresses the path by name. Only root may replace our directory in /tmp.
STAGING_TMP = returnb._TMP + r"""
ls -ldn /tmp | awk 'NR==1 && $3==0 && $4==0 && substr($1,1,1)=="d" &&
    (substr($1,10,1) ~ /[tT]/ || (substr($1,6,1)!="w" && substr($1,9,1)!="w")) {ok=1}
    END {exit !(NR==1 && ok)}'
"""

# Serial 9 BusyBox provides ls -ldn and awk. The private directory and its
# fixed regular members must be root-owned; a regular file must have one link.
STAGING_METADATA = r"""
metadata() {
    ls -ldn "$1" | awk -v mode="$2" '
        NR==1 && $3==0 && $4==0 && (mode=="regular" ? substr($1,1,1)=="-" : $1==mode) &&
        (substr($1,1,1)=="d" || $2==1) {ok=1}
        END {exit !(NR==1 && ok)}'
}
"""


def _stage(dev, folder, helper_sha, intent):
    files = [(folder / "rg-ab", HELPER, helper_sha, "700"),
             (CANDIDATE, upgrade.BOOT, PROBE, "600")]
    return stage_files(dev, "rg-probetrial9", files, intent)


@contextmanager
def stage_files(dev, prefix, files, intent):
    require(prefix in ("rg-probetrial9", "rg-resident9") and files and
            all(re.fullmatch(r"(target/)?[a-zA-Z0-9][a-zA-Z0-9_.-]*", name) and
                re.fullmatch(r"[0-9a-f]{64}", digest) and
                mode in ("600", "700") for _, name, digest, mode in files), "invalid field staging set")
    _, helper, helper_sha, _ = files[0]
    stage = dev.read(STAGING_TMP + f"\numask 077\nmktemp -d /tmp/{prefix}.XXXXXX").decode("ascii")
    require(re.fullmatch(rf"/tmp/{prefix}\.[A-Za-z0-9]{{6}}\n", stage), "unsafe staging path")
    stage = stage.rstrip("\n")
    head = (STAGING_TMP + STAGING_METADATA + f'test ! -L {stage}\ncd {stage}\nmetadata . drwx------\n'
            f"""awk -v d={stage} '$5==d || index($5,d"/")==1 {{bad=1}} END {{exit bad}}' /proc/self/mountinfo\n""")
    subdir = any(name.startswith("target/") for _, name, _, _ in files)
    try:
        if subdir:
            dev.read(head + "umask 077\nmkdir target\nmetadata target drwx------")
            head += "test ! -L target\nmetadata target drwx------\n"
        for local, name, digest, mode in files:
            dev.read(head + f'test ! -e {name}\ntest ! -L {name}')
            dev.push(local, stage + "/" + name)
            dev.read(head + f'test ! -L {name}\ntest -f {name}\n'
                     f'metadata {name} regular\n'
                     f'test "$(sha256sum {name})" = "{digest}  {name}"\nchmod {mode} {name}')
        yield (head + f'test ! -L {helper}\ntest -f {helper}\n'
               f'metadata {helper} -rwx------\n'
               f'test "$(sha256sum {helper})" = "{helper_sha}  {helper}"\n')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Before a NAND request, clean only our fixed tmpfs names on this boot.
        # Preserve uncertain submissions verbatim, including their staging.
        if not os.path.lexists(intent):
            try:
                names = " ".join(name for _, name, _, _ in files)
                clean = "rmdir target\n" if subdir else ""
                dev.read(head + f"rm -f {names}\n{clean}cd /tmp\nrmdir {stage}")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                error.add_note("unsubmitted tmpfs staging could not be removed: " + stage)
        raise


def _media(dev, head, op, mode, reserve=None):
    require(op in ("check", "commit") and mode in MODES.values() and
            (op == "commit") == (reserve is not None), "invalid helper operation")
    raw = dev.read(head + f"./{HELPER} {op} {dev.boot} {mode}", timeout=180, before_dispatch=reserve)
    end = RECOVERY if op == "check" else trial.TRY_A
    line = f"RG-ABPROBE9 {op} {dev.boot} {mode} {RECOVERY} {end}"
    require(raw == (line + "\n").encode(), "incomplete media helper receipt")
    return line


def _reboot(dev, header):
    return reboot_checked(dev, header[:16] + trial.TRY_A + header[32:])


def reboot_checked(dev, expected):
    # Match all four complete heads in the same boot-bound shell as the sole reboot request.
    require(re.fullmatch(r"00414230ffffffff[0-9a-f]{48}", expected), "invalid reboot control copies")
    reply = dev.read(returnb._ECC + f'heads=$({COPIES})\nset -- $heads\ntest "$#" = 4\n'
                     f'for h do test "$h" = {expected}; done\nubus call system reboot')
    # procd's system_reboot returns status zero with no blob message.
    require(reply == b"", "unexpected reboot acknowledgement; do not resend")


A_GUARD = r"""
test "$(cat /tmp/sysinfo/board_name)" = cyber,rg500l-eu-aa
printf 'RAM\n' | cmp -s - /etc/rg500l-trial
test -f /proc/device-tree/chosen/rg500l,ppe-learn-lab
test ! -e /proc/device-tree/chosen/rg500l,action
test ! -e /proc/device-tree/chosen/rg500l,ppe-forward-lab
awk '{for(i=1;i<=NF;i++) {if ($i=="bootslot=a") a++; else if ($i~/^(bootslot=|rgtest=|rdinit=|init=|ubi\.|mtdparts=)/) bad++}} END {exit !(a==1 && !bad)}' /proc/cmdline
test ! -e /sys/class/ubi/ubi0
dmesg | grep -Fq 'RG500L trial started, returning in 300 seconds'
test "$(cut -d. -f1 /proc/uptime)" -lt 240
"""


def _kernel_notes(raw):
    # sysfs exports the ELF note section, not the embedded vDSO's notes.
    pos, ids = 0, []
    while pos + 12 <= len(raw):
        namesz, descsz, kind = struct.unpack_from("<III", raw, pos)
        name = pos + 12
        desc = name + mtk.align(namesz, 4)
        pos = desc + mtk.align(descsz, 4)
        require(pos <= len(raw), "truncated running kernel note")
        if kind == 3 and raw[name:name + namesz] == b"GNU\0":
            ids.append(raw[desc:desc + descsz].hex())
    require(pos == len(raw) and ids == [BUILD_ID], "different running PPE kernel")


def _trial(dev, baseline, deadline):
    dev.read(A_GUARD + returnb._ECC)
    abentry._unit(BOARD, dev.read)
    _kernel_notes(dev.read("cat /sys/kernel/notes"))
    _heads(dev.read(COPIES), BOOTED_A)
    logs = _logs(dev, baseline)
    while time.monotonic() < deadline:
        state = ppe.snapshot(dev.read("cat " + ATTR.removesuffix("_probe")).decode("ascii"))
        require(not any(state[x] for x in ("discarded", "returned", "collisions", "bridge_submitted"))
                and not any(state[d]["submitted"] for d in ("up", "down")), "PPE not idle")
        if state["running"]:
            return logs
        time.sleep(1)
    raise TimeoutError("PPE did not become ready during this trial boot")


def _sample(raw, command):
    require(len(raw) <= 4096 and raw.count("\n") == 1 and raw.endswith("\n"),
            "invalid learning readback")
    result = ppe.learning(raw[:-1])
    require(result.get("tx_vid") == (7 if command == "learn-vlan" else 0) and
            "discarded" in result, "sample belongs to another experiment")
    return result


def _history(a):
    if not os.path.lexists(JOURNAL):
        return []
    root = mtdpolicy.private_dir(JOURNAL)
    files = {x.name for x in root.iterdir()}
    complete = []
    ids = set()
    for command, mode in MODES.items():
        names = [f"{command}.{stage}.json" for stage in STAGES]
        if not files:
            break
        require(set(names) <= files, "incomplete trial receipt; preserve evidence and stop")
        start, selected, sampling, sample, returned = [abfield._read(root / name) for name in names]
        before, after, boot = start["before"], returned["after"], sampling["boot_id"]
        first, last = before["boot_id"], after["boot_id"]
        require(start["release"] == RELEASE and start["probe"] == PROBE and start["port"] == PORT
                and start["original"] == EARLIER and start["command"] == command and start["mode"] == mode
                and before["boot_a"] == (a.previous if mode == "install" else a.candidate)
                and start["check"] == f"RG-ABPROBE9 check {first} {mode} {RECOVERY} {RECOVERY}"
                and selected["receipt"] == f"RG-ABPROBE9 commit {first} {mode} {RECOVERY} {trial.TRY_A}"
                and sampling["image"] == PROBE and sampling["kernel"] == a.kernel
                and sampling["build_id"] == BUILD_ID and
                sample["boot_id"] == boot and returned["sample_boot_id"] == boot and
                before["seed_config"] == after["seed_config"] and
                before["rom_key"] == after["rom_key"] == SHA(a.public) and
                before["root_b"] == after["root_b"] == a.slot["root_sha256"] and
                all(re.fullmatch(abentry.ID, s) for s in (first, boot, last)) and
                len({first, boot, last}) == 3 and not {boot, last} & ids and
                (not complete or complete[-1]["after"]["boot_id"] == first), "invalid trial receipt chain")
        baseline = complete[-1]["after"]["logs"] if complete else ["absent"] * 5
        abfield._check_logs(before["logs"], first, baseline)
        abfield._check_logs(sampling["logs"], boot, before["logs"])
        abfield._check_logs(after["logs"], last, before["logs"])
        _sample(sample["raw"], command)
        complete.append(dict(before_id=first, sample_id=boot, after=after))
        ids.update((first, boot, last))
        files -= set(names)
    require(not files, "unexpected trial evidence")
    return complete


def _save(round_name, stage, **evidence):
    abfield._save(JOURNAL / f"{round_name}.{stage}.json", evidence)


def execute(commit=None, boot_id=None, *, offline=False):
    require((commit is None and boot_id is None) or
            (commit in MODES and isinstance(boot_id, str) and re.fullmatch(abentry.ID, boot_id)),
            "explicit commit needs a round and its preflight B boot ID")
    require(not offline or commit is None, "offline verification has no commit")
    if not offline:
        trial.check_host()
    a = assets()
    if offline:
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            helper = a.helper(Path(tmp))
        return dict(release=RELEASE, candidate=PROBE, original=EARLIER, kernel=a.kernel,
                    helper=helper, port=PORT)
    with resident.exclusive():
        try:
            history = _history(a)
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError("malformed local trial receipt; preserve evidence and stop") from error
        require(len(history) < len(MODES), "both physical rounds already have return receipts")
        command = tuple(MODES)[len(history)]
        require(commit in (None, command), "wrong next trial round")
        dev = Device(_link(_transport()))
        require(boot_id in (None, dev.boot), "different B boot since preflight")
        previous = history[-1]["after"] if history else None
        used = {uid for row in history for uid in
                (row["before_id"], row["sample_id"], row["after"]["boot_id"])} | {dev.boot}
        require(previous is None or previous["boot_id"] == dev.boot, "not the observed return B")
        before = inspect_b(dev, a, a.candidate if previous else a.previous,
                           previous["logs"] if previous else None)
        require(previous is None or before["seed_config"] == previous["seed_config"],
                "B applied configuration receipt changed")
        if commit is None:
            return dict(action="preflight", next=command, port=PORT, boot_id=dev.boot,
                        release=RELEASE, candidate=PROBE, control=RECOVERY, mode=MODES[command])
        mtdpolicy.private_dir(JOURNAL.parent)
        JOURNAL.mkdir(mode=0o700, exist_ok=True)
        mtdpolicy.private_dir(JOURNAL)
        parent = os.open(JOURNAL.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            helper = a.helper(folder)
            with _stage(dev, folder, helper, JOURNAL / f"{command}.started.json") as head:
                checked = _media(dev, head, "check", MODES[command])
                _logs(dev, before["logs"])

                def reserve():
                    _save(command, "started", release=RELEASE, probe=PROBE, original=EARLIER, port=PORT,
                          command=command, mode=MODES[command], helper=helper, before=before, check=checked)

                line = _media(dev, head, "commit", MODES[command], reserve)
        _save(command, "selected", receipt=line)
        _logs(dev, before["logs"])
        start = time.monotonic()
        _reboot(dev, before["header"])
        active = _new_boot(dev, start + 200)
        require(active.boot not in used, "reused A trial boot")
        logs = _trial(active, before["logs"], start + 240)
        require(time.monotonic() < start + 240, "trial sampling deadline expired")
        _save(command, "sampling", boot_id=active.boot, image=PROBE, kernel=a.kernel,
              build_id=BUILD_ID, logs=logs)
        raw = active.read(A_GUARD + f"printf '%s\\n' {command} > {ATTR}\nsleep 1\ncat {ATTR}").decode("ascii")
        _save(command, "sample", boot_id=active.boot, raw=raw)
        result = _sample(raw, command)
        _logs(active, before["logs"])
        recovered = _new_boot(active, start + 460)
        require(recovered.boot not in used | {active.boot}, "not a fresh return to B")
        recovered.read("test \"$(cat /tmp/rg500l-resident-state)\" = recovery\n"
                       "grep -Fq 'RG500L unconfirmed trial timeout' /sys/fs/pstore/console-ramoops-0")
        up = _uptime(recovered)
        require(time.monotonic() - start >= 300 + up, "premature return from A")
        if up <= 300:
            time.sleep(301 - up)
        # Verify the fallback and diagnostics. Do not read back the just-written boot_a.
        after = inspect_b(recovered, a, None, before["logs"])
        require(before["seed_config"] == after["seed_config"] and after["logs"][4] != before["logs"][4],
                "changed applied configuration receipt or stale trial console")
        _save(command, "returned", sample_boot_id=active.boot, after=after)
        return dict(command=command, boot_id=active.boot, image=PROBE, raw=raw.strip(),
                    result=result, return_boot_id=recovered.boot)


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--offline", action="store_true", help="verify inputs and build without USB")
    group.add_argument("--commit", choices=tuple(MODES), help="run exactly one physical round")
    parser.add_argument("--boot-id", help="require this exact B recovery boot for commit")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(execute(args.commit, args.boot_id, offline=args.offline), sort_keys=True))
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        detail = "\n".join((str(exc), *getattr(exc, "__notes__", ())))
        raise SystemExit("STOP: " + detail) from None


if __name__ == "__main__":
    main()
