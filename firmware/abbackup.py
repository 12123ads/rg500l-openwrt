"""Offline RG500L-EU AB256 backup verification."""
import argparse
import hashlib
import os
from pathlib import Path
import re

from cryptography.exceptions import InvalidSignature

from kernel import mtk, pack
from kernel.mtk import require
from . import fullimage, mtdpolicy, ubi, upgrade

_LK_SHA = "f3db4a0f7aca2b2d2b24b6272fb2806a7c6d88d4721866c817bffdb0ddd8ef19"
_LK = ("lk", "aee_lk", "lk_main_dtb")
_EXT = ("loader_ext_dram",)
_MED = ("tinysys-medmcu-RV33_A", *(f"medhw-gc{core}-{bank}"
                                  for core in range(3) for bank in ("pm", "dm")))
_MED_CONTENT = "688e4962c2bbc2a4edb4859e23c185a44e157a43feed6b4c1db419ea3db334f8"
# Bind the complete capture, including the unmodified early boot chain and
# the confirmed A retry count. A later capture needs a fresh boot audit.
_MANIFEST = "59f23729de4d1d454169e7287c7bf38d862d9eb8667f634af528bdf021b11e7e"


def segments(raw, names):
    names = tuple(names)
    require(names in (_LK, _EXT, _MED), "unknown MTK segment sequence")
    records = []
    pos = 0
    for index, name in enumerate(names):
        header = raw[pos:pos+512]
        require(len(header) == 512 and header[:4] == mtk.MARK and
                header[8:40] == name.encode().ljust(32, b"\0") and
                mtk.u32(header, 52) == 512, "invalid MTK header for " + name)
        size = mtk.u32(header, 4)
        start = pos + 512
        cert = start + mtk.align(size)
        require(size and cert <= len(raw), "truncated MTK payload")
        payload = raw[start:cert]
        pos = cert
        for _ in range(2):
            require(pos + 512 <= len(raw), "short certificate header")
            pos += 512 + mtk.align(mtk.u32(raw, pos+4))
            require(pos <= len(raw), "short certificate")
        pair = raw[cert:pos]
        mtk.check_pair(pair, payload, header, last=index == len(names)-1)
        records.append((header, payload, pair))
    require(raw.count(b"\xff", pos) == len(raw)-pos, "unexpected MTK trailer")
    return records


def verify_medmcu(raw):
    """Verify seven ordered MTK components. Never extract or execute them."""
    require(len(raw) in (0x23e60, 1 << 20), "unexpected MED image length")
    records = segments(raw, _MED)
    # DER signatures can differ. Authenticate each segment first, then
    # pin the exact headers and 16-byte-padded data covered by cert2.
    data = b"".join(header + payload for header, payload, _ in records)
    require(mtk.sha(data).hex() == _MED_CONTENT, "unknown MED firmware")
    return tuple(mtk.u32(header, 4) for header, _, _ in records)


def decode_control(raw):
    """Read both slots' eight control bytes from four matching preloader records."""
    require(len(raw) == 4 * ubi.PEB, "misc read")
    offset = 2048  # LK record offset in every eraseblock, independent of NAND page size.
    head = raw[offset:offset + 16]
    require(head[:8] == b"\x00AB0\xff\xff\xff\xff", "invalid boot control header")
    # The preloader also copies the uninterpreted tail of the 32-byte record.
    tail = raw[offset + 16:offset + 32]
    for pos in range(ubi.PEB + offset, len(raw), ubi.PEB):
        require(raw[pos:pos + 16] == head, "boot control mirrors differ")
        require(raw[pos + 16:pos + 32] == tail, "boot control mirror tails differ")
    return head[8:]


def _control(raw):
    ctrl = decode_control(raw).hex()
    require(re.fullmatch(r"0f0[0-6]01000e000100", ctrl), "expected confirmed A")
    return ctrl


def _verify_boot_b(raw):
    end = 6407808
    require(mtk.sha(memoryview(raw)[:end]).hex() == fullimage.B_BOOT, "unexpected boot_b")
    require(raw.count(b"\xff", end) == len(raw) - end, "boot_b trailer")
    page = pack.PAGE
    require(raw[:8] == b"ANDROID!" and mtk.u32(raw, 36) == page, "boot_b header")
    cert = page + sum(mtk.align(mtk.u32(raw, offset), page) for offset in (8, 1648))
    require(page < cert < end, "boot_b certificate offset")
    mtk.check_pair(raw[cert:end], memoryview(raw)[page:cert], raw[:page])


def verify_backup(directory):
    parts = mtdpolicy.geometry()
    indices = (3, 49, 0, 25, 43, 12, 13, *range(30, 43), 44)
    directory = mtdpolicy.private_dir(directory)
    files = {"SHA256SUMS", *(f"mtd{i}" for i in indices)}
    require({p.name for p in directory.iterdir()} == files, "unexpected backup set")
    with upgrade.regular(directory / "SHA256SUMS", 2048) as stream:
        info = os.fstat(stream.fileno())
        require(info.st_mode & 0o7777 == 0o600 and info.st_uid == os.getuid(),
                "unsafe backup manifest")
        sums = stream.read(2049)
    require(mtk.sha(sums).hex() == _MANIFEST, "unrecognized backup manifest")
    retained = {3, 25, 35, 38, 40, 41, 42, 43, 44}
    snapshot = {}
    for i, line in zip(indices, sums.decode("ascii").splitlines(), strict=True):
        path = directory / f"mtd{i}"
        size = parts[i][2]
        with upgrade.regular(path, size) as stream:
            info = os.fstat(stream.fileno())
            require(info.st_size == size and info.st_mode & 0o7777 == 0o600 and
                    info.st_uid == os.getuid(), f"unsafe backup mtd{i}")
            if i in retained:
                data = stream.read(size)
                require(len(data) == size and not stream.read(1), "changed backup")
                digest = mtk.sha(data).hex()
            else:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            require(line == f"{digest}  mtd{i}", f"backup mismatch mtd{i}")
        if i == 49:
            require(digest == fullimage.PMT, "unexpected PMT")
        elif i == 3:
            _control(data)
        elif i == 35:
            verify_medmcu(data)
        elif i == 40:
            _verify_boot_b(data)
        elif i == 42:
            volume = ubi.root_volume(data)
            signature = ubi.verify_original(volume, snapshot[41], fullimage.B_VOLUME)
            require(mtk.sha(signature).hex() == fullimage.B_SIGNATURE, "unexpected rootfs_sig_b")
        elif i in retained:
            snapshot[i] = data
    require(snapshot[25] == snapshot[38], "LK copies differ")
    require(snapshot[43] == snapshot[44], "loader_ext copies differ")
    segments(snapshot[43], _EXT)
    payload = segments(snapshot[25], _LK)[0][1]
    require(mtk.sha(payload).hex() == _LK_SHA, "unknown original LK")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="original AB256 backup directory")
    args = parser.parse_args(argv)
    try:
        verify_backup(args.path.absolute())
    except (OSError, ValueError, InvalidSignature) as exc:
        parser.error(str(exc) or "invalid signature")
    print("AB256 backup verified offline: confirmed A, LK/loader_ext A+B, signed B MED-MCU/boot/root")


if __name__ == "__main__":
    main()
