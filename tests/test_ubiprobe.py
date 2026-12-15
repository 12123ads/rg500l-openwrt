"""Offline checks of the isolated UBI lab image. No USB, access to NAND or signing."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, WORK, ubi, ubiprobe
from tests.test_persistcheck import candidate_raw


class Mapping(unittest.TestCase):
    def test_physical_root_mapping_must_be_fixed(self):
        blocks = tuple(bytes([i]) * ubi.LEB for i in range(24))
        # The fixture normally puts the two table PEBs at the end.
        moved = candidate_raw(blocks)
        raw = moved[-2 * ubi.PEB:] + moved[:-2 * ubi.PEB]
        volume = ubiprobe.fixed_volume(raw)
        self.assertEqual(volume, b"".join(blocks))
        for left, right in ((0, 1), (1, 2), (2, 25), (24, 25)):
            with self.subTest(left=left, right=right):
                copy = bytearray(raw)
                a, b = left * ubi.PEB, right * ubi.PEB
                copy[a:a + ubi.PEB], copy[b:b + ubi.PEB] = copy[b:b + ubi.PEB], copy[a:a + ubi.PEB]
                self.assertEqual(ubi.root_volume(copy, fresh=True), volume)
                with self.assertRaisesRegex(ValueError, "physical mapping"):
                    ubiprobe.fixed_volume(copy)
        for wrong in (raw[:-ubi.PEB], raw + bytes(ubi.PEB), moved):
            with self.assertRaises(ValueError):
                ubiprobe.fixed_volume(wrong)

    def test_invalid_digest_is_not_a_path(self):
        for key in ("../seed", "a" * 63, "F" * 64, "1" * 65):
            with self.assertRaisesRegex(ValueError, "digest"):
                ubiprobe.load_pair(key, {})


class DeviceTree(unittest.TestCase):
    def test_write_window_and_boot_selector(self):
        WORK.mkdir(parents=True, exist_ok=True)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        for path in (TOP / "kernel").glob("*.dtsi"):
            shutil.copy(path, tmp)
        board = tmp / "rg500l.dts"
        board.write_text((TOP / "kernel/rg500l.dts").read_text().replace(
            " ubi.mtd=28 ubi.block=0,0", ""))
        phy = tmp / "phy13.dtsi"
        phy.write_text(phy.read_text().replace(
            '"mediatek,evb6890v1_64_cpe", "mediatek,mt6890", "cyber,rg500l-eu-aa"',
            '"cyber,rg500l-eu-aa", "mediatek,evb6890v1_64_cpe", "mediatek,mt6890"'))
        self.enterContext(patch.object(ubiprobe.image, "BOARD", board))
        dtb = tmp / "test.dtb"
        base = ubiprobe.PARTITIONS
        def get(*args):
            return subprocess.check_output(["fdtget", *args], text=True).splitlines()

        for operation in ("seed", "verify", "persistent"):
            dtb.write_bytes(ubiprobe.tree(operation))
            self.assertEqual(get(dtb, "/chosen", "rg500l,action"), [operation])
            names = get("-l", dtb, base)
            self.assertEqual(len(names), 50)
            writable = [p for p in names if "read-only" not in get("-p", dtb, base + "/" + p)]
            self.assertEqual(writable, ["partition@13600000"])
            self.assertEqual(get("-t", "x", dtb, base + "/" + writable[0], "reg"),
                             ["13600000 10000000"])
        with self.assertRaises(ValueError):
            ubiprobe.tree("erase")
        board.write_text((TOP / "kernel/rg500l.dts").read_text())
        with self.assertRaisesRegex(ValueError, "boot arguments"):
            ubiprobe.tree("seed")
        table = tmp / "ab256.dtsi"
        table.write_bytes(table.read_bytes().replace(b"read-only;", b"", 1))
        with self.assertRaisesRegex(ValueError, "AB256"):
            ubiprobe.tree("verify")
