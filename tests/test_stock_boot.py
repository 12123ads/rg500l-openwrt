"""Byte-for-byte acceptance of the original 500L boot envelope from the local OTA."""
import gzip
import hashlib
from pathlib import Path
import struct
import tarfile
import unittest

from kernel import mtk, pack

OTA = (Path(__file__).resolve().parents[1] /
       "private/firmware/reference-500l-6.18.55/ota/Cyber500L_cpe_op618_1019-ota.bin")
OTA_SHA256 = "d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1"
MEMBERS = {"vendor_info", "lk-verified.img", "boot-verified.img", "root.squashfs", "root_ro.sig"}
BOOT_BYTES = 7491200
KERNEL_SHA256 = "29edd5b7216c240794e97ea1e607a80ff5a17cc284fc6d66f10acf9bf1dac8e6"
IMAGE_SHA256 = "d898e962a1329c0569868f3f4a82681bee0171128a9a2d7a00f69e202fddad33"
DTB_SHA256 = "6f56ac2b1efb4b606d37edcbd403b0dd3048b889705d8d4edff0e6cd32551471"


@unittest.skipUnless(OTA.is_file(), "needs the private 500L 6.18.55 OTA")
class StockBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with OTA.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != OTA_SHA256:
                raise ValueError("unexpected 500L OTA digest")
        with tarfile.open(OTA, "r:gz") as archive:
            members = archive.getmembers()
            names = [member.name for member in members]
            if (len(names) != len(MEMBERS) or set(names) != MEMBERS or
                    not all(member.isfile() for member in members)):
                raise ValueError("unexpected 500L OTA members: " + repr(names))
            with archive.extractfile("boot-verified.img") as stream:
                cls.boot = stream.read()
        if len(cls.boot) != BOOT_BYTES:
            raise ValueError("unexpected 500L boot size")
        length = struct.unpack_from("<I", cls.boot, 8)[0]
        cls.kernel = cls.boot[pack.PAGE:pack.PAGE + length]
        cls.dtb = mtk.boot_tree(cls.boot)
        table = pack.PAGE + mtk.align(length, pack.PAGE)
        cls.end = table + mtk.align(struct.unpack_from("<I", cls.boot, 1648)[0], pack.PAGE)
        cls.header, cls.payload = pack.unsigned(cls.kernel, cls.dtb, kernel_addr=0x40200000)

    def test_original_image_and_dtb(self):
        self.assertEqual(hashlib.sha256(self.kernel).hexdigest(), KERNEL_SHA256)
        self.assertEqual(hashlib.sha256(self.dtb).hexdigest(), DTB_SHA256)
        self.assertEqual(hashlib.sha256(gzip.decompress(self.kernel)).hexdigest(), IMAGE_SHA256)

    def test_reproduces_vendor_header_and_payload(self):
        self.assertEqual(self.header, self.boot[:pack.PAGE])
        self.assertEqual(self.payload, self.boot[pack.PAGE:self.end])
        self.assertEqual(pack.PAGE + len(self.payload), self.end)

    def test_default_address_differs_only_in_load_address(self):
        header, payload = pack.unsigned(self.kernel, self.dtb)
        self.assertEqual(payload, self.payload)
        self.assertEqual([offset for offset in range(pack.PAGE)
                          if header[offset] != self.header[offset]], [14])

    def test_factory_signature(self):
        mtk.check_013424_pair(self.boot[self.end:], self.payload, self.header)
