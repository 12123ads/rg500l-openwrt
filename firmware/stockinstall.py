"""One-time protected install of the stock 6.18.55 A trial from confirmed B.

The only write targets are MTD 29 (root), 28 (root signature) and 27 (boot).
The host is read-only by default.  ``apply`` needs a private batch directory
that was bound by ``preflight`` on the same boot, and refuses any directory
that already contains a ``started`` marker.

The live B state is bound by USB port/product, boot ID, the captured serial-15
B release/misc/device identity, both 50-entry PMT copies, the same-slot B
root/overlay, an absent A slot, the device slot lock, and the temporary B
suppression wrapper and marker.  The package gate is ``stockrelease.verify``;
it proves the target boot/root, complete media, timer/guard files and the
isolated media receipt.  A missing gate stops before the first erase.

After ``started`` is durable, the fixed helper performs ``--prepare-target``
(B-preferred fallback) before any A erase and ``--select-a`` (A trial) only
after all three partitions erase/write/sync succeeded.  A separate explicit
``rearm`` command accepts a parent-written ``return.json`` observation and
uses the fixed ``--rearm-a`` transition; it never rewrites 27/28/29 and has
its own ``rearm-started`` marker.  A failed erase/write/sync stops the whole
attempt and never retries, rewrites or reads back the firmware targets.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import functools
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace

from kernel import mtk, pack, trial
from kernel.mtk import require
from . import (HERE, WORK, abaccept, mtdpolicy, stock618, stockboot,
               stockrollback, ubi, upgrade)

PORT = "1-1.4"
USB_PRODUCT = "RG500L-EU USB management"
USB_IDS = ("1d6b", "0104")
B_SERIAL = 15
B_SLOT = "b"
B_CONTROL = "0e0001000f000100"
B_CONTROL_PATTERN = re.compile(r"0e0001000f0[0-6]0100")
TRY_A = stockrollback.TRIAL
FALLBACK = stockrollback.FALLBACK
FALLBACK_WDT = stockrollback.FALLBACK_WDT


def _is_fallback(value):
    """Failed A, confirmed preferred B, with remaining B boot attempts."""
    return isinstance(value, str) and re.fullmatch(r"0e0600000f0[0-5]0100", value) is not None

RETURN = "rg500l-stockinstall-return-v1"
REARM_RECEIPT = "rg500l-stockinstall-rearm-v1"
SHA = r"[0-9a-f]{64}"
ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
RELEASE = re.compile(rb"15\n([0-9a-f]{32})\nb\n")
MAGIC = bytes.fromhex("00414230ffffffff")
MISC_BLOCK = ubi.PEB
MISC_COPIES = 4
MISC_HEADER = 2048
MISC_BYTES = MISC_COPIES * MISC_BLOCK
PMT_BYTES = 2 * ubi.PEB
ROOT_MTD, SIG_MTD, BOOT_MTD = 29, 28, 27
WRITE_ORDER = (ROOT_MTD, SIG_MTD, BOOT_MTD)
FILES = {ROOT_MTD: "root.ubi", SIG_MTD: "root_ro.sig", BOOT_MTD: "boot.img"}
ARTIFACTS = frozenset(FILES.values())
STATE_FILES = frozenset({"manifest.json", "media-qemu.json", "media-qemu.log",
                         "binding.json", "started", "receipt.json", "failure.json",
                         "return.json", "rearm-started", "rearm-receipt.json",
                         "rearm-failure.json", "replace-started", "replace-failure.json",
                         "lock", "misc-writer"})
MANIFEST = "rg500l-stock618-trial-v1"
BINDING = "rg500l-stock-install-binding-v1"
BOOT_RECEIPT = "rg500l-stock-install-boot-receipt-v1"
REPLACEMENT_BINDING = "rg500l-stock-install-replacement-binding-v1"
STARTED = "rg500l-stock-install-started-v1"
RECEIPT = "rg500l-stock-install-receipt-v1"
IDENTITY = WORK / "stock618-migration/identity"
WRAPPER_UPPER = "/overlay/upper" + stockrollback.WRAPPER_SERVICE
MARKER_DIR = str(PurePosixPath(stockrollback.MARKER_PATH).parent)
LIMITS = {ROOT_MTD: ubi.ROOT_LIMIT, SIG_MTD: 4096, BOOT_MTD: 32 << 20}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _read_private(path, limit, mode=0o600):
    with upgrade.regular(Path(path), limit) as stream:
        info = os.fstat(stream.fileno())
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == mode,
                f"expected a private file ({mode:04o})")
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, f"size changed: {Path(path).name}")
    return data


def _save_new(path, data, mode=0o600):
    path = Path(path)
    require(path.resolve() == path, "unsafe output path")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)
    require(path.read_bytes() == data, "output changed")


@contextmanager
def _host_lock(directory):
    path = Path(directory) / "lock"
    if os.path.lexists(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                "unsafe host lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another stock install is running") from None
        yield
    finally:
        os.close(fd)


@functools.lru_cache(maxsize=1)
def release():
    """Read and verify the fixed OTA once per process."""
    return stock618.inspect()


@dataclass(frozen=True)
class Capture:
    release: bytes
    devinfo: bytes
    raw1: bytes
    identity: str


def capture(directory=IDENTITY):
    """Read the same-unit serial-15 B capture and verify its factory signature."""
    directory = mtdpolicy.private_dir(Path(directory))
    release_data = _read_private(directory / "release", 64)
    match = RELEASE.fullmatch(release_data)
    require(match is not None, "capture is not a serial-15 B release")
    devinfo = _read_private(directory / "devinfo", 800)
    raw1 = _read_private(directory / "raw1", 2 << 20)
    misc = _read_private(directory / "misc", MISC_BYTES)
    identity = stockboot.verify_identity(release(), devinfo, raw1)
    require(stockboot.chip_id(devinfo) == identity, "capture device identity mismatch")
    require_b_control(control(misc))
    return Capture(release_data, devinfo, raw1, identity)


def misc_blocks(misc):
    require(isinstance(misc, (bytes, bytearray, memoryview)) and len(misc) == MISC_BYTES,
            "invalid misc image")
    return [bytes(misc[i * MISC_BLOCK:(i + 1) * MISC_BLOCK])
            for i in range(MISC_COPIES)]


def control(misc):
    """Return the 16-hex control shared by all four misc copies."""
    records = []
    for block in misc_blocks(misc):
        record = block[MISC_HEADER:MISC_HEADER + 32]
        require(record[:8] == MAGIC, "invalid boot control header")
        require(len(record) == 32, "short boot control record")
        records.append(record)
    require(len(set(records)) == 1, "boot control copies disagree")
    value = records[0][8:16].hex()
    require(re.fullmatch(r"[0-9a-f]{16}", value), "invalid boot control value")
    return value


def require_b_control(value):
    """A confirmed B may carry its own retry 0..6; A must stay at confirmed zero."""
    require(isinstance(value, str) and B_CONTROL_PATTERN.fullmatch(value) is not None,
            "not a confirmed B control state")
    return value


def check_boot(boot, source, identity, root_lebs, data_lebs, *, kernel_addr=None,
               diagnostic=False):
    """Verify the target-signed A boot and its exact stock kernel/DTB binding."""
    require(isinstance(boot, (bytes, bytearray, memoryview)), "invalid boot image")
    boot = bytes(boot)
    require(len(boot) < pack.BOOT_SIZE and boot[:8] == b"ANDROID!", "not an Android boot")
    size = mtk.u32(boot, 8)
    require(size == stock618.KERNEL_BYTES, "unexpected stock kernel length")
    kernel = boot[pack.PAGE:pack.PAGE + size]
    require(_sha(kernel) == stock618.KERNEL_GZIP_SHA256, "unexpected stock kernel")
    dtb = stockboot.device_tree(source, identity, "a", root_lebs=root_lebs,
                                data_lebs=data_lebs, diagnostic=diagnostic)
    kernel_addr = stockboot.KERNEL_ADDR if kernel_addr is None else kernel_addr
    header, payload = pack.unsigned(kernel, dtb, kernel_addr=kernel_addr)
    require(boot[:pack.PAGE] == header, "boot header does not reproduce")
    require(boot[pack.PAGE:pack.PAGE + len(payload)] == payload,
            "boot payload does not reproduce")
    signature = boot[pack.PAGE + len(payload):]
    require(len(signature) == stock618.BOOT_SIGNATURE_BYTES, "wrong boot signature length")
    mtk.check_pair(signature, payload, header)
    require(mtk.boot_tree(boot) == dtb, "boot tree changed during packing")
    return None


@functools.lru_cache(maxsize=2)
def ubiprobe_toolchain():
    from . import ubiprobe
    return ubiprobe.toolchain()


def build_target(name):
    """Compile the fixed misc writer from reviewed source."""
    require(name == "misc-writer", "invalid helper")
    source = HERE / "stock/install.c"
    cc, base = ubiprobe_toolchain()
    from . import image as image_module
    from .full import install as full_install
    usr = image_module.TREE / "staging_dir" / full_install.TARGET / "usr"
    includes = [HERE / "nand", usr / "include"]
    mtd_include = sorted(image_module.TREE.glob("build_dir/target-*/mtd-utils-*/include"))
    if mtd_include:
        includes.append(mtd_include[0])
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockinstall-helper-") as folder:
        target = Path(folder) / name
        env = dict(base, TMPDIR=folder)
        flags = ["-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s",
                 "-Wl,--build-id=none", "-ffunction-sections", "-fdata-sections",
                 "-Wl,--gc-sections"]
        result = subprocess.run(
            [cc, *flags, *(arg for path in includes for arg in ("-I", str(path))),
             "-L", str(usr / "lib"), str(source), "-lmbedcrypto", "-o", str(target)],
            cwd=folder, env=env, timeout=120,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        require(result.returncode == 0, "cannot build misc helper: "
                + result.stderr.decode("utf-8", "replace")[-800:])
        data = target.read_bytes()
    require(data[:4] == b"\x7fELF" and data[4:6] == b"\x02\x01"
            and data[18:20] == b"\xb7\0", "wrong target helper ABI")
    require(0 < len(data) <= 1 << 20, "oversized helper")
    return data


@dataclass(frozen=True)
class Batch:
    boot: bytes
    signature: bytes
    media: bytes
    manifest: dict
    media_qemu: bytes
    media_log: bytes

    def summary(self):
        return {
            "manifest_sha256": _sha(_canonical(self.manifest)),
            "media_qemu_sha256": _sha(self.media_qemu),
            "media_qemu_log_sha256": _sha(self.media_log),
            "files": self.manifest["files"],
            "geometry": self.manifest["geometry"],
            "source": self.manifest["source"],
        }

    def items(self):
        files = self.manifest["files"]
        return {27: self.boot[:files["boot.img"]["write_bytes"]],
                28: self.signature[:files["root_ro.sig"]["write_bytes"]],
                29: self.media[:files["root.ubi"]["write_bytes"]]}


def _manifest_file(directory, name, limit):
    path = Path(directory) / name
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid(), f"unsafe batch artifact: {name}")
    return upgrade.read(path, limit)


def _stockrelease_verify(directory, *, kernel_addr=None):
    try:
        from . import stockrelease
    except ImportError:
        raise RuntimeError("stockrelease verifier is not integrated; apply refused") from None
    if kernel_addr is not None:
        return stockrelease._verify(Path(directory), stock618.inspect(),
                                    kernel_addr=kernel_addr)
    require(getattr(stockrelease, "FORMAT", None) == MANIFEST
            and getattr(stockrelease, "FILES", None) == {
                "boot.img": (27, pack.BOOT_SIZE),
                "root_ro.sig": (28, stock618.ROOT_SIGNATURE_BYTES),
                "root.ubi": (29, ubi.ROOT_LIMIT)},
            "stockrelease manifest contract changed")
    return stockrelease.verify(Path(directory))


def load_batch(directory, *, verify=True, kernel_addr=None):
    """Verify the stockrelease package and bind its current-device boot."""
    directory = mtdpolicy.private_dir(Path(directory))
    names = {path.name for path in directory.iterdir()}
    files = names - STATE_FILES
    require(files == set(ARTIFACTS), "unexpected batch contents")
    media_qemu = _manifest_file(directory, "media-qemu.json", 64 << 10)
    media_log = _manifest_file(directory, "media-qemu.log", 2 << 20)
    manifest_raw = _manifest_file(directory, "manifest.json", 64 << 10)
    try:
        manifest = json.loads(manifest_raw)
    except json.JSONDecodeError:
        raise ValueError("invalid stockrelease manifest") from None
    if verify:
        verified = _stockrelease_verify(directory, kernel_addr=kernel_addr)
        require(isinstance(verified, dict) and set(manifest) <= set(verified)
                and all(verified[key] == value for key, value in manifest.items()),
                "stockrelease verifier returned a different manifest")
        manifest = verified
    require(manifest.get("format") == MANIFEST and manifest.get("slot") == "a"
            and manifest.get("kernel") == "6.18.55", "unexpected stockrelease manifest")
    source_info = manifest.get("source")
    require(isinstance(source_info, dict) and source_info.get("serial") == B_SERIAL
            and source_info.get("slot") == B_SLOT
            and re.fullmatch(SHA, str(source_info.get("release_sha256")))
            and re.fullmatch("[0-9a-f]{32}", str(source_info.get("batch"))),
            "manifest source is not the captured serial-15 B")
    captured = capture()
    require(source_info["release_sha256"] == _sha(captured.release)
            and source_info["batch"] == captured.release.splitlines()[1].decode(),
            "manifest source differs from the captured B marker")
    hardware = manifest.get("hardware")
    raw1_signature = captured.raw1[4096:4224] + captured.raw1[4256:4384]
    require(isinstance(hardware, dict)
            and hardware.get("devinfo_sha256") == _sha(captured.devinfo)
            and hardware.get("raw1_signature_sha256") == _sha(raw1_signature)
            and hardware.get("identity_sha256") == _sha(captured.identity),
            "manifest hardware differs from the captured device identity")
    entries = manifest.get("files")
    require(isinstance(entries, dict) and set(entries) == set(ARTIFACTS),
            "unexpected manifest file set")
    data = {}
    for name in ARTIFACTS:
        record = entries[name]
        require(isinstance(record, dict)
                and set(record) == {"mtd", "bytes", "sha256", "write_bytes"}
                and record["mtd"] == {value: number for number, value in FILES.items()}[name]
                and type(record["bytes"]) is int and type(record["write_bytes"]) is int
                and 0 < record["write_bytes"] <= record["bytes"]
                and type(record["sha256"]) is str and re.fullmatch(SHA, record["sha256"]),
                f"invalid manifest record: {name}")
        if name == "root.ubi":
            require(record["bytes"] == ubi.ROOT_LIMIT
                    and record["write_bytes"] % ubi.PEB == 0,
                    "invalid complete root media record")
        else:
            require(record["write_bytes"] == record["bytes"],
                    f"unexpected partial write for {name}")
        blob = _manifest_file(directory, name, LIMITS[record["mtd"]])
        require(len(blob) == record["bytes"] and _sha(blob) == record["sha256"],
                f"batch artifact changed: {name}")
        data[name] = blob
    geometry = manifest.get("geometry")
    require(isinstance(geometry, dict)
            and set(geometry) == {"root_lebs", "data_lebs", "bad_blocks"}
            and all(type(value) is int for value in geometry.values())
            and geometry["root_lebs"] > 0 and geometry["data_lebs"] >= 128
            and geometry["root_lebs"] + geometry["data_lebs"] == 940
            and geometry["bad_blocks"] == 0, "invalid stockrelease geometry")
    require(data["root.ubi"][entries["root.ubi"]["write_bytes"]:].count(b"\xff")
            == len(data["root.ubi"]) - entries["root.ubi"]["write_bytes"],
            "media tail is not erased")
    source = release()
    if verify:
        check_boot(data["boot.img"], source, captured.identity,
                   geometry["root_lebs"], geometry["data_lebs"],
                   kernel_addr=kernel_addr, diagnostic=manifest.get("diagnostic_boot", False))
    return Batch(data["boot.img"], data["root_ro.sig"], data["root.ubi"], manifest,
                 media_qemu, media_log)


def read_rows(text):
    rows, health = [], {}
    for line in text.splitlines():
        if line.startswith("HEALTH "):
            fields = line.split()
            require(len(fields) == 5 and fields[1].isdigit(), "invalid MTD health line")
            health[int(fields[1])] = tuple(int(value) for value in fields[2:])
        elif line.strip():
            fields = line.split()
            require(len(fields) == 3, "invalid MTD row")
            rows.append((fields[0], int(fields[1]), int(fields[2])))
    require(len(rows) == 50, "expected 50 MTD rows")
    return tuple(rows), health


def read_ubi(text):
    values = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        require(fields and fields[0] not in values, "duplicate UBI field")
        values[fields[0]] = fields[1:]
    require(set(values) == {"MTD", "UBI0", "RO", "ROOT", "DATA", "STATE", "UPPER", "WORK"},
            "incomplete UBI state")
    require(len(values["MTD"]) >= 1 and all(value.isdigit() for value in values["MTD"]),
            "invalid UBI attachment list")
    require(len(values["STATE"]) == 2 and all(value.isdigit() for value in values["STATE"]),
            "invalid volume state")
    require(values["UPPER"] in (["ok"], ["bad"]) and values["WORK"] in (["ok"], ["bad"]),
            "invalid overlay evidence")
    return (tuple(int(value) for value in values["MTD"]), int(values["UBI0"][0]),
            values["RO"][0], values["ROOT"][0], values["DATA"][0],
            tuple(int(value) for value in values["STATE"]),
            (values["UPPER"][0], values["WORK"][0]))


def _ls_entry(line):
    fields = line.split()
    require(len(fields) >= 8 and fields[0][:1] in ("-", "d", "l")
            and fields[1].isdigit() and fields[2].isdigit() and fields[4].isdigit(),
            "invalid ls row")
    return {"mode": fields[0], "links": int(fields[1]), "uid": int(fields[2]),
            "size": int(fields[4]), "path": fields[-1]}


def read_protection(text):
    files, current, same, link = {}, None, None, None
    for line in text.splitlines():
        if line.startswith("P "):
            current = line[2:]
            require(current.startswith("/") and current not in files, "invalid protection path")
            files[current] = {}
        elif line == "SAME":
            same = True
        elif line == "DIFF":
            same = False
        elif line.startswith("LINK "):
            link = line[5:]
        elif re.fullmatch(SHA + r"\s+/\S+", line):
            digest, path = line.split(None, 1)
            require(current == path and "sha256" not in files[current],
                    "unexpected protection digest")
            files[current]["sha256"] = digest
        elif line.strip():
            require(current is not None and not files[current],
                    "unexpected protection row")
            files[current].update(_ls_entry(line))
    require(same is not None and link is not None and current is not None,
            "incomplete protection evidence")
    return {"files": files, "same": same, "link": link}


def protection_digest(value):
    return _sha(_canonical(value))


def check_protection(value):
    """Device-side checks agreed with StockVerify; no wrapper execution."""
    require(value["same"] is True and value["link"] == "" and
            stockrollback.WRAPPER_SHA256 != stockrollback.ORIGINAL_SERVICE_SHA256,
            "B protection is not persistent or is shadowed")
    files = value["files"]
    for path in (stockrollback.WRAPPER_SERVICE, WRAPPER_UPPER,
                 stockrollback.ORIGINAL_SERVICE, MARKER_DIR, stockrollback.MARKER_PATH):
        require(path in files, f"missing B protection file: {path}")
    for path in (stockrollback.WRAPPER_SERVICE, WRAPPER_UPPER):
        row = files[path]
        require(row["mode"] == "-rwxr-xr-x" and row["links"] == 1 and row["uid"] == 0
                and row["size"] == len(stockrollback.WRAPPER_BYTES)
                and row["sha256"] == stockrollback.WRAPPER_SHA256,
                "unexpected B protection wrapper")
    original = files[stockrollback.ORIGINAL_SERVICE]
    require(original["mode"] == "-rwxr-xr-x" and original["links"] == 1
            and original["uid"] == 0
            and original["sha256"] == stockrollback.ORIGINAL_SERVICE_SHA256,
            "unexpected original B service")
    directory = files[MARKER_DIR]
    require(directory["mode"] == "drwx------" and directory["uid"] == 0,
            "unexpected B marker directory")
    marker = files[stockrollback.MARKER_PATH]
    require(marker["mode"] == "-rw-------" and marker["links"] == 1
            and marker["uid"] == 0 and marker["size"] == len(stockrollback.MARKER_BYTES)
            and marker["sha256"] == _sha(stockrollback.MARKER_BYTES),
            "unexpected B protection marker")
    return None


def check_mounts(raw):
    rows = []
    for line in raw.decode("utf-8", "strict").splitlines():
        left, separator, right = line.partition(" - ")
        require(separator and left.strip() and right.strip(), "invalid mount information")
        fields, source = left.split(), right.split()
        require(len(fields) >= 6 and len(source) >= 3, "invalid mount information")
        rows.append((fields[4], fields[2], source[0], source[1], source[2]))
        require(not re.fullmatch(r"31:(?:27|28|29)", fields[2])
                and not re.fullmatch(r"(?:.*/)?(?:mtd(?:block)?[:@]?(?:27|28|29)(?:ro)?|"
                                     r"(?:mtd[:@])?(?:boot|rootfs_sig|rootfs)_a)", source[1]),
                "A partition is mounted")
    root = [row for row in rows if row[0] == "/"]
    overlay = [row for row in rows if row[0] == "/overlay"]
    rom = [row for row in rows if row[0] == "/rom"]
    require(len(root) == len(overlay) == len(rom) == 1, "missing B root, overlay or ROM")
    _, _, kind, _, options = root[0]
    require(kind == "overlay" and "rw" in options.split(",")
            and "upperdir=/overlay/upper" in options.split(",")
            and "workdir=/overlay/work" in options.split(",")
            and any(part in ("lowerdir=/", "lowerdir=/rom")
                    for part in options.split(",")), "B root is not the expected overlay")
    kind, source, options = overlay[0][2], overlay[0][3], overlay[0][4]
    require(kind == "ubifs" and source in ("/dev/ubi0_1", "ubi0:rootfs_data")
            and "rw" in options.split(","), "B overlay is not the same-slot UBIFS")
    kind, source, options = rom[0][2], rom[0][3], rom[0][4]
    require(kind == "squashfs" and source == "/dev/ubiblock0_0"
            and "ro" in options.split(","), "B ROM is not read-only")
    return None


def check_pmt(pmt):
    require(isinstance(pmt, bytes) and len(pmt) == PMT_BYTES, "invalid PMT image")
    parts = mtdpolicy.geometry()
    entry = struct.Struct("<64sQ8xQ8x")
    copies = []
    for base in (0, ubi.PEB):
        records = []
        for i, (name, offset, size) in enumerate(parts):
            record = entry.unpack_from(pmt, base + 8 + i * entry.size)
            require(record == (name.encode().ljust(64, b"\0"), size, offset),
                    f"PMT copy differs at mtd{i}")
            records.append(record)
        copies.append(records)
    require(copies[0] == copies[1], "PMT copies disagree")
    return _sha(pmt)


def check_mtd(rows):
    require(list(rows) == mtdpolicy.geometry(), "device MTD layout differs")
    return _sha(_canonical([list(row) for row in rows]))


@dataclass(frozen=True)
class State:
    boot_id: str
    uptime: int
    cmdline: tuple
    release: bytes
    mountinfo: bytes
    ubi_mtd: tuple
    ubi0_mtd: int
    ro_mode: str
    volumes: tuple
    corrupted: tuple
    upper_work: tuple
    mtd: tuple
    health: dict
    pmt: bytes
    misc: bytes
    devinfo: bytes
    protection: dict


def check_state(state, expected, *, protection=True):
    require(re.fullmatch(ID, state.boot_id) is not None, "invalid boot identity")
    require(type(state.uptime) is int and state.uptime > 300, "B uptime is not stable")
    require(state.release == expected.release, "B release changed")
    require(RELEASE.fullmatch(state.release) is not None
            and stockboot.chip_id(state.devinfo) == expected.identity,
            "B device identity mismatch")
    require(state.devinfo == expected.devinfo, "live device identity differs from capture")
    if expected.misc_sha256 is not None:
        require(_sha(state.misc) == expected.misc_sha256, "B misc changed")
    value = control(state.misc)
    if expected.control is None:
        require_b_control(value)
    else:
        require(value == expected.control, "unexpected prepared control state")
    # Serial 15's initramfs attaches B itself, without a ubi.mtd argument.
    require([token for token in state.cmdline if token.startswith("bootslot=")]
            == ["bootslot=b"]
            and [token for token in state.cmdline if token.startswith("ubi.mtd=")]
            in ([], ["ubi.mtd=42"]), "B command line conflicts with its mounted root")
    require(state.ubi_mtd == (42,), "A is attached or B UBI is missing")
    require(state.ubi0_mtd == 42 and state.ro_mode == "0", "B UBI device is not writable")
    require(state.volumes == ("rootfs", "rootfs_data"), "unexpected B volume names")
    require(state.corrupted == (0, 0), "B volume reports corruption")
    require(state.upper_work == ("ok", "ok"), "B overlay upper/work is missing")
    check_mounts(state.mountinfo)
    check_mtd(state.mtd)
    check_pmt(state.pmt)
    for index in (3, 27, 28, 29, 40, 41, 42, 49):
        require(state.health.get(index) == (0, 0, 0), f"MTD {index} is not healthy")
    if protection:
        check_protection(state.protection)
    if expected.boot_id is not None:
        require(state.boot_id == expected.boot_id, "device rebooted; bind a new batch")
    if expected.pmt_sha256 is not None:
        require(_sha(state.pmt) == expected.pmt_sha256, "PMT changed after preflight")
    return None


def state_record(state):
    rows = [list(row) for row in state.mtd]
    return {
        "boot_id": state.boot_id,
        "serial": int(state.release.splitlines()[0]),
        "batch": state.release.splitlines()[1].decode(),
        "slot": state.release.splitlines()[2].decode(),
        "release_sha256": _sha(state.release),
        "misc_sha256": _sha(state.misc),
        "control": control(state.misc),
        "pmt_sha256": _sha(state.pmt),
        "mtd_sha256": check_mtd(state.mtd),
        "mountinfo_sha256": _sha(state.mountinfo),
        "cmdline_sha256": _sha(b" ".join(token.encode() for token in state.cmdline)),
        "devinfo_sha256": _sha(state.devinfo),
        "identity_sha256": _sha(stockboot.chip_id(state.devinfo)),
        "ubi_mtd": list(state.ubi_mtd),
        "protection_sha256": protection_digest(state.protection),
        "usb": {"port": PORT, "ids": ":".join(USB_IDS), "product": USB_PRODUCT},
        "mtd_rows": rows,
    }


@dataclass(frozen=True)
class Expect:
    release: bytes
    misc_sha256: str | None
    devinfo: bytes
    identity: str
    boot_id: str | None = None
    pmt_sha256: str | None = None
    control: str | None = None


def expect_from_capture(captured):
    # The live B may carry its own retry 0..6; bind its actual misc in preflight.
    return Expect(captured.release, None, captured.devinfo, captured.identity)


def check_usb_product(port=PORT):
    root = (abaccept.USB / port).resolve(strict=True)
    require(root.name == port, "USB port changed")
    require((root / "idVendor").read_text().strip() == USB_IDS[0]
            and (root / "idProduct").read_text().strip() == USB_IDS[1],
            "wrong USB identity")
    require((root / "product").read_text().strip() == USB_PRODUCT, "wrong USB product")
    return USB_PRODUCT


class Device:
    """Narrow ADB transport with an explicit remote exit sentinel."""

    def __init__(self, port, interface, transport):
        self.port = port
        self.interface = interface
        self.transport = transport
        self.adb = ["adb", "-t", transport]

    def refresh(self):
        require(self.port == PORT, "unsupported USB port")
        check_usb_product(self.port)
        require(abaccept.identify(SimpleNamespace(port=self.port)) == self.interface,
                "USB interface changed")
        require(abaccept._transport(abaccept._run(["adb", "devices", "-l"]),
                                    self.port) == self.transport,
                "ADB transport changed")

    def _run(self, args, timeout):
        try:
            result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError("device command timed out; outcome uncertain") from None
        require(result.returncode == 0, "device command failed: "
                + result.stderr.decode("utf-8", "replace")[-300:])
        return result.stdout

    @staticmethod
    def _wrap(script):
        # ADB can return host rc 0 while the remote command failed or printed
        # nothing.  Keep the proven argv shape but append a strict remote code.
        return ("set +e\n( set -e\n" + script + "\n)\nrc=$?\n"
                "printf '\\nRG_EXIT=%s\\n' \"$rc\"\nexit \"$rc\"")

    @staticmethod
    def _remote(out):
        marker = b"\nRG_EXIT="
        index = out.rfind(marker)
        require(index >= 0, "missing remote exit marker")
        tail = out[index + len(marker):]
        require(tail.endswith(b"\n") and tail.count(b"\n") == 1
                and tail[:-1].isdigit(), "invalid remote exit marker")
        code = int(tail[:-1])
        body = out[:index]
        if code:
            raise RuntimeError(f"remote command failed ({code}): "
                               + body.decode("utf-8", "replace")[-300:])
        return body

    def text(self, script, timeout=30):
        command = self._wrap(script)
        require(len(command.encode()) + len(b"exec:\0") <= 4096, "ADB request too long")
        return self._remote(self._run([*self.adb, "exec-out", "sh", "-ec", command],
                                      timeout)).decode("ascii").replace("\r\n", "\n")

    def binary(self, path, timeout=185):
        require(path.startswith("/") and "\n" not in path, "invalid device path")
        command = self._wrap("cat " + path)
        return self._remote(self._run([*self.adb, "exec-out", "sh", "-ec", command],
                                      timeout))

    def push(self, local, remote, timeout=600):
        require(remote.startswith("/tmp/rg-stockinstall.") and ".." not in remote,
                "invalid device staging path")
        self._run([*self.adb, "push", str(local), remote], timeout)
        return None

    def run(self, remote, timeout=900):
        require(remote.startswith("/tmp/rg-stockinstall.") and ".." not in remote,
                "invalid device staging path")
        command = self._wrap("sh " + remote)
        return self._remote(self._run([*self.adb, "exec-out", "sh", "-ec", command],
                                      timeout))

    def reboot(self, boot_id):
        script = (f"set -eu\ntest \"$(cat /proc/sys/kernel/random/boot_id)\" = {boot_id}\n"
                  "sync\nprintf 'RG-REBOOT-DISPATCH\\n'\nreboot")
        print("RG-REBOOT-DISPATCH", flush=True)
        try:
            result = subprocess.run([*self.adb, "exec-out", "sh", "-ec", script],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
        except subprocess.TimeoutExpired as error:
            output = getattr(error, "stdout", None) or getattr(error, "output", b"") or b""
            return "dispatched" if b"RG-REBOOT-DISPATCH" in output else "unknown"
        output = result.stdout or b""
        if b"RG-REBOOT-DISPATCH" in output:
            return "dispatched"
        return "unknown"


def open_device(port=PORT):
    require(port == PORT, "unsupported USB port")
    check_usb_product(port)
    try:
        interface = abaccept.identify(SimpleNamespace(port=port))
        transport = abaccept._transport(abaccept._run(["adb", "devices", "-l"]), port)
    except (OSError, ValueError, KeyError, TypeError, IndexError,
            subprocess.SubprocessError) as error:
        raise RuntimeError("cannot bind the current USB management port") from error
    return Device(port, interface, transport)


MTD_SCRIPT = r"""
set -eu
i=0
while [ "$i" -lt 50 ]; do
    printf '%s ' "$(cat /sys/class/mtd/mtd$i/name)"
    printf '%s ' "$(cat /sys/class/mtd/mtd$i/offset)"
    printf '%s\n' "$(cat /sys/class/mtd/mtd$i/size)"
    i=$((i + 1))
