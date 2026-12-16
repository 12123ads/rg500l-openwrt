"""Offline RG500L-EU AB256 backup verification, A-only LK build and counter rehearsal."""
import argparse
import hashlib
import os
import tempfile
from pathlib import Path

from kernel import mtk, pack, trial
from kernel.mtk import require
from . import PRIVATE, TOP, WORK, mtdpolicy, residentusb, ubi, upgrade

# LK PT_LOAD 0x84000000, get_suffix+0x2a. Both cached and freshly read
# priorities reach MOVS r3,0; CMP A,B; IT LO; MOVLO r3,1; LDR suffix[r3].
# Keep the conditional instruction and select suffix[0] even when A < B.
# The error return, verifier, AEE and command line strings are untouched.
_PATCHES = {
    "f3db4a0f7aca2b2d2b24b6272fb2806a7c6d88d4721866c817bffdb0ddd8ef19": {
        "lk": ((0xc262, b"\x01\x23", b"\x00\x23"),),
    },
}


def patch_payload(name, data):
    edits = _PATCHES.get(mtk.sha(data).hex(), {}).get(name)
    require(edits, "unknown boot payload")
    result = bytearray(data)
    end = 0
    for offset, old, new in edits:
        require(end <= offset and len(old) == len(new) and old != new and
                offset + len(old) <= len(data), "invalid patch range")
        end = offset + len(old)
        require(data[offset:end] == old, "unexpected original instruction")
        result[offset:end] = new
    return bytes(result)


_LK = ("lk", "aee_lk", "lk_main_dtb")
_EXT = ("loader_ext_dram",)
_BEFORE = PRIVATE / "a-only-before"
# Bind the complete capture, including the unmodified early boot chain and
# the confirmed A retry count. A later capture needs a fresh boot audit.
_MANIFEST = "59f23729de4d1d454169e7287c7bf38d862d9eb8667f634af528bdf021b11e7e"


def segments(raw, names):
    names = tuple(names)
    require(names in (_LK, _EXT), "unknown MTK segment sequence")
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


def _control(raw):
    ctrl = trial.decode_control(raw)
    # The preloader copies the entire 32-byte record on mirror recovery.
    # The trailing bytes have no interpreted fields in this project.
    tail = raw[2048 + 16:2048 + 32]
    require(all(raw[pos + 16:pos + 32] == tail for pos in range(262144 + 2048, len(raw), 262144)),
            "boot control mirror tails differ")
    return ctrl


def _verify_boot_b(raw):
    end = 6407808
    require(mtk.sha(memoryview(raw)[:end]).hex() == trial.B_BOOT, "unexpected boot_b")
    require(raw.count(b"\xff", end) == len(raw) - end, "boot_b trailer")
    page = pack.PAGE
    require(raw[:8] == b"ANDROID!" and mtk.u32(raw, 36) == page, "boot_b header")
    cert = page + sum(mtk.align(mtk.u32(raw, offset), page) for offset in (8, 1648))
    require(page < cert < end, "boot_b certificate offset")
    mtk.check_pair(raw[cert:end], memoryview(raw)[page:cert], raw[:page])


def _capture(directory=None):
    verify = directory is not None
    parts = mtdpolicy.geometry()
    indices = (3, 49, 0, 25, 43, 12, 13, *range(30, 43), 44)
    directory = mtdpolicy.private_dir(directory if verify else _BEFORE)
    files = {"SHA256SUMS", *(f"mtd{i}" for i in indices)}
    require({p.name for p in directory.iterdir()} == files, "unexpected backup set")
    with upgrade.regular(directory / "SHA256SUMS", 2048) as stream:
        if verify:
            info = os.fstat(stream.fileno())
            require(info.st_mode & 0o7777 == 0o600 and info.st_uid == os.getuid(),
                    "unsafe backup manifest")
        sums = stream.read(2049)
    require(mtk.sha(sums).hex() == _MANIFEST, "unrecognized backup manifest")
    retained = {3, 25, 43}
    if verify:
        retained.update((38, 40, 41, 42, 44))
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
            require(digest == trial.PMT, "unexpected PMT")
        elif i == 3:
            ctrl = _control(data)
            require(residentusb.is_confirmed(dict(state="confirmed", ctrl=ctrl)),
                    "expected confirmed A")
        elif i == 40 and verify:
            _verify_boot_b(data)
        elif i == 42 and verify:
            volume = ubi.root_volume(data)
            signature = ubi.verify_original(volume, snapshot[41], trial.B_VOLUME)
            require(mtk.sha(signature).hex() == trial.B_SIGNATURE, "unexpected rootfs_sig_b")
        elif i in retained:
            snapshot[i] = data
    lk = snapshot[25]
    segments(snapshot[43], _EXT)
    if verify:
        # Each byte-identical copy is covered by the same signature verification.
        require(lk == snapshot[38], "LK copies differ")
        require(snapshot[43] == snapshot[44], "loader_ext copies differ")
        payload = segments(lk, _LK)[0][1]
        require("lk" in _PATCHES.get(mtk.sha(payload).hex(), {}), "unknown original LK")
    return lk


