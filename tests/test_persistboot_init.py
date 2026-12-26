"""Offline guards for the A-slot persistence trial init. No QEMU, MTD or board.

Both firmware variants are cross-compiled with the flags the trial image uses.
The pure policy core is also compiled for the host and exercised through the
same functions the firmware calls, including the seed-site layout tables.
"""
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
import zlib

from firmware import TOP, WORK

WORK.mkdir(parents=True, exist_ok=True)

SRC = TOP / "firmware/nand/persistboot.c"
ROOT_BYTES = 24 * 253952
TABLE_RECORD = 172
TABLE_RECORDS = 128
TABLE_USED = TABLE_RECORDS * TABLE_RECORD
TABLE_IO = 24576
LAYOUT = 0x7FFFEFFF
TABLE_OK, TABLE_UNINITIALIZED, TABLE_BAD = 0, 1, 2
DIGEST = hashlib.sha256(bytes(ROOT_BYTES)).hexdigest()

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { TABLE_IO = 24576 };

extern int overlay_cmdline_physical(const char *cmd);
extern uint32_t overlay_crc32(const unsigned char *data, size_t length);
extern int overlay_digest_hex(const unsigned char digest[32], const char *hex);
extern int overlay_model_marker(const char *text, size_t length);
extern int overlay_vid_ok(const unsigned char vid[64]);
extern int overlay_vid_data(const unsigned char vid[64]);
extern int overlay_vid_layout(const unsigned char vid[64], uint64_t *sqnum);
extern int overlay_table_state(const unsigned char *leb);
extern int overlay_layout_scan(unsigned peb, const unsigned char vid[64],
                               const unsigned char *leb,
                               unsigned char best[2][TABLE_IO],
                               uint64_t newest[2], int found[2], int state[2],
                               int *conflict);
extern int overlay_layout_verdict(const unsigned char best[2][TABLE_IO],
                                  const int found[2], const int state[2],
                                  int conflict);

static int load(const char *path, unsigned char *out, size_t size)
{
    FILE *file = fopen(path, "rb");
    size_t got;
    int extra;

    if (!file)
        return 0;
    got = fread(out, 1, size, file);
    extra = fgetc(file);
    fclose(file);
    return got == size && extra == EOF;
}

static size_t load_all(const char *path, unsigned char *out, size_t size)
{
    FILE *file = fopen(path, "rb");
    size_t got;

    if (!file)
        return (size_t)-1;
    got = fread(out, 1, size, file);
    if (got == size && fgetc(file) != EOF)
        got = (size_t)-1;
    fclose(file);
    return got;
}

