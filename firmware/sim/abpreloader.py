"""Replay the AB256 preloader slot decisions in an isolated QEMU guest."""
import struct
import subprocess

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa

from kernel import mtk
from kernel.mtk import require
from firmware import TOP, fullimage, ubi, upgrade

FACTORY_PROGRAM = "d0b23aad86edc85fd5961e3589f19aa806bb78fd40cf789d4b7ef16f9f932ac6"
PROGRAM_NAME = "preloader_evb6890v1_64_cpe.bin"
GFH = "44e0f2f892464987cd42d4cc1631cec6c2845b95a7c1d2bd9dba02a2cc577451"


def selection(folder, record, slot):
    sample = bytes.fromhex("0200000000200000000000") + record
    result = subprocess.check_output(["qemu-arm", "./decide"], input=sample,
                                     cwd=folder, timeout=5)
    require(len(result) == 21 and result[:12] == b"loader_ext_" + slot.encode()
            and not result[-1], "unexpected loader decision")
    return result[12:20]


def preloader(folder, path):
    data = upgrade.read(path, 228500)
    require(fullimage.sha(data) == GFH, "unexpected preloader")
    (folder / "program").write_bytes(data)
    subprocess.run(["clang", "--target=armv7a-linux-gnueabi", "-fuse-ld=lld",
                    "-nostdlib", "-static", "-Wl,--build-id=none,-Ttext=0x201000",
                    "-Wl,--section-start=.state=0x117000,--section-start=.flag=0x238000",
                    TOP / "tests/preloader.S", "-o", "decide"],
                   cwd=folder, check=True, timeout=15)

    # Exercise the real selection and WDT reset-classification instructions.
    output = []
    for target, fallback in (("a", "b"), ("b", "a")):
        def slots(active, other):
            return bytes(active + other if target == "a" else other + active)

        source = slots([14, 0, 1, 0], [15, 0, 1, 0])
        pending = slots([15, 5, 0, 0], [14, 0, 1, 0])
        attempt = selection(folder, pending, target)
        rollback = selection(folder, attempt, fallback)
        require(attempt == slots([15, 6, 0, 0], [14, 0, 1, 0]) and
                rollback == slots([14, 6, 0, 0], [15, 1, 1, 0]), "rollback failed")
        confirmed = slots([15, 0, 1, 0], [14, 0, 1, 0])
        require(selection(folder, confirmed, target) == slots([15, 1, 1, 0], [14, 0, 1, 0]),
                "confirmed trial not selected")
        output.append((source, pending, attempt, rollback, confirmed))
    return output


def check_gfh(program, length, digest, keys):
    """Check the two MT6890 GFH certificates and the signed image digest."""
    require(len(program) == length and program[:8] == b"MMM\x018\0\0\0"
            and program[8:20] == b"FILE_INFO\0\0\0"
            and struct.unpack_from("<4I", program, 32) == (length, 0x80000, 320, 1644),
            "unexpected GFH header or length")
    chain = program[-1644:]
    require(mtk.u32(chain, 0) == 2, "expected two GFH certificates")
    for i, (meta, signed, signature, key_record) in enumerate(
            ((0x10100, 4, 0x430, 0x14), (0x20100, 0x530, 0x56c, 0x220))):
        require(struct.unpack_from("<4I", chain, signed) ==
                (0xe291f358, 0x10002, signature + 256 - signed, meta), "invalid GFH certificate")
        require(struct.unpack_from("<3I", chain, key_record) == (3, 256, 0)
                and chain[key_record+12:key_record+268] == b"\x01\0\x01" + bytes(253),
                "unexpected GFH public key format")
        modulus = int.from_bytes(chain[key_record+268:key_record+524], "big")
        key = rsa.RSAPublicNumbers(65537, modulus).public_key()
        require(mtk.fingerprint(key) == keys[i], "wrong GFH signing key")
        key.verify(chain[signature:signature+256], chain[signed:signature], mtk.PSS, hashes.SHA256())
    require(chain[0x54c:0x56c] == mtk.sha(program[:-1644]), "GFH content digest mismatch")
    require(mtk.sha(program).hex() == digest, "unapproved Preloader")


def window_images(program, snapshots, window_sha):
    window = program.ljust(ubi.PEB, b"\xff")
    require(mtk.sha(window).hex() == window_sha, "unrecognized Preloader erase block")
    for label, raw in zip(("primary", "backup"), snapshots, strict=True):
        require(raw[ubi.PEB:2*ubi.PEB] == window, "Preloader disagrees with " + label)
    return dict(program=program, window=window, mtd0=snapshots[0], mtd1=snapshots[1])