def _publish(raw, image):
    require(0 < len(image) <= len(raw) and image != raw[:len(image)], "invalid output")
    dest = WORK / "a-only" / mtk.sha(raw).hex()
    for directory in (WORK.parent, WORK, dest.parent, dest):
        directory.mkdir(mode=0o700, exist_ok=True)
        upgrade.directory(directory)
    mtdpolicy.private_dir(dest)
    path = dest / "lk_a.img"
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage = Path(tmp) / "signed"
        with stage.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(image)
            stream.flush()
            os.fsync(stream.fileno())
        require(upgrade.read(stage, len(image)) == image, "staging mismatch")
        try:
            os.link(stage, path)
        except FileExistsError:
            require(upgrade.read(path, len(image)) == image, "different output exists")
    return path


def build():
    raw = _capture()
    original = segments(raw, _LK)
    header, data, pair = original[0]
    patched = patch_payload("lk", data)
    keys = mtdpolicy.private_dir(TOP / "private/keys")
    for key in ("ROOT", "IMAGE"):
        with upgrade.regular(keys / (key + "_prvk.pem"), 8192):
            pass
    signer = mtk.TestSigner(keys)
    signed = signer.sign_pair(pair, patched, header, last=False)
    end = sum(len(field) for record in original for field in record)
    tail = raw[len(header)+len(data)+len(pair):end]
    image = header + patched + signed + tail
    result = segments(image, _LK)
    require(len(image) == end and result[1:] == original[1:] and
            result[0][0] == header and result[0][1] != data, "unexpected LK changes")
    restored = bytearray(result[0][1])
    for offset, old, new in _PATCHES[mtk.sha(data).hex()]["lk"]:
        require(restored[offset:offset+len(new)] == new, "missing LK change")
        restored[offset:offset+len(old)] = old
    require(restored == data, "unapproved LK change")
    path = _publish(raw, image)
    print("lk_a", len(image), mtk.sha(image).hex(), path)
    return path


def rehearse_counter(raw, *, ecc_failures, corrected_bits, bad_blocks):
    """Inspect a detached capture. Never return a flashable image."""
    require(all(type(value) is int and value == 0 for value in
                (ecc_failures, corrected_bits, bad_blocks)), "unclean counter capture")
    ctrl = _control(raw)
    require(residentusb.is_confirmed(dict(state="confirmed", ctrl=ctrl)), "not confirmed A")
    count = int(ctrl[2:4], 16)
    if count == 0:
        return 0, ()
    # Only a hypothetical 01 -> 00 reset is modelled. Never infer that clearing a
    # higher count or replaying this transition on NAND would be safe.
    if count != 1:
        return count, ()
    copy = bytearray(raw)
    for offset in range(2048 + 9, len(copy), 262144):
        copy[offset] = 0
    require(_control(copy) == residentusb.CONFIRMED, "unexpected control transition")
    changed = tuple(i for i, (old, new) in enumerate(zip(raw, copy)) if old != new)
    require(changed == tuple(i * 262144 + 2057 for i in range(4)), "unexpected counter change")
    return count, changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build")
    backup = sub.add_parser("verify-backup", help="verify the original AB256 capture offline")
    backup.add_argument("path", type=Path)
    inspect = sub.add_parser("counter", help="read a detached misc snapshot, no device access")
    inspect.add_argument("snapshot", type=Path)
    for attr in ("ecc-failures", "corrected-bits", "bad-blocks"):
        inspect.add_argument("--" + attr, required=True, type=int)
    args = parser.parse_args(argv)
    if args.command == "verify-backup":
        try:
            _capture(args.path.absolute())
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print("AB256 backup verified offline: confirmed A, LK/loader_ext A+B, signed B boot/root")
        return
    if args.command == "build":
        build()
        return
    count, changed = rehearse_counter(upgrade.read(args.snapshot.absolute(), 1 << 20),
                                      ecc_failures=args.ecc_failures,
                                      corrected_bits=args.corrected_bits, bad_blocks=args.bad_blocks)
    print(f"confirmed A, count={count}, copies=4, simulated differences={len(changed)}, no writes")


if __name__ == "__main__":
    main()