done
test ! -e /sys/class/mtd/mtd50
for i in 3 27 28 29 40 41 42 49; do
    printf 'HEALTH %s ' "$i"
    printf '%s ' "$(cat /sys/class/mtd/mtd$i/bad_blocks)"
    printf '%s ' "$(cat /sys/class/mtd/mtd$i/ecc_failures)"
    printf '%s\n' "$(cat /sys/class/mtd/mtd$i/corrected_bits)"
done
"""

UBI_SCRIPT = r"""
set -eu
printf 'MTD'
for f in /sys/class/ubi/ubi*/mtd_num; do printf ' %s' "$(cat "$f")"; done
printf '\nUBI0 %s\n' "$(cat /sys/class/ubi/ubi0/mtd_num)"
printf 'RO %s\n' "$(cat /sys/class/ubi/ubi0/ro_mode)"
printf 'ROOT %s\n' "$(cat /sys/class/ubi/ubi0_0/name)"
printf 'DATA %s\n' "$(cat /sys/class/ubi/ubi0_1/name)"
printf 'STATE %s %s\n' "$(cat /sys/class/ubi/ubi0_0/corrupted)" "$(cat /sys/class/ubi/ubi0_1/corrupted)"
if [ -d /overlay/upper ] && [ ! -L /overlay/upper ]; then echo 'UPPER ok'; else echo 'UPPER bad'; fi
if [ -d /overlay/work ] && [ ! -L /overlay/work ]; then echo 'WORK ok'; else echo 'WORK bad'; fi
"""

PROTECTION_SCRIPT = r"""
set -eu
for p in /etc/init.d/rg-ab /overlay/upper/etc/init.d/rg-ab /rom/etc/init.d/rg-ab \
         /overlay/rg500l-protect /overlay/rg500l-protect/active; do
    printf 'P %s\n' "$p"
    ls -ldn "$p" 2>/dev/null || true
    if [ -f "$p" ] && [ ! -L "$p" ]; then sha256sum "$p"; fi
