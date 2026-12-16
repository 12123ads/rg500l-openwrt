"""Read the signed SquashFS volume on AB256. Never import an existing writable layer."""
import hashlib
import struct
import subprocess
from zlib import crc32

from kernel import mtk
from kernel.mtk import require
from . import PRIVATE, TOP

PAGE, PEB = 4096, 262144
LEB = PEB - 2 * PAGE
LAYOUT = 0x7fffefff
ROOT_LIMIT = 256 << 20
A_VOLUME = "c455f6fefafefd18e30aeba63bce67bca1e0c7f5e2ff7a3efd61eaae57c99202"


def check_crc(record):
    return (crc32(record[:-4]) ^ 0xffffffff) == int.from_bytes(record[-4:], "big")


def root_volume(data, *, fresh=False):
    require(0 < len(data) <= ROOT_LIMIT and len(data) % PEB == 0, "invalid UBI length")
    blocks, tables = {}, {}
    for offset in range(0, len(data), PEB):
        ec = data[offset:offset+64]
        require(ec[:5] == b"UBI#\x01" and check_crc(ec)
                and struct.unpack_from(">II", ec, 16) == (PAGE, PAGE*2), f"EC at {offset}")
        vid = data[offset+PAGE:offset+PAGE+64]
        if not fresh and vid == b"\xff" * 64:
            continue
        require(vid[:6] == b"UBI!\x01\x01" and check_crc(vid), f"VID at {offset}")
        vol, number = struct.unpack_from(">II", vid, 8)
        if vol == 1 and not fresh:
            continue
        require(vol in (0, LAYOUT), f"unexpected volume {vol}")
        target = blocks if vol == 0 else tables
        require(number not in target, f"duplicate block {vol}/{number}")
        target[number] = data[offset+2*PAGE:offset+PEB]
    require(set(tables) == {0, 1} and tables[0][:128*172] == tables[1][:128*172],
            "UBI layout copies disagree")
    for idx in range(128):
        record = tables[0][idx*172:(idx+1)*172]
        require(check_crc(record), "bad UBI volume table CRC")
        if idx > 1:
            require(not any(record[:-4]), "extra volume")
            continue
        name = (b"rootfs", b"rootfs_data")[idx]
        size, align, pad, kind, updating, length = struct.unpack_from(">IIIBBH", record)
        require((align, pad, kind, updating) == (1, 0, 1, 0)
                and record[16:16+length] == name, f"bad volume record {name}")
        if idx == 0:
            require(0 < size < 1024 and set(blocks) == set(range(size)), "incomplete rootfs")
        elif fresh:
            require(size == 5 and record[144] == 1, "missing rootfs_data autoresize")
    return b"".join(blocks[n] for n in range(len(blocks)))


def payload(volume):
    require(volume[:4] == b"hsqs" and len(volume) >= 96, "SquashFS header")
    used = struct.unpack_from("<Q", volume, 40)[0]
    end = mtk.align(used, PAGE)
    require(96 <= used <= end <= len(volume) and not any(volume[used:end])
            and volume[end:] == b"\xff" * (len(volume)-end), "unexpected SquashFS padding")
    return volume[:mtk.align(used)]


def original(slot, original_dir=PRIVATE / "original"):
    from kernel.trial import B_VOLUME
    index, expected = {"a": (29, A_VOLUME), "b": (42, B_VOLUME)}[slot]
    volume = root_volume((original_dir / f"mtd{index}").read_bytes())
    sig = (original_dir / f"mtd{index-1}").read_bytes()
    return volume, verify_original(volume, sig, expected)


def verify_original(volume, sig, expected):
    """Verify the signed logical root against its known digest and detached partition."""
    require(hashlib.sha256(volume).hexdigest() == expected, "unexpected read-only volume")
    require(sig.count(b"\xff", 3680) == len(sig) - 3680, "root signature trailer")
    signature = sig[:3680]
    mtk.check_pair(signature, payload(volume), b"")
    return signature


def extract_a():
    volume, _ = original("a")
    sq = PRIVATE / "root-a.sqfs"
    sq.write_bytes(payload(volume))
    exe = TOP / ".tools/usr/bin/unsquashfs"
    subprocess.run([exe if exe.exists() else "unsquashfs", "-no-progress", "-d",
                    PRIVATE / "root-a", sq, "usr", "lib", "bin", "sbin", "etc"], check=True)


if __name__ == "__main__":
    import os
    os.umask(0o077)
    for slot in ("a","b"):
        print("PASS: signed original volume", slot, len(original(slot)[0]))
    extract_a()
