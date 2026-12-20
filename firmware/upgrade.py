"""Offline RG500L-EU AB256 trial bundles. No extraction or device operations."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import resource
import stat
import struct
import subprocess
import tarfile
import zlib

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from kernel import mtk, pack
from kernel.mtk import require
from . import HERE, WORK, disk, image, root, ubi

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
FALLBACK = (
    (40, "boot_b", 0x29B00000, pack.BOOT_SIZE),
    (41, "rootfs_sig_b", 0x2BB00000, 1 << 20),
    (42, "rootfs_b", 0x2BC00000, ubi.ROOT_LIMIT),
)
LIMITS = {"manifest.json": 4096, "manifest.sig": 256,
          **{name: spec[3] for name, spec in PARTS.items()}}
MAX_PACKAGE = sum(512 + mtk.align(limit, 512) for limit in LIMITS.values()) + 1024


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


def manifest(parts):
    items = {}
    for name, (number, label, offset, capacity) in PARTS.items():
        data = parts[name]
        items[name] = dict(mtd=number, partition=label, offset=offset, capacity=capacity,
                           length=len(data), sha256=hashlib.sha256(data).hexdigest())
    record = dict(format="rg500l-upgrade-v1", board=BOARD, target=TARGET, layout="AB256",
                  compat_version="1.0", version=VERSION, slot="a", mode="trial", files=items)
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()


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


def check_tree(tree):
    base = "/nfi@11005000/nand@0/partitions"
    with memory(tree) as fd:
        def get(kind, *args):
            return subprocess.check_output(["fdtget", "-t", kind, proc(fd), *args],
                                           pass_fds=(fd,), timeout=10).decode().splitlines()

        require(get("s", "/", "compatible")[0].split()[0] == BOARD, "wrong board")
        nodes = subprocess.check_output(["fdtget", "-l", proc(fd), base],
                                        pass_fds=(fd,), timeout=10).decode().splitlines()
        for number, label, offset, size in (*PARTS.values(), *FALLBACK):
            node = base + f"/partition@{offset:x}"
            require(number < len(nodes) and nodes[number] == f"partition@{offset:x}"
                    and get("s", node, "label") == [label]
                    and get("x", node, "reg", node, "read-only") == [f"{offset:x} {size:x}", ""],
                    f"wrong AB256 geometry or writable partition at mtd{number}")


def limit_metadata():
    resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))


def check_trial(squash):
    expected = {"etc/openwrt_version": (VERSION + "\n").encode(), "etc/rg500l-trial": b"RAM\n"}
    for name in ("lib/preinit/01_rg500l_trial", "lib/upgrade/platform.sh"):
        expected[name] = read(HERE / "files" / name, 4096)
    with memory(squash) as fd:
        for name in (*expected, "etc/openwrt_release"):
            with memory(b"") as out:
                subprocess.run([HOST / "unsquashfs4", "-processors", "1", "-strict-errors",
                                "-no-wildcards", "-cat", proc(fd), name], pass_fds=(fd,),
                               stdout=out, stderr=subprocess.DEVNULL, check=True,
                               timeout=15, preexec_fn=limit_metadata)
                data = os.pread(out, 4096, 0)
            if name in expected:
                require(data == expected[name], f"wrong trial file: {name}")
            else:
                for field, value in (("ID", "OpenWrt"), ("RELEASE", "SNAPSHOT"),
                                     ("REVISION", VERSION), ("TARGET", TARGET)):
                    prefix = f"DISTRIB_{field}=".encode()
                    require([s for s in data.splitlines() if s.startswith(prefix)] ==
                            [prefix + f"'{value}'".encode()], f"wrong release {field}")


def inflate(data, limit):
    stream = zlib.decompressobj(31)
    raw = stream.decompress(data, limit + 1)
    require(stream.eof and not stream.unused_data and len(raw) <= limit, "invalid gzip stream")
    return raw


def check_parts(parts):
    digest = root.verify(parts[ROOT], parts[SIG])
    boot = parts[BOOT]
    require(pack.PAGE < len(boot) < pack.BOOT_SIZE, "boot size")
    # Bound gzip expansion before image.validated decompresses the same bytes.
    limit = image.DT_ADDR - image.LOAD_ADDR
    stream = boot[pack.PAGE:pack.PAGE + mtk.u32(boot, 8)]
    require(inflate(stream, limit) == read(disk.KERNEL / "arch/arm64/boot/Image", limit),
            "unexpected native kernel")
    tree = image.nand_tree(image.device_tree())
    check_tree(tree)
    native = image.validated(boot, tree)
    require(image.USB3_LAB not in native, "RAM-only USB3 kernel")
    image.check_kernel(native)
    initrd = read(disk.KERNEL / "usr/initramfs_inc_data", limit)
    early = read(WORK / "early/init", limit)
    require(native.count(initrd) == 1 and inflate(initrd, limit).count(early) == 1 and
            early.count(digest.encode() + b"\0") == 1, "boot and root volume are not bound")
    volume = ubi.root_volume(parts[ROOT], fresh=True)
    check_trial(root.aligned_squash(ubi.payload(volume)))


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


def verify(package, public):
    with regular(package, MAX_PACKAGE) as f:
        message = read_member(f, "manifest.json")
        signature = read_member(f, "manifest.sig")
        check_signature(message, signature, public)
        parts = {name: read_member(f, name) for name in PARTS}
        require(f.read(1025) == bytes(1024), "missing end blocks or trailing data")
    # Byte equality also rejects duplicate JSON keys, alternate types and extra fields.
    require(message == manifest(parts), "wrong upgrade metadata, length or digest")
    check_parts(parts)
    return json.loads(message)


def create(source, output, secret, public):
    require({p.name for p in directory(source).iterdir()} == {*PARTS, "SHA256SUMS"},
            "expected exactly the three trial images and SHA256SUMS")
    parts = {name: read(source / name, LIMITS[name]) for name in PARTS}
    sums = [hashlib.sha256(data).hexdigest() + "  " + name for name, data in parts.items()]
    require(sorted(read(source / "SHA256SUMS", 1024).decode("ascii").splitlines()) ==
            sorted(sums), "wrong input checksums")
    check_parts(parts)
    message = manifest(parts)
    signature = sign(message, secret)
    check_signature(message, signature, public)
    require(directory(output.parent).resolve() != source.resolve(), "output inside input directory")
    with os.fdopen(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
        write_member(f, "manifest.json", message)
        write_member(f, "manifest.sig", signature)
        for name, data in parts.items():
            write_member(f, name, data)
        f.write(bytes(1024))
    return json.loads(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("pack", allow_abbrev=False)
    build.add_argument("--input", type=Path, required=True)
    build.add_argument("--secret-key", type=Path, required=True)
    for cmd in (build, commands.add_parser("verify", allow_abbrev=False)):
        cmd.add_argument("--public-key", type=Path, required=True)
        cmd.add_argument("package", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "pack":
            record = create(args.input, args.package, args.secret_key, args.public_key)
        else:
            record = verify(args.package, args.public_key)
    except (ValueError, OSError, EOFError, LookupError, struct.error, zlib.error, InvalidSignature,
            UnsupportedAlgorithm, subprocess.SubprocessError) as error:
        parser.exit(1, f"REJECT: {error or type(error).__name__}\n")
    print(json.dumps(record, sort_keys=True))


if __name__ == "__main__":
    main()
