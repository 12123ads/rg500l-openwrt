"""Signed, single-slot RG500L sysupgrade images. Never infer a layout from an upload."""
import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from kernel import mtk
from kernel.mtk import require
from . import WORK, mtdpolicy, root, ubi, upgrade

BOARD = "quectel_rg500l-eu"
PREFIX = f"sysupgrade-{BOARD}/"
CONTROL = f"BOARD={BOARD}\n".encode()
EPOCH = 1797201928
TREE = WORK / "openwrt"
LIMIT = 300 << 20


@dataclass(frozen=True)
class ModelPolicy:
    profile: str
    mode: str
    version: int
    password_hash: str = field(repr=False)
    addresses: dict[str, str] | None = field(default=None, repr=False)
    installed_version: int = 0
    runtime_source: Path | None = field(default=None, repr=False)

    def __post_init__(self):
        require(self.profile in ("management", "cellular") and self.mode in ("generic", "migrate"),
                "unsupported model profile")
        require(type(self.version) is type(self.installed_version) is int
                and 0 <= self.installed_version < self.version <= 2147483647, "model version")
        require(isinstance(self.password_hash, str) and re.fullmatch(
            r"\$6\$(?:rounds=[1-9][0-9]{3,8}\$)?[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}",
            self.password_hash), "model password hash")
        require(isinstance(self.runtime_source, Path) if self.profile == "cellular"
                else self.runtime_source is None, "model runtime source")
        if self.mode == "generic":
            require(self.addresses is None, "unexpected device identity")
        else:
            require(self.installed_version == 0 and isinstance(self.addresses, dict)
                    and self.addresses.keys() == {"eth0", "eth1", "usb0", "host"}
                    and all(isinstance(v, str) and re.fullmatch(r"[0-9a-f][26ae](?::[0-9a-f]{2}){5}", v)
                            for v in self.addresses.values())
                    and len(set(self.addresses.values())) == 4, "migration identity")

    @property
    def runtime(self):
        from .full.runtime import COMPATIBILITY
        return "none" if self.profile == "management" else COMPATIBILITY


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

    def header(self):
        rows = "".join(f'    {{"{name}", {start}ULL, {size}ULL, {int(flag)}}},\n'
                       for name, start, size, flag in self.parts)
        return f"""#define RG_BOARD "{self.board}"
#define RG_TARGET "{self.target}"
#define RG_LAYOUT "{self.digest}"
#define RG_BOOT {self.boot_index}
#define RG_SIG {self.sig_index}
#define RG_UBI {self.ubi_index}
#define RG_PAGE {self.page}
#define RG_PEB {self.peb}
#define RG_RESERVE {self.bad_reserve}
#define RG_MIN_DATA {root.MIN_DATA_PEBS}
static const struct rg_part {{
    const char *name;
    unsigned long long start, size;
    int writable;
}} rg_parts[] = {{
{rows}}};
"""


def load_layout():
    """The fixed-A LK keeps the factory PMT. Only the three A roles are writable."""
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
        raise ValueError("A-only baseline unavailable") from exc


def simulation_layout():
    blocks = (1024, 4, 128, 2940)
    parts = tuple((f"NAND simulator partition {i}", sum(blocks[:i]) * ubi.PEB,
                   count * ubi.PEB, True) for i, count in enumerate(blocks))
    return Layout("rg500l-sim", "mediatek/mt6890", parts, 2, 1, 0, ubi.PAGE, ubi.PEB, 80)


SQUASH = "root.squashfs"


def production_inputs(boot, sig, squash, layout, *, model=None):
    from .full import early, production
    require(layout == load_layout() and root.aligned_squash(squash) == squash,
            "A-only inputs")
    volume = squash.ljust(mtk.align(len(squash), ubi.LEB), b"\xff")
    mtk.check_pair(sig, ubi.payload(volume), b"")
    key = production.kernel_identity(boot)
    return early.tree(layout, key, volume, model=model), early.initramfs(volume, squash, layout)


def build_inputs(source, layout, *, model=None):
    """Independently rebuild the DT and initramfs, never trust an uploaded sidecar."""
    mtdpolicy.private_dir(source)
    require({p.name for p in source.iterdir()} == {upgrade.BOOT, upgrade.SIG, SQUASH},
            "unexpected source files")
    boot = upgrade.read(source / upgrade.BOOT, layout.parts[layout.boot_index][2] - 1)
    sig = upgrade.read(source / upgrade.SIG, 3680)
    squash = upgrade.read(source / SQUASH, ubi.ROOT_LIMIT)
    return boot, sig, squash, *production_inputs(boot, sig, squash, layout, model=model)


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


def archive(tmp, boot, sig, squash):
    folder = tmp / PREFIX
    folder.mkdir()
    for name, content in (("kernel", boot), ("root", squash), ("root_ro.sig", sig)):
        (folder / name).write_bytes(content)
    out = tmp / "release"
    run(TREE / "scripts/sysupgrade-tar.sh", "--board", BOARD, "--kernel", folder / "kernel",
        "--rootfs", folder / "root", out, cwd=tmp)
    run("tar", "--append", "--file", out, "--owner=0", "--group=0", "--numeric-owner",
        f"--mtime=@{EPOCH}", PREFIX + "root_ro.sig", cwd=tmp)
    return out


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


