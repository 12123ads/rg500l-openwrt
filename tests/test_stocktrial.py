"""Offline checks for the one-shot stock A-trial fallback."""
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

from firmware import HERE, WORK, mtdpolicy, stocktrial, ubiprobe

MAGIC = bytes.fromhex("00414230ffffffff")
TRIAL = bytes.fromhex(stocktrial.TRIAL)
RETRY6 = bytes.fromhex(stocktrial.RETRY6)
TARGET = bytes.fromhex(stocktrial.TARGET)
CONFIRMED = bytes.fromhex(stocktrial.CONFIRMED)
CONFIRMED1 = bytes.fromhex("0f0101000e000100")
CONFIRMED5 = bytes.fromhex("0f0501000e000100")
CONFIRMED6 = bytes.fromhex("0f0601000e000100")
CONFIRMED1_B2 = bytes.fromhex("0f0101000e020100")
CONFIRMED_B2 = bytes.fromhex("0f0001000e020100")
TRAILING = b"\xff" * 16
BLOCK, HEADER = 262144, 2048
BOOT_ID = b"01234567-89ab-4cde-8f01-23456789abcd\n"
BOOT_ID_TEXT = BOOT_ID.decode("ascii").strip()
REFERENCE = HERE.parent / "private/firmware/reference-500l-6.18.55/rootfs-src"


def record(control):
    return MAGIC + control + TRAILING


def records(media):
    return [media[offset + HEADER:offset + HEADER + 32]
            for offset in range(0, len(media), BLOCK)]


@unittest.skipUnless(
    shutil.which("qemu-aarch64") and
    (HERE / "stock/trial.c").is_file(),
    "needs the target toolchain and qemu-aarch64")
class _Fixture(unittest.TestCase):
    source = HERE / "stock/trial.c"

    @classmethod
    def setUpClass(cls):
        try:
            cc, env = ubiprobe.toolchain()
        except (OSError, ValueError):
            raise unittest.SkipTest("needs the OpenWrt target toolchain")
        cls.folder = Path(tempfile.mkdtemp(prefix="stocktrial-test-", dir=WORK))
        cls.guest = cls.folder / "guest"
        env = dict(env, TMPDIR=str(cls.folder))
        subprocess.run(
            [cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
             "-s", "-Wl,--build-id=none", "-DTRIAL_TEST", '-DROOT="./root"',
             '-DTEST_MISC="./media"', "-I", str(HERE / "nand"),
             str(cls.source), "-o", str(cls.guest)],
            env=env, check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="stocktrial-case-", dir=WORK))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.root = self.folder / "root"
        self.media = self.folder / "media"
        self.fixture()

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode()
        path.write_bytes(data)

    def geometry_properties(self, root=432, data=508, *, length=4, raw=None):
        if raw is not None:
            self.put("proc/device-tree/chosen/rg500l,stock-root-lebs", raw)
            self.put("proc/device-tree/chosen/rg500l,stock-data-lebs",
                     struct.pack(">I", data))
            return
        self.put("proc/device-tree/chosen/rg500l,stock-root-lebs",
                 struct.pack(">I", root)[:length])
        self.put("proc/device-tree/chosen/rg500l,stock-data-lebs",
                 struct.pack(">I", data)[:length])

    def fixture(self):
        for name in ("proc/sys/kernel/random", "proc/device-tree/chosen",
                     "proc/self", "sys/class/ubi/ubi0_0", "sys/class/ubi/ubi0_1",
                     "sys/class/ubi/ubi0", "sys/class/block/ubiblock0_0",
                     "etc/rg500l-stock",
                     "rom/etc/rg500l-stock", "rom/lib/modules/6.18.55",
                     "tmp", "overlay"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.put("proc/cmdline", "console=ttyAMA0 bootslot=a ubi.mtd=28\n")
        self.put("proc/device-tree/chosen/rg500l,stock-slot", b"a\0")
        self.geometry_properties()
        self.put("proc/sys/kernel/osrelease", "6.18.55\n")
        self.put("proc/sys/kernel/random/boot_id", BOOT_ID)
        for name, value in (
                ("sys/class/ubi/ubi0/mtd_num", "29\n"),
                ("sys/class/ubi/ubi0/ro_mode", "0\n"),
                ("sys/class/ubi/ubi0_0/name", "rootfs\n"),
                ("sys/class/ubi/ubi0_1/name", "rootfs_data\n"),
                ("sys/class/ubi/ubi0_0/reserved_ebs", "432\n"),
                ("sys/class/ubi/ubi0_1/reserved_ebs", "508\n"),
                ("sys/class/ubi/ubi0_0/corrupted", "0\n"),
                ("sys/class/ubi/ubi0_1/corrupted", "0\n")):
            self.put(name, value)
        for index, (name, offset, size) in enumerate(mtdpolicy.geometry()):
            self.put(f"sys/class/mtd/mtd{index}/name", name + "\n")
            self.put(f"sys/class/mtd/mtd{index}/offset", f"{offset}\n")
            self.put(f"sys/class/mtd/mtd{index}/size", f"{size}\n")
        self.put("etc/rg500l-stock/slot", "a\n")
        self.put("rom/etc/rg500l-stock/slot", "a\n")
        self.set_mounts()
        self.write_block_dev()
        self.set_state("2")
        self.set_boot_complete(True)
        self.write_control(TRIAL)

    def set_mounts(self, rom="/dev/ubiblock0_0"):
        self.put("proc/self/mounts",
                 "overlayfs:/overlay / overlay rw,relatime,lowerdir=/,"
                 "upperdir=/overlay/upper,workdir=/overlay/work 0 0\n"
                 "/dev/ubi0_1 /overlay ubifs rw,relatime 0 0\n"
                 f"{rom} /rom squashfs ro,relatime 0 0\n")

    def write_block_dev(self, value=None):
        if value is None:
            st = (self.root / "rom").stat()
            value = f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}\n"
        self.put("sys/class/block/ubiblock0_0/dev", value)

    def set_state(self, value):
        path = self.root / "overlay/.fs_state"
        path.unlink(missing_ok=True)
        path.symlink_to(value)

    def set_boot_complete(self, present=True, content=BOOT_ID, mode=0o600):
        path = self.root / "tmp/rg500l-stock-boot-complete"
        path.unlink(missing_ok=True)
        if present:
            path.write_bytes(content)
            path.chmod(mode)

    def write_control(self, control, *, change=None, copies=4):
        pattern = bytearray((i * 37) % 251 for i in range(BLOCK))
        data = bytearray()
        for index in range(copies):
            block = bytearray(pattern)
            block[HEADER:HEADER + 32] = record(control)
            if change == index:
                block[HEADER + 8] ^= 1
            data += block
        self.media.write_bytes(data)

    def run_guest(self, mode="timer", value=0, **env):
        options = dict(os.environ, **env)
        return subprocess.run(["qemu-aarch64", str(self.guest), mode, str(value)],
                              cwd=self.folder, env=options, capture_output=True,
                              text=True, timeout=20)


