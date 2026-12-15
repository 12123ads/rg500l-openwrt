"""Fault-injection checks for the simulated single-slot commit.

Every run compiles ``firmware/full/write.c`` into a harness that replaces open,
ioctl, mount, read, write, sync and close with deterministic simulated calls.
No host MTD, UBI, block or /dev node is ever opened, and the production file is
only accepted with ``RG_SIMULATED`` defined.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

from firmware import HERE, WORK, fullimage

CC = shutil.which("cc")
HARNESS = HERE.parent / "tests/fullwrite.c"
SOURCE = HERE / "full/write.c"
FLAGS = ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O1"]

# scenario -> (failure phase, last operation, substrings that must not appear)
FAILURES = {
    "capacity": ("capacity", "fstat image",
                 ("media", "UBI_IOC", "mount ", "MEMERASE", "pwrite", "open /dev/mtd")),
    "media": ("media", "media",
              ("UBI_IOC", "mount ", "pwrite", "open /dev/mtd")),
    "media-after": ("volume-state", "media",
                    ("open /dev/mtd", "MEMERASE", "pwrite")),
    "digest": ("backup-digest", "hash backup",
               ("UBI_IOC", "mount ", "pwrite", "open /dev/mtd")),
    "backup-change": ("backup-verify", "hash temp",
                      ("open /dev/mtd", "pwrite", "rename ")),
    "volume-readonly": ("volume-readonly", "ioctl UBI_IOCVOLRMBLK",
                        ("UBI_IOCRMVOL", "UBI_IOCRSVOL", "UBI_IOCVOLUP",
                         "UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-delete": ("volume-delete", "ioctl UBI_IOCRMVOL",
                      ("UBI_IOCRSVOL", "UBI_IOCVOLUP", "UBI_IOCMKVOL",
                       "mount ", "open /dev/mtd", "pwrite")),
    "volume-resize": ("volume-resize", "ioctl UBI_IOCRSVOL",
                      ("UBI_IOCVOLUP", "UBI_IOCMKVOL", "mount ",
                       "open /dev/mtd", "pwrite")),
    "volume-update": ("volume-update", "ioctl UBI_IOCVOLUP",
                      ("UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-write": ("volume-write", "write root",
                     ("UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-short": ("volume-write", "write root",
                     ("UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-sync": ("volume-sync", "fsync root",
                    ("UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-close": ("volume-close", "close /dev/ubi0_0",
                     ("UBI_IOCMKVOL", "mount ", "open /dev/mtd", "pwrite")),
    "volume-create": ("volume-create", "ioctl UBI_IOCMKVOL",
                      ("mount ", "open /dev/mtd", "pwrite")),
    "volume-mount": ("volume-mount", "mount ",
                     ("open /dev/mtd", "pwrite")),
    "mount-point": ("mount-point", "mkdir ",
                    ("mount ", "open /dev/mtd", "pwrite")),
    "backup-create": ("backup-create", "open /tmp/rg500l-full/rootfs_data/",
                      ("open /dev/mtd", "pwrite", "rename ")),
    "backup-copy": ("backup-copy", "write temp",
                    ("hash temp", "rename ", "open /dev/mtd", "pwrite")),
    "backup-stat": ("backup-copy", "fstat backup",
                    ("rename ", "open /dev/mtd", "pwrite")),
    "backup-short": ("backup-copy", "write temp",
                     ("hash temp", "rename ", "open /dev/mtd", "pwrite")),
    "backup-sync": ("backup-sync", "fsync temp",
                    ("rename ", "open /dev/mtd", "pwrite")),
    "backup-close": ("backup-close", "close /tmp/rg500l-full/rootfs_data/",
                     ("rename ", "open /dev/mtd", "pwrite")),
    "backup-rename": ("backup-rename", "rename ",
                      ("umount ", "open /dev/mtd", "pwrite")),
    "volume-unmount": ("volume-unmount", "umount ",
                       ("open /dev/mtd", "pwrite")),
    "image-change": ("image-changed", "fstat image",
                     ("open /dev/mtd", "pwrite", "MEMERASE")),
    "image-change-boot": ("image-changed", "fstat image",
                          ("open /dev/mtd2", "pwrite mtd2")),
    "signature-open": ("signature-open", "open /dev/mtd1",
                       ("mtd2", "pwrite mtd2")),
    "signature-geometry": ("signature-geometry", "ioctl MEMGETINFO",
                           ("pwrite", "mtd2")),
    "signature-bad-block": ("signature-bad-block", "ioctl MEMGETBADBLOCK",
                            ("MEMERASE", "pwrite", "mtd2")),
    "signature-ecc": ("signature-ecc", "ioctl ECCGETSTATS",
                      ("MEMERASE", "pwrite", "mtd2")),
    "signature-ecc-after": ("signature-ecc", "ioctl ECCGETSTATS",
                            ("sync", "close /dev/mtd1", "mtd2")),
    "tail-erase": ("signature-erase", "ioctl MEMERASE", ("mtd2", "sync")),
    "wrong-device": ("dev-number", "fstat /dev/ubi0", ("UBI_IOCRMVOL", "MEMERASE")),
    "signature-erase": ("signature-erase", "ioctl MEMERASE",
                        ("pwrite", "mtd2")),
    "signature-write": ("signature-write", "pwrite mtd1",
                        ("sync", "close /dev/mtd1", "mtd2")),
    "signature-short": ("signature-write", "pwrite mtd1",
                        ("sync", "close /dev/mtd1", "mtd2")),
    "signature-sync": ("signature-sync", "close /dev/mtd1",
                       ("mtd2",)),
    "boot-open": ("boot-open", "open /dev/mtd2", ("pwrite mtd2",)),
    "boot-geometry": ("boot-geometry", "ioctl MEMGETINFO", ("pwrite mtd2",)),
    "boot-bad-block": ("boot-bad-block", "ioctl MEMGETBADBLOCK",
                       ("pwrite mtd2",)),
    "boot-ecc": ("boot-ecc", "ioctl ECCGETSTATS", ("pwrite mtd2",)),
    "boot-erase": ("boot-erase", "ioctl MEMERASE", ("pwrite mtd2",)),
    "boot-write": ("boot-write", "pwrite mtd2", ("close /dev/mtd2",)),
    "boot-short": ("boot-write", "pwrite mtd2", ("close /dev/mtd2",)),
    "boot-sync": ("boot-sync", "close /dev/mtd2", ()),
}


def layout_header(simulated=True):
    extra = ('#define RG_SIMULATED 1\n' if simulated else '')
    extra += ('#define RG_KEY_NAME "0123456789abcdef"\n'
              f'#define RG_KEY_SHA256 "{"0" * 64}"\n'
              '#define RG_REVISION "r39359-16caa1fe55"\n')
    return fullimage.simulation_layout().header() + extra


def operations(stdout):
    return [line[3:] for line in stdout.splitlines() if line.startswith("OP ")]


def absent(ops, token):
    if token == "sync":
        return "sync" not in ops
    return not any(token in op for op in ops)


@unittest.skipUnless(CC and SOURCE.is_file() and HARNESS.is_file(), "needs the C toolchain")
class Commit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        WORK.mkdir(parents=True, exist_ok=True)
        cls.tmp = Path(tempfile.mkdtemp(dir=WORK, prefix="fullwrite."))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        (cls.tmp / "layout.h").write_text(layout_header())
        cls.exe = cls.tmp / "fullwrite"
        cls.build(cls.tmp, cls.exe)

    @classmethod
    def build(cls, include, output):
        subprocess.run([CC, *FLAGS, "-I", str(include), "-I", str(HERE / "full"),
                        str(HARNESS), "-o", str(output)],
                       cwd=HERE.parent, check=True, timeout=60)

    def run_case(self, scenario):
        result = subprocess.run([self.exe, scenario], capture_output=True,
                                text=True, timeout=15)
        return result, operations(result.stdout)

    def test_success_writes_each_target_once(self):
        result, ops = self.run_case("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT OK", result.stdout)
        self.assertNotIn("HARNESS", result.stdout)
        for text in ("ioctl UBI_IOCVOLRMBLK", "ioctl UBI_IOCRMVOL 1",
                     "ioctl UBI_IOCRSVOL 0 761856",
                     "ioctl UBI_IOCVOLUP 600000",
                     "ioctl UBI_IOCMKVOL 1 237953024 rootfs_data",
                     "hash backup", "hash temp", "rename ",
                     "mount ubi0:rootfs_data /tmp/rg500l-full/rootfs_data ubifs",
                     "umount /tmp/rg500l-full/rootfs_data"):
            self.assertTrue(any(op.startswith(text) for op in ops), (text, ops))
        self.assertEqual(
            [line for line in result.stderr.splitlines() if line.startswith("RG-FULL ")],
            ["RG-FULL root ready", "RG-FULL signature ready", "RG-FULL boot ready"])
        self.assertEqual(sum(op == "media" for op in ops), 2)
        self.assertEqual(sum("UBI_IOCVOLRMBLK" in op for op in ops), 1)
        self.assertEqual(sum("MEMERASE" in op for op in ops), 132)
        self.assertEqual(sum("pwrite mtd1" in op for op in ops), 1)
        self.assertEqual(sum("pwrite mtd2" in op for op in ops), 4)
        self.assertLess(max(i for i, op in enumerate(ops) if op.startswith("pwrite mtd1")),
                        min(i for i, op in enumerate(ops) if op.startswith("pwrite mtd2")))
        self.assertLess(max(i for i, op in enumerate(ops) if op.startswith("open /dev/mtd1")),
                        min(i for i, op in enumerate(ops) if op.startswith("open /dev/mtd2")))
        self.assertNotIn("reboot", " ".join(ops))
        self.assertNotIn("mtd-readback", result.stdout)

    def test_reset_skips_the_backup(self):
        result, ops = self.run_case("reset")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT OK", result.stdout)
        self.assertFalse([op for op in ops if "backup" in op or ".sysupgrade" in op])
        self.assertIn("mount ubi0:rootfs_data /tmp/rg500l-full/rootfs_data ubifs", ops)
        self.assertEqual(sum("pwrite mtd2" in op for op in ops), 4)

    def test_every_failure_stops_at_the_reported_step(self):
        for scenario, (phase, last, forbidden) in FAILURES.items():
            with self.subTest(scenario=scenario):
                result, ops = self.run_case(scenario)
                self.assertEqual(result.returncode, 1,
                                 (result.stdout, result.stderr))
                self.assertIn(f"RESULT FAIL {phase}", result.stdout)
                self.assertNotIn("HARNESS", result.stdout)
                self.assertTrue(ops, scenario)
                self.assertTrue(ops[-1].startswith(last),
                                (scenario, ops[-1]))
                for item in forbidden:
                    self.assertTrue(absent(ops, item), (scenario, item, ops))
                self.assertTrue(absent(ops, "reboot"), scenario)
                if scenario.startswith("signature-"):
                    self.assertFalse([op for op in ops if "mtd2" in op])
                if scenario.startswith("boot-"):
                    self.assertTrue([op for op in ops if "pwrite mtd1" in op])
                    self.assertTrue([op for op in ops if "close /dev/mtd1" in op])
                    if scenario in ("boot-write", "boot-short"):
                        self.assertEqual(sum(op == "sync" for op in ops), 1)

    def test_same_size_skips_resize(self):
        result, ops = self.run_case("same-size")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RESULT OK", result.stdout)
        self.assertTrue(absent(ops, "UBI_IOCRSVOL"))
        for text in ("ioctl UBI_IOCRMVOL 1", "ioctl UBI_IOCVOLUP 600000",
                     "ioctl UBI_IOCMKVOL 1 237953024 rootfs_data"):
            self.assertIn(text, ops)

    def test_native_partition_indices_and_cross_block_write(self):
        layout = fullimage.load_layout()
        folder = Path(tempfile.mkdtemp(dir=self.tmp, prefix="native."))
        (folder / "layout.h").write_text(layout.header() + "#define RG_SIMULATED 0\n")
        exe = folder / "writer"
        self.build(folder, exe)
        for scenario, expected in (("ok", 0), ("tail-erase", 1), ("boot-short", 1)):
            result = subprocess.run([exe, scenario], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, expected, result.stderr)
            ops = operations(result.stdout)
            self.assertNotIn("HARNESS", result.stdout)
            targets = [op for op in ops if op.startswith("open /dev/mtd")]
            want = [f"open /dev/mtd{layout.sig_index}"]
            if scenario != "tail-erase":
                want.append(f"open /dev/mtd{layout.boot_index}")
            self.assertEqual(targets, want)
            if not expected:
                self.assertIn("RESULT OK", result.stdout)
                self.assertIn(f"pwrite mtd{layout.boot_index} off={layout.peb} len={layout.page}", ops)
            else:
                self.assertIn("RESULT FAIL " + ("signature-erase" if scenario == "tail-erase"
                                               else "boot-write"), result.stdout)

    def test_missing_profile_is_refused(self):
        folder = Path(tempfile.mkdtemp(dir=self.tmp, prefix="nosim."))
        (folder / "layout.h").write_text(layout_header(simulated=False))
        result = subprocess.run(
            [CC, *FLAGS, "-I", str(folder), "-I", str(HERE / "full"),
             str(HARNESS), "-o", str(folder / "fullwrite")],
            cwd=HERE.parent, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("A-only baseline unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
