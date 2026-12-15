"""Offline guards for the isolated UBIFS trial init. No QEMU, MTD or device.

The compiled lab initramfs is checked for both media. The coordinator runs the
positive, corrupt-root and wrong-phase QEMU boots."""
import gzip
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from zlib import crc32 as zlib_crc32

from firmware import WORK, ubi
from firmware import ubiprobe as probe

SRC = probe.SRC / "ubiprobe.c"
TEXT = SRC.read_text()
ROOT_BYTES = 24 * ubi.LEB
VOLUME = bytes(ROOT_BYTES)
GCC = sorted((probe.image.TREE / "staging_dir").glob(
    "toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc"))
GEN_INIT_CPIO = probe.disk.KERNEL / "usr/gen_init_cpio"


def guarded_sections():
    """Split the simulator and physical halves of the guarded source."""
    start = TEXT.index("#ifdef SIMULATED\nstatic void sim_phase_text")
    stop = TEXT.index("#else /* physical board */")
    return TEXT[start:stop], TEXT[stop:]


def elf(binary):
    """Return (type, machine, has_interp) for the static executable check."""
    assert binary[:4] == b"\x7fELF" and binary[4:6] == b"\x02\x01"
    phoff = struct.unpack_from("<Q", binary, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", binary, 54)
    return (struct.unpack_from("<H", binary, 16)[0],
            struct.unpack_from("<H", binary, 18)[0],
            any(struct.unpack_from("<I", binary, at)[0] == 3  # PT_INTERP
                for at in range(phoff, phoff + phentsize * phnum, phentsize)))


class Contract(unittest.TestCase):
    def test_no_formatting_or_root_execution(self):
        for token in ("UBI_IOCMKVOL", "UBI_IOCRMVOL", "UBI_IOCRSVOL",
                      "UBI_IOCVOLUP", "UBI_IOCEBER", "UBI_IOCVOLCRBLK",
                      "execl", "execv", "system(", "popen(", "socket(",
                      "switch_root"):
            self.assertNotIn(token, TEXT)
        self.assertEqual(TEXT.count('open("/dev/kmsg"'), 1)

    def test_root_and_phase_are_checked_before_a_writable_attach(self):
        sim, phys = guarded_sections()
        for half, phase, attach in (
                (sim, "check_phase(raw, phase)", "attach(ctrl)"),
                (phys, "check_phase(raw, action)",
                 "ioctl(ctrl, UBI_IOCATT, &req)")):
            self.assertLess(half.index("check_root_mtd(raw)"),
                            half.index(phase))
            self.assertLess(half.index(phase), half.index(attach))
        # seed checks two pages of every free PEB, not just the tail.
        self.assertIn("ROOT_START + ROOT_LEBS; peb < TOTAL_PEBS", TEXT)
        self.assertIn('"UBI!\\x01\\x01"', TEXT)

    def test_watchdog_is_activated_only_on_the_board(self):
        sim, phys = guarded_sections()
        self.assertNotIn("watchdog", sim)
        self.assertIn(
            'open("/dev/watchdog0", O_WRONLY | O_CLOEXEC | O_NOFOLLOW)', phys)
        self.assertIn('/state", "active"', phys)
        self.assertIn("timeout == 31", phys)
        self.assertIn("write(wd_fd, &byte, 1)", phys)
        self.assertNotIn("close(wd_fd)", phys)
        first = phys.index("keepalive();")
        second = phys.index("keepalive();", first + 1)
        third = phys.index("keepalive();", second + 1)
        fourth = phys.index("keepalive();", third + 1)
        with self.assertRaises(ValueError):
            phys.index("keepalive();", fourth + 1)
        attach = phys.index("ioctl(ctrl, UBI_IOCATT")
        self.assertLess(first, attach)
        self.assertLess(attach, second)
        self.assertLess(phys.index("run_phase(action)"), third)
        self.assertLess(third, fourth)
        self.assertLess(fourth, phys.index("detach_ubi(ctrl)"))


@unittest.skipUnless(shutil.which("cc"), "needs a host C compiler")
class Checksum(unittest.TestCase):
    def test_crc32_matches_zlib(self):
        body = re.search(r"static uint32_t crc32_ieee\(.*?\n\}\n", TEXT,
                         re.S)[0]
        harness = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
""" + body + r"""
int main(int argc, char **argv)
{
    unsigned char buf[256];
    for (int a = 1; a < argc; a++) {
        size_t len = strlen(argv[a]) / 2;
        for (size_t i = 0; i < len; i++) {
            unsigned value;
            sscanf(argv[a] + i * 2, "%2x", &value);
            buf[i] = (unsigned char)value;
        }
        printf("%08x\n", crc32_ieee(buf, len));
    }
    return 0;
}
"""
        vectors = [b"", b"123456789", bytes(range(60)),
                   bytes((i * 37 + 11) & 0xff for i in range(256))]
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            source = Path(directory) / "crc.c"
            source.write_text(harness)
            binary = Path(directory) / "crc"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            source, "-o", binary], check=True)
            got = subprocess.check_output(
                [binary, *[v.hex() for v in vectors]], text=True).split()
        self.assertEqual([int(value, 16) for value in got],
                         [zlib_crc32(value) for value in vectors])


@unittest.skipUnless(GCC and GEN_INIT_CPIO.is_file(),
                     "needs the OpenWrt toolchain and gen_init_cpio")
class Build(unittest.TestCase):
    def build(self, simulated):
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            folder = Path(directory)
            archive = gzip.decompress(probe.initramfs(folder, VOLUME,
                                                      simulated=simulated))
            binary = (folder / "init").read_bytes()
        self.assertEqual(archive.count(binary), 1)
        self.assertIn(hashlib.sha256(VOLUME).hexdigest().encode(), archive)
        return binary

    def test_static_aarch64_pair(self):
        for simulated in (False, True):
            with self.subTest(simulated=simulated):
                self.assertEqual(elf(self.build(simulated)), (2, 183, False))

    def test_variants_are_isolated(self):
        phys, sim = self.build(False), self.build(True)
        for binary in (phys, sim):
            for marker in (b"RG-UBI phase mismatch", b"RG-UBI root mismatch",
                           b"RG-UBI FAIL", b"RG-UBI %s PASS"):
                self.assertIn(marker, binary)
        for token in (b"/dev/vda", b"/dev/mtd0", b"NAND simulator"):
            self.assertIn(token, sim)
            self.assertNotIn(token, phys)
        for token in (b"/dev/mtd29ro", b"rootfs_a", b"/dev/watchdog0",
                      b"/dev/kmsg", b"corrected_bits", b"ecc_failures"):
            self.assertIn(token, phys)
            self.assertNotIn(token, sim)

    def test_wrong_root_size_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            with self.assertRaises(subprocess.CalledProcessError):
                probe.initramfs(Path(directory), b"", simulated=False)