done
if cmp -s /etc/init.d/rg-ab /overlay/upper/etc/init.d/rg-ab; then echo SAME; else echo DIFF; fi
printf 'LINK %s\n' "$(readlink /etc/init.d/rg-ab || true)"
"""


def read_devinfo(device):
    """Read the 800-byte identity from the current 6.18 atag (804, count 200)."""
    raw = device.binary("/proc/device-tree/chosen/atag,devinfo")
    require(len(raw) == 804 and struct.unpack_from("<I", raw, 0)[0] == 200,
            "unexpected atag devinfo")
    return raw[4:]


def inspect(device):
    """Read only the bound B state; every field is later checked."""
    device.refresh()
    boot_id = device.text("cat /proc/sys/kernel/random/boot_id").strip()
    uptime = device.text("cut -d. -f1 /proc/uptime").strip()
    require(uptime.isdigit(), "invalid B uptime")
    cmdline = tuple(device.text("cat /proc/cmdline").split())
    release_data = device.text("cat /rom/etc/rg500l/release").encode("ascii")
    mountinfo = device.text("cat /proc/self/mountinfo").encode("ascii")
    mtd, health = read_rows(device.text(MTD_SCRIPT))
    ubi_mtd, ubi0, ro_mode, root_name, data_name, corrupted, upper_work = read_ubi(device.text(UBI_SCRIPT))
    pmt = device.binary("/dev/mtd49ro")
    require(len(pmt) == PMT_BYTES, "short PMT")
    misc = device.binary("/dev/mtd3ro")
    require(len(misc) == MISC_BYTES, "short misc")
    devinfo = read_devinfo(device)
    protection = read_protection(device.text(PROTECTION_SCRIPT))
    return State(boot_id, int(uptime), cmdline, release_data, mountinfo, ubi_mtd, ubi0,
                 ro_mode, (root_name, data_name), corrupted, upper_work, mtd, health,
                 pmt, misc, devinfo, protection)


def build_binding(batch, state, helper):
    record = state_record(state)
    binding = {
        "format": BINDING,
        "slot": "a",
        "gates": {"timer": True, "bguard": "install_script"},
        "artifacts": batch.summary(),
        "helper": {"sha256": _sha(helper), "bytes": len(helper)},
        "device": record,
        "apply_allowed": True,
    }
    return binding


def build_replacement_binding(batch, state, helper, old_binding, old_receipt):
    return {
        "format": REPLACEMENT_BINDING,
        "slot": "a",
        "gates": {"timer": True, "bguard": "installed"},
        "artifacts": batch.summary(),
        "helper": {"sha256": _sha(helper), "bytes": len(helper)},
        "device": state_record(state),
        "previous_binding_sha256": _sha(_canonical(old_binding)),
        "previous_receipt_sha256": _sha(_canonical(old_receipt)),
        "apply_allowed": False,
        "rearm_allowed": True,
    }


def load_binding(directory, batch):
    directory = mtdpolicy.private_dir(Path(directory))
    path = directory / "binding.json"
    data = _read_private(path, 64 << 10)
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        raise ValueError("invalid binding JSON") from None
    require(isinstance(value, dict) and value.get("slot") == "a",
            "binding is not a stock install binding")
    if value.get("format") == BINDING:
        require(value.get("apply_allowed") is True
                and value.get("gates") == {"timer": True, "bguard": "install_script"},
                "binding is not a complete stock install gate")
    elif value.get("format") == REPLACEMENT_BINDING:
        require(value.get("apply_allowed") is False
                and value.get("rearm_allowed") is True
                and value.get("gates") == {"timer": True, "bguard": "installed"}
                and re.fullmatch(SHA, str(value.get("previous_binding_sha256")))
                and re.fullmatch(SHA, str(value.get("previous_receipt_sha256"))),
                "replacement binding is incomplete")
    else:
        raise ValueError("unknown binding format")
    require(value.get("artifacts") == batch.summary(), "artifact binding changed")
    helper = _read_private(directory / "misc-writer", 1 << 20, 0o700)
    require(value.get("helper") == {"sha256": _sha(helper), "bytes": len(helper)},
            "misc helper binding changed")
    device = value.get("device")
    require(isinstance(device, dict) and set(device) == {
        "boot_id", "serial", "batch", "slot", "release_sha256", "misc_sha256", "control",
        "pmt_sha256", "mtd_sha256", "mountinfo_sha256", "cmdline_sha256", "devinfo_sha256",
        "identity_sha256", "ubi_mtd", "protection_sha256", "usb", "mtd_rows"},
        "invalid device binding")
    control_ok = (B_CONTROL_PATTERN.fullmatch(str(device["control"])) is not None
                  if value["format"] == BINDING
                  else _is_fallback(device["control"]))
    require(device["serial"] == B_SERIAL and device["slot"] == B_SLOT and control_ok
            and re.fullmatch("[0-9a-f]{32}", str(device["batch"]))
            and re.fullmatch(ID, device["boot_id"]), "invalid serial-15 B binding")
    return value


def _write_binding(directory, binding):
    path = Path(directory) / "binding.json"
    data = _canonical(binding)
    if os.path.lexists(path):
        require(_read_private(path, 64 << 10) == data, "binding already exists and differs")
        return path
    _save_new(path, data, 0o600)
    return path


def preflight(directory, *, device=None):
    """Read the live B and write a one-time binding; no NAND write."""
    directory = mtdpolicy.private_dir(Path(directory))
    with _host_lock(directory):
        require(not os.path.lexists(directory / "started"), "batch already started")
        batch = load_batch(directory)
        captured = capture()
        helper = build_target("misc-writer")
        path = directory / "misc-writer"
        if os.path.lexists(path):
            require(_read_private(path, 1 << 20, 0o700) == helper, "misc helper changed")
        else:
            _save_new(path, helper, 0o700)
        live = device if device is not None else open_device()
        state = inspect(live)
        check_state(state, expect_from_capture(captured), protection=False)
        try:
            check_protection(state.protection)
            bguard = "installed"
        except ValueError:
            bguard = "install_script"
        binding = build_binding(batch, state, helper)
        _write_binding(directory, binding)
        return {"status": "preflight", "apply_allowed": True, "bguard": bguard,
                "binding_sha256": _sha(_canonical(binding)),
                "device": binding["device"], "artifacts": binding["artifacts"],
                "helper": binding["helper"]}


def _expect_from_binding(binding):
    captured = capture()
    device = binding["device"]
    require(_sha(captured.release) == device["release_sha256"], "capture release changed")
    require(_sha(captured.devinfo) == device["devinfo_sha256"], "capture device changed")
    return Expect(captured.release, device["misc_sha256"], captured.devinfo,
                  captured.identity, device["boot_id"], device["pmt_sha256"])


def _compare_binding(state, binding, *, protection=True):
    record = state_record(state)
    expected = dict(binding["device"])
    if not protection:
        record.pop("protection_sha256", None)
        expected.pop("protection_sha256", None)
    require(record == expected, "live B state differs from preflight binding")


def check_prepared(state, binding, *, control=FALLBACK):
    """After a misc-only transition only misc/control may differ."""
    record = state_record(state)
    for key, value in binding["device"].items():
        if key in ("misc_sha256", "control", "protection_sha256"):
            continue
        require(record[key] == value, f"prepared B state changed: {key}")
    require(record["control"] == control, "misc transition did not persist")
    return None


def _stage(batch, helper, directory):
    folder = tempfile.TemporaryDirectory(dir=directory, prefix=".stage-")
    root = Path(folder.name)
    items = {}
    for index, number in enumerate(WRITE_ORDER):
        name = FILES[number]
        data = batch.items()[number]
        path = root / f"{index}-{name}"
        with path.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        items[number] = (path, _sha(data), len(data))
    helper_path = root / "misc-writer"
    with helper_path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o700)
        stream.write(helper)
        stream.flush()
        os.fsync(stream.fileno())
    return folder, items, helper_path


def _remote_stage(device):
    text = device.text("mktemp -d /tmp/rg-stockinstall.XXXXXX").strip()
    require(re.fullmatch(r"/tmp/rg-stockinstall\.[A-Za-z0-9]{6}", text) is not None,
            "unsafe device staging directory")
    device.text(f"chmod 700 {text}")
    return text


def _free_ram(device):
    value = device.text("df -k /tmp | tail -n 1 | awk '{print $4}'").strip()
    require(value.isdigit(), "invalid device RAM free space")
    return int(value) * 1024


def _upload(device, remote, name, path, digest, mode):
    target = remote + "/" + name
    require(re.fullmatch(r"/tmp/rg-stockinstall\.[A-Za-z0-9]{6}", remote)
            and name in (*FILES.values(), "misc-writer", "bguard.sh", "run.sh",
                         "replace.sh"),
            "unsafe device upload path")
    device.push(path, target)
    observed = device.text(f'sha256sum {target}').split()
    require(observed == [digest, target], "device upload hash mismatch")
    device.text(f"chmod {mode:o} {target}\ntest -f {target}\ntest ! -L {target}")


def write_script(remote, state, uploads, misc_sha256):
    """Build the single locked script using the fixed C --write-a path."""
    helper = f"{remote}/misc-writer"
    lines = [
        "set -eu",
        "umask 077",
        f"cd {remote}",
        "exec 9</tmp/rg500l-slot.lock",
        "flock -n 9",
        f'test "$(cat /proc/sys/kernel/random/boot_id)" = {state.boot_id}',
        f'test "$(sha256sum /dev/mtd3ro)" = "{misc_sha256}  /dev/mtd3ro"',
        f'test "$(sha256sum {helper})" = "{uploads["helper"][0]}  {helper}"',
    ]
    release = state.release.decode("ascii").splitlines()
    require(len(release) == 3, "invalid B release")
    lines.append('test "$(cat /rom/etc/rg500l/release)" = "$(printf '
                 + " ".join(shlex.quote(value) for value in ("%s\n%s\n%s\n", *release))
                 + ')"')
    lines.extend([
        f'test "$(sha256sum {stockrollback.WRAPPER_SERVICE})" = "'
        f'{stockrollback.WRAPPER_SHA256}  {stockrollback.WRAPPER_SERVICE}"',
        f'test "$(sha256sum {WRAPPER_UPPER})" = "'
        f'{stockrollback.WRAPPER_SHA256}  {WRAPPER_UPPER}"',
        f'test "$(sha256sum {stockrollback.ORIGINAL_SERVICE})" = "'
        f'{stockrollback.ORIGINAL_SERVICE_SHA256}  {stockrollback.ORIGINAL_SERVICE}"',
        f'test "$(sha256sum {stockrollback.MARKER_PATH})" = "'
        f'{_sha(stockrollback.MARKER_BYTES)}  {stockrollback.MARKER_PATH}"',
        f'"{helper}" --write-a {state.boot_id} {uploads[29][0]} '
        f'{uploads[28][0]} {uploads[27][0]}',
        f'test "$(sha256sum /dev/mtd3ro)" = "{misc_sha256}  /dev/mtd3ro"',
        f'"{helper}" --select-a {state.boot_id}',
        'sync',
        'echo SELECTED',
        'echo COMPLETE',
    ])
    return "\n".join(lines).encode() + b"\n"


def _upload_all(device, remote, stage, helper, helper_path):
    total = sum(size for _, _, size in stage.values()) + len(helper)
    require(_free_ram(device) > total + (16 << 20), "not enough RAM for device staging")
    uploads = {}
    for number, (path, digest, size) in stage.items():
        _upload(device, remote, FILES[number], path, digest, 0o600)
        uploads[number] = (digest, size)
    _upload(device, remote, "misc-writer", helper_path, _sha(helper), 0o700)
    uploads["helper"] = (_sha(helper), len(helper))
    return uploads


def check_replacement(state, binding, control):
    """Stable B hardware/layout; a new boot may carry a new boot profile."""
    record = state_record(state)
    skip = {"boot_id", "misc_sha256", "control", "protection_sha256",
            "cmdline_sha256", "mountinfo_sha256"}
    for key, value in binding["device"].items():
        if key in skip:
            continue
        require(record[key] == value, f"replacement B state changed: {key}")
    require(record["boot_id"] != binding["device"]["boot_id"],
            "replacement did not reboot the source B")
    require(record["control"] == control, "replacement misc control differs")
    return None


def replace_script(remote, state, boot_sha, helper_sha, misc_sha):
    lines = [
        "set -eu", "umask 077", f"cd {remote}",
        "exec 9</tmp/rg500l-slot.lock", "flock -n 9",
        f'test "$(cat /proc/sys/kernel/random/boot_id)" = {state.boot_id}',
        f'test "$(sha256sum /dev/mtd3ro)" = "{misc_sha}  /dev/mtd3ro"',
        f'test "$(sha256sum misc-writer)" = "{helper_sha}  misc-writer"',
        f'test "$(sha256sum boot.img)" = "{boot_sha}  boot.img"',
        f'test "$(sha256sum {stockrollback.WRAPPER_SERVICE})" = "'
        f'{stockrollback.WRAPPER_SHA256}  {stockrollback.WRAPPER_SERVICE}"',
        f'test "$(sha256sum {WRAPPER_UPPER})" = "'
        f'{stockrollback.WRAPPER_SHA256}  {WRAPPER_UPPER}"',
        f'test "$(sha256sum {stockrollback.ORIGINAL_SERVICE})" = "'
        f'{stockrollback.ORIGINAL_SERVICE_SHA256}  {stockrollback.ORIGINAL_SERVICE}"',
        f'test "$(sha256sum {stockrollback.MARKER_PATH})" = "'
        f'{_sha(stockrollback.MARKER_BYTES)}  {stockrollback.MARKER_PATH}"',
        f'"./misc-writer" --replace-boot {state.boot_id} {boot_sha}',
        f'"./misc-writer" --rearm-a {state.boot_id}',
        "sync", "echo SELECTED", "echo COMPLETE",
    ]
    return "\n".join(lines).encode() + b"\n"


def _install_bguard(device, remote, state):
    """Run StockVerify's idempotent Bguard installer outside the slot lock."""
    script = stockrollback.install_script(state.boot_id, _sha(state.release), _sha(state.misc))
    require(isinstance(script, bytes) and script.startswith(b"#!/bin/sh\n"),
            "invalid Bguard installer")
    with tempfile.NamedTemporaryFile(dir=WORK, prefix="stockinstall-bguard-",
                                     delete=False) as stream:
        stream.write(script)
        stream.flush()
        os.fchmod(stream.fileno(), 0o700)
        os.fsync(stream.fileno())
        path = Path(stream.name)
    try:
        _upload(device, remote, "bguard.sh", path, _sha(script), 0o700)
        output = device.run(remote + "/bguard.sh")
    finally:
        path.unlink(missing_ok=True)
    require(any(line in output.splitlines() for line in
                (b"RG-STOCKROLLBACK installed", b"RG-STOCKROLLBACK already installed")),
            "Bguard installer did not acknowledge")
    return output