class Guest(_Fixture):
    def test_success_and_retry6(self):
        for control in (TRIAL, RETRY6):
            with self.subTest(control=control.hex()):
                self.write_control(control)
                for name in ("tmp/rg500l-slot.lock", "tmp/rg500l-stock-trial-started"):
                    (self.root / name).unlink(missing_ok=True)
                result = self.run_guest()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(records(self.media.read_bytes()),
                                 [record(TARGET)] * 4)
                self.assertEqual((self.root / "tmp/rg500l-slot.lock").stat().st_mode & 0o777,
                                 0o600)
                self.assertTrue((self.root / "tmp/rg500l-stock-trial-started").is_file())

    def test_extra_user_data_ubi_is_ignored(self):
        self.put("sys/class/ubi/ubi1/mtd_num", "48\n")
        self.put("sys/class/ubi/ubi1/ro_mode", "0\n")
        self.put("sys/class/ubi/ubi1_0/name", "data\n")
        result = self.run_guest()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records(self.media.read_bytes()), [record(TARGET)] * 4)

    def test_timeout_waits_before_commit(self):
        started = time.monotonic()
        result = self.run_guest(value=1)
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertEqual(records(self.media.read_bytes()), [record(TARGET)] * 4)

    def test_boot_id_and_control_change_during_wait_stop(self):
        for kind in ("boot", "control"):
            with self.subTest(kind=kind):
                self.fixture_restore()
                process = subprocess.Popen(
                    ["qemu-aarch64", str(self.guest), "timer", "1"],
                    cwd=self.folder,
                    env=dict(os.environ), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True)
                time.sleep(0.25)
                if kind == "boot":
                    self.put("proc/sys/kernel/random/boot_id",
                             "aaaaaaaa-bbbb-4ccc-8ddd-000000000001\n")
                else:
                    self.write_control(TRIAL, change=0)
                _, error = process.communicate(timeout=10)
                self.assertNotEqual(process.returncode, 0, error)
                self.assertNotIn(record(TARGET), records(self.media.read_bytes()))

    def test_wrong_bindings_do_not_write(self):
        cases = {
            "bootslot=b": ("proc/cmdline", "console=ttyAMA0 bootslot=b ubi.mtd=28\n"),
            "device-tree slot": ("proc/device-tree/chosen/rg500l,stock-slot", b"b\0"),
            "kernel": ("proc/sys/kernel/osrelease", "6.17.0\n"),
            "boot id": ("proc/sys/kernel/random/boot_id", b"not-a-boot-id\n"),
            "root marker": ("rom/etc/rg500l-stock/slot", "b\n"),
            "merged marker": ("etc/rg500l-stock/slot", "b\n"),
            "ubi mtd": ("sys/class/ubi/ubi0/mtd_num", "42\n"),
            "root capacity": ("sys/class/ubi/ubi0_0/reserved_ebs", "433\n"),
            "data capacity": ("sys/class/ubi/ubi0_1/reserved_ebs", "507\n"),
            "dt root": ("proc/device-tree/chosen/rg500l,stock-root-lebs",
                         struct.pack(">I", 431)),
            "dt data": ("proc/device-tree/chosen/rg500l,stock-data-lebs",
                         struct.pack(">I", 507)),
            "dt sum": ("proc/device-tree/chosen/rg500l,stock-root-lebs",
                        struct.pack(">I", 812)),
            "dt data min": ("proc/device-tree/chosen/rg500l,stock-data-lebs",
                             struct.pack(">I", 127)),
            "dt length": ("proc/device-tree/chosen/rg500l,stock-root-lebs",
                           struct.pack(">I", 432)[:3]),
            "mtd geometry": ("sys/class/mtd/mtd29/size", "268435455\n"),
            "mount": ("proc/self/mounts",
                      "/dev/ubi0_1 /overlay ubifs rw,relatime 0 0\n"
                      "/dev/ubiblock0_0 /rom squashfs ro,relatime 0 0\n"),
        }
        for label, (name, value) in cases.items():
            with self.subTest(label=label):
                self.fixture_restore()
                self.put(name, value)
                before = self.media.read_bytes()
                result = self.run_guest()
                self.assertNotEqual(result.returncode, 0, label)
                self.assertEqual(self.media.read_bytes(), before)

    def fixture_restore(self):
        # Rebuild the small mutable fixture files without replacing the tree.
        self.put("proc/cmdline", "console=ttyAMA0 bootslot=a ubi.mtd=28\n")
        self.put("proc/device-tree/chosen/rg500l,stock-slot", b"a\0")
        self.geometry_properties()
        self.put("proc/sys/kernel/osrelease", "6.18.55\n")
        self.put("proc/sys/kernel/random/boot_id", BOOT_ID)
        self.put("sys/class/ubi/ubi0/mtd_num", "29\n")
        self.put("sys/class/ubi/ubi0_0/reserved_ebs", "432\n")
        self.put("sys/class/ubi/ubi0_1/reserved_ebs", "508\n")
        self.put("sys/class/mtd/mtd29/size", "268435456\n")
        self.put("rom/etc/rg500l-stock/slot", "a\n")
        self.put("etc/rg500l-stock/slot", "a\n")
        self.set_mounts()
        self.write_block_dev()
        self.set_state("2")
        self.set_boot_complete(True)
        for name in ("tmp/rg500l-slot.lock", "tmp/rg500l-stock-trial-started"):
            (self.root / name).unlink(missing_ok=True)
        self.write_control(TRIAL)

    def test_control_conflicts_do_not_write(self):
        for label, control in (("b preferred", TARGET),
                               ("b success clear", bytes.fromhex("0f0500000e000000")),
                               ("update byte", bytes.fromhex("0f0500010e000100"))):
            with self.subTest(label=label):
                self.fixture_restore()
                self.write_control(control)
                before = self.media.read_bytes()
                self.assertNotEqual(self.run_guest().returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)
        self.fixture_restore()
        self.write_control(TRIAL, change=1)
        before = self.media.read_bytes()
        self.assertNotEqual(self.run_guest().returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)


    def test_confirmed_retry_is_normalized(self):
        cases = {
            "retry1": (CONFIRMED1, CONFIRMED),
            "retry5": (CONFIRMED5, CONFIRMED),
            "retry1 with B retry2": (CONFIRMED1_B2, CONFIRMED_B2),
        }
        for label, (source, target) in cases.items():
            with self.subTest(label=label):
                self.fixture_restore()
                self.write_control(source)
                result = self.run_guest()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("retry normalized", result.stdout)
                self.assertEqual(records(self.media.read_bytes()),
                                 [record(target)] * 4)
                self.assertFalse(
                    (self.root / "tmp/rg500l-stock-trial-started").exists())

    def test_confirmed_retry_requires_same_slot(self):
        self.fixture_restore()
        self.write_control(CONFIRMED1)
        self.put("sys/class/ubi/ubi0/mtd_num", "42\n")
        before = self.media.read_bytes()
        result = self.run_guest()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)

    def test_confirmed_retry_sync_failure_stops(self):
        for name in ("TRIAL_FAIL_WRITE", "TRIAL_FAIL_SYNC", "TRIAL_CORRUPT"):
            with self.subTest(name=name):
                self.fixture_restore()
                self.write_control(CONFIRMED1)
                result = self.run_guest(**{name: "2"})
                self.assertNotEqual(result.returncode, 0)
                current = records(self.media.read_bytes())
                self.assertEqual(current[0], record(CONFIRMED1))
                self.assertEqual(current[1], record(CONFIRMED1))
                self.assertEqual(current[3], record(CONFIRMED))
                if name == "TRIAL_FAIL_SYNC":
                    self.assertEqual(current[2], record(CONFIRMED))
                else:
                    self.assertNotEqual(current[2], record(CONFIRMED))


    def test_rom_dev_root_alias_requires_block_device(self):
        self.fixture_restore()
        self.set_mounts("/dev/root")
        result = self.run_guest()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records(self.media.read_bytes()), [record(TARGET)] * 4)
        for label, source in (("root alias", "/dev/root"),
                              ("ubiblock path", "/dev/ubiblock0_0")):
            with self.subTest(label=label):
                self.fixture_restore()
                self.set_mounts(source)
                st = (self.root / "rom").stat()
                self.write_block_dev(
                    f"{os.major(st.st_dev) + 1}:{os.minor(st.st_dev)}\n")
                before = self.media.read_bytes()
                result = self.run_guest()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)


    def test_timer_accepts_pending_state(self):
        self.fixture_restore()
        self.set_state("1")
        self.set_boot_complete(False)
        started = time.monotonic()
        result = self.run_guest(value=1)
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertEqual(records(self.media.read_bytes()), [record(TARGET)] * 4)

    def test_confirm_requires_ready_state_and_marker(self):
        self.fixture_restore()
        self.set_state("1")
        self.set_boot_complete(False)
        before = self.media.read_bytes()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)
        self.set_state("2")
        before = self.media.read_bytes()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)
        self.set_boot_complete(True)
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(records(self.media.read_bytes()),
                         [record(CONFIRMED)] * 4)

    def test_confirmed_retry_waits_for_ready_marker(self):
        self.fixture_restore()
        self.write_control(CONFIRMED1)
        self.set_state("2")
        self.set_boot_complete(False)
        before = self.media.read_bytes()
        started = time.monotonic()
        result = self.run_guest(TRIAL_BOOT_SECONDS="1")
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertEqual(self.media.read_bytes(), before)
        self.set_boot_complete(True)
        result = self.run_guest(TRIAL_BOOT_SECONDS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("retry normalized", result.stdout)
        self.assertEqual(records(self.media.read_bytes()),
                         [record(CONFIRMED)] * 4)


    def test_ready_marker_rejects_bad_type_mode_or_content(self):
        cases = ("missing", "mode", "content", "symlink")
        for label in cases:
            with self.subTest(label=label):
                self.fixture_restore()
                marker = self.root / "tmp/rg500l-stock-boot-complete"
                if label == "missing":
                    self.set_boot_complete(False)
                elif label == "mode":
                    self.set_boot_complete(mode=0o644)
                elif label == "content":
                    self.set_boot_complete(content=b"aaaaaaaa-bbbb-4ccc-8ddd-000000000001\n")
                else:
                    target = self.root / "tmp/valid-boot-complete"
                    target.write_bytes(BOOT_ID)
                    target.chmod(0o600)
                    marker.unlink(missing_ok=True)
                    marker.symlink_to("valid-boot-complete")
                before = self.media.read_bytes()
                result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)


    def test_confirmed_retry_requires_valid_ready_marker(self):
        cases = {
            "missing": None,
            "mode": 0o644,
            "content": b"aaaaaaaa-bbbb-4ccc-8ddd-000000000001\n",
        }
        for label, value in cases.items():
            with self.subTest(label=label):
                self.fixture_restore()
                self.write_control(CONFIRMED1)
                self.set_state("2")
                if label == "missing":
                    self.set_boot_complete(False)
                elif label == "mode":
                    self.set_boot_complete(mode=value)
                else:
                    self.set_boot_complete(content=value)
                before = self.media.read_bytes()
                result = self.run_guest(TRIAL_BOOT_SECONDS="0")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.media.read_bytes(), before)

    def test_confirmed_retry_waits_for_ready_transition(self):
        process = subprocess.Popen(
            ["qemu-aarch64", str(self.guest), "timer", "0"], cwd=self.folder,
            env=dict(os.environ, TRIAL_BOOT_SECONDS="3"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.fixture_restore()
        self.write_control(CONFIRMED1)
        self.set_state("1")
        self.set_boot_complete(False)
        # The subprocess was started with the old fixture; restart it after
        # setting the state so this test is deterministic.
        process.kill()
        process.communicate()
        process = subprocess.Popen(
            ["qemu-aarch64", str(self.guest), "timer", "0"], cwd=self.folder,
            env=dict(os.environ, TRIAL_BOOT_SECONDS="3"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.4)
            self.assertEqual(records(self.media.read_bytes()),
                             [record(CONFIRMED1)] * 4)
            self.set_state("2")
            self.set_boot_complete(True)
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertEqual(records(self.media.read_bytes()),
                         [record(CONFIRMED)] * 4)

    def test_duplicate_request_is_rejected(self):
        self.assertEqual(self.run_guest().returncode, 0)
        self.write_control(TRIAL)
        before = self.media.read_bytes()
        result = self.run_guest()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)
        self.assertTrue((self.root / "tmp/rg500l-stock-trial-started").is_file())

    def test_write_sync_and_readback_failures_stop(self):
        for name in ("TRIAL_FAIL_WRITE", "TRIAL_FAIL_SYNC", "TRIAL_CORRUPT"):
            with self.subTest(name=name):
                self.fixture_restore()
                result = self.run_guest(**{name: "2"})
                self.assertNotEqual(result.returncode, 0)
                current = records(self.media.read_bytes())
                self.assertEqual(current[0], record(TRIAL))
                self.assertEqual(current[1], record(TRIAL))
                self.assertEqual(current[3], record(TARGET))
                if name == "TRIAL_FAIL_SYNC":
                    self.assertEqual(current[2], record(TARGET))
                else:
                    self.assertNotEqual(current[2], record(TARGET))


    def test_confirmed_timer_exits_without_rollback(self):
        for control in (CONFIRMED, CONFIRMED6):
            with self.subTest(control=control.hex()):
                self.fixture_restore()
                self.write_control(control)
                before = self.media.read_bytes()
                result = self.run_guest()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.media.read_bytes(), before)
                self.assertFalse(
                    (self.root / "tmp/rg500l-stock-trial-started").exists())

    def test_confirm_success_then_reject(self):
        self.assertFalse((self.root / "tmp/rg500l-stock-trial-started").exists())
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("A confirmed", result.stdout)
        self.assertEqual(records(self.media.read_bytes()),
                         [record(CONFIRMED)] * 4)
        self.assertFalse((self.root / "tmp/rg500l-stock-trial-started").exists())
        before = self.media.read_bytes()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)

    def test_confirm_uptime_and_boot_id(self):
        cases = {
            "uptime 240": ("confirm", BOOT_ID_TEXT, "240"),
            "uptime late": ("confirm", BOOT_ID_TEXT, "999"),
            "wrong boot id": ("confirm",
                              "aaaaaaaa-bbbb-4ccc-8ddd-000000000001", "10"),
            "malformed boot id": ("confirm", "not-a-boot-id", "10"),
        }
        for label, (mode, value, uptime) in cases.items():
            with self.subTest(label=label):
                self.fixture_restore()
                before = self.media.read_bytes()
                result = self.run_guest(mode, value, TRIAL_UPTIME=uptime)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)

    def test_confirm_peer_b_and_confirmed_rejected(self):
        for label, name, value in (
                ("bootslot b", "proc/cmdline",
                 "console=ttyAMA0 bootslot=b ubi.mtd=28\n"),
                ("ubi mtd b", "sys/class/ubi/ubi0/mtd_num", "42\n")):
            with self.subTest(label=label):
                self.fixture_restore()
                self.put(name, value)
                before = self.media.read_bytes()
                result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)
        self.fixture_restore()
        self.write_control(CONFIRMED)
        before = self.media.read_bytes()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)
        self.fixture_restore()
        self.assertEqual(self.run_guest().returncode, 0)
        before = self.media.read_bytes()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), before)

    def test_confirm_failure_stops_after_reverse_write(self):
        for name in ("TRIAL_FAIL_WRITE", "TRIAL_FAIL_SYNC", "TRIAL_CORRUPT"):
            with self.subTest(name=name):
                self.fixture_restore()
                result = self.run_guest("confirm", BOOT_ID_TEXT,
                                        TRIAL_UPTIME="10", **{name: "2"})
                self.assertNotEqual(result.returncode, 0)
                current = records(self.media.read_bytes())
                self.assertEqual(current[0], record(TRIAL))
                self.assertEqual(current[1], record(TRIAL))
                self.assertEqual(current[3], record(CONFIRMED))
                if name == "TRIAL_FAIL_SYNC":
                    self.assertEqual(current[2], record(CONFIRMED))
                else:
                    self.assertNotEqual(current[2], record(CONFIRMED))

    def test_confirm_wins_while_timer_waits(self):
        process = subprocess.Popen(
            ["qemu-aarch64", str(self.guest), "timer", "2"], cwd=self.folder,
            env=dict(os.environ), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.25)
            started = time.monotonic()
            result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
            elapsed = time.monotonic() - started
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(elapsed, 1.5, "timer held the slot lock")
            _, timer_error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, timer_error)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertEqual(records(self.media.read_bytes()),
                         [record(CONFIRMED)] * 4)
        self.assertNotIn("B preferred", result.stdout)
        self.assertIn("A confirmed", result.stdout)

    def test_confirm_no_other_file_is_written(self):
        def digest_tree():
            result = {}
            for path in self.root.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    name = path.relative_to(self.root).as_posix()
                    if name == "tmp/rg500l-slot.lock":
                        continue
                    result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            return result
        before = digest_tree()
        result = self.run_guest("confirm", BOOT_ID_TEXT, TRIAL_UPTIME="10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digest_tree(), before)

    def test_no_other_partition_or_file_is_written(self):
        def digest_tree():
            result = {}
            for path in self.root.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    name = path.relative_to(self.root).as_posix()
                    if name in ("tmp/rg500l-slot.lock", "tmp/rg500l-stock-trial-started"):
                        continue
                    result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            return result
        before = digest_tree()
        self.assertEqual(self.run_guest().returncode, 0)
        self.assertEqual(digest_tree(), before)


class ConfirmRunning(_Fixture):
    source = HERE / "stock/confirm-running.c"

    def confirm(self, boot=BOOT_ID_TEXT, uptime="1200", **env):
        return self.run_guest("--confirm-running", boot, TRIAL_UPTIME=uptime, **env)

    def test_confirm_running_changes_only_control_then_rejects_repeat(self):
        self.write_control(TARGET)
        before = self.media.read_bytes()
        result = self.confirm()
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = bytearray(before)
        for offset in range(0, len(expected), BLOCK):
            expected[offset + HEADER + 8:offset + HEADER + 16] = CONFIRMED
        self.assertEqual(self.media.read_bytes(), bytes(expected))
        result = self.confirm()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.media.read_bytes(), bytes(expected))

    def test_wrong_boot_or_early_request_refused(self):
        self.write_control(TARGET)
        before = self.media.read_bytes()
        for boot, uptime in (("aaaaaaaa-bbbb-4ccc-8ddd-000000000001", "1200"),
                             (BOOT_ID_TEXT, "299")):
            result = self.confirm(boot, uptime)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.media.read_bytes(), before)

    def test_requires_ready_a_and_matching_copies(self):
        for case in ("pending", "no-marker", "other-slot", "other-root", "copies"):
            self.fixture()
            self.write_control(TARGET, change=2 if case == "copies" else None)
            if case == "pending":
                self.set_state("1")
            elif case == "no-marker":
                self.set_boot_complete(False)
            elif case == "other-slot":
                self.put("proc/cmdline", "bootslot=b ubi.mtd=42\n")
            elif case == "other-root":
                self.put("sys/class/ubi/ubi0/mtd_num", "42\n")
            before = self.media.read_bytes()
            with self.subTest(case=case):
                self.assertNotEqual(self.confirm().returncode, 0)
                self.assertEqual(self.media.read_bytes(), before)

    def test_only_expired_trial_is_accepted(self):
        for control in (TRIAL, RETRY6, CONFIRMED, bytes.fromhex("0e0600000f000000")):
            self.write_control(control)
            before = self.media.read_bytes()
            self.assertNotEqual(self.confirm().returncode, 0)
            self.assertEqual(self.media.read_bytes(), before)

    def test_io_failure_stops_before_lower_copies(self):
        for failure in ("TRIAL_FAIL_WRITE", "TRIAL_FAIL_SYNC", "TRIAL_CORRUPT"):
            self.write_control(TARGET)
            result = self.confirm(**{failure: "2"})
            self.assertNotEqual(result.returncode, 0)
            current = records(self.media.read_bytes())
            self.assertEqual(current[:2], [record(TARGET)] * 2)
            self.assertEqual(current[3], record(CONFIRMED))
            if failure == "TRIAL_FAIL_SYNC":
                self.assertEqual(current[2], record(CONFIRMED))
            else:
                self.assertNotEqual(current[2], record(CONFIRMED))


