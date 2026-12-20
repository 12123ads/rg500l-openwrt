"""Read-only verification of the signed release used to build AB256 resident A.

The layout inside the signed metadata describes the input package. It must
never supply the resident kernel's partition permissions.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tarfile
import tempfile
import zlib

from kernel import mtk
from kernel.mtk import require
from . import HERE, PRIVATE, WORK, mtdpolicy, root, ubi, upgrade

RELEASE = "3151932d373a8f940358bbd0fa58e1830fcc0b903dac9317069ce6838eed0e4b"

BOARD = "quectel_rg500l-eu"
PREFIX = f"sysupgrade-{BOARD}/"
CONTROL = f"BOARD={BOARD}\n".encode()
EPOCH = 1797201928
TREE = WORK / "openwrt"
LIMIT = 300 << 20


@dataclass(frozen=True)
class Layout:
    board: str
    target: str
    parts: tuple[tuple[str, int, int, bool], ...]
    boot_index: int
    sig_index: int
    ubi_index: int
    page: int
    peb: int
    bad_reserve: int

    def __post_init__(self):
        require(re.fullmatch(r"[a-z0-9,_-]+", self.board) and self.target == "mediatek/mt6890"
                and type(self.parts) is tuple and 3 <= len(self.parts) <= 64, "invalid board")
        require(all(type(x) is int for x in (self.page, self.peb, self.bad_reserve))
                and (self.page, self.peb, self.bad_reserve) == (ubi.PAGE, ubi.PEB, root.BAD_PEBS),
                "invalid NAND geometry")
        names = set()
        end = 0
        for row in self.parts:
            require(type(row) is tuple and len(row) == 4, "invalid part")
            name, start, size, writable = row
            require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9_ .-]{1,63}", name)
                    and name not in names and type(writable) is bool, "invalid partition name or flags")
            require(type(start) is type(size) is int and start == end and size > 0
                    and size % self.peb == 0 and start + size <= 1 << 30, "invalid boundary")
            end += size
            names.add(name)
        roles = self.boot_index, self.sig_index, self.ubi_index
        require(len(set(roles)) == 3 and all(type(i) is int and 0 <= i < len(self.parts)
                and self.parts[i][3] for i in roles), "invalid writable targets")
        self.capacity(1)

    def capacity(self, length):
        leb = self.peb - 2 * self.page
        blocks = (length + leb - 1) // leb
        data = self.parts[self.ubi_index][2] // self.peb - self.bad_reserve - 4 - blocks
        require(length > 0 and data >= root.MIN_DATA_PEBS, "insufficient UBI capacity")
        return blocks, data

    @property
    def digest(self):
        raw = json.dumps(asdict(self), sort_keys=True, separators=(",", ":")) + "\n"
        return hashlib.sha256(raw.encode("ascii")).hexdigest()


def load_layout():
    """Reproduce the signed input's AB256 layout digest from local geometry."""
    try:
        table = mtdpolicy.geometry()
        roles = ("boot_a", "rootfs_sig_a", "rootfs_a")
        names = [row[0] for row in table]
        indices = tuple(names.index(name) for name in roles)
        parts = tuple((*row, row[0] in roles) for row in table)
        require(tuple(table[i][2] for i in indices) == (32 << 20, 1 << 20, ubi.ROOT_LIMIT),
                "unexpected target sizes")
        return Layout(upgrade.BOARD, upgrade.TARGET, parts, *indices,
                      ubi.PAGE, ubi.PEB, root.BAD_PEBS)
    except (ValueError, OSError) as exc:
        raise ValueError("AB256 input layout unavailable") from exc


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(*args, cwd=None, data=None):
    env = dict(os.environ, TOPDIR=str(TREE), SOURCE_DATE_EPOCH=str(EPOCH),
               PATH=f"{upgrade.HOST}:{os.environ['PATH']}", LC_ALL="C")
    return subprocess.run(args, check=True, cwd=cwd, input=data, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env, timeout=90).stdout


def public_key(public):
    key = upgrade.read(public, 4096)
    lines = key.splitlines()
    require(len(lines) == 2 and lines[0].startswith(b"untrusted comment: "), "public key")
    raw = upgrade.decode(lines[1], "public key")
    require(len(raw) == 42 and raw[:2] == b"Ed", "public key")
    name = raw[2:10].hex()
    require(run("usign", "-F", "-p", "-", data=key).strip() == name.encode(), "fingerprint")
    return name, key


@contextmanager
def workspace(public, parent):
    name, key = public_key(public)
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        tmp = Path(folder).resolve()
        (tmp / "keys").mkdir(mode=0o700)
        pub = tmp / "keys" / name
        pub.write_bytes(key)
        yield tmp, pub


