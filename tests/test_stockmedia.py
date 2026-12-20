"""Offline AB256 media for the 500L 6.18.55 full root."""
import hashlib
import io
import mmap
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zlib

from kernel import mtk
from firmware import TOP, WORK, persistcheck as pc, squash, stockmedia, ubi

PAYLOAD_BYTES = 109504096
PAGE_BYTES = 109506560
PAYLOAD_USED = 109504088
PAYLOAD_SHA256 = "ed5b30637b81893a803f7ebcc6fafdf152968f38cea67288396b976047fea2d8"
ROOT_CONTAINER_SHA256 = "eca79a7cdc9e71abc79840e93bf31ddfc78058cc2a350a71e796d79597568f2a"
ROOT_LEBS = 432
DATA_LEBS = 508
SIGNATURE = TOP / "private/firmware/model-templates/root_ro.sig"
KEYS = TOP / "private/keys"
OTA = (TOP / "private/firmware/reference-500l-6.18.55/ota/"
       "Cyber500L_cpe_op618_1019-ota.bin")


def crc(data):
    return (zlib.crc32(data) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def signed_payload(length=PAYLOAD_BYTES, used=PAYLOAD_USED):
    data = bytearray(length)
    data[:4] = b"hsqs"
    struct.pack_into("<Q", data, 40, used)
    return bytes(data)


@unittest.skipUnless(SIGNATURE.is_file() and (KEYS / "ROOT_prvk.pem").is_file(),
                     "needs the private test keys and signature template")
class StockMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = signed_payload()
        cls.template = SIGNATURE.read_bytes()
        cls.signer = mtk.TestSigner(KEYS)
        cls.signature = cls.signer.sign_pair(cls.template, cls.payload, b"")
        cls.root = stockmedia.Root("a", cls.payload, cls.signature)
        cls.plan = stockmedia.geometry(cls.payload, slot="a")
        cls.media = stockmedia.build(cls.root)
        cls.report = stockmedia.check(cls.media, cls.root)

    def test_geometry_matches_the_complete_root(self):
        plan = self.plan
        self.assertEqual(plan.payload_bytes, PAYLOAD_BYTES)
        self.assertEqual(plan.root_bytes, PAGE_BYTES)
        self.assertEqual(plan.root_lebs, ROOT_LEBS)
        self.assertEqual(plan.data_lebs, DATA_LEBS)
        self.assertEqual(plan.capacity_lebs, 940)
        self.assertEqual(plan.legacy_data_lebs, DATA_LEBS)
        self.assertEqual(plan.bad_limit_lebs, (8, 80))
        self.assertEqual(plan.reserve_lebs, 84)
        self.assertEqual((plan.pebs, plan.slot_mtd, plan.slot_size),
                         (1024, 29, ubi.ROOT_LIMIT))
        peer = stockmedia.geometry(self.payload, slot="b")
        self.assertEqual((peer.slot_mtd, peer.data_lebs, peer.capacity_lebs),
                         (42, DATA_LEBS, 940))
        self.assertEqual(squash.check_space(PAGE_BYTES), DATA_LEBS)

    def test_bad_blocks_choose_a_shared_capacity(self):
        for bad, data, capacity, reserve in ((0, 508, 940, 84), (1, 508, 940, 84),
                                             (80, 508, 940, 84), (81, 507, 939, 85),
                                             (100, 488, 920, 104)):
            with self.subTest(bad=bad):
                plan = stockmedia.geometry(self.payload, slot="a", bad_blocks=bad)
                self.assertEqual((plan.data_lebs, plan.capacity_lebs, plan.reserve_lebs),
                                 (data, capacity, reserve))
                self.assertLessEqual(plan.data_lebs, plan.legacy_data_lebs)
        for bad in (700, True, -1, 1025, 1.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                stockmedia.geometry(self.payload, slot="a", bad_blocks=bad)

    def test_full_media_has_atomic_tables_and_empty_ubifs(self):
        self.assertEqual(len(self.media), self.plan.pebs * ubi.PEB)
        report = self.report
        self.assertEqual(report.table_sha256,
                         hashlib.sha256(self.media[2 * ubi.PAGE:ubi.PEB][:stockmedia.TABLE_IO])
                         .hexdigest())
        self.assertLess(report.table_sequences[0], report.table_sequences[1])
        self.assertEqual(report.ubifs_lebs, 13)
        self.assertEqual(report.ubifs_max_lebs, DATA_LEBS)
        self.assertEqual((report.ubifs_leb_size, report.ubifs_min_io_size),
                         (ubi.LEB, ubi.PAGE))
        self.assertEqual(report.free_pebs, 577)
        self.assertEqual(report.legacy_data_lebs, DATA_LEBS)
        self.assertEqual(report.slot_proven, False)
        self.assertIn("signed", report.binding_note)
        empty = stockmedia.empty_ubifs(self.plan, report.root_sha256)
        self.assertEqual(report.ubifs_sha256, hashlib.sha256(empty).hexdigest())
        self.assertEqual(stockmedia.ubifs_geometry(empty)["max_leb_cnt"], DATA_LEBS)

        for pnum in (0, 1):
            vid = self.media[pnum * ubi.PEB + ubi.PAGE:pnum * ubi.PEB + ubi.PAGE + 64]
            self.assertEqual((vid[:6], vid[6], vid[7]), (b"UBI!\x01\x01", 1, 5))
            self.assertEqual(struct.unpack_from(">II", vid, 8),
                             (ubi.LAYOUT, pnum))
            self.assertEqual(struct.unpack_from(">I", vid, 20)[0], stockmedia.TABLE_IO)
            self.assertGreater(struct.unpack_from(">Q", vid, 40)[0], 0)
        bodies = [self.media[n * ubi.PEB + 2 * ubi.PAGE:(n + 1) * ubi.PEB]
                  for n in (0, 1)]
        self.assertEqual(bodies[0][:stockmedia.TABLE_IO],
                         bodies[1][:stockmedia.TABLE_IO])

        volume = (self.payload + bytes(self.plan.root_bytes - self.plan.payload_bytes))
        volume = volume.ljust(ROOT_LEBS * ubi.LEB, b"\xff")
        mapped = b"".join(self.media[(2 + n) * ubi.PEB + 2 * ubi.PAGE:
                                     (3 + n) * ubi.PEB] for n in range(ROOT_LEBS))
        self.assertEqual(mapped, volume)
        self.assertEqual(ubi.payload(mapped), self.payload)
        checked = pc.verify_stream(io.BytesIO(self.media), volume, expanded=True)
        self.assertEqual((checked["rootfs_leb"], checked["rootfs_data_leb"]),
                         (ROOT_LEBS, DATA_LEBS))
        self.assertEqual((checked["layout_copies"], checked["retired_tables"]),
                         (2, 0))
        self.assertEqual(checked["mapped_data_leb"], 13)
        self.assertEqual(checked["image_seq"], report.image_sequence)

    def test_slot_label_mismatch_and_signature_are_rejected(self):
        """Reject media/label and cryptographic mismatches, not slot provenance."""
        with self.assertRaises(ValueError):
            stockmedia.check(self.media, stockmedia.Root("b", self.payload, self.signature))
        with self.assertRaises(ValueError):
            stockmedia.build(stockmedia.Root("a", self.payload, bytes(3680)))
        other = signed_payload(8000, 8000)
        other_sig = self.signer.sign_pair(self.template, other, b"")
        with self.assertRaises(ValueError):
            stockmedia.build(stockmedia.Root("a", self.payload, other_sig))
        for slot in ("c", "", "A"):
            with self.subTest(slot=slot), self.assertRaises(ValueError):
                stockmedia.Root(slot, self.payload, self.signature)
        with self.assertRaises(ValueError):
            stockmedia.Root("a", self.payload, b"x" * 10)

    def test_bad_tables_and_mappings_are_rejected(self):
        bad = bytearray(self.media)
        table = self.media[2 * ubi.PAGE:ubi.PEB]

        def damaged(offset, value, *, restore=None):
            old = bytes(bad[offset:offset + len(value)])
            bad[offset:offset + len(value)] = value
            try:
                with self.assertRaises(ValueError):
                    stockmedia.check(bad, self.root)
            finally:
                bad[offset:offset + len(value)] = restore if restore is not None else old

        # Corrupt one table record, then make the two copies disagree.
        damaged(2 * ubi.PAGE + 10, bytes([bad[2 * ubi.PAGE + 10] ^ 1]))
        damaged(ubi.PEB + 2 * ubi.PAGE + 10,
                bytes([bad[ubi.PEB + 2 * ubi.PAGE + 10] ^ 1]))
        # Break a layout VID header CRC.
        damaged(ubi.PAGE + 60, bytes([bad[ubi.PAGE + 60] ^ 1]))
        # A rootfs size that disagrees with the signed payload.
        record = bytearray(table[:stockmedia.RECORD])
        struct.pack_into(">I", record, 0, ROOT_LEBS - 1)
        struct.pack_into(">I", record, 168, crc(record[:168]))
        damaged(2 * ubi.PAGE, bytes(record))
        # A factory-style autoresize record is not a complete slot table.
        record = bytearray(table[stockmedia.RECORD:2 * stockmedia.RECORD])
        record[144] = 1
        struct.pack_into(">I", record, 168, crc(record[:168]))
        damaged(2 * ubi.PAGE + stockmedia.RECORD, bytes(record))
        record = bytearray(table[stockmedia.RECORD:2 * stockmedia.RECORD])
        struct.pack_into(">I", record, 0, 5)
        struct.pack_into(">I", record, 168, crc(record[:168]))
        damaged(2 * ubi.PAGE + stockmedia.RECORD, bytes(record))
        # Duplicate a rootfs LEB mapping.
        vid = bytearray(self.media[3 * ubi.PEB + ubi.PAGE:3 * ubi.PEB + ubi.PAGE + 64])
        struct.pack_into(">I", vid, 12, 0)
        struct.pack_into(">I", vid, 60, crc(bytes(vid[:60])))
        damaged(3 * ubi.PEB + ubi.PAGE, bytes(vid))
        # Erase a rootfs PEB.
        damaged(2 * ubi.PEB, b"\xff" * ubi.PEB)
        # Change one configuration LEB away from the canonical empty UBIFS.
        damaged(434 * ubi.PEB + 2 * ubi.PAGE + 100,
                bytes([bad[434 * ubi.PEB + 2 * ubi.PAGE + 100] ^ 1]))

    def test_capacity_boundary_and_insufficient_space(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            for lebs, accepted in ((812, True), (813, False)):
                with self.subTest(lebs=lebs):
                    path = folder / str(lebs)
                    with path.open("wb") as stream:
                        stream.truncate(lebs * ubi.LEB - ubi.PAGE)
                    with path.open("r+b") as stream:
                        stream.write(b"hsqs")
                        stream.seek(40)
                        stream.write(struct.pack("<Q", lebs * ubi.LEB - ubi.PAGE))
                    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0,
                                                              access=mmap.ACCESS_READ) as mapping:
                        view = memoryview(mapping)
                        try:
                            if accepted:
                                plan = stockmedia.geometry(view, slot="a")
                                self.assertEqual((plan.root_lebs, plan.data_lebs), (812, 128))
                            else:
                                with self.assertRaises(ValueError):
                                    stockmedia.geometry(view, slot="a")
                                with self.assertRaises(ValueError):
                                    stockmedia.geometry(view, slot="a", bad_blocks=1)
                        finally:
                            view.release()

    def test_bad_blocks_shrink_the_built_configuration_volume(self):
        media = stockmedia.build(self.root, bad_blocks=81)
        report = stockmedia.check(media, self.root, bad_blocks=81)
        self.assertEqual((report.data_lebs, report.capacity_lebs, report.reserve_lebs),
                         (507, 939, 85))
        self.assertEqual(report.ubifs_max_lebs, 507)
        record = media[2 * ubi.PAGE + stockmedia.RECORD:
                       2 * ubi.PAGE + 2 * stockmedia.RECORD]
        self.assertEqual(struct.unpack_from(">I", record, 0)[0], 507)
        self.assertEqual(report.mount_proven, False)
        self.assertEqual(report.mount_data_lebs, 507)
        self.assertIn("offline", report.mount_note)
        self.assertEqual(report.slot_proven, False)
        self.assertIn("signed", report.binding_note)
        self.assertEqual(report.free_pebs, 577)

    def test_canonical_ubifs_is_reproducible_in_a_new_process(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            (folder / "media").write_bytes(self.media)
            (folder / "payload").write_bytes(self.payload)
            (folder / "signature").write_bytes(self.signature)
            script = (
                "from pathlib import Path\n"
                "import sys\n"
                "from firmware import stockmedia\n"
                "folder = Path(sys.argv[1])\n"
                "root = stockmedia.Root('a', (folder / 'payload').read_bytes(),\n"
                "                       (folder / 'signature').read_bytes())\n"
                "report = stockmedia.check((folder / 'media').read_bytes(), root)\n"
                "print(report.root_lebs, report.data_lebs, report.ubifs_sha256)\n")
            result = subprocess.run([sys.executable, "-B", "-c", script, str(folder)],
                                    cwd=TOP, capture_output=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout.decode().strip(),
                             f"{ROOT_LEBS} {DATA_LEBS} {self.report.ubifs_sha256}")


@unittest.skipUnless(OTA.is_file(), "needs the private 500L 6.18.55 OTA")
class RealStockRoot(unittest.TestCase):
    def test_real_media_and_factory_signature(self):
        with tarfile.open(OTA, "r:gz") as archive:
            container = archive.extractfile("root.squashfs").read()
            signature = archive.extractfile("root_ro.sig").read()
        self.assertEqual(hashlib.sha256(container).hexdigest(), ROOT_CONTAINER_SHA256)
        volume = ubi.root_volume(container, fresh=True)
        payload = ubi.payload(volume)
        self.assertEqual(len(payload), PAYLOAD_BYTES)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), PAYLOAD_SHA256)
        plan = stockmedia.geometry(payload, slot="a")
        self.assertEqual((plan.payload_bytes, plan.root_bytes), (PAYLOAD_BYTES, PAGE_BYTES))
        self.assertEqual((plan.root_lebs, plan.data_lebs), (ROOT_LEBS, DATA_LEBS))
        mtk.check_013424_pair(signature, payload, b"")
        signed = stockmedia.Root("a", payload, signature)
        media = stockmedia.build(signed, verify=mtk.check_013424_pair)
        report = stockmedia.check(media, signed, verify=mtk.check_013424_pair)
        self.assertEqual((report.payload_bytes, report.root_bytes),
                         (PAYLOAD_BYTES, PAGE_BYTES))
        self.assertEqual((report.root_lebs, report.data_lebs, report.ubifs_lebs),
                         (ROOT_LEBS, DATA_LEBS, 13))