def metadata(layout, boot, sig, squash, pub, *, trusted=None, model=None):
    from .full.inputs import check_boot, inspect_root

    require(0 < len(boot) < layout.parts[layout.boot_index][2]
            and mtk.align(len(sig), layout.page) <= layout.parts[layout.sig_index][2], "capacity")
    require(squash == root.aligned_squash(squash), "root padding")
    r, d = layout.capacity(len(squash))
    volume = squash.ljust(r * (layout.peb - 2 * layout.page), b"\xff")
    if layout == simulation_layout():
        upgrade.check_signature(volume, sig, pub)
        require(boot[56:60] == b"ARM\x64", "simulation Image")
        native = boot
    else:
        require(layout == load_layout(), "A-only baseline unavailable")
        if trusted is None:
            trusted = production_inputs(boot, sig, squash, layout, model=model)
        native = check_boot(boot, sig, volume, layout, *trusted)
    revision, unit = inspect_root(squash, layout, pub.name, pub.read_bytes(), model=model)
    if model is not None or layout != simulation_layout():
        require(revision == upgrade.VERSION, "wrong target revision")
    record = dict(metadata_version="1.1", compat_version="1.0", supported_devices=[layout.board],
                  version=dict(dist="OpenWrt", version="SNAPSHOT", target=layout.target,
                               board=BOARD, revision=revision),
                  rg500l=dict(layout_sha256=layout.digest, kernel_sha256=sha(native),
                              root_sha256=sha(volume), unit_sha256=unit, root_lebs=r, data_lebs=d))
    if model is not None and model.mode == "generic":
        fields = record["rg500l"]
        del fields["unit_sha256"]
        fields.update(boot="fixed-a", format=2, hardware="AA", minimum_upgrader=2,
                      profile=model.profile, release=model.version, runtime=model.runtime)
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def seal(tmp, out, info, secret, pub):
    key = tmp / "secret"
    key.write_bytes(upgrade.read(secret, 4096))
    key.chmod(0o600)
    cert, sig = tmp / "cert", tmp / "signature"
    (tmp / "info").write_bytes(info)
    run("fwtool", "-I", tmp / "info", out)
    run("ucert", "-I", "-c", cert, "-p", pub, "-s", key)
    run("usign", "-S", "-s", key, "-m", out, "-x", sig)
    # Pinned ucert 57270b24 returns write_file's boolean (1 on success).
    # A read error also returns 1. Check the append and verify the complete chain.
    original = upgrade.read(cert, 1024)
    result = subprocess.run([upgrade.HOST / "ucert", "-A", "-c", cert, "-x", sig],
                            stderr=subprocess.DEVNULL, timeout=15)
    appended = upgrade.read(cert, 1024)
    require(result.returncode == 1 and appended.startswith(original)
            and appended[len(original):][8:].rstrip(b"\0") == upgrade.read(sig, 256),
            "certificate append")
    run("fwtool", "-S", cert, out)


def split(data, kind):
    require(len(data) >= 16, "truncated firmware")
    magic, crc, tag, length = struct.unpack_from(">4sIII", data, len(data) - 16)
    header = 8 * kind
    require(magic == b"FWx0" and tag == kind << 24 and
            16 + header < length <= min(len(data), 16 + header + (30720 if kind else 1024))
            and crc == zlib.crc32(memoryview(data)[:-16]) ^ 0xffffffff
            and not any(data[-length:-length + header]), "invalid trailer")
    return data[:-length], data[-length + header:-16]


def verify_file(package, pub, layout, trusted=None, *, model=None):
    raw = upgrade.read(package, LIMIT)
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
    require(info == metadata(layout, *members(tar, layout), pub, trusted=trusted, model=model),
            "metadata")
    return sha(raw)


def publish(output, secret, public, layout, boot, sig, squash, trusted=None, *, model=None):
    parent = upgrade.directory(output.parent)
    require(not os.path.lexists(output), "output exists")
    with workspace(public, parent) as (tmp, pub):
        info = metadata(layout, boot, sig, squash, pub, trusted=trusted, model=model)
        out = archive(tmp, boot, sig, squash)
        seal(tmp, out, info, secret, pub)
        out.chmod(0o600)
        digest = verify_file(out, pub, layout, trusted, model=model)
        os.link(out, output)
        return digest


def pack(source, output, secret, public, *, model=None):
    layout = load_layout()
    upgrade.directory(source)
    require(not output.absolute().is_relative_to(source.absolute()), "overlapping output")
    boot, sig, squash, dtb, initramfs = build_inputs(source, layout, model=model)
    return publish(output, secret, public, layout, boot, sig, root.aligned_squash(squash),
                   (dtb, initramfs), model=model)


def verify(package, public, *, model=None):
    layout = load_layout()
    with workspace(public, WORK) as (_, pub):
        return verify_file(package, pub, layout, model=model)


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for command in ("pack", "verify"):
        p = commands.add_parser(command, allow_abbrev=False)
        if command == "pack":
            p.add_argument("--input", type=Path, required=True)
            p.add_argument("--secret-key", type=Path, required=True)
        p.add_argument("--public-key", type=Path, required=True)
        p.add_argument("package", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "pack":
            digest = pack(args.input, args.package, args.secret_key, args.public_key)
        else:
            digest = verify(args.package, args.public_key)
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError, struct.error,
            InvalidSignature, UnsupportedAlgorithm, KeyError, zlib.error) as error:
        stage = "A-only baseline unavailable" if str(error) == "A-only baseline unavailable" else args.action
        print("STOP:", stage, file=sys.stderr)
        return 1
    print("PASS: RG500L A-only sysupgrade", digest)
    return 0


if __name__ == "__main__":
    # Keep Layout's dataclass identity shared with the early boot checks.
    from . import fullimage
    sys.exit(fullimage.main())
