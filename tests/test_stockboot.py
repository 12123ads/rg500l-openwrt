"""Device binding for the unchanged stock kernel; no transport or device writes."""
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from cryptography.exceptions import InvalidSignature

from firmware import TOP, WORK, stock618, stockboot
from kernel import mtk, pack

CAPTURE = WORK / "stock618-migration/identity"


class Identity(unittest.TestCase):
    def test_word_order_and_size(self):
        info = bytearray(800)
        struct.pack_into("<4I", info, 48, 0x12345678, 0x90abcdef, 0x10203040, 0x50607080)
        self.assertEqual(stockboot.chip_id(info), b"1234567890abcdef1020304050607080")
        for size in (0, 799, 801, 804):
            with self.subTest(size=size), self.assertRaises(ValueError):
                stockboot.chip_id(bytes(size))


@unittest.skipUnless(stock618.OTA.is_file() and (CAPTURE / "devinfo").is_file()
                     and (CAPTURE / "raw1").is_file(), "needs the verified private device capture")
class Bound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = stock618.inspect()
        cls.info = (CAPTURE / "devinfo").read_bytes()
        cls.raw = (CAPTURE / "raw1").read_bytes()

    def test_factory_identity_and_corruption(self):
        identity = stockboot.verify_identity(self.release, self.info, self.raw)
        self.assertEqual(identity, stockboot.chip_id(self.info))
        other = bytearray(self.info)
        other[48] ^= 1
        with self.assertRaises(InvalidSignature):
            stockboot.verify_identity(self.release, other, self.raw)
        damaged = bytearray(self.raw)
        damaged[4096] ^= 1
        with self.assertRaises(InvalidSignature):
            stockboot.verify_identity(self.release, self.info, damaged)
        with self.assertRaises(ValueError):
            stockboot.verify_identity(self.release, self.info, self.raw[:4096])

    def test_diagnostic_boot_keeps_kernel_and_requires_matching_profile(self):
        from firmware import stockinstall
        identity = stockboot.chip_id(self.info)
        normal = stockboot.device_tree(self.release, identity, "a", root_lebs=432,
                                        data_lebs=508)
        boot = stockboot.build(self.release, self.info, self.raw, slot="a", root_lebs=432,
                               data_lebs=508, diagnostic=True)
        size = mtk.u32(boot, 8)
        self.assertEqual(hashlib.sha256(boot[pack.PAGE:pack.PAGE + size]).hexdigest(),
                         stock618.KERNEL_GZIP_SHA256)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            trees = []
            for label, data in (("normal", normal), ("diagnostic", mtk.boot_tree(boot))):
                path = Path(name) / label
                path.write_bytes(data)
                trees.append(subprocess.check_output(
                    ["dtc", "-q", "-I", "dtb", "-O", "dts", path], text=True))
            self.assertIn("panic=8 oops=panic initcall_debug ignore_loglevel", trees[1])
            self.assertEqual(trees[1].replace(" " + " ".join(stockboot.DIAGNOSTIC_ARGS), ""),
                             trees[0])
        stockinstall.check_boot(boot, self.release, identity, 432, 508, diagnostic=True)
        with self.assertRaises(ValueError):
            stockinstall.check_boot(boot, self.release, identity, 432, 508)
        with self.assertRaises(ValueError):
            stockboot.device_tree(self.release, identity, "a", root_lebs=432,
                                   data_lebs=508, diagnostic="yes")

    def test_only_binding_properties_change(self):
        identity = stockboot.chip_id(self.info)
        original = mtk.boot_tree(self.release.boot)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            before, after = Path(name) / "before", Path(name) / "after"
            before.write_bytes(original)
            original_text = subprocess.check_output(
                ["dtc", "-q", "-I", "dtb", "-O", "dts", before], text=True)
            for slot in ("a", "b"):
                data = stockboot.device_tree(self.release, identity, slot,
                                             root_lebs=432, data_lebs=508)
                after.write_bytes(data)
                value = subprocess.check_output(
                    ["fdtget", "-t", "s", after, "/chosen", stockboot.SLOT_PROPERTY],
                    text=True).strip()
                self.assertEqual(value, slot)
                for prop, expected in (("rg500l,stock-root-lebs", "432"),
                                       ("rg500l,stock-data-lebs", "508")):
                    self.assertEqual(subprocess.check_output(
                        ["fdtget", "-t", "u", after, "/chosen", prop], text=True).strip(), expected)
                args = subprocess.check_output(
                    ["fdtget", "-t", "s", after, "/chosen", "bootargs"], text=True).split()
                self.assertIn("ubi.mtd=28", args)
                self.assertIn("mtdpath=/dev/mtd45", args)
                self.assertIn("androidboot.chipid=0x" + identity.decode(), args)
                new_text = subprocess.check_output(
                    ["dtc", "-q", "-I", "dtb", "-O", "dts", after], text=True)
                new_text = new_text.replace(" androidboot.chipid=0x" + identity.decode(), "")
                new_text = "".join(line for line in new_text.splitlines(keepends=True)
                                   if not any(prop in line for prop in
                                       (stockboot.SLOT_PROPERTY, "rg500l,stock-root-lebs",
                                        "rg500l,stock-data-lebs")))
                self.assertEqual(new_text, original_text)
        for slot, chip in (("c", identity), ("a", b"wrong")):
            with self.assertRaises(ValueError):
                stockboot.device_tree(self.release, chip, slot, root_lebs=432, data_lebs=508)
        for root_lebs, data_lebs in ((0, 508), (432, 127), (813, 128)):
            with self.assertRaises(ValueError):
                stockboot.device_tree(self.release, identity, "a",
                                      root_lebs=root_lebs, data_lebs=data_lebs)

    @unittest.skipUnless((TOP / "private/keys/ROOT_prvk.pem").is_file(),
                         "needs this device's existing target signing materials")
    def test_target_signed_boot_keeps_factory_kernel(self):
        boot = stockboot.build(self.release, self.info, self.raw, slot="a",
                               root_lebs=432, data_lebs=508)
        size = mtk.u32(boot, 8)
        kernel = boot[pack.PAGE:pack.PAGE + size]
        self.assertEqual(hashlib.sha256(kernel).hexdigest(), stock618.KERNEL_GZIP_SHA256)
        self.assertEqual(mtk.u32(boot, 12), 0x40000000)
        header, payload = pack.unsigned(kernel, mtk.boot_tree(boot), kernel_addr=0x40000000)
        original_header, original_payload = pack.unsigned(
            kernel, mtk.boot_tree(boot), kernel_addr=stock618.KERNEL_ADDR)
        self.assertEqual(payload, original_payload)
        self.assertNotEqual(header, original_header)
        self.assertEqual(boot[:pack.PAGE], header)
        self.assertEqual(boot[pack.PAGE:pack.PAGE + len(payload)], payload)
        mtk.check_pair(boot[pack.PAGE + len(payload):], payload, header)
        self.assertLess(len(boot), pack.BOOT_SIZE)


if __name__ == "__main__":
    unittest.main()