int main(int argc, char **argv)
{
    static unsigned char buffer[1 << 20];
    static unsigned char leb[TABLE_IO];
    static unsigned char best[2][TABLE_IO];
    unsigned char vid[64];
    uint64_t newest[2] = {0, 0};
    uint64_t sequence = 0;
    int found[2] = {0, 0}, state[2] = {2, 2}, conflict = 0;
    int bad = 0;
    size_t length;

    if (argc < 3)
        return 2;
    if (!strcmp(argv[1], "cmdline-physical")) {
        printf("%d\n", overlay_cmdline_physical(argv[2]));
    } else if (!strcmp(argv[1], "crc")) {
        length = load_all(argv[2], buffer, sizeof(buffer));
        if (length == (size_t)-1)
            return 3;
        printf("%08x\n", overlay_crc32(buffer, length));
    } else if (!strcmp(argv[1], "digest")) {
        if (argc < 4 || !load(argv[2], buffer, 32))
            return 3;
        printf("%d\n", overlay_digest_hex(buffer, argv[3]));
    } else if (!strcmp(argv[1], "marker")) {
        length = load_all(argv[2], buffer, sizeof(buffer));
        if (length == (size_t)-1)
            return 3;
        printf("%d\n", overlay_model_marker((const char *)buffer, length));
    } else if (!strcmp(argv[1], "vid")) {
        int layout;

        if (!load(argv[2], vid, sizeof(vid)))
            return 3;
        layout = overlay_vid_layout(vid, &sequence);
        printf("%d %d %d %llu\n", overlay_vid_ok(vid), overlay_vid_data(vid),
               layout, (unsigned long long)sequence);
    } else if (!strcmp(argv[1], "table")) {
        if (!load(argv[2], leb, sizeof(leb)))
            return 3;
        printf("%d\n", overlay_table_state(leb));
    } else if (!strcmp(argv[1], "layout")) {
        FILE *file = fopen(argv[2], "rb");

        if (!file)
            return 3;
        for (;;) {
            uint32_t peb;
            size_t n = fread(&peb, 1, sizeof(peb), file);

            if (!n)
                break;
            if (n != sizeof(peb) ||
                fread(vid, 1, sizeof(vid), file) != sizeof(vid) ||
                fread(leb, 1, sizeof(leb), file) != sizeof(leb)) {
                fclose(file);
                return 3;
            }
            if (overlay_layout_scan(peb, vid, leb, best, newest, found,
                                    state, &conflict) == 2) {
                bad = 1;
                break;
            }
        }
        fclose(file);
        printf("%d\n", bad ? 2 :
               overlay_layout_verdict(best, found, state, conflict));
    } else {
        return 2;
    }
    return 0;
}
"""


def elf(binary):
    """Return (type, machine, has_interp) for the static executable check."""
    assert binary[:4] == b"\x7fELF" and binary[4:6] == b"\x02\x01"
    phoff = struct.unpack_from("<Q", binary, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", binary, 54)
    return (struct.unpack_from("<H", binary, 16)[0],
            struct.unpack_from("<H", binary, 18)[0],
            any(struct.unpack_from("<I", binary, at)[0] == 3
                for at in range(phoff, phoff + phentsize * phnum, phentsize)))


def toolchain():
    staging = TOP / "work/firmware/openwrt/staging_dir"
    compilers = sorted(staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc"))
    user = staging / "target-aarch64_cortex-a53_musl/usr"
    if not compilers or not (user / "include/mbedtls/sha256.h").is_file():
        return None
    return compilers[0], user


@unittest.skipUnless(toolchain(), "needs the OpenWrt toolchain and libmbedcrypto")
class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cc, cls.user = toolchain()
        cls.staging = TOP / "work/firmware/openwrt/staging_dir"

    def build(self, slot):
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            binary = Path(directory) / "init"
            flags = ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os",
                     "-static", "-s", "-I", str(self.user / "include"),
                     *release_defines(slot), "-DRG_AB_PID1"]
            subprocess.run(
                [str(self.cc), *flags, f'-DROOT_DIGEST="{DIGEST}"',
                 f"-DROOT_BYTES={ROOT_BYTES}", str(SRC),
                 "-L", str(self.user / "lib"), "-lmbedcrypto", "-o", str(binary)],
                check=True, env={**os.environ,
                                 "STAGING_DIR": str(self.staging)})
            return binary.read_bytes()

    def test_static_aarch64_pair(self):
        for slot in "ab":
            with self.subTest(slot=slot):
                self.assertEqual(elf(self.build(slot)), (2, 183, False))


@unittest.skipUnless(shutil.which("cc"), "needs a host C compiler")
class Policy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(dir=WORK)
        cls.path = Path(cls.folder.name)
        source = cls.path / "harness.c"
        source.write_text(HARNESS)
        cls.binary = cls.path / "policy"
        subprocess.run(
            ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os",
             "-DPERSIST_HOST_POLICY", *release_defines("a"),
             f'-DROOT_DIGEST="{DIGEST}"',
             f"-DROOT_BYTES={ROOT_BYTES}", str(SRC), str(source),
             "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_tool(self, *args):
        return subprocess.check_output([self.binary, *args], text=True).strip()

    def put(self, name, data):
        path = self.path / name
        path.write_bytes(data)
        return path

    def cmdline(self, kind, text):
        return int(self.run_tool("cmdline-" + kind, text))

    def table(self, data, pad=b"\xff"):
        self.assertEqual(len(data), TABLE_USED)
        return self.put("table", data + pad * (TABLE_IO - TABLE_USED))

    def test_physical_cmdline_requires_one_bootslot_a(self):
        for text in ("bootslot=a", "console=ttyS0 bootslot=a foo=bar",
                     "console=ttyS0,921600n1 bootslot=a ramoops.ftrace_size=4096"):
            with self.subTest(text=text):
                self.assertEqual(self.cmdline("physical", text), 1)
        for text in ("", "bootslot=b", "bootslot=a bootslot=a",
                     "bootslot=ab", "bootslot=a bootslot=b",
                     "ubi.mtd=29 bootslot=a", "bootslot=a ubi.block=0,0",
                     "bootslot=a rgtest=verify", "bootslot=a mtdparts=x",
                     "bootslot=a init=/bin/sh", "bootslot=a rdinit=/persist",
                     "xbootslot=a", "nobootslot=a"):
            with self.subTest(text=text):
                self.assertEqual(self.cmdline("physical", text), 0)

    def test_crc_matches_zlib(self):
        vectors = [b"", b"123456789", bytes(range(60)),
                   bytes((i * 37 + 11) & 0xff for i in range(256))]
        for index, value in enumerate(vectors):
            with self.subTest(index=index):
                path = self.put(f"crc-{index}", value)
                crc = int(self.run_tool("crc", str(path)), 16)
                self.assertEqual(crc, zlib.crc32(value))
                self.assertEqual(crc ^ 0xFFFFFFFF, ubi_crc(value))

    def test_digest_is_exact_lowercase_hex(self):
        digest = bytes(range(32))
        path = self.put("digest", digest)
        good = bytes(digest).hex()
        self.assertEqual(int(self.run_tool("digest", str(path), good)), 1)
        self.assertEqual(int(self.run_tool("digest", str(path), good.upper())), 0)
        for bad in (good[:-1], good + "0", good[:-2] + "zz",
                    good[:62] + ("00" if good[62:] != "00" else "11")):
            with self.subTest(bad=bad):
                self.assertEqual(int(self.run_tool("digest", str(path), bad)), 0)

    def test_release_marker_is_exactly_model_eight(self):
        for text, expected in ((b"cellular\ngeneric\n8\n", 1),
                               (b"cellular\ngeneric\n8", 0),
                               (b"cellular\ngeneric\n7\n", 0),
                               (b"cellular\ngeneric\n8\n\n", 0),
                               (b"", 0), (b"RAM\n", 0)):
            with self.subTest(text=text):
                path = self.put("marker", text)
                self.assertEqual(int(self.run_tool("marker", str(path))), expected)

    def test_vid_header_crc_and_volume(self):
        data = self.put("vid-data", mock_vid(1, 3, sqnum=9))
        self.assertEqual(self.run_tool("vid", str(data)), "1 1 0 0")
        layout = self.put("vid-layout", mock_vid(LAYOUT, 1, sqnum=7))
        self.assertEqual(self.run_tool("vid", str(layout)), "1 0 1 7")
        corrupt = bytearray(mock_vid(1, 0))
        corrupt[60] ^= 1
        self.assertEqual(self.run_tool("vid", str(self.put("vid-bad", corrupt))),
                         "0 0 0 0")
        wrong = bytearray(mock_vid(1, 0))
        wrong[0] = ord("X")
        self.assertEqual(self.run_tool("vid", str(self.put("vid-magic", wrong))),
                         "0 0 0 0")

    def test_current_table_shape(self):
        cases = (
            (current_table(), "0"),
            (initial_table(), "1"),
            (volume_table(5, data_flags=0), "1"),
            (current_table(data_flags=1), "1"),
            (current_table(data_updating=1), "1"),
            (volume_table(917), "1"),
            (volume_table(24, root=23), "2"),
            (current_table(root_updating=1), "2"),
            (current_table(root_flags=1), "2"),
            (table_with_extra(), "2"),
            (broken_record_crc(), "2"),
        )
        for data, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.run_tool("table", str(self.table(data))),
                                 expected)
        self.assertEqual(
            self.run_tool("table", str(self.table(current_table(), pad=b"\x00"))),
            "0")

    def test_seed_site_tables_pass_before_probe_marker(self):
        new = current_table()
        entries = [
            (26, copied_vid(0, new, sqnum=1), new),
            (27, copied_vid(1, new, sqnum=2), new),
        ]
        self.assertEqual(self.layout(entries), TABLE_OK)

    def test_uninitialized_and_malformed_layouts_are_rejected(self):
        old, new = initial_table(), current_table()
        cases = {
            # The retired static installer copies (no copy flag, sequence 0)
            # are no longer current and never authenticate.
            "only-static": [(0, mock_vid(LAYOUT, 0, data_size=0), new),
                            (1, mock_vid(LAYOUT, 1, data_size=0), new)],
            "missing-copy": [(26, copied_vid(0, new, sqnum=1), new)],
            "bad-data-crc": [(26, copied_vid(0, new, sqnum=1, crc=1), new),
                             (27, copied_vid(1, new, sqnum=2), new)],
            "bad-size": [(26, mock_vid(LAYOUT, 0, copy=1, data_size=0,
                                       sqnum=1, data_crc=record_crc(new)), new),
                         (27, copied_vid(1, new, sqnum=2), new)],
            "zero-sequence": [(26, copied_vid(0, new, sqnum=0), new),
                              (27, copied_vid(1, new, sqnum=2), new)],
            "same-leb-conflict": [(26, copied_vid(0, new, sqnum=1), new),
                                  (30, copied_vid(0, new, sqnum=1), new),
                                  (27, copied_vid(1, new, sqnum=2), new)],
            "copies-disagree": [(26, copied_vid(0, new, sqnum=1), new),
                                (27, copied_vid(1, new, sqnum=2, pad=b"\x00"),
                                 padded(new, b"\x00"))],
            "uninitialized-newest": [(26, copied_vid(0, new, sqnum=1), new),
                                     (27, copied_vid(1, old, sqnum=2), old)],
        }
        expected = {
            "only-static": TABLE_BAD,
            "missing-copy": TABLE_BAD,
            "bad-data-crc": TABLE_BAD,
            "bad-size": TABLE_BAD,
            "zero-sequence": TABLE_BAD,
            "same-leb-conflict": TABLE_BAD,
            "copies-disagree": TABLE_BAD,
            "uninitialized-newest": TABLE_BAD,
        }
        for name, entries in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.layout(entries), expected[name])
        # A damaged lower sequence copy is never skipped silently.
        broken = bytearray(copied_vid(0, new, sqnum=1))
        broken[32] ^= 1
        self.assertEqual(self.layout([
            (26, bytes(broken), new),
            (27, copied_vid(1, new, sqnum=2), new),
        ]), TABLE_BAD)

    def test_real_expanded_layout_copies_pass(self):
        for name in ("verify",):
            path = TOP / "work/firmware/log/ubi-1" / name / "mtd29"
            if not path.is_file():
                self.skipTest("no local expanded ubi-1 snapshot")
            raw = path.read_bytes()
            entries = []
            for peb in range(1024):
                vid = raw[peb * 262144 + 4096:peb * 262144 + 4160]
                if (vid[:6] == b"UBI!\x01\x01" and vid[6] == 1
                        and ubi_crc(vid[:60]) == struct.unpack(">I", vid[60:64])[0]
                        and struct.unpack(">I", vid[8:12])[0] == LAYOUT):
                    body = raw[peb * 262144 + 8192:
                               peb * 262144 + 8192 + TABLE_IO]
                    entries.append((peb, vid, body))
            with self.subTest(name=name):
                self.assertEqual(self.layout(entries), TABLE_OK)

    def test_equal_sequence_across_layout_lebs_is_not_a_conflict(self):
        new = current_table()
        self.assertEqual(self.layout([
            (26, copied_vid(0, new, sqnum=3), new),
            (27, copied_vid(1, new, sqnum=3), new),
        ]), TABLE_OK)

    def test_newest_copy_wins_over_retired_table(self):
        new = current_table()
        self.assertEqual(self.layout([
            (8, copied_vid(0, new, sqnum=1), new),
            (26, copied_vid(0, new, sqnum=5), new),
            (9, copied_vid(1, new, sqnum=2), new),
            (27, copied_vid(1, new, sqnum=6), new),
        ]), TABLE_OK)

    def layout(self, entries):
        data = bytearray()
        for peb, vid, leb in entries:
            body = padded(leb)
            data += struct.pack("<I", peb) + vid + body
        return int(self.run_tool("layout", str(self.put("layout", bytes(data)))))


# Run the real patched PID 1 over disposable files. Only privileged kernel
# operations are emulated. The hash check, bind inode check, descriptor handoff
# and exec of the observer in the new root run as ordinary host operations.
MED_SYS = r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/watchdog.h>
#include <mtd/ubi-user.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

static int attached, data_ro, root_ro, hook_ro;
static int scenario(const char *name) { return !strcmp(getenv("SCENARIO"), name); }
pid_t __wrap_getpid(void) { return scenario("non-init") ? 2 : 1; }
void __wrap_sync(void) {}
int __wrap_reboot(int cmd) { (void)cmd; return -1; }

int __wrap_mount(const char *source, const char *dest, const char *type,
                 unsigned long flags, const void *data)
{
    (void)data;
    if (type && !strcmp(type, "ubifs"))
        data_ro = !strcmp(source, "ubi0:rootfs_data") && !strcmp(dest, "./data") && flags == MS_RDONLY;
    else if (type && !strcmp(type, "squashfs"))
        root_ro = !strcmp(source, "./dev/ubiblock0_0") && !strcmp(dest, "./new") &&
                  flags == (MS_RDONLY | MS_NODEV);
    else if (flags == MS_BIND) {
        assert(!strcmp(dest, "./new/lib/preinit/02_default_set_state"));
        if (scenario("bind-error"))
            return -1;
        assert(!unlink(dest) && !link(source, dest));
    } else if (flags == (MS_BIND | MS_REMOUNT | MS_RDONLY)) {
        hook_ro = 1;
        if (scenario("late-ecc")) {
            int fd = open("./sys/class/mtd/mtd3/ecc_failures", O_WRONLY);
            assert(fd >= 0 && write(fd, "1", 1) == 1 && !close(fd));
        }
    } else
        assert(type && (!strcmp(type, "devtmpfs") || !strcmp(type, "proc") || !strcmp(type, "sysfs")));
    return 0;
}
int __wrap_statvfs(const char *path, struct statvfs *fs)
{
    memset(fs, 0, sizeof(*fs));
    if (!strcmp(path, "./new")) fs->f_flag = root_ro ? ST_RDONLY : 0;
    else if (!strcmp(path, "./data")) fs->f_flag = data_ro ? ST_RDONLY : 0;
    else {
        assert(!strcmp(path, "./new/lib/preinit/02_default_set_state"));
        fs->f_flag = hook_ro ? ST_RDONLY : 0;
    }
    return 0;
}
int __wrap_umount(const char *path)
{
    if (!strcmp(path, "./data")) data_ro = 0;
    else assert(!strcmp(path, "./proc") || !strcmp(path, "./sys"));
    return 0;
}
int __wrap_umount2(const char *path, int flags)
{
    assert(!strcmp(path, "./dev") && flags == MNT_DETACH);
    return 0;
}
int __real_access(const char *, int);
int __wrap_access(const char *path, int mode)
{
    if (!attached && !strcmp(path, "./sys/class/ubi/ubi0")) {
        errno = ENOENT;
        return -1;
    }
    return __real_access(path, mode);
}
int __wrap_ioctl(int fd, unsigned long req, ...)
{
    (void)fd;
    va_list args;
    va_start(args, req);
    if (req == WDIOC_GETTIMEOUT) *va_arg(args, int *) = 31;
    else if (req == UBI_IOCATT) {
        struct ubi_attach_req *attach = va_arg(args, struct ubi_attach_req *);
        assert(!attached && attach->mtd_num == 29 && attach->max_beb_per1024 == 20);
        attached = 1;
    } else assert(req == UBI_IOCVOLCRBLK && attached);
    va_end(args);
    return 0;
}
ssize_t __real_write(int, const void *, size_t);
ssize_t __wrap_write(int fd, const void *buf, size_t size)
{
    struct stat attr, current;
    if (!stat("./sys/kernel/rg500l_med_start", &attr) && !fstat(fd, &current) &&
        attr.st_dev == current.st_dev && attr.st_ino == current.st_ino) {
        int record = open("requests", O_WRONLY | O_CREAT | O_APPEND, 0600);
        assert(record >= 0 && __real_write(record, buf, size) == (ssize_t)size && !close(record));
        if (scenario("short-write"))
            return 0;
    }
    return __real_write(fd, buf, size);
}
"""


