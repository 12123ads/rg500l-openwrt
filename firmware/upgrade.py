"""Private files, signatures and bounded USTAR members for AB256 releases."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import subprocess
import tarfile
import tempfile
import zlib

from kernel import pack
from kernel.mtk import require
from . import WORK, ubi

HOST = WORK / "openwrt/staging_dir/host/bin"
USIGN = HOST / "usign"
BOARD = "cyber,rg500l-eu-aa"
VERSION = "r39359-16caa1fe55"  # firmware/board.sh
TARGET = "mediatek/mt6890"
BOOT, SIG, ROOT = "boot-verified.img", "root_ro.sig", "rootfs.ubi"
# The order is part of the format. Never take paths or destinations from the package.
PARTS = {
    BOOT: (27, "boot_a", 0x11500000, pack.BOOT_SIZE),
    SIG: (28, "rootfs_sig_a", 0x13500000, 1 << 20),
    ROOT: (29, "rootfs_a", 0x13600000, ubi.ROOT_LIMIT),
}
LIMITS = {"manifest.json": 4096, "manifest.sig": 256,
          **{name: spec[3] for name, spec in PARTS.items()}}


def put(path, data, mode=0o644):
    require(path.resolve() == path, "unsafe installation path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def directory(path):
    require(path.is_dir() and path.absolute() == path.resolve(strict=True),
            "expected directory without links or traversal")
    return path


@contextmanager
def regular(path, limit):
    directory(path.parent)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"unsafe file: {path.name}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        actual = os.fstat(f.fileno())
        require(os.path.samestat(info, actual) and 0 < actual.st_size <= limit,
                f"changed or invalid size: {path.name}")
        yield f


def read(path, limit):
    with regular(path, limit) as f:
        data = f.read(limit + 1)
        require(0 < len(data) <= limit, f"size changed: {path.name}")
        return data


@contextmanager
def memory(data):
    """Give host tools seekable anonymous inputs without unpacking to disk."""
    with os.fdopen(os.memfd_create("rg500l"), "w+b") as f:
        f.write(data)
        f.seek(0)
        yield f.fileno()


def proc(fd):
    return f"/proc/self/fd/{fd}"


def sign(message, secret):
    # Only usign consumes the explicitly supplied secret. No default signing key.
    with regular(secret, 4096) as key, memory(message) as fd:
        return subprocess.check_output([USIGN, "-S", "-s", proc(key.fileno()),
                                        "-m", proc(fd), "-x", "-"],
                                       pass_fds=(key.fileno(), fd), timeout=10)


def decode(encoded, name):
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise ValueError(f"invalid {name} encoding") from error


def check_signature(message, signature, public):
    # usign ignores comments and doesn't compare the fingerprint when using -p.
    # Require its canonical two-line signature, including the trusted key ID.
    key = read(public, 4096)
    lines = key.splitlines()
    require(len(lines) == 2 and lines[0].startswith(b"untrusted comment: "), "bad public key")
    raw = decode(lines[1], "public key")
    require(len(raw) == 42 and raw[:2] == b"Ed", "expected usign public key")
    record = decode(signature.partition(b"\n")[2].removesuffix(b"\n"), "signature")
    comment = b"untrusted comment: signed by key " + raw[2:10].hex().encode()
    require(len(record) == 74 and record[:10] == raw[:10] and
            signature == comment + b"\n" + base64.b64encode(record) + b"\n", "bad signature format")
    # Enforce the canonical Ed25519 scalar even on permissive usign versions.
    order = 2**252 + 27742317777372353535851937790883648493
    require(int.from_bytes(record[-32:], "little") < order, "noncanonical signature")
    with memory(key) as pub, memory(signature) as sig:
        result = subprocess.run([USIGN, "-V", "-q", "-p", proc(pub), "-x", proc(sig), "-m", "-"],
                                input=message, pass_fds=(pub, sig), timeout=10)
        require(result.returncode == 0, "invalid release signature")


def inflate(data, limit):
    stream = zlib.decompressobj(31)
    raw = stream.decompress(data, limit + 1)
    require(stream.eof and not stream.unused_data and len(raw) <= limit, "invalid gzip stream")
    return raw


def header(name, size, limit=None):
    require(0 < size <= (LIMITS[name] if limit is None else limit), f"bad size: {name}")
    info = tarfile.TarInfo(name)
    info.size = size
    return info.tobuf(tarfile.USTAR_FORMAT)


def write_member(f, name, data, limit=None):
    f.write(header(name, len(data), limit))
    f.write(data)
    f.write(bytes(-len(data) % 512))


def read_member(f, name, limit=None):
    # Reject aliases, duplicate names, links, extensions and alternate encodings
    # before interpreting any data. No generic tar parser or extraction path.
    block = f.read(512)
    require(len(block) == 512, "short package header")
    size = int(block[124:135], 8)
    require(block == header(name, size, limit), f"unexpected tar header for {name}")
    data = f.read(size)
    pad = -size % 512
    require(len(data) == size and f.read(pad) == bytes(pad), f"short or dirty member: {name}")
    return data
