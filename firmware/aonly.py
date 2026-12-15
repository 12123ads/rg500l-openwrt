"""Offline RG500L-EU A-only LK build from the single AB256 capture."""
import argparse
import hashlib
import os
import tempfile
from pathlib import Path

from kernel import mtk, trial
from kernel.mtk import require
from . import PRIVATE, TOP, WORK, mtdpolicy, residentusb, upgrade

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


def _capture():
    parts = mtdpolicy.geometry()
    indices = (3, 49, 0, 25, 43, 12, 13, *range(30, 43), 44)
    directory = mtdpolicy.private_dir(_BEFORE)
    files = {"SHA256SUMS", *(f"mtd{i}" for i in indices)}
    require({p.name for p in directory.iterdir()} == files, "unexpected backup set")
    sums = upgrade.read(directory / "SHA256SUMS", 2048)
    require(mtk.sha(sums).hex() == _MANIFEST, "unrecognized backup manifest")
    lk = None
    for i, line in zip(indices, sums.decode("ascii").splitlines(), strict=True):
        path = directory / f"mtd{i}"
        size = parts[i][2]
        with upgrade.regular(path, size) as stream:
            info = os.fstat(stream.fileno())
            require(info.st_size == size and info.st_mode & 0o7777 == 0o600 and
                    info.st_uid == os.getuid(), f"unsafe backup mtd{i}")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            require(line == f"{digest}  mtd{i}", f"backup mismatch mtd{i}")
            if i in (3, 25, 43):
                stream.seek(0)
                data = stream.read(size)
                require(mtk.sha(data).hex() == digest, "changed backup")
        if i == 49:
            require(digest == trial.PMT, "unexpected PMT")
        elif i == 3:
            ctrl = trial.decode_control(data)
            require(residentusb.is_confirmed(dict(state="confirmed", ctrl=ctrl)),
                    "expected confirmed A")
        elif i == 43:
            segments(data, _EXT)
        elif i == 25:
            lk = data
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build"])
    parser.parse_args(argv)
    build()


if __name__ == "__main__":
    main()