@unittest.skipUnless(shutil.which("cc"), "needs a host C compiler")
class ResidentAdmission(unittest.TestCase):
    def test_authenticated_root_and_watchdog_handoff(self):
        from firmware import abbuild, abrelease, mtdpolicy, ubi

        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def put(path, value=b""):
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(value if isinstance(value, bytes) else str(value).encode())
            return dest

        source = root / "persistboot.c"
        shutil.copyfile(SRC, source)
        subprocess.run(["patch", "--silent", "--batch", "--fuzz=0", "-p1", "-i",
                        abbuild.NAND / "persistboot-med.patch"], cwd=root, check=True)
        # Relocate absolute paths into the fixture, including sha256sum's input.
        source.write_text(source.read_text().replace('"/', '"./').replace('"  /dev/', '"  ./dev/'))
        shim = put("kernel.c", MED_SYS)
        calls = ("getpid", "mount", "umount", "umount2", "statvfs", "ioctl", "access", "write", "sync", "reboot")
        subprocess.run(["cc", "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-DRG_AB_PID1",
                        *release_defines("a", serial=39), f'-DROOT_DIGEST="{DIGEST}"',
                        f"-DROOT_BYTES={ROOT_BYTES}", source, shim,
                        *(f"-Wl,--wrap={call}" for call in calls), "-o", root / "pid1"], check=True)
        for i, (name, start, size, writable) in enumerate(mtdpolicy.release_policy("a", serial=39)):
            for key, value in dict(name=name, offset=start, size=size, flags=1024 if writable else 0).items():
                put(f"sys/class/mtd/mtd{i}/{key}", value)
        for key, value in dict(erasesize=ubi.PEB, writesize=4096, oobsize=256,
                               ecc_step_size=512, ecc_strength=12).items():
            put("sys/class/mtd/mtd29/" + key, value)
        for dev in (3, 29):
            for key in ("ecc_failures", "corrected_bits", "bad_blocks"):
                put(f"sys/class/mtd/mtd{dev}/{key}", 0)
        for key, value in dict(mtd_num=29, ro_mode=0, eraseblock_size=ubi.LEB, min_io_size=4096,
                               reserved_for_bad=80, bad_peb_count=0, volumes_count=2,
                               avail_eraseblocks=0, total_eraseblocks=1024).items():
            put("sys/class/ubi/ubi0/" + key, value)
        for i, (name, blocks) in enumerate((("rootfs", 24), ("rootfs_data", 916))):
            for key, value in dict(name=name, reserved_ebs=blocks, type="dynamic", alignment=1,
                                   usable_eb_size=ubi.LEB, corrupted=0, upd_marker=0,
                                   data_bytes=blocks * ubi.LEB).items():
                put(f"sys/class/ubi/ubi0_{i}/{key}", value)
        for path in ("dev/kmsg", "dev/watchdog0", "dev/ubi_ctrl", "dev/ubi0_1", "dev/ubiblock0_0",
                     "proc/mounts", "new/lib/preinit/02_default_set_state", "resident-preinit",
                     "proc/device-tree/nfi@11005000/nand@0/rg500l,ab-a"):
            put(path, "\n")
        (root / "data").mkdir()
        for key, value in {"timeout": 31, "state": "active",
                           "device/of_node/compatible": "mediatek,mt6880-wdt"}.items():
            put("sys/class/watchdog/watchdog0/" + key, value)
        chosen = "proc/device-tree/chosen/rg500l,"
        for key, value in {"action": b"ab-a\0", "med-resident": b"", "root-sha256": DIGEST,
                           "root-lebs": 24, "data-lebs": 916}.items():
            put(chosen + key, value)
        put("proc/device-tree/model", "MediaTek evb6890v1_64_cpe")
        put("proc/device-tree/compatible", "cyber,rg500l-eu-aa")
        put("proc/cmdline", "bootslot=a")
        put("new/etc/rg500l/model", abrelease.MODEL)
        release = abrelease.marker(39, "0" * 32, "a")
        put("new/etc/rg500l/release", release)
        put("new/sbin/mount_root").chmod(0o755)
        put("bin/busybox", """#!/bin/sh
case "$1" in
    sha256sum) shift; exec sha256sum "$@" ;;
    switch_root) [ "$2 $3" = "./new ./sbin/init" ] && exec ./new/sbin/init ;;
esac
exit 61
""").chmod(0o755)
        put("new/sbin/init", """#!/bin/sh
[ -n "$WDTFD" ] && [ "/proc/$$/fd/$WDTFD" -ef ./dev/watchdog0 ] &&
    [ ./resident-preinit -ef ./new/lib/preinit/02_default_set_state ] &&
    [ "$(cat ./sys/kernel/rg500l_med_start)" = 1 ] && echo ready > booted
""").chmod(0o755)
        with put("dev/mtd3ro").open("wb") as f:
            for i in range(4):
                f.seek(ubi.PEB * i + 2048)
                f.write(bytes.fromhex("00414230ffffffff0f0001000e000100") + bytes(16))
        with put("dev/ubi0_0").open("wb") as f:
            f.truncate(ROOT_BYTES)
        endpoint = "sys/kernel/rg500l_med_start"
        for scenario in ("non-init", "no-marker", "valued-marker", "trial", "wrong-action",
                         "pending-overlay", "bad-root", "wrong-release", "bind-error", "late-ecc",
                         "missing-endpoint", "short-write", "success"):
            with self.subTest(scenario=scenario):
                for artifact in ("booted", "requests", "data/root.sha256", "data/.rg500l-ubi-probe",
                                 chosen + "med-trial"):
                    (root / artifact).unlink(missing_ok=True)
                put("sys/class/mtd/mtd3/ecc_failures", 0)
                put(chosen + "action", b"ab-a\0med-peer\0" if scenario == "wrong-action" else b"ab-a\0")
                put(chosen + "med-resident", b"x" if scenario == "valued-marker" else b"")
                if scenario == "no-marker":
                    (root / (chosen + "med-resident")).unlink()
                if scenario == "trial":
                    put(chosen + "med-trial")
                if scenario == "pending-overlay":
                    put("data/.rg500l-ubi-probe")
                with (root / "dev/ubi0_0").open("r+b") as f:
                    f.write(b"!" if scenario == "bad-root" else b"\0")
                put("new/etc/rg500l/release", b"wrong" if scenario == "wrong-release" else release)
                watchdog = put("dev/watchdog0")
                attr = put(endpoint)
                if scenario == "missing-endpoint":
                    attr.unlink()
                run = subprocess.run(["./pid1"], cwd=root, env={**os.environ, "SCENARIO": scenario},
                                     capture_output=True, timeout=3)
                admitted = scenario in ("short-write", "success")
                requests = root / "requests"
                self.assertEqual(requests.read_bytes() if requests.exists() else b"", b"1" if admitted else b"")
                self.assertEqual(run.returncode, 0 if scenario == "success" else 1, run.stderr)
                self.assertEqual((root / "booted").exists(), scenario == "success")
                if scenario == "success":
                    self.assertEqual(attr.read_bytes(), b"1")
                    self.assertTrue(watchdog.read_bytes() and not any(watchdog.read_bytes()))


