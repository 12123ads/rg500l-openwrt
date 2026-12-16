"""Run the real ARM admission and transaction code with synthetic proc/sysfs."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, TOP, WORK, fullimage, ubiprobe


class GuardCase(unittest.TestCase):
    native = False
    policy = ""
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(dir=TOP)
        cls.addClassCleanup(build.cleanup)
        cls.build = Path(build.name)
        cls.layout = fullimage.load_layout() if cls.native else fullimage.simulation_layout()
        (cls.build / "layout.h").write_text(cls.layout.header() +
                                             f"#define RG_SIMULATED {int(not cls.native)}\n" +
                                             cls.policy)
        cc, env = ubiprobe.toolchain()
        usr, = (fullimage.TREE / "staging_dir").glob("target-aarch64_*/usr")
        subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
                        "-I", cls.build, "-I", HERE / "full", "-I", usr / "include",
                        TOP / "tests/fullguard.c", HERE / "full/rgfull.c",
                        "-L", usr / "lib", "-lmbedcrypto",
                        *["-Wl,--wrap=" + name for name in
                          ("lstat", "stat", "fstat", "statfs", "ioctl", "getppid")],
                        "-o", cls.build / "guard"], check=True, env=env)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(str(data) + "\n")
        path.chmod(0o600)
        return path

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.build)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "usr").mkdir()
        (self.root / "guard").touch()
        (self.root / "lib").symlink_to("usr/lib")
        (self.root / "lib64").symlink_to("usr/lib")
        self.put("proc/device-tree/model", "linux,dummy-virt")
        self.put("proc/cmdline", "console=ttyAMA0 rgtest=full rdinit=/fullinit "
                 "nandsim.overridesize=12 nandsim.parts=1024,4,128 nandsim.bch=12")
        self.put("proc/sys/kernel/random/boot_id", "1" * 36)
        self.put("proc/meminfo", "MemAvailable: 500000 kB")
        self.put("proc/1/comm", "upgraded")
        self.put("proc/self/ns/mnt", "mnt")
        self.put("rom/etc/rg500l-test-version", "old")
        self.put("rom/etc/rg500l/usb0", "02:00:00:00:00:01")
        self.put("rom/etc/rg500l/host", "02:00:00:00:00:02")
        self.put("tmp/sysinfo/board_name", "linux,dummy-virt")
        (self.root / "overlay").mkdir()
        (self.root / "overlay/.fs_state").symlink_to("2")
        self.put("proc/mounts", "tmpfs /tmp tmpfs rw,x 0 0\n"
                 "/dev/ubiblock0_0 /rom squashfs ro,x 0 0\n"
                 "/dev/ubi0_1 /overlay ubifs rw,x 0 0\noverlayfs:/overlay / overlay rw,x 0 0")
        self.table()
        self.source = self.put("tmp/input", "release")
        self.lock = "tmp/rg500l-full/"
        self.put(self.lock + "mode", 1)
        self.put(self.lock + "expected", fullimage.sha(self.source.read_bytes()))
        self.put("tmp/sysupgrade.tgz", "local-archive")

    def table(self):
        def node(name, attrs):
            for attr, value in dict(attrs, dev="240:1").items():
                self.put("sys/class/" + name + "/" + attr, value)
            return self.put("dev/" + name.split("/")[-1], "dev")

        rows = ["dev:    size   erasesize  name"]
        for i, (name, start, size, writable) in enumerate(self.layout.parts):
            rows.append(f'mtd{i}: {size:08x} 00040000 "{name}"')
            path = node(f"mtd/mtd{i}", dict(name=name, offset=start, size=size, type="nand",
                        flags=1024 if writable else 0, erasesize=262144, writesize=4096, corrected_bits=0,
                        ecc_failures=0, bad_blocks=0))
            with path.open("wb") as f:
                f.truncate(size)
        self.put("proc/mtd", "\n".join(rows))
        node("ubi/ubi0", dict(mtd_num=self.layout.ubi_index, eraseblock_size=253952, min_io_size=4096,
             ro_mode=0, volumes_count=2, reserved_for_bad=80, bad_peb_count=0,
             total_eraseblocks=1024, avail_eraseblocks=0))
        for i, (name, n) in enumerate((("rootfs", 30), ("rootfs_data", 910))):
            node(f"ubi/ubi0_{i}", dict(name=name, type="dynamic", alignment=1,
                 usable_eb_size=253952, corrupted=0, upd_marker=0, reserved_ebs=n,
                 data_bytes=n * 253952))

    def invoke(self, action, expected, phase="", **extra):
        path = "/tmp/rg500l-full/image.bin" if action == "write" else "/tmp/input"
        p = subprocess.run(["bwrap", "--unshare-all", "--uid", "0", "--gid", "0",
                            "--bind", self.root, "/", "--ro-bind", "/usr", "/usr",
                            "--ro-bind", self.build / "guard", "/guard", "--chdir", "/",
                            "/usr/bin/qemu-aarch64", "/guard", action,
                            *([] if action in ("boot-count", "check-download") else [path])],
                           env=dict(PATH="/usr/bin", UPGRADE_BACKUP="/tmp/sysupgrade.tgz", **extra),
                           timeout=10, capture_output=True, text=True)
        self.assertEqual(p.returncode, expected, p.stderr)
        if phase:
            self.assertIn("RG-FULL STOP " + phase, p.stderr)
        return p.stdout

    def ram(self):
        self.invoke("prepare", 0)
        self.put("proc/mounts", "tmpfs /tmp tmpfs rw,x 0 0\ntmpfs / tmpfs rw,x 0 0")


class Native(GuardCase):
    native = True
    chosen = "proc/device-tree/chosen/rg500l,"

    def dt(self, path, value):
        self.put(path, "").write_bytes(value.encode() + b"\0")

    def setUp(self):
        super().setUp()
        self.dt("proc/device-tree/compatible", self.layout.board)
        self.dt("proc/device-tree/model", "MediaTek evb6890v1_64_cpe")
        self.put("proc/device-tree/nfi@11005000/nand@0/rg500l,aonly", "").write_bytes(b"")
        self.put("tmp/sysinfo/board_name", self.layout.board)
        self.put("proc/cmdline", "console=tty0 bootslot=a")
        self.put("dev/ubiblock0_0", "")
        self.put("sys/class/block/ubiblock0_0/dev", "250:0")
        for key, value in (("action", "aonly"), ("kernel-sha256", "a"*64),
                           ("root-sha256", "b"*64), ("layout-sha256", self.layout.digest),
                           ("root-lebs", "30"), ("data-lebs", "910")):
            self.dt(self.chosen + key, value)
        with (self.root / "dev/mtd3").open("r+b") as misc:
            for i in range(4):
                misc.seek(i * 262144 + 2048)
                misc.write(bytes.fromhex("00414230ffffffff0f0001000e000100"))

    def test_confirmed_counters(self):
        for counts, confirmed, b_priority, accepted in (
                ((0,)*4, 1, 14, True), ((1,)*4, 1, 14, True), ((4,)*4, 1, 14, True),
                ((5,)*4, 1, 14, True), ((6,)*4, 1, 14, True),
                ((1, 1, 1, 0), 1, 14, False), ((7,)*4, 1, 14, False),
                ((255,)*4, 1, 14, False), ((6,)*4, 0, 14, False), ((1,)*4, 1, 15, False)):
            with self.subTest(counts=counts, confirmed=confirmed, b_priority=b_priority):
                with (self.root / "dev/mtd3").open("r+b") as misc:
                    for i, count in enumerate(counts):
                        misc.seek(i * 262144 + 2057)
                        misc.write(bytes((count, confirmed, 0, b_priority)))
                path = self.root / "dev/mtd3"
                before = path.read_bytes()
                result = (0, "") if accepted else (1, "control")
                output = self.invoke("boot-count", *result)
                self.assertEqual(output, f"slot=a confirmed=1 copies=4 count={counts[0]}\n"
                                 if accepted else "")
                if accepted and counts[0] >= 5:
                    result = (1, "boot-count-limit")
                self.invoke("check", *result)
                self.assertEqual(path.read_bytes(), before)

    def test_reconstructed_control(self):
        path = self.root / "dev/mtd3"
        for count, tail in [*((n, 255) for n in range(8)), (0, 254)]:
            with self.subTest(count=count, tail=tail):
                record = bytes.fromhex(f"00414230ffffffff0f{count:02x}010000000100")
                with path.open("r+b") as misc:
                    for i in range(4):
                        misc.seek(i * 262144 + 2048)
                        misc.write(record + b"\xff" * 15 + bytes([tail]))
                before = path.read_bytes()
                if count > 6 or tail != 255:
                    self.invoke("boot-count", 1, "control")
                    self.invoke("check", 1, "control")
                else:
                    self.assertIn(f"count={count}\n", self.invoke("boot-count", 0, ""))
                    self.invoke("check", *((0, "") if count <= 4 else (1, "boot-count-limit")))
                self.assertEqual(path.read_bytes(), before)

    def test_control_mirror_tail(self):
        path = self.root / "dev/mtd3"
        lock = self.root / "tmp/rg500l-full"
        lock.rename(self.root / "tmp/parked")
        with path.open("r+b") as misc:
            for i in range(4):
                misc.seek(i * 262144 + 2048 + 16)
                misc.write(bytes(range(16)))
        self.invoke("check-download", 0)
        for i in range(4):
            offset = i * 262144 + 2048 + (16 if i % 2 else 31)
            with path.open("r+b") as misc:
                misc.seek(offset)
                misc.write(b"\xff")
            before = path.read_bytes()
            self.assertEqual(self.invoke("boot-count", 1, "control"), "")
            self.invoke("check-download", 1, "control")
            self.assertEqual(path.read_bytes(), before)
            with path.open("r+b") as misc:
                misc.seek(offset)
                misc.write(bytes([0 if i % 2 else 15]))

    def test_reboot_budget_and_ram_recheck(self):
        path = self.root / "dev/mtd3"
        lock = self.root / "tmp/rg500l-full"
        self.invoke("check-download", 1, "unexpected-file")
        lock.rename(self.root / "tmp/parked")
        for count in (3, 4, 5, 6):
            with path.open("r+b") as misc:
                for i in range(4):
                    misc.seek(i * 262144 + 2057)
                    misc.write(bytes([count]))
            expected = (0, "") if count == 3 else (1, "boot-count-limit")
            self.invoke("check-download", *expected)
        (self.root / "tmp/parked").rename(lock)
        self.invoke("prepare", 1, "boot-count-limit")
        (lock / "image.bin").unlink(missing_ok=True)
        with path.open("r+b") as misc:
            for i in range(4):
                misc.seek(i * 262144 + 2057)
                misc.write(b"\x04")
        self.ram()
        with path.open("r+b") as misc:
            for i in range(4):
                misc.seek(i * 262144 + 2057)
                misc.write(b"\x05")
        before = path.read_bytes()
        self.invoke("write", 1, "boot-count-limit")
        self.assertEqual(path.read_bytes(), before)

    def test_count_requires_clean_read(self):
        self.source.unlink()
        self.assertEqual(self.invoke("boot-count", 1, "raw-ecc", RG_ECC="1"), "")
        with (self.root / "dev/mtd3").open("r+b") as sample:
            sample.truncate(3 * 262144 + 2048 + 15)
        self.assertEqual(self.invoke("boot-count", 1, "raw-geometry"), "")

    def test_native(self):
        self.invoke("check", 0)
        self.invoke("check", 1, "raw-ecc", RG_ECC="1")
        self.invoke("check", 1, "dev-number", RG_SWAP="1")
        self.invoke("check", 1, "capacity", RG_TOO_LARGE="1")
        self.ram()
        self.invoke("write", 76)
        self.dt(self.chosen + "root-sha256", "c"*64)
        self.invoke("write", 1, "identity")
        self.dt(self.chosen + "root-sha256", "b"*64)
        with (self.root / "dev/mtd3").open("r+b") as misc:
            for i in range(4):
                misc.seek(i * 262144 + 2048 + 10)
                misc.write(b"\0")
                misc.flush()
                self.invoke("write", 1, "control")
                misc.seek(i * 262144 + 2048 + 10)
                misc.write(b"\1")

    def test_bridge(self):
        self.dt(self.chosen + "action", "aonly-bridge")
        self.invoke("check", 1, "rom")
        self.put("dev/loop0", "")
        self.put("sys/class/block/loop0/ro", 1)
        self.put("sys/class/block/loop0/loop/autoclear", 1)
        path = self.root / "proc/mounts"
        path.write_text(path.read_text().replace("ubiblock0_0", "loop0"))
        self.invoke("check", 1, "rom-device")
        self.invoke("prepare", 0, RG_LOOP="1")
        self.put("proc/mounts", "tmpfs /tmp tmpfs rw,x 0 0\ntmpfs / tmpfs rw,x 0 0")
        self.invoke("write", 76)

    def test_rejection(self):
        for key, value, reason in (("action", "trial", "action"), ("root-lebs", "030", "dt-count"),
                                   ("data-lebs", "909", "current-volumes"),
                                   ("layout-sha256", "a"*64, "layout"),
                                   ("kernel-sha256", "A"*64, "dt-hash")):
            path = self.root / (self.chosen + key)
            original = path.read_bytes()
            self.dt(self.chosen + key, value)
            self.invoke("check", 1, reason)
            path.write_bytes(original)
        for arg in ("bootslot=b", "bootslot=a", "rgtest=full", "ubi.mtd=0", "rdinit=/test"):
            self.put("proc/cmdline", "bootslot=a " + arg)
            self.invoke("check", 1, "slot" if arg.startswith("bootslot") else "cmdline")
        self.put("proc/cmdline", "bootslot=a")
        self.put("sys/class/block/ubiblock0_0/dev", "251:0")
        self.invoke("check", 1, "ubiblock-device")
        self.put("sys/class/block/ubiblock0_0/dev", "250:0")
        self.put("sys/class/mtd/mtd3/flags", 1024)
        self.invoke("check", 1, "mtd-geometry")
        self.dt("proc/device-tree/compatible", "linux,dummy-virt")
        self.invoke("check", 1, "board")


class ModelAdmission(GuardCase):
    policy = '#define RG_MODEL_PROFILE "management"\n#define RG_MODEL_VERSION 2\n'

    def test_model_transaction(self):
        for port in ("usb0", "host"):
            (self.root / "rom/etc/rg500l" / port).unlink()
        marker = "rom/etc/rg500l/model"
        for value in ("management\ngeneric\n1", "management\nunknown\n2", "cellular\ngeneric\n2"):
            self.put(marker, value)
            self.invoke("check", 1)
        self.put(marker, "management\nmigrate\n2")
        self.invoke("check", 0)
        self.put(marker, "management\ngeneric\n2")
        self.ram()
        (self.root / marker).unlink()
        (self.root / self.lock / "unit").write_bytes(b"0" * 64)
        self.invoke("write", 1, "identity")


class Admission(GuardCase):
    def test_threshold_and_read_only(self):
        before = set(self.root.rglob("*"))
        digest = self.invoke("check", 0)
        self.assertEqual(digest.strip(), fullimage.sha(self.source.read_bytes()))
        self.assertEqual(set(self.root.rglob("*")), before)
        self.invoke("check", 1, "capacity", RG_TOO_LARGE="1")
        self.invoke("check", 1, "raw-bad-block", RG_BAD_BLOCK="1")
        self.ram()
        self.invoke("write", 76)

    def test_preflight(self):
        for path, value, reason in (
                ("proc/device-tree/model", "other", "identity"),
                ("sys/class/mtd/mtd1/flags", 0, "mtd-geometry"),
                ("sys/class/mtd/mtd0/ecc_failures", 1, "ecc"),
                ("sys/class/ubi/ubi0_0/upd_marker", 1, "volume"),
                ("sys/class/ubi/ubi0/volumes_count", 3, "ubi"),
                ("proc/meminfo", "MemAvailable: 30 kB", "memory")):
            original = (self.root / path).read_bytes()
            self.put(path, value)
            self.invoke("prepare", 1, reason)
            (self.root / path).write_bytes(original)
            (self.root / self.lock / "image.bin").unlink(missing_ok=True)
        self.source.write_text("another release")
        self.invoke("prepare", 1, "identity")
        self.assertFalse((self.root / self.lock / "state").exists())

    def test_private_mounts(self):
        self.ram()
        self.put("proc/39/ns/mnt", "other")
        self.invoke("write", 1, "namespace-busy")
        dev = "12 10 0:4 / / rw - devtmpfs devtmpfs rw"
        for mounts in (dev + "\n13 12 0:8 / /bin/sh ro - overlay overlay ro",
                       "13 12 0:8 / / ro - squashfs /dev/ubiblock0_0 ro",
                       "13 12 0:8 / / rw - ubifs /dev/ubi0_1 rw"):
            self.put("proc/39/mountinfo", mounts)
            self.invoke("write", 1, "namespace-busy")
        self.put("proc/39/mountinfo", dev)
        self.invoke("write", 76)
    def test_ram_recheck(self):
        self.ram()
        for path, value, reason in (
                ("proc/mounts", "tmpfs / tmpfs rw,x 0 0\nubi /overlay ubifs rw,x 0 0", "busy"),
                ("proc/1/comm", "procd", "identity"),
                ("proc/sys/kernel/random/boot_id", "2" * 36, "identity"),
                ("tmp/sysupgrade.tgz", "changed", "identity"),
                (self.lock + "image.bin", "changed", "identity")):
            original = (self.root / path).read_bytes()
            self.put(path, value)
            self.invoke("write", 1, reason)
            (self.root / path).write_bytes(original)
