"""Execute firmware/stock/install.c against a fully private C fixture.

The helper is included unchanged by stockinstall_guest.c.  That harness maps
every absolute path under RG_QA_ROOT and emulates the fixed MTD3 device,
the three A targets 27/28/29 and their sysfs/ioctls; no real /dev/mtd* or
other device is touched.  The write and replace-boot paths are linked
against real mbedtls.
"""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import TOP, WORK

GUEST = Path(__file__).with_name("stockinstall_guest.c")
BLOCK = 262144
HEADER = 2048
COPIES = 4
BYTES = BLOCK * COPIES
MAGIC = bytes.fromhex("00414230ffffffff")
B_CONTROL = bytes.fromhex("0e0001000f000100")
FALLBACK = bytes.fromhex("0e0600000f000100")
TRY_A = bytes.fromhex("0f0500000e000100")
BOOT_ID = "01234567-89ab-cdef-0123-456789abcdef"
CMD_B = b"bootslot=b\n"
CMD_B_UBI = b"bootslot=b ubi.mtd=42\n"
ROOT_SOURCE = 447 * BLOCK
BOOT_SOURCE = 7491200
SIG_SOURCE = 3680
TARGETS = {
    27: ("boot_a", 0x11500000, 32 << 20),
    28: ("rootfs_sig_a", 0x13500000, 1 << 20),
    29: ("rootfs_a", 0x13600000, 256 << 20),
}


def initial_image(control=B_CONTROL):
    data = bytearray(b"\xff" * BYTES)
    for index in range(COPIES):
        offset = index * BLOCK + HEADER
        data[offset:offset + 8] = MAGIC
        data[offset + 8:offset + 16] = control
        data[offset + 16:offset + 32] = b"\x5a" * 16
    return bytes(data)


def controls(data):
    return [data[index * BLOCK + HEADER + 8:index * BLOCK + HEADER + 16]
            for index in range(COPIES)]


def block(data, index):
    return data[index * BLOCK:(index + 1) * BLOCK]