def release_defines(slot, *, serial=12):
    """The per-slot build inputs the release initramfs supplies."""
    from firmware import mtdpolicy

    parts = mtdpolicy.release_policy(slot, serial=serial)
    table = ",".join(f'{{"{name}",{start},{size}}}' for name, start, size, _ in parts)
    return [f'-DRG_SLOT="{slot}"', f"-DRG_SLOT_B={int(slot == 'b')}",
            f'-DRG_ACTION="ab-{slot}"',
            f"-DRG_EXPECTED_MASK={mtdpolicy.mask(parts)}",
            f"-DRESIDENT_WRITABLE_MASK={mtdpolicy.mask(parts)}", f"-DRG_PARTS={{{table}}}",
            f'-DRG_RELEASE="{serial}\\n' + "0" * 32 + '\\n' + slot + '\\n"']


def ubi_crc(data):
    return zlib.crc32(data) ^ 0xFFFFFFFF


def padded(table, pad=b"\xff"):
    assert len(table) <= TABLE_IO
    return table + pad * (TABLE_IO - len(table))


def record(size, name, *, flags=0, updating=0, vol_type=1, alignment=1,
           data_pad=0):
    raw = bytearray(TABLE_RECORD)
    struct.pack_into(">IIIBBH", raw, 0, size, alignment, data_pad, vol_type,
                     updating, len(name))
    raw[16:16 + len(name)] = name
    raw[144] = flags
    struct.pack_into(">I", raw, 168, ubi_crc(raw[:168]))
    return bytes(raw)