class Build(unittest.TestCase):
    def test_contract(self):
        contract = stocktrial.contract()
        self.assertEqual(contract["trial_seconds"], 300)
        self.assertEqual(contract["control"]["trial"], "0f0500000e000100")
        self.assertEqual(contract["control"]["retry6"], "0f0600000e000100")
        self.assertEqual(contract["control"]["target"], "0e0600000f000100")
        self.assertEqual(contract["control"]["confirmed"], "0f0001000e000100")
        self.assertEqual(contract["confirm_seconds"], 240)
        self.assertEqual(contract["confirm"]["target"], "0f0001000e000100")
        self.assertEqual(contract["confirm"]["usage"],
                         "rg-stock-trial --confirm BOOT_ID")
        self.assertEqual(contract["confirm"]["reboot"], "never")
        self.assertEqual(contract["normal_boot"]["confirmed_retry"],
                         "1..5 clears only the A retry byte to 0")
        self.assertEqual(contract["normal_boot"]["retry0"],
                         "no write and no wait")
        self.assertEqual(contract["normal_boot"]["retry6"],
                         "no write and no wait")
        self.assertEqual(contract["normal_boot"]["max_wait"], 300)
        self.assertEqual(contract["ready_marker"]["path"],
                         "/tmp/rg500l-stock-boot-complete")
        self.assertEqual(contract["ready_marker"]["mode"],
                         "0600 root regular file")
        self.assertEqual(contract["slot"]["ubi_mtd"], 29)
        self.assertEqual(contract["ubi"]["mtd"], 29)
        self.assertIn("mtd_num=29", contract["ubi"]["selection"])
        self.assertEqual(contract["geometry"]["sum_max"], 940)
        self.assertEqual(contract["geometry"]["data_min"], 128)
        self.assertIn("big-endian u32", contract["geometry"]["source"])
        self.assertEqual(contract["slot"]["root_markers"],
                         ["/rom/etc/rg500l-stock/slot", "/etc/rg500l-stock/slot"])
        self.assertEqual(contract["paths"], {
            "binary": "usr/libexec/rg-stock-trial",
            "init": "etc/init.d/rg-stock-trial",
            "rc": "etc/rc.d/S0000rg-stock-trial",
            "rc_target": "../init.d/rg-stock-trial",
        })
        self.assertEqual(contract["ready_rc"],
                         "etc/rc.d/S99zz-rg-stock-ready")
        self.assertFalse(contract["covered_early_boot"])
        self.assertGreaterEqual(len(contract["limits"]), 4)
        self.assertTrue(any("START=00" in item for item in contract["limits"]))
        self.assertTrue(any("kernel" in item.lower() for item in contract["limits"]))
        self.assertEqual(stocktrial._geometry_rows(), mtdpolicy.geometry())

    def test_init_script_is_early_and_one_shot(self):
        data = stocktrial.init_script()
        self.assertIn(b"START=00\n", data)
        self.assertIn(b"/usr/libexec/rg-stock-trial", data)
        self.assertIn(b"&", data)
        self.assertNotIn(b"procd_open_instance", data)
        self.assertNotIn(b"USE_PROCD", data)
        self.assertIn(b"S99zz-rg-stock-ready", data)
        self.assertIn(b"/tmp/rg500l-stock-boot-complete", data)

    def test_build_returns_static_aarch64(self):
        try:
            ubiprobe.toolchain()
        except (OSError, ValueError):
            self.skipTest("needs the OpenWrt target toolchain")
        first = stocktrial.build()
        second = stocktrial.build()
        self.assertEqual(first, second)
        self.assertEqual(first[:7], b"\x7fELF\x02\x01\x01")
        self.assertEqual(first[18:20], b"\xb7\x00")
        self.assertLess(len(first), 1 << 20)
        files = stocktrial.files()
        self.assertEqual(set(files), {stocktrial.BINARY, stocktrial.INIT})
        for name, (data, mode) in files.items():
            self.assertEqual(mode, 0o755)
            self.assertTrue(data)
        self.assertEqual(files[stocktrial.BINARY][0], first)

    def test_geometry_is_read_at_runtime(self):
        source = stocktrial.SOURCE.read_text(encoding="ascii")
        self.assertNotIn("STOCK_ROOT_LEBS", source)
        self.assertNotIn("STOCK_DATA_LEBS", source)
        self.assertIn("stock-root-lebs", source)
        self.assertIn("stock-data-lebs", source)
        self.assertIn("stock_number(path) == root_lebs", source)
        self.assertIn("stock_number(path) == data_lebs", source)