class CInstall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc")
        if not cc:
            raise unittest.SkipTest("no host C compiler")
        include = None
        if not Path("/usr/include/mtd/mtd-user.h").is_file():
            headers = sorted((TOP / "work/firmware/openwrt/build_dir").glob(
                "target-*/mtd-utils-*/include"))
            if not headers:
                raise unittest.SkipTest("no MTD headers for the host compiler")
            include = str(headers[0])
        cls.build = tempfile.TemporaryDirectory(dir=WORK, prefix="stockinstall-c-")
        cls.addClassCleanup(cls.build.cleanup)
        cls.binary = Path(cls.build.name) / "stockinstall-guest"
        command = [cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O0", "-g"]
        if include is not None:
            command.extend(("-I", include))
        mbed_include = Path("/usr/include/mbedtls3")
        mbed_lib = Path("/usr/lib/mbedtls3/libmbedcrypto.so")
        if not (mbed_include / "mbedtls/sha256.h").is_file() or not mbed_lib.is_file():
            raise unittest.SkipTest("no host mbedtls headers/library")
        command.extend(("-I", str(mbed_include), "-L", str(mbed_lib.parent),
                        "-Wl,-rpath," + str(mbed_lib.parent), "-lmbedcrypto"))
        command.extend((str(GUEST), "-o", str(cls.binary)))
        result = subprocess.run(command, cwd=TOP, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError("C guest did not compile:\n" + result.stderr)

    def make_fixture(self, cmdline=CMD_B, *, mtd_num="42", misc_control=B_CONTROL):
        temporary = tempfile.TemporaryDirectory(dir=WORK, prefix="stockinstall-c-fixture-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for relative in ("dev", "proc/self", "proc/sys/kernel/random",
                         "rom/etc/rg500l", "sys/class/ubi/ubi0",
                         "sys/class/ubi/ubi0_0", "sys/class/ubi/ubi0_1", "tmp"):
            (root / relative).mkdir(parents=True, exist_ok=True)
        (root / "dev/mtd3").write_bytes(initial_image(misc_control))
        (root / "proc/sys/kernel/random/boot_id").write_text(BOOT_ID + "\n")
        (root / "proc/cmdline").write_bytes(cmdline)
        (root / "proc/self/mounts").write_bytes(
            b"overlay / overlay rw,upperdir=/overlay/upper,workdir=/overlay/work 0 0\n")
        (root / "rom/etc/rg500l/release").write_bytes(
            b"15\n" + b"a" * 32 + b"\nb\n")
        (root / "sys/class/ubi/ubi0/mtd_num").write_text(mtd_num + "\n")
        (root / "sys/class/ubi/ubi0/ro_mode").write_text("0\n")
        (root / "sys/class/ubi/ubi0_0/name").write_text("rootfs\n")
        (root / "sys/class/ubi/ubi0_1/name").write_text("rootfs_data\n")
        (root / "tmp/rg500l-slot.lock").write_bytes(b"")
        return root

    def make_write_fixture(self, misc_control=FALLBACK):
        root = self.make_fixture(misc_control=misc_control)
        remote = root / "tmp/rg-stockinstall.QA0001"
        remote.mkdir()
        sources = {}
        for name, length, seed in (
                ("root.ubi", ROOT_SOURCE, b"R" * 4096),
                ("root_ro.sig", SIG_SOURCE, b"S" * SIG_SOURCE),
                ("boot.img", BOOT_SOURCE, b"B" * 4096)):
            path = remote / name
            path.touch()
            with path.open("r+b") as stream:
                stream.truncate(length)
                stream.seek(0)
                stream.write(seed)
            path.chmod(0o600)
            sources[name] = path
        sentinel = b"\xa5" * 4096
        for number, (name, offset, size) in TARGETS.items():
            path = root / f"dev/mtd{number}"
            path.touch()
            with path.open("r+b") as stream:
                stream.truncate(size)
                for at in range(0, size, BLOCK):
                    stream.seek(at)
                    stream.write(sentinel)
            sysfs = root / f"sys/class/mtd/mtd{number}"
            sysfs.mkdir(parents=True)
            (sysfs / "name").write_text(name + "\n")
            (sysfs / "offset").write_text(str(offset) + "\n")
            (sysfs / "size").write_text(str(size) + "\n")
            for leaf in ("bad_blocks", "ecc_failures", "corrected_bits"):
                (sysfs / leaf).write_text("0\n")
        return root, remote, sources

    def run_guest(self, root, *arguments, fail=None, block_number=None,
                  mtd=None, badblock=None, cwd=None):
        env = dict(os.environ, RG_QA_ROOT=str(root))
        if fail is not None:
            env["RG_QA_FAIL"] = fail
            if block_number is not None:
                env["RG_QA_BLOCK"] = str(block_number)
        if mtd is not None:
            env["RG_QA_MTD"] = str(mtd)
        if badblock is not None:
            env["RG_QA_BADBLOCK_MTD"], env["RG_QA_BADBLOCK_BLOCK"] = map(str, badblock)
        return subprocess.run([str(self.binary), *arguments], cwd=cwd or root, env=env,
                              capture_output=True, text=True, timeout=20)

    @staticmethod
    def digest(path, length=None):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            remaining = length
            while remaining is None or remaining:
                chunk = stream.read(1 << 20 if remaining is None else min(1 << 20, remaining))
                if not chunk:
                    break
                digest.update(chunk)
                if remaining is not None:
                    remaining -= len(chunk)
        return digest.hexdigest()

    @staticmethod
    def target_page(root, number, offset):
        with (root / f"dev/mtd{number}").open("rb") as stream:
            stream.seek(offset)
            return stream.read(4096)

    def assert_target_untouched(self, root, number):
        for offset in range(0, TARGETS[number][2], BLOCK):
            self.assertEqual(self.target_page(root, number, offset), b"\xa5" * 4096,
                             f"target mtd{number} block at {offset} changed")

    def assert_target_later_untouched(self, root, number):
        for offset in range(BLOCK, TARGETS[number][2], BLOCK):
            self.assertEqual(self.target_page(root, number, offset), b"\xa5" * 4096,
                             f"target mtd{number} block at {offset} changed")

    def run_write(self, root, remote, sources, *, fail=None, mtd=None,
                  block=None, badblock=None, hashes=None):
        values = hashes or {name: self.digest(path) for name, path in sources.items()}
        arguments = ["--write-a", BOOT_ID, values["root.ubi"],
                     values["root_ro.sig"], values["boot.img"]]
        return self.run_guest(root, *arguments, fail=fail, mtd=mtd,
                              block_number=block, badblock=badblock, cwd=remote)

    @staticmethod
    def image(root):
        return (root / "dev/mtd3").read_bytes()

    def assert_control(self, data, expected):
        for index, value in enumerate(controls(data)):
            self.assertEqual(value, expected, f"copy {index}")

    def assert_only_control_changed(self, before, after):
        changed = [index for index, (old, new) in enumerate(zip(before, after))
                   if old != new]
        allowed = {copy * BLOCK + HEADER + offset
                   for copy in range(COPIES) for offset in range(8, 16)}
        self.assertTrue(changed, "no control byte changed")
        self.assertEqual(set(changed) - allowed, set())

    def assert_block_control(self, data, index, expected):
        block_data = block(data, index)
        original = block(initial_image(), index)
        self.assertEqual(block_data[:HEADER + 8], original[:HEADER + 8])
        self.assertEqual(block_data[HEADER + 8:HEADER + 16], expected)
        self.assertEqual(block_data[HEADER + 16:], original[HEADER + 16:])

    def test_write_a_rejects_wrong_source_sizes(self):
        cases = (("root.ubi", 0), ("root_ro.sig", SIG_SOURCE - 1),
                 ("boot.img", (32 << 20) + 1))
        for name, size in cases:
            with self.subTest(name=name):
                root, remote, sources = self.make_write_fixture()
                before_b = self.image(root)
                with sources[name].open("r+b") as stream:
                    stream.truncate(size)
                result = self.run_write(root, remote, sources)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertEqual(self.image(root), before_b)
                for number in (27, 28, 29):
                    self.assert_target_untouched(root, number)

    def assert_ff_tail(self, path, start):
        with path.open("rb") as stream:
            stream.seek(start)
            while True:
                chunk = stream.read(1 << 20)
                if not chunk:
                    return
                self.assertEqual(chunk, b"\xff" * len(chunk), f"tail not erased at {start}")

    def run_replace(self, root, remote, sources, *, sha27=None, fail=None,
                    mtd=27, block=0):
        if sha27 is None:
            sha27 = self.digest(sources["boot.img"])
        return self.run_guest(root, "--replace-boot", BOOT_ID, sha27,
                              cwd=remote, fail=fail, mtd=mtd, block_number=block)

    def assert_boot_success(self, root, sources, control):
        source = sources["boot.img"]
        length = source.stat().st_size
        self.assertEqual(self.digest(root / "dev/mtd27", length),
                         self.digest(source), "boot prefix")
        tail = ((length + 4095) // 4096) * 4096
        self.assert_ff_tail(root / "dev/mtd27", tail)
        self.assertEqual(self.image(root), initial_image(control))
        for number in (28, 29):
            self.assert_target_untouched(root, number)

    def test_replace_boot_each_fallback_state_then_rearm(self):
        for retry in range(6):
            control = bytes.fromhex(f"0e0600000f0{retry}0100")
            with self.subTest(control=control):
                root, remote, sources = self.make_write_fixture(misc_control=control)
                before_boot = (root / "dev/mtd27").read_bytes()
                result = self.run_replace(root, remote, sources)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "BOOT-WROTE-27\n")
                self.assert_boot_success(root, sources, control)
                written = (root / "dev/mtd27").read_bytes()
                result = self.run_guest(root, "--rearm-a", BOOT_ID, cwd=remote)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("RG-STOCKINSTALL REARMED", result.stdout)
                self.assertEqual((root / "dev/mtd27").read_bytes(), written)
                self.assertEqual(self.image(root), initial_image(TRY_A))
                for number in (28, 29):
                    self.assert_target_untouched(root, number)
                self.assertNotEqual(before_boot, written)

    def test_replace_boot_wrong_control_does_not_write(self):
        for control in (B_CONTROL, TRY_A, bytes.fromhex("0e0600000f060100"),
                        bytes.fromhex("0e0600000f020000")):
            with self.subTest(control=control):
                root, remote, sources = self.make_write_fixture(misc_control=control)
                before_b = self.image(root)
                result = self.run_replace(root, remote, sources)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertEqual(self.image(root), before_b)
                for number in (27, 28, 29):
                    self.assert_target_untouched(root, number)

    def test_replace_boot_bad_sha_input_geometry_and_badblock(self):
        root, remote, sources = self.make_write_fixture()
        result = self.run_replace(root, remote, sources, sha27="0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        for number in (27, 28, 29):
            self.assert_target_untouched(root, number)

        for name, size in (("boot.img", 0), ("boot.img", (32 << 20) + 1)):
            with self.subTest(name=name, size=size):
                root, remote, sources = self.make_write_fixture()
                with sources[name].open("r+b") as stream:
                    stream.truncate(size)
                result = self.run_replace(root, remote, sources)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                for number in (27, 28, 29):
                    self.assert_target_untouched(root, number)

        root, remote, sources = self.make_write_fixture()
        (root / "sys/class/mtd/mtd27/size").write_text(str(TARGETS[27][2] + 1) + "\n")
        result = self.run_replace(root, remote, sources)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        for number in (27, 28, 29):
            self.assert_target_untouched(root, number)

        root, remote, sources = self.make_write_fixture()
        result = self.run_guest(root, "--replace-boot", BOOT_ID,
                                self.digest(sources["boot.img"]), cwd=remote,
                                badblock=(27, 0))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        for number in (27, 28, 29):
            self.assert_target_untouched(root, number)

    def test_replace_boot_failures_stop_without_other_targets(self):
        for fail in ("erase", "pwrite", "sync"):
            with self.subTest(fail=fail):
                root, remote, sources = self.make_write_fixture()
                before_b = self.image(root)
                result = self.run_replace(root, remote, sources, fail=fail,
                                          mtd=27, block=0)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertNotIn("BOOT-WROTE", result.stdout)
                self.assertNotIn("SELECTED", result.stdout)
                self.assertEqual(self.image(root), before_b)
                for number in (28, 29):
                    self.assert_target_untouched(root, number)
                if fail != "sync":
                    self.assert_target_later_untouched(root, 27)

    def test_replace_boot_lock_rejected(self):
        root, remote, sources = self.make_write_fixture()
        before_b = self.image(root)
        with (root / "tmp/rg500l-slot.lock").open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_replace(root, remote, sources)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        self.assertEqual(self.image(root), before_b)
        for number in (27, 28, 29):
            self.assert_target_untouched(root, number)

    def test_write_a_success_writes_prefix_and_erases_tail(self):
        root, remote, sources = self.make_write_fixture()
        before_b = self.image(root)
        result = self.run_write(root, remote, sources)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["WROTE-29", "WROTE-28", "WROTE-27"])
        self.assertEqual(self.image(root), before_b)
        for number, (_, _, size) in TARGETS.items():
            source = sources[{29: "root.ubi", 28: "root_ro.sig", 27: "boot.img"}[number]]
            length = source.stat().st_size
            self.assertEqual(self.digest(root / f"dev/mtd{number}", length),
                             self.digest(source), f"prefix mtd{number}")
            tail = ((length + 4095) // 4096) * 4096
            if tail < size:
                self.assert_ff_tail(root / f"dev/mtd{number}", tail)
            self.assertEqual(self.target_page(root, number, size - 4096),
                             b"\xff" * 4096, f"end mtd{number}")

    def test_write_a_lock_contention_rejected(self):
        root, remote, sources = self.make_write_fixture()
        before_b = self.image(root)
        with (root / "tmp/rg500l-slot.lock").open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_write(root, remote, sources)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        self.assertEqual(self.image(root), before_b)
        for number in (27, 28, 29):
            self.assert_target_untouched(root, number)

    def test_write_a_failure_stops_without_later_writes(self):
        for fail in ("erase", "pwrite", "sync"):
            for number in (29, 28, 27):
                with self.subTest(fail=fail, target=number):
                    root, remote, sources = self.make_write_fixture()
                    before_b = self.image(root)
                    result = self.run_write(root, remote, sources, fail=fail,
                                            mtd=number, block=0)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("stopped", result.stderr)
                    self.assertEqual(self.image(root), before_b)
                    for later in (29, 28, 27):
                        if later < number:
                            self.assert_target_untouched(root, later)
                    if fail != "sync":
                        self.assert_target_later_untouched(root, number)

    def test_write_a_rejects_bad_sha_input_geometry_and_badblock(self):
        cases = []
        root, remote, sources = self.make_write_fixture()
        cases.append(("sha", root, remote, sources, {"root.ubi": "0" * 64}))
        root, remote, sources = self.make_write_fixture()
        with sources["root.ubi"].open("r+b") as stream:
            stream.truncate(0)
        cases.append(("input-size", root, remote, sources, None))
        root, remote, sources = self.make_write_fixture()
        (root / "sys/class/mtd/mtd29/size").write_text(str(TARGETS[29][2] + 1) + "\n")
        cases.append(("geometry", root, remote, sources, None))
        root, remote, sources = self.make_write_fixture()
        cases.append(("badblock", root, remote, sources, None))
        for name, root, remote, sources, overrides in cases:
            with self.subTest(case=name):
                before_b = self.image(root)
                values = {} if overrides is None else overrides
                hashes = None
                if values:
                    hashes = {key: self.digest(path) for key, path in sources.items()}
                    hashes.update(values)
                result = self.run_write(root, remote, sources, hashes=hashes,
                                        badblock=(29, 0) if name == "badblock" else None)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertEqual(self.image(root), before_b)
                for number in (27, 28, 29):
                    self.assert_target_untouched(root, number)

    def test_check_and_prepare_then_select(self):
        root = self.make_fixture()
        before = self.image(root)
        result = self.run_guest(root, "check", BOOT_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"RG-STOCKINSTALL check {BOOT_ID}", result.stdout)
        self.assertEqual(self.image(root), before)

        result = self.run_guest(root, "--prepare-target", BOOT_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RG-STOCKINSTALL PREPARED", result.stdout)
        prepared = self.image(root)
        self.assert_only_control_changed(before, prepared)
        self.assert_control(prepared, FALLBACK)

        result = self.run_guest(root, "--select-a", BOOT_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RG-STOCKINSTALL SELECTED", result.stdout)
        selected = self.image(root)
        self.assert_only_control_changed(prepared, selected)
        self.assert_control(selected, TRY_A)

    def test_rearm_after_prepare(self):
        root = self.make_fixture()
        before = self.image(root)
        self.assertEqual(self.run_guest(root, "--prepare-target", BOOT_ID).returncode, 0)
        prepared = self.image(root)
        result = self.run_guest(root, "--rearm-a", BOOT_ID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RG-STOCKINSTALL REARMED", result.stdout)
        rearmed = self.image(root)
        self.assert_only_control_changed(prepared, rearmed)
        self.assert_control(rearmed, TRY_A)
        self.assert_only_control_changed(before, rearmed)

    def test_select_requires_prepare_and_correct_source(self):
        root = self.make_fixture()
        before = self.image(root)
        result = self.run_guest(root, "--select-a", BOOT_ID)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.image(root), before)

        self.assertEqual(self.run_guest(root, "--prepare-target", BOOT_ID).returncode, 0)
        prepared = self.image(root)
        result = self.run_guest(root, "--prepare-target", BOOT_ID)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.image(root), prepared)

        self.assertEqual(self.run_guest(root, "--select-a", BOOT_ID).returncode, 0)
        selected = self.image(root)
        result = self.run_guest(root, "--rearm-a", BOOT_ID)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.image(root), selected)

    def test_bad_magic_and_inconsistent_copies_rejected(self):
        for change in ("magic", "copy"):
            with self.subTest(change=change):
                root = self.make_fixture()
                data = bytearray(self.image(root))
                if change == "magic":
                    data[HEADER] ^= 0xff
                else:
                    data[BLOCK + HEADER + 9] ^= 0xff
                (root / "dev/mtd3").write_bytes(bytes(data))
                result = self.run_guest(root, "--prepare-target", BOOT_ID)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertEqual(self.image(root), bytes(data))

    def test_wrong_boot_id_rejected(self):
        root = self.make_fixture()
        before = self.image(root)
        result = self.run_guest(root, "--prepare-target",
                                "99999999-89ab-cdef-0123-456789abcdef")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        self.assertEqual(self.image(root), before)

    def test_lock_contention_rejected(self):
        root = self.make_fixture()
        before = self.image(root)
        with (root / "tmp/rg500l-slot.lock").open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_guest(root, "--prepare-target", BOOT_ID)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        self.assertEqual(self.image(root), before)

    def test_cmdline_no_ubi_and_one_ubi42(self):
        for cmdline in (CMD_B, CMD_B_UBI):
            with self.subTest(cmdline=cmdline):
                root = self.make_fixture(cmdline)
                before = self.image(root)
                result = self.run_guest(root, "check", BOOT_ID)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.image(root), before)

    def test_cmdline_wrong_or_duplicate_ubi_rejected(self):
        cases = (
            b"console=ttyMSM0 bootslot=a\n",
            b"console=ttyMSM0 bootslot=b bootslot=b\n",
            b"console=ttyMSM0 bootslot=b ubi.mtd=29\n",
            b"console=ttyMSM0 bootslot=b ubi.mtd=42 ubi.mtd=42\n",
            b"console=ttyMSM0 bootslot=b ubi.mtd=42 ubi.mtd=29\n",
        )
        for cmdline in cases:
            with self.subTest(cmdline=cmdline):
                root = self.make_fixture(cmdline)
                before = self.image(root)
                result = self.run_guest(root, "--prepare-target", BOOT_ID)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                self.assertEqual(self.image(root), before)

    def test_check_ubi_still_requires_actual_42(self):
        root = self.make_fixture(CMD_B, mtd_num="29")
        before = self.image(root)
        result = self.run_guest(root, "check", BOOT_ID)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stopped", result.stderr)
        self.assertEqual(self.image(root), before)

    def test_failures_stop_in_reverse_order(self):
        for fail in ("erase", "pwrite", "sync", "read"):
            for target in range(COPIES - 1, -1, -1):
                with self.subTest(fail=fail, target=target):
                    root = self.make_fixture()
                    before = self.image(root)
                    result = self.run_guest(
                        root, "--prepare-target", BOOT_ID,
                        fail=fail, block_number=target)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("stopped", result.stderr)
                    after = self.image(root)
                    for low in range(target):
                        self.assertEqual(block(after, low), block(before, low),
                                         f"low copy {low} changed")
                    for high in range(target + 1, COPIES):
                        self.assert_block_control(after, high, FALLBACK)
                    if fail == "sync":
                        self.assert_block_control(after, target, FALLBACK)
                    else:
                        self.assertEqual(block(after, target), block(before, target),
                                         f"failed target {target} changed")

    def test_final_readback_failure_never_reports_success(self):
        for target in range(COPIES - 1, -1, -1):
            with self.subTest(target=target):
                root = self.make_fixture()
                result = self.run_guest(
                    root, "--prepare-target", BOOT_ID,
                    fail="readback", block_number=target)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stopped", result.stderr)
                after = self.image(root)
                self.assert_control(after, FALLBACK)


    def test_short_real_proc_cmdline_is_not_fixed_4095_bytes(self):
        root = self.make_fixture(CMD_B)
        result = self.run_guest(root, "check", BOOT_ID)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_overlong_or_embedded_nul_cmdline_refused(self):
        for data in (b"bootslot=b " + b"x" * 4096, b"bootslot=b\0ubi.mtd=29\n"):
            root = self.make_fixture(data)
            before = self.image(root)
            result = self.run_guest(root, "--prepare-target", BOOT_ID)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.image(root), before)
