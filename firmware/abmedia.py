"""Slot-bound release media with Linux atomic tables and a canonical empty UBIFS."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from kernel import mtk
from kernel.mtk import require
from . import WORK, fullimage, mtdpolicy, persistcheck as pc, root, ubi, upgrade

NAMES = (upgrade.ROOT, upgrade.SIG, upgrade.BOOT)
SLOTS = {"a": (29, 28, 27), "b": (42, 41, 40)}


@dataclass(frozen=True)
class Bundle:
    slot: str
    media: bytes
    signature: bytes
    boot: bytes

    def parts(self):
        return self.media, self.signature, self.boot

    def images(self):
        require(self.slot in SLOTS, "invalid slot")
        geo = mtdpolicy.geometry()
        pieces = []
        for name, n, data in zip(NAMES, SLOTS[self.slot], self.parts(), strict=True):
            label, offset, size = geo[n]
            require(label.endswith("_" + self.slot) and type(data) is bytes and 0 < len(data) <= size,
                    "wrong partition or size")
            pieces.append(dict(name=name, mtd=n, label=label, offset=offset, capacity=size,
                               length=len(data), sha256=fullimage.sha(data)))
        return pieces


def _capacity(blocks):
    require(type(blocks) is int and 24 <= blocks <= 32, "invalid release root reservation")
    data = root.check_space(blocks * ubi.LEB)
    require(data == 940 - blocks, "unexpected AB256 reserve")
    return data


def _sequence(volume):
    return int.from_bytes(hashlib.sha256(volume).digest()[:4], "big") or 1


def _record(name, size):
    record = struct.pack(">IIIBBH", size, 1, 0, pc.DYNAMIC, 0, len(name)) + \
        name.ljust(128, b"\0") + bytes(1 + 23)
    return record + struct.pack(">I", (pc.crc32(record) ^ 0xFFFFFFFF) & 0xFFFFFFFF)


def _table(volume):
    """The 128 volume records an expanded release carries."""
    blocks = len(volume) // ubi.LEB
    records = _record(b"rootfs", blocks) + \
        _record(b"rootfs_data", _capacity(blocks))
    blank = bytes(pc.RECORD - 4)
    empty = blank + struct.pack(">I", (pc.crc32(blank) ^ 0xFFFFFFFF) & 0xFFFFFFFF)
    records += empty * (pc.TABLE_RECORDS - 2)
    return records.ljust(pc.TABLE_IO, b"\0").ljust(ubi.LEB, b"\xff")


def _ec(sequence):
    header = bytearray(64)
    header[:5] = b"UBI#\x01"
    struct.pack_into(">Q", header, 8, 0)
    struct.pack_into(">II", header, 16, ubi.PAGE, 2 * ubi.PAGE)
    struct.pack_into(">I", header, 24, sequence)
    struct.pack_into(">I", header, 60, pc.crc32(header[:60]) ^ 0xFFFFFFFF)
    return bytes(header)


def _vid(table, lnum, sqnum):
    header = bytearray(64)
    header[:6] = b"UBI!\x01\x01"
    header[6] = 1                       # copy flag: the data CRC applies
    header[7] = pc.LAYOUT_COMPAT
    struct.pack_into(">II", header, 8, ubi.LAYOUT, lnum)
    struct.pack_into(">I", header, 20, pc.TABLE_IO)
    struct.pack_into(">I", header, 32, (pc.crc32(table[:pc.TABLE_IO]) ^ 0xFFFFFFFF) & 0xFFFFFFFF)
    struct.pack_into(">Q", header, 40, sqnum)
    struct.pack_into(">I", header, 60, pc.crc32(header[:60]) ^ 0xFFFFFFFF)
    return bytes(header)


def layout(volume):
    """Replace the static ubinize tables with the two Linux atomic copies.

    A release is built without running the device or QEMU: the EC header keeps
    the image sequence ubinize wrote, the VID headers carry the layout volume
    and increasing sequence numbers, and each body is the expanded volume
    table with a matching CRC32.
    """
    blocks = len(volume) // ubi.LEB
    _capacity(blocks)
    table = _table(volume)
    sequence = _sequence(volume)
    # The rest of the media is static (sequence zero) or erased, so 1 and 2
    # leave the global sequence far from overflow after the first attach.
    media = bytearray()
    for lnum, sqnum in enumerate((1, 2)):
        media += _ec(sequence).ljust(ubi.PAGE, b"\xff")
        media += _vid(table, lnum, sqnum).ljust(ubi.PAGE, b"\xff")
        media += table
    return bytes(media)


def _format(volume, seed=None):
    blocks = len(volume) // ubi.LEB
    data = _capacity(blocks)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        env = dict(os.environ, TMPDIR=name)
        args = [upgrade.HOST / "mkfs.ubifs", "-U", "-m", str(ubi.PAGE), "-e", str(ubi.LEB),
                "-c", str(data)]
        if seed is None:
            # Reproduce every byte, including the UUID, inode timestamps and unused space.
            seed = tmp / "empty"
            seed.mkdir(mode=0o700)
            seed.chmod(0o700)
            env["SOURCE_DATE_EPOCH"] = "1600000000"
            args.append("--uuid-node=000000000001")
        else:
            env.pop("SOURCE_DATE_EPOCH", None)
        subprocess.run([*args, "-r", seed, "-o", "data"], cwd=tmp, env=env, check=True, timeout=60)
        (tmp / "root").write_bytes(volume)
        (tmp / "volumes").write_text(
            "[rootfs]\nmode=ubi\nvol_id=0\nvol_type=dynamic\nvol_name=rootfs\n"
            f"image=root\nvol_size={len(volume)}\n\n"
            "[rootfs_data]\nmode=ubi\nvol_id=1\nvol_type=dynamic\nvol_name=rootfs_data\n"
            f"image=data\nvol_size={data * ubi.LEB}\n")
        subprocess.run([upgrade.HOST / "ubinize", "-p", str(ubi.PEB), "-m", str(ubi.PAGE),
                        "-O", str(ubi.PAGE), "-Q", str(_sequence(volume)), "-o", "media",
                        "volumes"], cwd=tmp, env=env, check=True, timeout=60)
        return (tmp / "media").read_bytes()


class _Snapshot:
    """Supply the erased NAND tail without allocating a partition-sized buffer."""
    def __init__(self, media):
        self.media = media
        self.offset = 0

    def read(self, size):
        require(size == ubi.PEB, "unexpected snapshot read")
        start = self.offset
        self.offset += size
        return self.media[start:self.offset] if start < len(self.media) else pc.ERASED_PEB


def _verify(media, volume, signature):
    require(len(signature) == 3680, "invalid detached signature length")
    mtk.check_pair(signature, ubi.payload(volume), b"")
    info = pc.verify_stream(_Snapshot(media), volume, expanded=True)
    require(info["image_seq"] == _sequence(volume), "wrong release image sequence")
    previous = 0
    for n in range(2):
        start = n * ubi.PEB + ubi.PAGE
        vid = media[start:start + 64]
        seq = int.from_bytes(vid[40:48], "big")
        require(int.from_bytes(vid[8:12], "big") == ubi.LAYOUT
                and int.from_bytes(vid[12:16], "big") == n and seq > previous,
                "out-of-order atomic tables")
        previous = seq


def template(squash, slot, root_lebs):
    require(slot in SLOTS, "invalid release slot")
    _capacity(root_lebs)
    packed = root.aligned_squash(squash)
    require(len(packed) <= root_lebs * ubi.LEB, "release root overflow")
    raw, signature, _ = root.signed(packed, peer=slot == "b")
    volume = packed.ljust(root_lebs * ubi.LEB, b"\xff")
    require(ubi.payload(volume) == ubi.payload(ubi.root_volume(raw, fresh=True)),
            "signature coverage changed")
    media = layout(volume) + _format(volume)[2 * ubi.PEB:]
    _verify(media, volume, signature)
    return Bundle(slot, media, signature, b""), volume


def validate(bundle):
    require(bundle.slot in SLOTS, "invalid release slot")
    volume = ubi.root_volume(bundle.media)
    _capacity(len(volume) // ubi.LEB)
    packed = root.aligned_squash(ubi.payload(volume))
    require(volume == packed.ljust(len(volume), b"\xff"), "invalid release padding")
    _verify(bundle.media, volume, bundle.signature)
    start = 2 * ubi.PEB
    require(memoryview(bundle.media)[start:] == memoryview(_format(volume))[start:],
            "noncanonical root mapping or nonempty configuration")
    return volume


def materialize(bundle, seed, output):
    volume = validate(bundle)
    seed = Path(seed)
    require(seed.is_dir() and not seed.is_symlink(), "expected local seed directory")
    source = _format(volume, seed.resolve())
    media = layout(volume) + source[2 * ubi.PEB:]
    _verify(media, volume, bundle.signature)
    digest = hashlib.sha256(media).hexdigest()
    output = Path(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        staged = Path(name) / "media"
        with staged.open("x+b") as stream:
            stream.write(media)
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "materialized media digest changed")
        os.link(staged, output)
    return digest
