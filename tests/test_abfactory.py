import hashlib
import json
import unittest

from firmware import abrelease, mtdpolicy
from firmware.sim import abfactory, abcycle


class FactoryEvidence(unittest.TestCase):
    def test_physical_tail_and_offset(self):
        content = b"signed component"
        data = bytearray(b"other bank" + content + b"\xff"*63)

        class Medium:
            def read(self, offset, length):
                return bytes(data[offset:offset+length])

        row = dict(offset=10, capacity=len(content)+63, label="md1img_b")
        pin = hashlib.sha256(content).hexdigest()
        self.assertEqual(abfactory.check_extent(Medium(), row, len(content), pin),
                         hashlib.sha256(data[10:]).hexdigest())
        for offset in (10, len(data)-1):
            with self.subTest(offset=offset):
                data[offset] ^= 1
                with self.assertRaises(ValueError):
                    abfactory.check_extent(Medium(), row, len(content), pin)
                data[offset] ^= 1

    def test_shared_partition_write_is_visible(self):
        class Medium:
            bitmap = bytearray(abcycle.PAGES // 8)

        snapshot = Medium()
        misc = mtdpolicy.geometry()[3][1] // abcycle.PAGE // 8
        snapshot.bitmap[misc:misc+32] = (b"\x01" + bytes(7))*4
        abfactory.check_unpaired(snapshot)
        for pos in (0, misc+1, len(snapshot.bitmap)-1):
            snapshot.bitmap[pos] = 1
            with self.assertRaises(ValueError):
                abfactory.check_unpaired(snapshot)
            snapshot.bitmap[pos] = 0

    def test_s99_cannot_confirm_early_or_skip_a_pair(self):
        rows = [dict(label=name+"_a", kind="system" if name in abrelease.SYSTEM else "clone")
                for name in abrelease.ORDER]
        rows[1]["kind"] = "payload"
        manifest = dict(serial=12, batch="ab"*16, slots={"a": {"regions": rows}})
        selected = bytes.fromhex("0e0001000f040000")
        good = "0e0001000f000100"
        cleared = "ABCYCLE CONTROL 0e0001000f000000"
        commit = "ABCYCLE CONTROL " + good
        order = ("rootfs", "rootfs_sig", "boot", "mcf1", "mcf2", "md1img", "md1dsp", "spmfw",
                 "pi_img", "dpm", "medmcu", "sspm", "mcupm", "lk", "tee", "loader_ext")
        status = dict(active="b", state="confirmed", phase="complete", serial=12,
                      batch=manifest["batch"], control=good, reason="", trust="verified", evidence="receipt")
        log = ["ABCYCLE BOOT b", f'ABFACTORY BOOT b 12 {manifest["batch"]} '
               f'aaaaaaaa-0000-4000-8000-000000000000 pending {selected.hex()} ' + "a"*64,
               "ABFACTORY S99 BEGIN", cleared, *("ABCYCLE WRITE " + n + "_a" for n in order),
               "ABCYCLE MEDIA 1048576 " + "b"*64, "ABCYCLE SEED " + "c"*64, commit, "ABFACTORY S99 END 0",
               "ABFACTORY STATUS " + json.dumps(status), "ABFACTORY DONE"]
        def check(lines):
            return abfactory.check_trace(("\n".join(lines)+"\n").encode(), "b", False, selected,
                                         manifest, manifest)

        self.assertEqual(check(log)[1].hex(), good)
        early = log.copy()
        early.remove(commit)
        early.insert(early.index(cleared)+1, commit)
        for bad in (early, [s for s in log if s != "ABCYCLE WRITE mcf2_a"],
                    [s.replace("loader_ext_a", "loader_ext_b") for s in log],
                    [*log, "Restarting system"]):
            with self.assertRaises(ValueError):
                check(bad)
