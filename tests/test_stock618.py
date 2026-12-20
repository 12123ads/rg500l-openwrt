"""Offline acceptance of the fixed 500L 6.18.55 OTA and its signed root."""
import gzip
import io
import hashlib
from pathlib import Path
import tarfile
import tempfile
import unittest

from firmware import WORK, stock618, ubi
from kernel import mtk


def tarball(members):
    """Build an in-memory gzip tar from (name, bytes) pairs or TarInfo objects."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:") as tar:
        for member in members:
            if isinstance(member, tarfile.TarInfo):
                tar.addfile(member)
                continue
            name, data = member
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(raw.getvalue())


def symlink(name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.SYMTYPE
    info.linkname = "elsewhere"
    return info


@unittest.skipUnless(stock618.OTA.is_file(), "needs the private fixed 500L 6.18.55 OTA")
class Fixed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = stock618.inspect()
        cls.report = cls.release.report

    def test_package_members(self):
        ota = self.report["ota"]
        self.assertEqual((ota["bytes"], ota["sha256"]), (stock618.OTA_BYTES,
                                                         stock618.OTA_SHA256))
        self.assertEqual({name: value["bytes"] for name, value in ota["members"].items()},
                         stock618.MEMBER_BYTES)
        self.assertEqual(ota["members"]["lk-verified.img"]["sha256"], stock618.LK_SHA256)
        self.assertEqual(set(self.release.members), set(stock618.MEMBER_BYTES))
        self.assertEqual(self.release.boot, self.release.members["boot-verified.img"])
        self.assertEqual(self.release.container, self.release.members["root.squashfs"])
        self.assertEqual(self.release.signature, self.release.members["root_ro.sig"])

    def test_boot_fields_and_digests(self):
        boot = self.report["boot"]
        self.assertEqual(boot["bytes"], stock618.BOOT_BYTES)
        self.assertEqual(boot["kernel_bytes"], stock618.KERNEL_BYTES)
        self.assertEqual(boot["kernel_addr"], stock618.KERNEL_ADDR)
        self.assertEqual((boot["ramdisk_bytes"], boot["ramdisk_addr"]),
                         (0, 0x41000000))
        self.assertEqual((boot["second_bytes"], boot["second_addr"]),
                         (0, 0x40f00000))
        self.assertEqual(boot["tags_addr"], 0x42f00000)
        self.assertEqual((boot["page_size"], boot["header_version"], boot["os_version"]),
                         (2048, 2, 0x20000))
        self.assertEqual((boot["name"], boot["cmdline"]),
                         ("mt6890", "bootopt=64S3,32N2,64N2"))
        self.assertEqual(boot["kernel_gzip_sha256"], stock618.KERNEL_GZIP_SHA256)
        self.assertEqual(boot["image_sha256"], stock618.IMAGE_SHA256)
        self.assertEqual(boot["image_bytes"], stock618.IMAGE_BYTES)
        self.assertEqual(boot["dtb_sha256"], stock618.DTB_SHA256)
        self.assertEqual(boot["dtb_bytes"], stock618.DTB_BYTES)
        self.assertEqual(stock618.check_boot(self.release.boot), boot)

    def test_root_signature_and_digests(self):
        root = self.report["root"]
        self.assertEqual(root["container_bytes"], stock618.ROOT_BYTES)
        self.assertEqual(root["container_sha256"], stock618.ROOT_CONTAINER_SHA256)
        self.assertEqual(root["lebs"], 432)
        self.assertEqual(root["volume_bytes"], stock618.ROOT_VOLUME_BYTES)
        self.assertEqual(root["volume_sha256"], stock618.ROOT_VOLUME_SHA256)
        self.assertEqual(root["payload_bytes"], stock618.ROOT_PAYLOAD_BYTES)
        self.assertEqual(root["payload_sha256"], stock618.ROOT_PAYLOAD_SHA256)
        self.assertEqual(root["bytes_used"], stock618.ROOT_BYTES_USED)
        self.assertEqual(root["image_sha256"], stock618.ROOT_IMAGE_SHA256)
        self.assertEqual(root["signature_bytes"], stock618.ROOT_SIGNATURE_BYTES)
        self.assertEqual(root["signature_sha256"], stock618.ROOT_SIGNATURE_SHA256)
        self.assertEqual(stock618.check_root(self.release.container,
                                             self.release.signature), root)
        self.assertEqual(hashlib.sha256(self.release.squash).hexdigest(),
                         stock618.ROOT_PAYLOAD_SHA256)
        self.assertEqual(hashlib.sha256(self.release.image).hexdigest(),
                         stock618.ROOT_IMAGE_SHA256)

    def test_package_root_and_modules(self):
        rootfs = self.report["rootfs"]
        self.assertEqual(rootfs["homepage"], {
            "bytes": 664, "sha256": stock618.NATIVE_INDEX_SHA256,
            "target": "cgi-bin/luci/"})
        self.assertFalse(rootfs["panel"])
        self.assertTrue(rootfs["modem_views"])
        self.assertEqual(rootfs["release"], {
            "DISTRIB_ID": "OpenWrt", "DISTRIB_RELEASE": "SNAPSHOT",
            "DISTRIB_REVISION": "t750-main-port5-e4974473dbae",
            "DISTRIB_TARGET": "gem6xxx/evb6890v1_64_cpe",
            "DISTRIB_ARCH": "aarch64_cortex-a55_neon-vfpv4",
            "DISTRIB_DESCRIPTION": "OpenWrt SNAPSHOT t750-main-port5-e4974473dbae",
            "DISTRIB_TAINTS": "no-all busybox"})
        self.assertEqual(rootfs["version"], "t750-main-port5-e4974473dbae")
        self.assertEqual(rootfs["packages"]["count"], stock618.PACKAGE_COUNT)
        self.assertEqual(tuple(rootfs["packages"]["components"]),
                         stock618.COMPONENT_PACKAGES)
        modules = self.report["modules"]
        self.assertEqual(modules["count"], stock618.MODULE_COUNT)
        self.assertEqual(modules["bytes"], 7898688)
        self.assertEqual(modules["manifest_sha256"],
                         "bb99b943bb524846e961a382bdac88724e676c43806e4d3f15d41753fdc02c72")

    def test_source_anchor_is_separate(self):
        # The project's production trust anchor must not accept this factory root.
        with self.assertRaises(ValueError):
            mtk.check_pair(self.release.signature, self.release.squash, b"")
        # The vendor source signature is valid under its own fixed anchor.
        mtk.check_013424_pair(self.release.signature, self.release.squash, b"")

    def test_boot_corruption_rejected(self):
        boot = self.release.boot
        for offset in (0, 8, stock618.PAGE + 100, len(boot) - 1):
            with self.subTest(offset=offset):
                broken = bytearray(boot)
                broken[offset] ^= 1
                with self.assertRaises(ValueError):
                    stock618.check_boot(bytes(broken))

    def test_root_corruption_rejected(self):
        container = self.release.container
        data = bytearray(container)
        data[2 * ubi.PEB + 2 * ubi.PAGE + 100] ^= 1
        with self.assertRaises(ValueError):
            stock618.check_root(bytes(data), self.release.signature)
        signature = bytearray(self.release.signature)
        signature[100] ^= 1
        with self.assertRaises(ValueError):
            stock618.check_root(container, bytes(signature))


class Archive(unittest.TestCase):
    def test_accepts_exact_members(self):
        data = tarball([("a", b"hello"), ("b", b"world")])
        self.assertEqual(stock618.archive(data, {"a": 5, "b": 5}),
                         {"a": b"hello", "b": b"world"})

    def test_rejects_extra_member(self):
        data = tarball([("a", b"1"), ("b", b"2"), ("c", b"3")])
        with self.assertRaises(ValueError):
            stock618.archive(data, {"a": 1, "b": 1})

    def test_rejects_missing_member(self):
        data = tarball([("a", b"1")])
        with self.assertRaises(ValueError):
            stock618.archive(data, {"a": 1, "b": 1})

    def test_rejects_duplicate_member(self):
        data = tarball([("a", b"1"), ("a", b"1")])
        with self.assertRaises(ValueError):
            stock618.archive(data, {"a": 1, "b": 1})

    def test_rejects_non_regular_member(self):
        data = tarball([("a", b"1"), symlink("b")])
        with self.assertRaises(ValueError):
            stock618.archive(data, {"a": 1, "b": 1})

    def test_rejects_wrong_size(self):
        data = tarball([("a", b"1"), ("b", b"22")])
        with self.assertRaises(ValueError):
            stock618.archive(data, {"a": 1, "b": 1})

    def test_rejects_trailing_data(self):
        raw = gzip.decompress(tarball([("a", b"1")]))
        with self.assertRaises(ValueError):
            stock618.archive(gzip.compress(raw + b"junk"), {"a": 1})

    def test_rejects_non_gzip_and_truncation(self):
        with self.assertRaises(ValueError):
            stock618.archive(b"not a gzip stream", {"a": 1})
        data = tarball([("a", b"1")])
        with self.assertRaises(ValueError):
            stock618.archive(data[:-5], {"a": 1})

    def test_read_rejects_symlink(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            link = Path(folder) / "ota.bin"
            link.symlink_to(stock618.OTA)
            with self.assertRaises(ValueError):
                stock618.read(link)
