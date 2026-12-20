"""Offline stock trial package boundaries; real artifacts are never modified."""
import copy
import hashlib
import unittest

from firmware import WORK, stock618, stockrelease, ubi
from kernel import mtk, pack

CANDIDATE = WORK / "stock618-migration/candidate-a-load400"
PREVIOUS = WORK / "stock618-migration/candidate-a3"


def manifest():
    batch = "ab" * 16
    marker = ("15\n" + batch + "\nb\n").encode()
    return {
        "format": stockrelease.FORMAT, "slot": "a", "kernel": "6.18.55",
        "ota_sha256": stock618.OTA_SHA256,
        "source": {"serial": 15, "slot": "b", "batch": batch,
                   "release_sha256": hashlib.sha256(marker).hexdigest()},
        "hardware": dict.fromkeys(("devinfo_sha256", "raw1_signature_sha256",
                                   "identity_sha256"), "ab" * 32),
        "geometry": {"root_lebs": 432, "data_lebs": 508, "bad_blocks": 0},
        "files": {
            "boot.img": {"mtd": 27, "bytes": 7491200, "write_bytes": 7491200,
                         "sha256": "12" * 32},
            "root_ro.sig": {"mtd": 28, "bytes": 3680, "write_bytes": 3680,
                            "sha256": "34" * 32},
            "root.ubi": {"mtd": 29, "bytes": ubi.ROOT_LIMIT,
                         "write_bytes": 447 * ubi.PEB, "sha256": "56" * 32},
        },
    }


class Metadata(unittest.TestCase):
    def test_peer_and_wrong_source_refused(self):
        for section, name, value in (
            (None, "slot", "b"), (None, "kernel", "6.18.67"),
            ("source", "slot", "a"), ("source", "serial", 14),
            ("source", "batch", 15), ("source", "release_sha256", "00" * 32),
        ):
            data = manifest()
            row = data if section is None else data[section]
            row[name] = value
            with self.subTest(section=section, name=name), self.assertRaises(ValueError):
                stockrelease._manifest(data)

    def test_wrong_target_and_partial_lengths_refused(self):
        changes = [
            ("boot.img", "mtd", 40), ("root_ro.sig", "mtd", 41),
            ("root.ubi", "mtd", 42), ("root.ubi", "bytes", ubi.ROOT_LIMIT - 1),
            ("root.ubi", "write_bytes", 0), ("root.ubi", "write_bytes", ubi.PEB + 1),
            ("root.ubi", "write_bytes", ubi.ROOT_LIMIT + ubi.PEB),
            ("boot.img", "write_bytes", 4096), ("root_ro.sig", "sha256", None),
        ]
        for file, field, value in changes:
            data = manifest()
            data["files"][file][field] = value
            with self.subTest(file=file, field=field, value=value), self.assertRaises(ValueError):
                stockrelease._manifest(data)

    def test_wrong_capacity_and_file_set_refused(self):
        for field, value in (("root_lebs", 433), ("data_lebs", 127), ("bad_blocks", 1)):
            data = manifest()
            data["geometry"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                stockrelease._manifest(data)
        data = manifest()
        data["files"]["misc"] = copy.deepcopy(data["files"]["boot.img"])
        with self.assertRaises(ValueError):
            stockrelease._manifest(data)
        del data["files"]["misc"]
        del data["files"]["root_ro.sig"]
        with self.assertRaises(ValueError):
            stockrelease._manifest(data)


@unittest.skipUnless((CANDIDATE / "manifest.json").is_file(), "needs the completed offline candidate")
class Candidate(unittest.TestCase):
    def test_boot_update_preserves_installed_root_and_kernel(self):
        old = stockrelease._json(PREVIOUS / "manifest.json")
        new = stockrelease.verify(CANDIDATE)
        for name in ("root.ubi", "root_ro.sig"):
            self.assertEqual(new["files"][name], old["files"][name])
        before = (PREVIOUS / "boot.img").read_bytes()
        after = (CANDIDATE / "boot.img").read_bytes()
        size = mtk.u32(before, 8)
        end = pack.PAGE + mtk.align(size, pack.PAGE) + mtk.align(mtk.u32(before, 1648), pack.PAGE)
        self.assertEqual(before[pack.PAGE:end], after[pack.PAGE:end])
        self.assertEqual(mtk.u32(before, 12), 0x40200000)
        self.assertEqual(mtk.u32(after, 12), 0x40000000)
        self.assertEqual([i for i in range(pack.PAGE) if before[i] != after[i]], [14])
        with self.assertRaisesRegex(ValueError, "boot envelope"):
            stockrelease.verify(PREVIOUS)

    def test_actual_candidate(self):
        data = stockrelease.verify(CANDIDATE)
        self.assertEqual(data["slot"], "a")
        self.assertEqual(data["source"]["serial"], 15)
        self.assertGreater(data["geometry"]["root_lebs"], 32)
        self.assertEqual({v["mtd"] for v in data["files"].values()}, {27, 28, 29})


if __name__ == "__main__":
    unittest.main()