EMPTY = bytes(168) + struct.pack(">I", ubi_crc(bytes(168)))


def volume_table(data_size, *, data_flags=0, data_updating=0, root=24,
                 root_flags=0, root_updating=0):
    data = bytearray()
    data += record(root, b"rootfs", flags=root_flags, updating=root_updating)
    data += record(data_size, b"rootfs_data", flags=data_flags,
                   updating=data_updating)
    data += EMPTY * (TABLE_RECORDS - 2)
    assert len(data) == TABLE_USED
    return bytes(data)


def initial_table():
    return volume_table(5, data_flags=1)


def current_table(*, data_flags=0, data_updating=0, root_updating=0,
                  root_flags=0):
    return volume_table(916, data_flags=data_flags, data_updating=data_updating,
                        root_updating=root_updating, root_flags=root_flags)


def table_with_extra():
    data = bytearray(current_table())
    data[2 * TABLE_RECORD:3 * TABLE_RECORD] = record(2, b"hidden")
    return bytes(data)


def broken_record_crc():
    data = bytearray(current_table())
    data[168] ^= 1
    return bytes(data)


def record_crc(table):
    return ubi_crc(table)


def mock_vid(volume, lnum, *, copy=0, data_size=0, sqnum=0, data_crc=0,
             compat=5):
    header = bytearray(64)
    struct.pack_into(">IBBBBII4xIIII4xQ12xI", header, 0, 0x55424921, 1, 1,
                     copy, compat, volume, lnum, data_size, 0, 0, data_crc,
                     sqnum, 0)
    struct.pack_into(">I", header, 60, ubi_crc(header[:60]))
    return bytes(header)


def copied_vid(lnum, table, *, sqnum, crc=None, pad=b"\xff"):
    body = padded(table, pad)
    return mock_vid(LAYOUT, lnum, copy=1, data_size=TABLE_IO, sqnum=sqnum,
                    data_crc=ubi_crc(body) if crc is None else crc)


if __name__ == "__main__":
    unittest.main()