def _prepare(device, remote, state, helper_digest):
    device.refresh()
    helper = f"{remote}/misc-writer"
    script = ("set -eu\n"
              "exec 9</tmp/rg500l-slot.lock\n"
              "flock -n 9\n"
              f'test "$(sha256sum {helper})" = "{helper_digest}  {helper}"\n'
              f"{helper} --prepare-target {state.boot_id}\n")
    output = device.text(script)
    require("PREPARED" in output, "misc preparation failed; no A write")
    return output


def _write_and_reboot(device, remote, state, misc_sha256):
    device.refresh()
    output = device.run(remote + "/run.sh")
    for marker in (b"WROTE-29", b"WROTE-28", b"WROTE-27", b"SELECTED", b"COMPLETE"):
        require(marker in output.splitlines(), f"missing write acknowledgement: {marker.decode()}")
    return device.reboot(state.boot_id)


def apply(directory, *, device=None):
    """One-time protected write; explicit apply only."""
    directory = mtdpolicy.private_dir(Path(directory))
    trial.check_host()
    with _host_lock(directory):
        require(not os.path.lexists(directory / "started"), "install already started; do not retry")
        require(not os.path.lexists(directory / "receipt.json"), "install already completed")
        batch = load_batch(directory)
        binding = load_binding(directory, batch)
        helper = _read_private(directory / "misc-writer", 1 << 20, 0o700)
        require(_sha(helper) == binding["helper"]["sha256"], "misc helper changed")
        captured = capture()
        live = device if device is not None else open_device()
        state = inspect(live)
        check_state(state, _expect_from_binding(binding), protection=False)
        _compare_binding(state, binding, protection=False)
        started = _canonical({"format": STARTED, "boot_id": state.boot_id,
                              "binding_sha256": _sha(_canonical(binding)),
                              "artifacts": binding["artifacts"]})
        _save_new(directory / "started", started, 0o600)
        folder = None
        try:
            folder, stage, helper_path = _stage(batch, helper, directory)
            remote = _remote_stage(live)
            uploads = _upload_all(live, remote, stage, helper, helper_path)
            _install_bguard(live, remote, state)
            guarded = inspect(live)
            check_state(guarded, _expect_from_binding(binding))
            _compare_binding(guarded, binding, protection=False)
            _prepare(live, remote, guarded, uploads["helper"][0])
            prepared = inspect(live)
            check_state(prepared, Expect(captured.release, None, captured.devinfo,
                                         captured.identity, state.boot_id,
                                         binding["device"]["pmt_sha256"], FALLBACK))
            check_prepared(prepared, binding)
            script = write_script(remote, prepared, uploads, _sha(prepared.misc))
            script_path = Path(folder.name) / "run.sh"
            with script_path.open("xb") as stream:
                os.fchmod(stream.fileno(), 0o700)
                stream.write(script)
                stream.flush()
                os.fsync(stream.fileno())
            _upload(live, remote, "run.sh", script_path, _sha(script), 0o700)
            reboot = _write_and_reboot(live, remote, prepared, _sha(prepared.misc))
            receipt = {
                "format": RECEIPT, "status": "control-updated",
                "boot_id": state.boot_id, "binding_sha256": _sha(_canonical(binding)),
                "artifacts": binding["artifacts"], "writes": list(WRITE_ORDER),
                "source_control": binding["device"]["control"],
                "prepared_control": FALLBACK, "control": TRY_A, "reboot": reboot,
            }
            _save_new(directory / "receipt.json", _canonical(receipt), 0o600)
            return receipt
        except BaseException as error:
            failure = {"format": RECEIPT, "status": "stopped", "boot_id": state.boot_id,
                       "error": str(error)[:500], "do_not_retry": True}
            try:
                _save_new(directory / "failure.json", _canonical(failure), 0o600)
            except OSError:
                pass
            raise
        finally:
            if folder is not None:
                folder.cleanup()


