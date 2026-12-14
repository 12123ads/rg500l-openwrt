"""Source port, fixed-layout assembly, and the device-bound reference."""
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from rg500l import ROOT, devicecheck, editable, fixed, layout, matched, mtk, phy13, phy13_root, sourcekit, vendor


class SourcePort(unittest.TestCase):
    def test_port_files_and_default(self):
        files = set(sourcekit.selected())
        self.assertTrue({"port/mt6890.patch", "port/mt6890/sgmii.inc", "port/rg500l.config",
                         "port/mt6890/boot-v2.json", "port/mt6890/running.json", "port/rg500l.mk",
                         "scripts/check-local.sh", "rg500l/matched.py", "rg500l/fixed.py",
                         "rg500l/devicecheck.py", "rg500l/vendor.py"} <= files)
        profile = (ROOT/"port/rg500l.config").read_text()
        self.assertIn("CONFIG_TARGET_mediatek_mt6890_DEVICE_quectel_rg500l-eu=y", profile)
        self.assertIn("CONFIG_USE_APK=n", profile)
        self.assertEqual(set(phy13.TARGETS), {"rootfs_a", "rootfs_sig_a", "boot_a"})

    def test_reference_rejects_drift(self):
        baseline = json.loads((matched.PROFILE/"running.json").read_text())
        self.assertEqual(set(baseline), {"boot_unsigned", "kernel", "rootfs_ubi",
                                         "rootfs_volume", "rootfs_signed"})
        for key in baseline:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                matched.compare(dict(baseline, **{key: "0"*64}))

    def test_pc_relative_instructions(self):
        self.assertEqual(fixed.instruction(12, "17fffffe", "b 0x4"), "b .-8")
        self.assertEqual(fixed.instruction(0, "17ffffff", "b 0xfffffffffffffffc"), "b .-4")
        self.assertEqual(fixed.instruction(0, "52800001", "mov w1, #0x0 // #0"), "mov w1, #0x0")
        self.assertTrue(fixed.instruction(0, "90000001", "adrp x1, 0x0").startswith(".inst "))

    def test_device_slot_guard(self):
        args = b"debug bootslot=a ubi.mtd=29"
        layout = b"boot_a rootfs_sig_a rootfs_a 29 rootfs"
        devicecheck.check_slot(args, layout)
        for line in (args.replace(b"=a", b"=b"), args.replace(b"29", b"42"),
                     args+b" bootslot=b", args+b" ubi.mtd=42"):
            with self.assertRaises(ValueError):
                devicecheck.check_slot(line, layout)
        with self.assertRaises(ValueError):
            devicecheck.check_slot(args, layout.replace(b"29", b"42"))

    @patch("rg500l.phy13_boot.embedded_id", return_value=b"0"*32)
    def test_read_only_device_comparison(self, _embedded):
        replies = [b"a"*36, b"bootslot=a ubi.mtd=29", b"boot_a rootfs_sig_a rootfs_a 29 rootfs",
                   bytes(800), b"boot".ljust(4096), b"sig".ljust(4096), b"root", b"a"*36]

        def run(data):
            values = iter(data)
            devicecheck.compare_slot(b"boot", b"sig", b"root", lambda cmd: next(values))

        run(replies)
        for position, replacement in ((3, b"x"*800), (4, b"boot"), (5, bytes(4096)),
                                      (6, b"changed"), (7, b"b"*36)):
            with self.subTest(index=position), self.assertRaises(ValueError):
                run(replies[:position] + [replacement] + replies[position+1:])

    def test_fragment_export_preserves_data_only(self):
        data = bytearray(144)
        data[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<H", data, 18, 183)
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HH", data, 54, 56, 1)
        struct.pack_into("<IIQQQQ", data, 64, 1, 5, 0, 0, 0, 136)
        data[120:] = bytes(range(1, 25))
        expected = {}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sources = vendor.write_fragments(root, "bin/test", data, expected)
            self.assertEqual(sources, [Path("bin/test/00000078.S")])
            reduced = (root/"bin/test.data").read_bytes()
            self.assertEqual(reduced, data[:120]+bytes(16)+data[136:])
            self.assertEqual(expected["bin/test"], mtk.sha(data).hex())
        with self.assertRaisesRegex(ValueError, "AArch64"):
            list(fixed.elf_ranges(bytes(144)))

    def test_source_offsets_across_sections(self):
        end = fixed.CHUNK + 48
        groups = fixed.code_groups("pkg", [(4, 12, "a"), (32, end, "b")], end)
        self.assertEqual(groups, [[(4, 12, "a"), (32, end-24, "b")], [(end-24, end, "b")]])
        self.assertEqual(fixed.source_name("pkg", groups[1]), Path("pkg/00040018.S"))
        with self.assertRaisesRegex(ValueError, "invalid code range"):
            fixed.code_groups("pkg", [(4, 12, "a"), (8, 16, "b")], 16)

    def test_matched_text_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            root, edits = Path(td)/"root", Path(td)/"edits"
            done = root/phy13_root.DONE
            done.parent.mkdir(parents=True)
            done.write_text("original\n")
            (root/"etc/banner").write_text("baseline\n")
            self.assertEqual(editable.export_text(root, edits, matched=True), 1)
            self.assertEqual(set(editable.text_inputs(edits)), {"etc/banner"})
            (edits/"etc/banner").write_text("custom\n")
            self.assertEqual(set(editable.apply_text(root, edits, matched=True)), {"etc/banner"})
            old = edits/phy13_root.DONE
            old.parent.mkdir()
            for content in (done.read_bytes(), phy13_root.TRIAL.read_bytes()):
                old.write_bytes(content)
                self.assertEqual(editable.apply_text(root, edits, matched=True), {})
            old.write_text("unreviewed\n")
            with self.assertRaisesRegex(ValueError, "files/phy13"):
                editable.apply_text(root, edits, matched=True)
            self.assertEqual(done.read_text(), "original\n")

    @unittest.skipUnless(vendor.DATA.is_dir(), "requires local source kit")
    def test_portable_inventory(self):
        meta = json.loads((vendor.DATA/"layout.json").read_text())
        self.assertEqual(len(meta["expected"]), 680)
        self.assertEqual(sum(k.endswith(".ko") for k in meta["expected"]), 175)
        self.assertEqual(len(vendor.partitions(vendor.DATA, None)), 50)
        self.assertFalse((vendor.DATA/"Backup").exists())
        self.assertTrue((ROOT/"private/rootfs/etc/banner").is_file())
        vendor.check_texts(ROOT/"private/rootfs", meta)
        self.assertEqual(sum(v[1] == "text" for v in meta["files"].values()), 3616)
        sources = set()
        for rel in meta["expected"]:
            data = (vendor.DATA/"sections"/(rel+".data")).read_bytes()
            groups, _ = fixed.code_layout(rel, data)
            for spans in groups:
                path = fixed.SOURCES/fixed.source_name(rel, spans)
                self.assertTrue(path.is_file() and not path.is_symlink(), str(path))
                sources.add(path)
                for start, stop, _ in spans:
                    self.assertTrue(data[start:stop] == bytes(stop-start), rel)
        self.assertEqual(len(sources), 795)

    @unittest.skipUnless(vendor.DATA.is_dir(), "requires local source kit")
    def test_signature_inputs(self):
        raw = (vendor.DATA/"running.pairs").read_bytes()
        for pair in vendor.running_pairs(raw):
            self.assertEqual(len(mtk.certificates(pair)), 2)
        for pos in (0, 3712, len(raw)-1):
            with self.assertRaisesRegex(ValueError, "running A signatures"):
                vendor.running_pairs(raw[:pos] + bytes([raw[pos]^1]) + raw[pos+1:])

    @unittest.skipUnless(os.environ.get("RG_MATCHED"), "requires Matched package")
    def test_live_payload_lock(self):
        pkg = Path(os.environ["RG_MATCHED"])
        boot = (pkg/layout.IMAGES["boot"]).read_bytes()
        ubi = (pkg/layout.IMAGES["rootfs"]).read_bytes()
        from rg500l import board
        import gzip
        _, stream, _ = board.kernel_info(boot)
        matched.compare(matched.fingerprints(boot, ubi, gzip.decompress(stream)))
