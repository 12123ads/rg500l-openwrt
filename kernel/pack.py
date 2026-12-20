"""Build and verify the RG500L-EU boot_a image without accessing a device."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from . import mtk
from .mtk import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / "work/rgkernel"
BOOT = OUT / "boot-verified.img"
VERSION = b"6.18.67-rg500l"
PAGE = 2048
BOOT_SIZE = 32 << 20


def device_tree():
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", HERE / "rg500l.dts"])


def check_image(image):
    require(image[56:60] == b"ARM\x64" and b"Linux version " + VERSION + b" " in image,
            "unexpected Linux Image")
    off, size, flags = struct.unpack_from("<QQQ", image, 8)
    require(off == 0 and 0 < len(image) <= size <= 0x2800000 and flags & 7 == 2,
            "wrong ARM64 image geometry")
    ik = gzip.decompress(image.split(b"IKCFG_ST", 1)[1].split(b"IKCFG_ED", 1)[0])
    require(ik == (OUT / "linux-6.18.67/.config").read_bytes(), "stale config")
    for option in (b"# CONFIG_MODULES is not set", b"CONFIG_ARCH_MEDIATEK=y",
                   b"CONFIG_COMMON_CLK_MT6890=y", b"CONFIG_MEDIATEK_WATCHDOG=y",
                   b"CONFIG_PSTORE_CONSOLE=y", b"CONFIG_BLK_DEV_INITRD=y"):
        require(option in ik.splitlines(), repr(option))


def unsigned(kernel, dtb, *, kernel_addr=0x40080000):
    """LK expects Android v2, one DT entry and no external ramdisk or second stage.

    The vendor 500L header loads the kernel at 0x40200000 instead of the
    project kernel's 0x40080000; everything else in the header is identical.
    """
    require(0 <= kernel_addr <= 0xffffffff, "kernel load address")
    table = struct.pack(">16I", 0xd7b7ab1e, 64 + len(dtb), 32, 32, 1, 32, PAGE, 0,
                        len(dtb), 64, 0, 0, 0, 0, 0, 0) + dtb
    boot_id = hashlib.sha1(usedforsecurity=False)
    for section in (kernel, b"", b"", b"", table):
        boot_id.update(section)
        boot_id.update(struct.pack("<I", len(section)))
    header = bytearray(PAGE)
    struct.pack_into("<8s10I16s512s32s", header, 0, b"ANDROID!", len(kernel), kernel_addr,
                     0, 0x41000000, 0, 0x40f00000, 0x42f00000, PAGE, 2, 0x20000,
                     b"mt6890", b"bootopt=64S3,32N2,64N2 ", boot_id.digest())
    struct.pack_into("<IQIIQ", header, 1632, 0, 0, 1660, len(table), 0x41f00000)
    payload = kernel.ljust(mtk.align(len(kernel), PAGE), b"\0")
    payload += table.ljust(mtk.align(len(table), PAGE), b"\0")
    return bytes(header), payload


def verify(boot):
    require(PAGE < len(boot) < BOOT_SIZE, "A boot partition size")
    length = mtk.u32(boot, 8)
    require(0 < length < len(boot) - PAGE, "invalid kernel length")
    kernel = boot[PAGE:PAGE + length]
    header, payload = unsigned(kernel, device_tree())
    require(boot[:PAGE] == header, "wrong Android v2 header or boot ID")
    require(boot[PAGE:PAGE + len(payload)] == payload, "wrong board tree or padding")
    mtk.check_pair(boot[PAGE + len(payload):], payload, header)
    image = gzip.decompress(kernel)
    require(image == (OUT / "Image").read_bytes(), "different Image")
    check_image(image)
    return image


def sign():
    image = (OUT / "Image").read_bytes()
    check_image(image)
    header, payload = unsigned(gzip.compress(image, compresslevel=9, mtime=0), device_tree())
    signer = mtk.TestSigner(ROOT / "private/keys")
    template = (ROOT / "private/vendor/boot.cert").read_bytes()
    return header + payload + signer.sign_pair(template, payload, header)


def pack(verify_only=False):
    os.umask(0o077)
    boot = BOOT.read_bytes() if verify_only else sign()
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        temp = Path(folder)
        (temp / "Image").write_bytes(verify(boot))
        subprocess.run(["bash", HERE / "qemu.sh", temp / "Image"], check=True)
        if not verify_only:
            candidate = temp / BOOT.name
            candidate.write_bytes(boot)
            candidate.replace(BOOT)
    print("PASS: signed boot, DTB, Image and QEMU", hashlib.sha256(boot).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="check the existing boot image")
    pack(parser.parse_args().verify)