def observe(*, device=None):
    """Read-only, explicit state observation; never opens a write path."""
    live = device if device is not None else open_device()
    state = inspect(live)
    return {"device": state_record(state), "apply_allowed": False,
            "note": "read-only observation; run preflight to bind a batch"}


def _apply_receipt(directory, binding, batch):
    data = _read_private(Path(directory) / "receipt.json", 64 << 10)
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        raise ValueError("invalid apply receipt") from None
    if isinstance(value, dict) and value.get("format") == BOOT_RECEIPT:
        require(binding.get("format") == REPLACEMENT_BINDING
                and value.get("status") == "boot-updated" and value.get("writes") == [27]
                and value.get("control") == TRY_A
                and value.get("binding_sha256") == _sha(_canonical(binding))
                and value.get("artifacts") == batch.summary()
                and value.get("boot_id") == binding["device"]["boot_id"],
                "replacement receipt does not match its binding")
        parent = value.get("previous")
        provenance = value.get("provenance")
        require(isinstance(parent, dict) and isinstance(provenance, dict)
                and parent.get("format") == RECEIPT
                and parent.get("status") == "control-updated"
                and parent.get("control") == TRY_A
                and parent.get("writes") == list(WRITE_ORDER)
                and parent.get("binding_sha256") == binding["previous_binding_sha256"]
                and _sha(_canonical(parent)) == binding["previous_receipt_sha256"],
                "replacement lacks the original complete installation")
        prior = parent.get("artifacts", {})
        current = batch.summary()
        require(isinstance(prior, dict)
                and prior.get("source") == current["source"]
                and prior.get("geometry") == current["geometry"]
                and all(prior.get("files", {}).get(name) == current["files"][name]
                        for name in ("root.ubi", "root_ro.sig"))
                and value.get("boot_sha256") == current["files"]["boot.img"]["sha256"]
                and provenance == {
                    "old_manifest_sha256": prior.get("manifest_sha256"),
                    "new_manifest_sha256": current["manifest_sha256"],
                    "root_sha256": current["files"]["root.ubi"]["sha256"],
                    "root_signature_sha256": current["files"]["root_ro.sig"]["sha256"],
                    "old_boot_sha256": prior.get("files", {}).get("boot.img", {}).get("sha256"),
                    "new_boot_sha256": current["files"]["boot.img"]["sha256"],
                    "old_receipt_sha256": binding["previous_receipt_sha256"],
                    "old_binding_sha256": binding["previous_binding_sha256"],
                }, "replacement provenance changes the installed root")
        return value
    require(isinstance(value, dict) and value.get("format") == RECEIPT
            and value.get("status") == "control-updated"
            and value.get("control") == TRY_A
            and value.get("writes") == list(WRITE_ORDER)
            and value.get("binding_sha256") == _sha(_canonical(binding))
            and value.get("artifacts") == batch.summary()
            and re.fullmatch(ID, str(value.get("boot_id"))) is not None,
            "apply receipt is incomplete or belongs to another batch")
    return value


