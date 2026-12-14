"""Release regression tests. All fixtures stay on the host."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

from cryptography.exceptions import InvalidSignature

from rg500l import board, layout, mtk, vendor
from rg500l import firmware as fw
from rg500l.rootfs import PEB, PAGE, read_ubi

FACTORY = Path(os.environ.get("RG_INPUT", fw.DEFAULT))


class Phy13(unittest.TestCase):
    def test_phy13_wiring(self):
        from rg500l import phy13_boot
        with tempfile.TemporaryDirectory() as tmp:
            phy13_boot.device_tree(Path(tmp))
            board.validate_tree(Path(tmp) / 'phy13.dtb')

    @unittest.skipUnless((FACTORY/"Backup/boot_a").is_file(), "needs original Backup kernel")
    def test_matched_kernel_and_identity(self):
        from rg500l import phy13_boot
        import gzip
        from rg500l.rootfs import checked
        base = Path(os.environ.get('RG_INPUT', fw.DEFAULT))
        backup = checked(base / 'Backup/boot_a')
        _, stream, _ = board.kernel_info(backup)
        expected = bytearray(gzip.decompress(stream))
        struct.pack_into("<I", expected, 0x4879d4, 0x52800001)
        struct.pack_into("<I", expected, 0x4879dc, 0x72a00021)
        fixed = phy13_boot.matched_kernel(backup)
        self.assertEqual(mtk.sha(fixed), mtk.sha(expected))
        info = bytearray(800)
        struct.pack_into("<4I", info, 48, 0xab, 0x12345678, 0, 0xff)
        identity = phy13_boot.chip_id(info)
        self.assertEqual(identity, b"000000ab1234567800000000000000ff")
        with self.assertRaises(ValueError):
            phy13_boot.chip_id(info[:-1])
        with self.assertRaises(InvalidSignature):
            phy13_boot.verify_identity(fixed, b"\xff" * (2 * layout.MIB), identity)
        with tempfile.TemporaryDirectory() as temp:
            dtb = phy13_boot.device_tree(Path(temp), identity)
            board.validate_tree(Path(temp) / "phy13.dtb")
            self.assertIn(b" mtdpath=/dev/mtd45 androidboot.chipid=0x" + identity + b"\0", dtb)
            self.assertNotIn(b"fstools_overlay_name", dtb)
            self.assertNotIn(identity, phy13_boot.device_tree(Path(temp)))

    @unittest.skipUnless((FACTORY/fw.OCPU/layout.SIGNED["boot"]).is_file(), "legacy OCPU comparison")
    def test_kernel_delta(self):
        import gzip
        from rg500l import phy13_boot
        from rg500l.rootfs import checked
        base = Path(os.environ.get('RG_INPUT', fw.DEFAULT))
        _, image, _ = board.kernel_info(fw.template(base, 'boot'), board.OCPU_CONFIG)
        fixed = phy13_boot.kernel_image(image, checked(base / 'Backup/boot_a'))
        expected = bytearray(gzip.decompress(image))
        # Independent whitelist: both MDIO translations, bounded MAC read,
        # enable mask, RTL8221B option 2 and the second MAC's 2.5G flag.
        for offset, word in [(0x47687c, 0x71000c1f), (0x47689c, 0x52800060),
                             (0x47bb68, 0x52800001), (0x47bb70, 0x72a00021),
                             (0x47bb7c, 0x52806021), (0x5991d4, 0x52800054)]:
            struct.pack_into('<I', expected, offset, word)
        expected[0x110fa50] = 1
        self.assertEqual(mtk.sha(fixed), mtk.sha(expected))


class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = vendor.DATA if vendor.DATA.is_dir() else Path(os.environ.get('RG_INPUT', fw.DEFAULT))
        cls.factory = cls.base / fw.FACTORY / layout.SCATTER
        if not cls.factory.is_file():
            raise unittest.SkipTest("requires the device-local factory scatter XML")
        cls.xml = layout.render(cls.factory)
        cls.new = layout.validate(ET.fromstring(cls.xml))

    def test_shift_all_affected_partitions(self):
        old = layout.rows(ET.parse(self.factory))
        self.assertEqual(list(old), list(self.new))
        delta = 0
        for name, (start, size) in old.items():
            change = 192 * layout.MIB if name in ('rootfs_a', 'rootfs_b') else 0
            self.assertEqual(self.new[name], (start if name == 'pmt' else start + delta, size + change))
            delta += change
        self.assertEqual(delta, 384 * layout.MIB)
        self.assertEqual(sum(self.new['rootfs_' + s][1] for s in 'ab'), 512 * layout.MIB)
        self.assertEqual(list(old)[29], 'rootfs_a')
        self.assertEqual(list(old)[42], 'rootfs_b')

    def test_reserved(self):
        excluded = {'preloader', 'preloader_backup', 'nvcfg', 'nvdata', 'proinfo',
                    'protect1', 'protect2', 'nvram', 'user_data', 'pmt', 'misc', 'para',
                    'expdb', 'raw1', 'raw2', 'qraw', 'seccfg', 'boot_para'}
        self.assertEqual(self.new.keys() - layout.TARGETS.keys(), excluded)
        self.assertEqual(len(layout.TARGETS), 32)
        self.assertEqual(set(layout.IMAGES), {n[:-2] for n in layout.TARGETS})

    def test_fail_closed(self):
        for key, value in [('physical_start_addr', '0'), ('file_name', '/tmp/other'),
                           ('is_upgradable', 'false'), ('is_download', 'false'),
                           ('operation_type', 'INVISIBLE'), ('partition_size', '0x4000000')]:
            tree = ET.fromstring(self.xml)
            item = tree.findall('./storage_type/partition_index')[42]
            item.find(key).text = value
            with self.assertRaises(ValueError, msg=key):
                layout.validate(tree)

    @unittest.skipUnless((FACTORY/"Backup/pmt").is_file(), "legacy 280 MiB partition map")
    def test_incompatible(self):
        old = layout.pmt(FACTORY / 'Backup/pmt')
        self.assertEqual(old['rootfs_a'][1], 280 * layout.MIB)
        self.assertGreater(len(layout.compare(self.new, old)), 10)
        self.assertGreater(len(layout.compare(self.new, layout.rows(ET.parse(self.factory)))), 10)

    def test_synthetic_pmt_parser(self):
        # Simulate NEEDRESIZE filling the remaining blocks. Never emit a flashable table.
        data = bytearray(layout.BLOCK * 2)
        for base, tag in [(0, b'3vTP'), (layout.BLOCK, b'3TPM')]:
            data[base:base+4] = tag
            for i, (name, (start, size)) in enumerate(self.new.items()):
                if name == 'user_data':
                    size = layout.PMT - start
                struct.pack_into('<64sQQQQ', data, base+8+i*96, name.encode(), size, 0, start, 0)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'synthetic'
            path.write_bytes(data)
            self.assertFalse(layout.compare(self.new, layout.pmt(path)))
            data[128] ^= 1
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                layout.pmt(path)


@unittest.skipUnless(os.environ.get('RG_PACKAGE') or os.environ.get('RG_MATCHED'), 'requires candidate images')
class Tamper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkg = Path(os.environ.get('RG_MATCHED') or os.environ['RG_PACKAGE'])
        cls.parts = {'boot': layout.IMAGES['boot']} if os.environ.get('RG_MATCHED') else layout.SIGNED

    def test_mtk_rejects_corruption(self):
        for name, filename in self.parts.items():
            image = bytearray((self.pkg / filename).read_bytes())
            for pos in [128, 3072, len(image)-20]:
                with self.subTest(name=name, offset=pos):
                    image[pos] ^= 1
                    with self.assertRaises((ValueError, InvalidSignature)):
                        mtk.segments(bytes(image), name)
                    image[pos] ^= 1

    def test_rootfs_ubi_and_signature(self):
        raw = bytearray((self.pkg / 'root.squashfs').read_bytes())
        signature = (self.pkg / 'root_ro.sig').read_bytes()
        mtk.check_pair(signature, fw.squash_payload(bytes(raw)), b'')
        for pos in (10, PAGE+9, 2*PAGE+1, PEB+2*PAGE+1):
            raw[pos] ^= 1
            with self.assertRaises(ValueError):
                read_ubi(bytes(raw), fresh=True)
            raw[pos] ^= 1
        raw[2*PEB+2*PAGE+200] ^= 1
        with self.assertRaises(ValueError):
            mtk.check_pair(signature, fw.squash_payload(bytes(raw)), b'')

    def test_openssl_verification(self):
        """Verify all RSA-PSS signatures with a second implementation."""
        pairs = [(self.pkg / 'root_ro.sig').read_bytes()]
        for name, filename in self.parts.items():
            pairs.extend(p[2] for p in mtk.segments((self.pkg / filename).read_bytes(), name))
        self.assertEqual(len(pairs), 2 if os.environ.get('RG_MATCHED') else 24)
        with tempfile.TemporaryDirectory() as td:
            key = Path(td) / 'public.der'
            sig = Path(td) / 'signature'
            for pair in pairs:
                for start, end, public, _ in mtk.certificates(pair):
                    key.write_bytes(public)
                    raw = pair[start:end]
                    self.assertEqual(raw[-261:-256], b'\x03\x82\x01\x01\x00')
                    sig.write_bytes(raw[-256:])
                    length = int.from_bytes(raw[6:8], 'big')
                    result = subprocess.run([
                        'openssl', 'dgst', '-sha256', '-keyform', 'DER', '-verify', key,
                        '-signature', sig, '-sigopt', 'rsa_padding_mode:pss', '-sigopt',
                        'rsa_pss_saltlen:32', '-sigopt', 'rsa_mgf1_md:sha256'],
                        input=raw[4:8+length], check=True, capture_output=True)
                    self.assertIn(b'Verified OK', result.stdout)


if __name__ == '__main__':
    unittest.main()