@unittest.skipUnless(
    (REFERENCE / "etc/rc.common").is_file() and
    (REFERENCE / "lib/functions.sh").is_file() and
    (REFERENCE / "lib/functions/service.sh").is_file(),
    "needs the same-package rc.common and shell libraries")
class InitScript(unittest.TestCase):
    def fixture(self):
        folder = Path(tempfile.mkdtemp(prefix="stocktrial-init-", dir=WORK))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        root = folder / "root"
        for name in ("etc/rc.d", "etc/init.d", "lib/functions", "usr/libexec",
                     "tmp", "overlay", "proc/sys/kernel/random"):
            (root / name).mkdir(parents=True, exist_ok=True)
        for name in ("etc/rc.common", "lib/functions.sh",
                     "lib/functions/service.sh"):
            shutil.copyfile(REFERENCE / name, root / name)
        (root / "proc/sys/kernel/random/boot_id").write_bytes(BOOT_ID)
        (root / "overlay/.fs_state").symlink_to("2")
        helper = root / "usr/libexec/rg-stock-trial"
        log = folder / "helper.log"
        helper.write_text("#!/bin/sh\necho started >> %s\n" % shlex.quote(str(log)))
        helper.chmod(0o755)
        script = (HERE / "stock/trial-init").read_text()
        replacements = {
            "/usr/libexec/rg-stock-trial": str(helper),
            "/tmp/": str(root / "tmp") + "/",
            "/proc/sys/kernel/random/boot_id":
                str(root / "proc/sys/kernel/random/boot_id"),
            "/overlay/.fs_state": str(root / "overlay/.fs_state"),
        }
        for old in sorted(replacements, key=len, reverse=True):
            script = script.replace(old, replacements[old])
        early = root / "etc/init.d/rg-stock-trial"
        early.write_text(script)
        (root / "etc/rc.d/S99zz-rg-stock-ready").symlink_to(
            "../init.d/rg-stock-trial")
        return folder, root, early, log

    def run_boot(self, root, initscript):
        env = dict(os.environ, IPKG_INSTROOT=str(root))
        result = subprocess.run(
            ["sh", str(root / "etc/rc.common"), str(initscript), "boot"],
            env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_early_boot_starts_helper(self):
        _, root, early, log = self.fixture()
        self.run_boot(root, early)
        deadline = time.monotonic() + 2
        while not log.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(log.exists(), "early boot did not start the helper")
        self.assertFalse((root / "tmp/rg500l-stock-boot-complete").exists())

    def test_late_boot_only_writes_marker(self):
        _, root, _, log = self.fixture()
        self.run_boot(root, root / "etc/rc.d/S99zz-rg-stock-ready")
        self.assertFalse(log.exists(), "late boot started the helper")
        marker = root / "tmp/rg500l-stock-boot-complete"
        self.assertTrue(marker.is_file() and not marker.is_symlink())
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(marker.read_bytes(), BOOT_ID)

    def test_late_boot_pending_writes_nothing(self):
        _, root, _, log = self.fixture()
        state = root / "overlay/.fs_state"
        state.unlink()
        state.symlink_to("1")
        self.run_boot(root, root / "etc/rc.d/S99zz-rg-stock-ready")
        self.assertFalse(log.exists())
        self.assertFalse((root / "tmp/rg500l-stock-boot-complete").exists())


if __name__ == "__main__":
    unittest.main()