def read_return(directory):
    path = Path(directory) / "return.json"
    data = _read_private(path, 64 << 10)
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        raise ValueError("invalid return observation") from None
    require(isinstance(value, dict) and set(value) == {
        "format", "manifest_sha256", "a_boot_id", "b_boot_id", "a_kernel",
        "a_root_mtd", "return_control", "return_reason"},
        "invalid return observation fields")
    require(value["format"] == RETURN
            and re.fullmatch(SHA, str(value["manifest_sha256"])) is not None
            and re.fullmatch(ID, str(value["a_boot_id"])) is not None
            and re.fullmatch(ID, str(value["b_boot_id"])) is not None
            and value["a_boot_id"] != value["b_boot_id"]
            and value["a_kernel"] == "6.18.55" and value["a_root_mtd"] == 29
            and _is_fallback(value["return_control"])
            and value["return_reason"] in ("timeout", "wdt", "manual"),
            "return observation is not a confirmed A trial return")
    return value


def _rearm_run(device, remote, state, helper_digest):
    helper = f"{remote}/misc-writer"
    script = ("set -eu\n"
              "exec 9</tmp/rg500l-slot.lock\n"
              "flock -n 9\n"
              f'test "$(sha256sum {helper})" = "{helper_digest}  {helper}"\n'
              f"{helper} --rearm-a {state.boot_id}\n")
    output = device.text(script)
    require("REARMED" in output, "rearm misc transition failed")
    return output


