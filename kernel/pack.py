"""Android v2 LK image envelope for the RG500L-EU."""
import hashlib
from pathlib import Path
import struct
import subprocess

from . import mtk
from .mtk import require

HERE = Path(__file__).resolve().parent
PAGE = 2048
BOOT_SIZE = 32 << 20


def device_tree():
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", HERE / "rg500l.dts"])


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