def members(raw, layout):
    pos = 0
    result = {}
    for name, limit in (("", 0), ("CONTROL", len(CONTROL)),
                        ("kernel", layout.parts[layout.boot_index][2] - 1),
                        ("root", layout.parts[layout.ubi_index][2]), ("root_ro.sig", 3680)):
        block = raw[pos:pos + 512]
        info = tarfile.TarInfo.frombuf(block, "ascii", "strict")
        size = info.size
        path = (PREFIX + name).encode()
        require(block[:100] == path.ljust(100, b"\0") and
                info.type == (tarfile.REGTYPE if name else tarfile.DIRTYPE)
                and info.uid == info.gid == 0 and info.mtime == EPOCH and
                not any(block[157:257]) and not any(block[345:]) and
                (0 < size <= limit if name else size == 0), "tar member")
        pos += 512
        end = pos + size
        require(end <= len(raw) and not any(raw[end:mtk.align(end, 512)]), "tar padding")
        result[name] = raw[pos:end]
        pos = mtk.align(end, 512)
    require(result["CONTROL"] == CONTROL and len(raw) == mtk.align(pos + 1024, 10240)
            and not any(raw[pos:]), "tar end")
    return result["kernel"], result["root_ro.sig"], result["root"]


def split(data, kind):
    require(len(data) >= 16, "truncated firmware")
    magic, crc, tag, length = struct.unpack_from(">4sIII", data, len(data) - 16)
    header = 8 * kind
    require(magic == b"FWx0" and tag == kind << 24 and
            16 + header < length <= min(len(data), 16 + header + (30720 if kind else 1024))
            and crc == zlib.crc32(memoryview(data)[:-16]) ^ 0xffffffff
            and not any(data[-length:-length + header]), "invalid trailer")
    return data[:-length], data[-length + header:-16]


def _authenticated(raw, pub):
    signed, cert = split(raw, 0)
    tar, info = split(signed, 1)
    # One AUTH certificate and one detached Ed25519 signature, no ignored tail.
    boundary = len(cert) - 160
    require(boundary > 164 and cert[:8] == struct.pack(">II", boundary, 155)
            and cert[159:160] == b"\0" and cert[160] == 1
            and int.from_bytes(cert[161:164], "big") == boundary - 160
            and cert[boundary:boundary + 8] == struct.pack(">II", 160, 155)
            and cert[-1:] == b"\0", "unexpected certificate chain")
    with tempfile.TemporaryDirectory(dir=pub.parent.parent) as folder:
        path = Path(folder) / "cert"
        run("fwtool", "-s", path, "-", data=raw)
        require(path.read_bytes() == cert, "certificate")
        stream = run("fwtool", "-T", "-s", "/dev/null", "-", data=raw)
        require(stream == signed, "signed bytes")
        run("ucert", "-V", "-m", "-", "-c", path, "-P", pub.parent, data=stream)
        upgrade.check_signature(stream, cert[-152:-1], pub)
        require(run("fwtool", "-T", "-i", "/dev/null", "-", data=signed) == tar, "tar bytes")
    return tar, info


def verify(package):
    """Read the pinned release once and return its verified kernel, signature and roots."""
    from .full import inputs, runtime

    raw = upgrade.read(package, LIMIT)
    require(sha(raw) == RELEASE, "wrong model package")
    layout = load_layout()
    with workspace(HERE / "model.pub", WORK) as (_, pub):
        tar, info = _authenticated(raw, pub)
        boot, sig, squash = members(tar, layout)
        require(squash == root.aligned_squash(squash), "root padding")
        r, d = layout.capacity(len(squash))
        require((r, d) == (24, 916), "unsupported resident layout")
        volume = squash.ljust(r * ubi.LEB, b"\xff")
        native = inputs.release_kernel(boot, sig, volume, layout)
        revision = inputs.inspect_root(squash, layout, pub.name, pub.read_bytes(), PRIVATE)
    record = dict(metadata_version="1.1", compat_version="1.0", supported_devices=[layout.board],
                  version=dict(dist="OpenWrt", version="SNAPSHOT", target=layout.target,
                               board=BOARD, revision=revision),
                  rg500l=dict(layout_sha256=layout.digest, kernel_sha256=sha(native),
                              root_sha256=sha(volume), root_lebs=r, data_lebs=d,
                              boot="fixed-a", format=2, hardware="AA", minimum_upgrader=2,
                              profile="cellular", release=6, runtime=runtime.COMPATIBILITY))
    expected = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(info == expected, "metadata")
    return native, sig, squash, volume