def rearm(directory, *, device=None):
    """Explicitly re-arm the same signed A after a confirmed return to B."""
    directory = mtdpolicy.private_dir(Path(directory))
    trial.check_host()
    with _host_lock(directory):
        require(not os.path.lexists(directory / "rearm-started"),
                "rearm already started; do not retry")
        batch = load_batch(directory)
        binding = load_binding(directory, batch)
        receipt = _apply_receipt(directory, binding, batch)
        observed = read_return(directory)
        require(observed["manifest_sha256"] == receipt["artifacts"]["manifest_sha256"]
                and observed["manifest_sha256"] == batch.summary()["manifest_sha256"],
                "return observation belongs to another manifest")
        require(observed["a_boot_id"] != receipt["boot_id"]
                and observed["b_boot_id"] != receipt["boot_id"],
                "return observation reuses the pre-install B boot")
        helper = _read_private(directory / "misc-writer", 1 << 20, 0o700)
        require(_sha(helper) == binding["helper"]["sha256"], "misc helper changed")
        captured = capture()
        live = device if device is not None else open_device()
        state = inspect(live)
        require(state.boot_id == observed["b_boot_id"], "not the observed return B boot")
        require(control(state.misc) == observed["return_control"],
                "current B control differs from return observation")
        check_state(state, Expect(captured.release, None, captured.devinfo,
                                  captured.identity, None, None,
                                  observed["return_control"]))
        check_replacement(state, binding, observed["return_control"])
        started = _canonical({
            "format": "rg500l-stockinstall-rearm-started-v1",
            "boot_id": state.boot_id, "a_boot_id": observed["a_boot_id"],
            "binding_sha256": _sha(_canonical(binding)),
            "return_sha256": _sha(_canonical(observed)),
        })
        _save_new(directory / "rearm-started", started, 0o600)
        try:
            remote = _remote_stage(live)
            _upload(live, remote, "misc-writer", directory / "misc-writer",
                    _sha(helper), 0o700)
            _rearm_run(live, remote, state, _sha(helper))
            reboot = live.reboot(state.boot_id)
            record = {
                "format": REARM_RECEIPT, "status": "rearmed",
                "boot_id": state.boot_id, "a_boot_id": observed["a_boot_id"],
                "return_sha256": _sha(_canonical(observed)),
                "binding_sha256": _sha(_canonical(binding)),
                "control": TRY_A, "reboot": reboot,
            }
            _save_new(directory / "rearm-receipt.json", _canonical(record), 0o600)
            return record
        except BaseException as error:
            failure = {"format": REARM_RECEIPT, "status": "stopped",
                       "boot_id": state.boot_id, "error": str(error)[:500],
                       "do_not_retry": True}
            try:
                _save_new(directory / "rearm-failure.json", _canonical(failure), 0o600)
            except OSError:
                pass
            raise


