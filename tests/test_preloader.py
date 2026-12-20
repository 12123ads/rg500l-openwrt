"""Run only the matched preloader's slot decisions in a user-mode ARM process."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, upgrade
from kernel.mtk import require


PROGRAM = "44e0f2f892464987cd42d4cc1631cec6c2845b95a7c1d2bd9dba02a2cc577451"


@unittest.skipUnless(os.environ.get("RG_PRELOADER"), "set RG_PRELOADER to the audited GFH binary")
class Preloader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = upgrade.read(Path(os.environ["RG_PRELOADER"]).absolute(), 228500)
        require(len(data) == 228500 and hashlib.sha256(data).hexdigest() == PROGRAM,
                "unrecognized preloader program")
        temp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        (cls.folder / "program").write_bytes(data)
        for name, flags in (("replay", []), ("mirrors", ["-DREAD_MIRRORS",
                                                         "-Wl,--section-start=.cache=0x10e000"])):
            subprocess.run(["clang", "--target=armv7a-linux-gnueabi", "-fuse-ld=lld",
                            "-nostdlib", "-static", "-Wl,--build-id=none,-Ttext=0x201000",
                            "-Wl,--section-start=.state=0x117000,--section-start=.flag=0x238000",
                            *flags, Path(__file__).resolve().with_name("preloader.S"), "-o", name],
                           check=True, cwd=cls.folder, timeout=10,
                           env=dict(PATH=os.environ["PATH"], TMPDIR=temp.name))

    def replay(self, slots, *, abnormal=0, status=0, mode=0, full=0, reason=0):
        self.assertEqual(len(slots), 8)
        self.assertEqual(slots[3::4], bytes(2))  # no preloader update operations
        packet = (status.to_bytes(4, "little") + mode.to_bytes(4, "little")
                  + bytes((full, abnormal, reason)) + slots)
        out = subprocess.check_output(["qemu-arm", "./replay"], input=packet, timeout=3,
                                      cwd=self.folder, env=dict(PATH=os.environ["PATH"]))
        self.assertEqual(len(out), 21)
        return out[:12].decode("ascii"), out[12:20], out[20]

    @staticmethod
    def slots(a, b=0, *, active="a", confirmed_a=1, confirmed_b=1):
        pa, pb = (15, 14) if active == "a" else (14, 15)
        return bytes((pa, a, confirmed_a, 0, pb, b, confirmed_b, 0))

    def test_selection_precedes_increment(self):
        for count in range(6):
            with self.subTest(count=count):
                self.assertEqual(self.replay(self.slots(count), status=2, mode=0x2000),
                                 ("loader_ext_a", self.slots(count + 1), 0))
        for a, b in ((0, 1), (1, 1), (1, 0)):
            state = self.slots(6, confirmed_a=a, confirmed_b=b)
            self.assertEqual(self.replay(state),
                             ("loader_ext_b", self.slots(6, active="b", confirmed_a=a, confirmed_b=b), 0))

    def test_reconstructed_selection(self):
        for count in range(7):
            state = bytes((15, count, 1, 0, 0, 0, 1, 0))
            for abnormal in (0, 1):
                for wdt in (0, 1):
                    with self.subTest(count=count, abnormal=abnormal, wdt=wdt):
                        if count == 6 and not abnormal:
                            expected = ("loader_ext_b", self.slots(6, wdt, active="b"), 0)
                        else:
                            expected = ("loader_ext_a", bytes((15, count + wdt)) + state[2:], 0)
                        self.assertEqual(self.replay(state, abnormal=abnormal, status=2 * wdt,
                                                     mode=0x2000 * wdt), expected)

    def test_bidirectional_pending_trial(self):
        # Carry the resulting bytes into a fresh process, without a Linux
        # confirmation or the vendor boot-complete script between boots.
        for candidate, fallback in (("a", "b"), ("b", "a")):
            def trial(count, other=0, active=candidate):
                if candidate == "a":
                    return self.slots(count, other, active=active, confirmed_a=0)
                return self.slots(other, count, active=active, confirmed_b=0)

            with self.subTest(candidate=candidate):
                state = trial(5)
                for _ in range(2):
                    loader, state, _ = self.replay(state)
                    self.assertEqual((loader, state), ("loader_ext_" + candidate, trial(5)))
                loader, state, _ = self.replay(state, status=2, mode=0x2000)
                self.assertEqual((loader, state), ("loader_ext_" + candidate, trial(6)))
                self.assertEqual(self.replay(state, abnormal=1),
                                 ("loader_ext_" + candidate, state, 0))
                loader, state, _ = self.replay(state, status=2, mode=0x2000)
                self.assertEqual((loader, state), ("loader_ext_" + fallback, trial(6, 1, fallback)))
                self.assertEqual(self.replay(state), ("loader_ext_" + fallback, state, 0))

    def test_exhausted_backup_does_not_switch_back(self):
        for candidate, fallback in (("a", "b"), ("b", "a")):
            with self.subTest(candidate=candidate):
                start = self.slots(6, 5) if candidate == "a" else self.slots(5, 6, active="b")
                loader, state, _ = self.replay(start, status=2, mode=0x2000)
                self.assertEqual((loader, state), ("loader_ext_" + fallback,
                                                   self.slots(6, 6, active=fallback)))
                self.assertEqual(self.replay(state), (loader, state, 0))

    def test_isolate_and_timeout(self):
        for target in "ab":
            source = "b" if target == "a" else "a"
            def pair(first, second):
                return bytes.fromhex(first + second if target == "a" else second + first)
            isolated = pair("0e060000", "0f000100")
            self.assertEqual(self.replay(isolated), ("loader_ext_" + source, isolated, 0))
            for count in (3, 4):
                healthy = pair(f"0e0{count}0100", "0f000100")
                self.assertEqual(self.replay(healthy), ("loader_ext_" + source, healthy, 0))
            pending = pair("0f050000", "0e000100")
            self.assertEqual(self.replay(pending), ("loader_ext_" + target, pending, 0))
            expired = pair("0f060000", "0e000100")
            self.assertEqual(self.replay(expired, abnormal=1),
                             ("loader_ext_" + target, expired, 0))
            self.assertEqual(self.replay(expired, status=2, mode=0x2000),
                             ("loader_ext_" + source, pair("0e060000", "0f010100"), 0))

    def test_reboot_classes(self):
        # Synthetic WDT inputs only. No assumption about a Linux reset's cause.
        for status, mode, full in ((0, 0, 0), (0, 0, 1), (2, 0, 0),
                                   (1, 0x2000, 0), (0x40002, 0x2000, 0)):
            with self.subTest(status=status, mode=mode, full=full):
                self.assertEqual(self.replay(self.slots(5), status=status, mode=mode, full=full),
                                 ("loader_ext_a", self.slots(5), 0))

    def mirrors(self, counts, errors=0):
        records = [bytes.fromhex(f"00414230ffffffff0f{n:02x}01000e000100") + bytes([i]) * 16
                   if n is not None else bytes(32) for i, n in enumerate(counts)]
        return self.read_mirrors(records, errors)

    def read_mirrors(self, records, errors=0):
        packet = b"".join(records) + bytes([errors])
        out = subprocess.check_output(["qemu-arm", "./mirrors"], input=packet, timeout=3,
                                      cwd=self.folder, env=dict(PATH=os.environ["PATH"]))
        self.assertEqual(len(out), 70)
        cached, seen, repair = int.from_bytes(out[:4], "little"), out[36], out[37]
        if not cached:
            self.assertEqual((seen, repair), (15, 255))
            return None
        self.assertEqual(cached, 1)
        chosen = seen.bit_length() - 1
        self.assertEqual(seen, (1 << (chosen + 1)) - 1)
        self.assertEqual(out[4:36], records[chosen])
        self.assertEqual(out[38:], records[chosen] if repair != 255 else bytes(32))
        return chosen, repair

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP for historical replay")
    def test_historical_selection(self):
        from firmware import abbackup, mtdpolicy

        directory = mtdpolicy.private_dir(Path(os.environ["RG_AB_BACKUP"]).absolute())
        sums = upgrade.read(directory / "SHA256SUMS", 2048)
        require(hashlib.sha256(sums).hexdigest() == abbackup._MANIFEST, "unexpected backup manifest")
        lines = sums.decode("ascii").splitlines()
        parts = mtdpolicy.geometry()

        def partition(index):
            name = f"mtd{index}"
            size = parts[index][2]
            data = upgrade.read(directory / name, size)
            digest = hashlib.sha256(data).hexdigest()
            require(len(data) == size and f"{digest}  {name}" in lines, f"backup mismatch {name}")
            return data

        program = partition(0)[0x40000:0x40000 + 228500]
        require(hashlib.sha256(program).hexdigest() == PROGRAM, "historical program mismatch")
        verified = set()
        for index in (43, 44):
            abbackup.segments(partition(index), abbackup._EXT)
            verified.add(parts[index][0])

        misc = partition(3)
        abbackup._control(misc)
        # Only the checked header and slot fields enter the mirror reader.
        records = []
        for offset in range(2048, len(misc), 262144):
            fields = misc[offset:offset + 16]
            require(fields == bytes.fromhex("00414230ffffffff") + self.slots(1),
                    "unexpected historical control fields")
            records.append(fields + bytes(16))
        self.assertEqual(len(records), 4)
        chosen, repair = self.read_mirrors(records)
        self.assertEqual((chosen, repair), (0, 255))
        state = records[chosen][8:16]
        for count in range(2, 7):
            loader, state, flag = self.replay(state, status=2, mode=0x2000)
            self.assertEqual((loader, state, flag), ("loader_ext_a", self.slots(count), 0))
            self.assertIn(loader, verified)
        loader, state, flag = self.replay(state, status=2, mode=0x2000)
        self.assertEqual((loader, state, flag), ("loader_ext_b", self.slots(6, 1, active="b"), 0))
        self.assertIn(loader, verified)

    def test_mirror_order_not_majority(self):
        for counts in ((6, 0, 0, 0), (0, 6, 6, 6), (7, 1, 1, 1)):
            self.assertEqual(self.mirrors(counts), (0, 255))

    def test_mirror_fallback_and_repair_intent(self):
        for i in range(1, 4):
            with self.subTest(first_valid=i):
                expected = i, i - 1
                self.assertEqual(self.mirrors([None] * i + [3] * (4 - i)), expected)
                self.assertEqual(self.mirrors([2] * 4, errors=(1 << i) - 1), expected)
        self.assertIsNone(self.mirrors([None] * 4))
        self.assertIsNone(self.mirrors([2] * 4, errors=15))

    def test_force_download_branch_without_strap(self):
        for reason in range(16):
            with self.subTest(reason=reason):
                self.assertEqual(self.replay(self.slots(3), reason=reason),
                                 ("loader_ext_a", self.slots(3), int(bool(reason & 9))))

    def test_normal_boot_reply(self):
        """An eight-byte request, no CR or LF. This does not emulate USB."""
        subprocess.run(["clang", "--target=armv7a-linux-gnueabi", "-fuse-ld=lld",
                        "-nostdlib", "-static", "-Wl,--build-id=none,-Ttext=0x201000",
                        "-Wl,--section-start=.result=0x113000",
                        Path(__file__).resolve().with_name("normal_boot.S"), "-o", "normal"],
                       cwd=self.folder, check=True, timeout=10)
        for request, expected in ((b"AT+NBOOT", b"AT+OK\x05\x01\x00"),
                                  (b"AT+NBOO\r", b"AT+UNKONWN\xff\x00\xff")):
            actual = subprocess.check_output(["qemu-arm", "./normal"], input=request,
                                             cwd=self.folder, timeout=3)
            self.assertEqual(actual, expected)