def replace_boot(new, previous, *, device=None):
    """Write only MTD27 from a verified boot-update package, then rearm A."""
    new = mtdpolicy.private_dir(Path(new))
    previous = mtdpolicy.private_dir(Path(previous))
    require(new != previous, "new and previous directories must differ")
    trial.check_host()
    with _host_lock(new):
        require(not os.path.lexists(new / "replace-started"),
                "boot replacement already started; do not retry")
        new_batch = load_batch(new)
        old_batch = load_batch(previous, kernel_addr=stock618.KERNEL_ADDR)
        old_binding = load_binding(previous, old_batch)
        old_receipt = _apply_receipt(previous, old_binding, old_batch)
        for name in ("root.ubi", "root_ro.sig"):
            require(new_batch.manifest["files"][name]["sha256"] ==
                    old_batch.manifest["files"][name]["sha256"],
                    f"replacement changes {name}")
        require(new_batch.manifest["geometry"] == old_batch.manifest["geometry"],
                "replacement changes geometry")
        old_boot = old_batch.manifest["files"]["boot.img"]["sha256"]
        new_boot = new_batch.manifest["files"]["boot.img"]["sha256"]
        require(old_boot != new_boot, "replacement boot is unchanged")
        captured = capture()
        live = device if device is not None else open_device()
        state = inspect(live)
        current_control = control(state.misc)
        require(_is_fallback(current_control),
                "replacement requires a fallback control")
        check_state(state, Expect(captured.release, None, captured.devinfo,
                                  captured.identity, None, None, current_control))
        check_replacement(state, old_binding, current_control)
        require(state.boot_id != old_binding["device"]["boot_id"],
                "source B boot was not replaced")
        helper = build_target("misc-writer")
        started = _canonical({"format": "rg500l-stock-install-replace-started-v1",
                              "boot_id": state.boot_id,
                              "new_manifest_sha256": new_batch.summary()["manifest_sha256"],
                              "old_receipt_sha256": _sha(_canonical(old_receipt))})
        _save_new(new / "replace-started", started, 0o600)
        folder = None
        try:
            folder = tempfile.TemporaryDirectory(dir=new, prefix=".replace-")
            stage = Path(folder.name)
            boot_path = stage / "boot.img"
            boot_path.write_bytes(new_batch.boot)
            boot_path.chmod(0o600)
            helper_path = stage / "misc-writer"
            helper_path.write_bytes(helper)
            helper_path.chmod(0o700)
            remote = _remote_stage(live)
            _upload(live, remote, "boot.img", boot_path, new_boot, 0o600)
            _upload(live, remote, "misc-writer", helper_path, _sha(helper), 0o700)
            script = replace_script(remote, state, new_boot, _sha(helper),
                                    _sha(state.misc))
            script_path = stage / "replace.sh"
            script_path.write_bytes(script)
            script_path.chmod(0o700)
            _upload(live, remote, "replace.sh", script_path, _sha(script), 0o700)
            live.refresh()
            output = live.run(remote + "/replace.sh")
            lines = output.splitlines()
            for marker in (b"BOOT-WROTE-27", b"SELECTED", b"COMPLETE"):
                require(marker in lines, f"missing replacement acknowledgement: {marker!r}")
            _save_new(new / "misc-writer", helper, 0o700)
            replacement = build_replacement_binding(
                new_batch, state, helper, old_binding, old_receipt)
            _save_new(new / "binding.json", _canonical(replacement), 0o600)
            reboot = live.reboot(state.boot_id)
            record = {
                "format": BOOT_RECEIPT, "status": "boot-updated",
                "boot_id": state.boot_id, "writes": [27],
                "binding_sha256": _sha(_canonical(replacement)),
                "artifacts": new_batch.summary(),
                "boot_sha256": new_boot, "previous": old_receipt,
                "provenance": {
                    "old_manifest_sha256": old_batch.summary()["manifest_sha256"],
                    "new_manifest_sha256": new_batch.summary()["manifest_sha256"],
                    "root_sha256": new_batch.manifest["files"]["root.ubi"]["sha256"],
                    "root_signature_sha256": new_batch.manifest["files"]["root_ro.sig"]["sha256"],
                    "old_boot_sha256": old_boot, "new_boot_sha256": new_boot,
                    "old_receipt_sha256": _sha(_canonical(old_receipt)),
                    "old_binding_sha256": _sha(_canonical(old_binding)),
                },
                "control": TRY_A, "reboot": reboot,
            }
            _save_new(new / "receipt.json", _canonical(record), 0o600)
            return record
        except BaseException as error:
            failure = {"format": BOOT_RECEIPT, "status": "stopped",
                       "boot_id": state.boot_id, "error": str(error)[:500],
                       "do_not_retry": True}
            try:
                _save_new(new / "replace-failure.json", _canonical(failure), 0o600)
            except OSError:
                pass
            raise
        finally:
            if folder is not None:
                folder.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("observe", "preflight", "apply", "rearm", "replace-boot"),
                        nargs="?", default="preflight")
    parser.add_argument("batch", type=Path, nargs="?")
    parser.add_argument("--previous", type=Path)
    arguments = parser.parse_args(argv)
    if arguments.command != "observe" and arguments.batch is None:
        parser.error("a private batch directory is required")
    if arguments.command == "replace-boot" and arguments.previous is None:
        parser.error("--previous is required for replace-boot")
    if arguments.command == "observe":
        result = observe()
    elif arguments.command == "apply":
        result = apply(arguments.batch)
    elif arguments.command == "rearm":
        result = rearm(arguments.batch)
    elif arguments.command == "replace-boot":
        result = replace_boot(arguments.batch, arguments.previous)
    else:
        result = preflight(arguments.batch)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
