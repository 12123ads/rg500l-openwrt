"""Exercise the peer's physical write policy, reset interlocks and RAM-only root."""
import gzip
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from firmware import TOP, WORK, abbuild, image, ubi
from firmware.experiments import med_peer_kernel as peer
from firmware.sim import abcycle
from tests.test_dpmaif_tx import definition


def patched(directory, original, name, patch):
    """Apply one real file delta without modifying the prepared native cache."""
    text = patch.read_text()
    first = text.index("--- a/" + name + "\n")
    last = text.find("\n--- a/", first + 1)
    path = directory / Path(name).name
    shutil.copyfile(original, path)
    subprocess.run(["patch", "--batch", "--fuzz=0", str(path)],
                   input=text[first:last + 1 if last >= 0 else None], text=True,
                   stdout=subprocess.DEVNULL, check=True)
    return path.read_text()


def compile_c(directory, name, source):
    path = directory / (name + ".c")
    path.write_text(source)
    binary = directory / name
    subprocess.run(["cc", "-Wall", "-Werror", "-O1", "-I", directory, path, "-o", binary], check=True)
    return binary


class PeerKernel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.native = image.kernel_dir() / "linux-6.18.67"

    def pid1(self):
        return patched(self.path, peer.abbuild.NAND / "persistboot.c", "persistboot.c", peer.PID1_PATCH)

    def test_final_attempt_or_wait_for_power(self):
        model = self.pid1()
        source = r"""
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define emit(...) dprintf(STDOUT_FILENO,__VA_ARGS__)
#define reboot(...) _exit(90)
#define CHECK(x) do { if (!(x)) fail(); } while (0)
#define check_ecc() ((void)0)
enum { PEB = 262144 };
static const char *misc;
static int open_misc(const char *n, int mode) {
    assert(!strcmp(n, "/dev/mtd3ro") && !(mode & O_ACCMODE));
    return open(misc, mode);
}
#define open open_misc
"""
        binary = compile_c(self.path, "admit", source + definition(model, "fail") + "\n" +
                           definition(model, "check_control") +
                           "\nint main(int n,char **v){assert(n==2);misc=v[1];check_control();return 0;}\n")
        final = bytes.fromhex("00414230ffffffff0e0001000f060000") + bytes(range(16))
        path = self.path / "misc"
        for changes in ((), ((0, 13, 5),), ((1, 10, 0),), ((2, 14, 1),), ((3, 31, 255),),
                        tuple((i, 13, 5) for i in range(4)), tuple((i, 14, 1) for i in range(4))):
            with self.subTest(changes=changes):
                with path.open("wb") as f:
                    for i in range(4):
                        record = bytearray(final)
                        for copy, index, value in changes:
                            if i == copy:
                                record[index] = value
                        f.seek(i * 262144 + 2048)
                        f.write(record)
                if not changes:
                    subprocess.run([binary, path], check=True, timeout=2)
                    continue
                child = subprocess.Popen([binary, path], stdout=subprocess.PIPE)
                try:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        child.communicate(timeout=0.15)
                    child.kill()
                    output, _ = child.communicate(timeout=2)
                    self.assertIn(b"waiting for complete power removal", output)
                    self.assertEqual(child.returncode, -signal.SIGKILL)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()

    def test_peer_preinit_accepts_only_the_final_attempt_without_a_timer(self):
        # Relocate the live file interfaces. Run the actual shell hook,
        # including its handoff marker and the check for a background timer.
        for name in ("dev", "sys/class/mtd/mtd3", "proc", "etc/init.d", "etc/sysctl.d",
                     "tmp", "overlay", "rom/lib/rg500l", "rom/usr/sbin", "usr/libexec/rg500l"):
            (self.path / name).mkdir(parents=True, exist_ok=True)
        for key in ("bad_blocks", "corrected_bits", "ecc_failures"):
            (self.path / "sys/class/mtd/mtd3" / key).write_text("0\n")
        for name in ("overlay/deny", "rom/lib/rg500l/download-check", "rom/usr/sbin/rg-ab"):
            (self.path / name).write_text("exit 1\n")
        (self.path / "proc/mounts").write_text(
            "overlay / overlay rw 0 0\n/dev/ubiblock0_0 /rom squashfs ro 0 0\ntmpfs /overlay tmpfs rw 0 0\n")
        hook = peer.PEER_INIT.read_text().replace("@PEER_IDENTITY@", "# fixture identity").replace(
            "@PEER_MODEM@", "#!/bin/sh\nexit 0")
        hook = re.sub(r'(?<![\w/.-])/(?=(?:dev|sys|proc|etc|usr|lib|sbin|tmp|overlay|rom)/)',
                      str(self.path) + "/", hook)
        script = "boot_hook_add() { :; }\n" + hook + '\nrg_peer_begin || exit 42\n[ -z "$(jobs -p)" ]'
        misc = self.path / "dev/mtd3ro"
        marker = self.path / "tmp/rg500l-med-peer"
        for attempt in (5, 6):
            with self.subTest(attempt=attempt):
                (self.path / "etc/sysctl.d/10-default.conf").write_text("kernel.panic=3\n")
                with misc.open("wb") as f:
                    for block in range(4):
                        record = bytearray.fromhex("00414230ffffffff0e0001000f060000") + bytearray(16)
                        record[13] = attempt
                        f.seek(block * 262144 + 2048)
                        f.write(record)
                result = subprocess.run(["sh", "-c", script], timeout=2)
                self.assertEqual(result.returncode, 0 if attempt == 6 else 42)
                self.assertEqual(marker.exists(), attempt == 6)
        self.assertEqual(marker.read_text(), "final-pending\n")
        self.assertEqual((self.path / "etc/sysctl.d/10-default.conf").read_text(), "kernel.panic=0\n")
        subprocess.run(["sh", self.path / "usr/libexec/rg500l/modem"], check=True, timeout=2)

    def test_actual_nand_program_and_erase_ranges(self):
        name = "drivers/mtd/nand/raw/mtk_nand.c"
        nand = patched(self.path, self.native / name, name, peer.PATCH)
        (self.path / "rg500l-parts.h").write_text(peer.parts_header())
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint64_t u64;
#define SZ_4K 4096U
#define SZ_256K 262144U
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define IS_ALIGNED(n, a) (!((n) % (a)))
struct mt6880_partition {const char *name; u64 start,end; bool writable;};
static const struct mt6880_partition mt6880_parts[] = {
#include "rg500l-parts.h"
};
"""
        funcs = ("mt6880_resident_range", "mt6880_ubi_page_allowed", "mt6880_ubi_erase_page")
        code += "\n".join(definition(nand, n) for n in funcs)
        code += r"""
int main(void) {
    assert(ARRAY_SIZE(mt6880_parts) == 50);
    for (unsigned int i=0; i<50; i++) {
        const struct mt6880_partition *p = &mt6880_parts[i];
        assert(mt6880_ubi_page_allowed(p->start / SZ_4K) == (i == 42));
        assert(mt6880_ubi_page_allowed(p->end / SZ_4K - 1) == (i == 42));
        assert(mt6880_ubi_erase_page(p->start / SZ_4K) == (i == 42));
    }
    assert(!mt6880_resident_range(mt6880_parts[42].end - SZ_4K, 2 * SZ_4K));
}
"""
        subprocess.run([compile_c(self.path, "nand", code)], check=True)

    def test_inherited_watchdog_enable_readback(self):
        name = "drivers/watchdog/mtk_wdt.c"
        src = patched(self.path, self.native / name, name, peer.PATCH)
        impl = "\n".join(definition(src, f) for f in (
            "mtk_wdt_stop", "rg_med_peer_watchdog_stopped", "mtk_wdt_peer_hold"))
        code = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
typedef uint32_t u32;
#define __iomem
#define WDT_MODE 0
#define WDT_MODE_EN 1
#define WDT_MODE_KEY 0x22000000
#define smp_store_release(p,v) (*(p)=(v))
#define smp_load_acquire(p) (*(p))
struct watchdog_device {void *priv;};
struct mtk_wdt_dev {struct watchdog_device wdt_dev; void *wdt_base;};
#define watchdog_set_drvdata(d,v) ((d)->priv=(v))
#define watchdog_get_drvdata(d) ((d)->priv)
static bool stuck, peer_watchdog_stopped;
static u32 mode;
static u32 readl(void *reg) {assert(reg==&mode);return mode;}
static void iowrite32(u32 value, void *reg) {
    assert(reg==&mode && value==((mode&~1U)|WDT_MODE_KEY));
    if (!stuck) mode=value&~WDT_MODE_KEY;
}
"""
        code += impl + r"""
int main(int argc,char **argv) {
    assert(argc==2); stuck=atoi(argv[1])==2; mode=0x44 | (atoi(argv[1])!=0);
    struct mtk_wdt_dev wdt={.wdt_base=&mode};
    assert(!rg_med_peer_watchdog_stopped());
    assert(mtk_wdt_peer_hold(&wdt)==(stuck?-EIO:0));
    assert(rg_med_peer_watchdog_stopped()==!stuck);
    assert(mode==(stuck?0x45:0x44));
}
"""
        binary = compile_c(self.path, "wdt", code)
        for mode in range(3):
            subprocess.run([binary, str(mode)], check=True)

    @unittest.skipUnless(os.environ.get("RG_MED_PEER_OTA"), "requires the B38 OTA and prepared NAND simulator")
    def test_b38_filesystem_handoff_to_procd(self):
        linux = Path(os.environ.get("SIM_KERNEL", WORK / "sim/ab256")).resolve()
        with tarfile.open(os.environ["RG_MED_PEER_OTA"], "r:gz") as archive:
            member = archive.getmember("b/rootfs.ubi")
            self.assertTrue(member.isfile() and member.size <= 16 << 20)
            media = archive.extractfile(member).read()
        volume = ubi.root_volume(media)
        self.assertEqual(peer.fullimage.sha(volume), peer.B38_VOLUME)
        (self.path / "b38.ubi").write_bytes(media)
        preinit = peer._preinit(ubi.payload(volume))
        ramdisk = peer._ramdisk(self.path, volume, preinit)
        token = "peer-filesystem"
        abcycle.prepare_simulator(self.path, linux, token)
        parts = ",".join(str(size // ubi.PEB) for _, _, size, _ in peer.peer_parts())
        options = "id_bytes=0xad,0xa3,0x81,0x16,0x20 overridesize=12 bch=12 cache_file=/dev/vda parts=" + parts
        abbuild.program(self.path, "guest-init", [Path(__file__).with_name("med_peer_boot.c")],
                        flags=("-DRG_AB_PID1", "-DRESIDENT", f"-DRESIDENT_WRITABLE_MASK={peer.MASK}",
                               f'-DROOT_DIGEST="{peer.B38_VOLUME}"', f"-DROOT_BYTES={len(volume)}",
                               f'-DGUEST_NAND_OPTIONS="{options}"'))
        listing = self.path / "guest.list"
        listing.write_text("".join(f"file /{name} {self.path / name} {mode} 0 0\n"
                                   for name, mode in (("guest-init", "755"), ("b38.ubi", "400"), ("nandsim.ko", "400"))))
        extra = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", listing])
        rd = self.path / "guest.rd"
        rd.write_bytes(ramdisk + gzip.compress(extra, compresslevel=1, mtime=0))

        local = TOP / "work/qemu/usr"
        command = ["qemu-system-aarch64"]
        env = os.environ.copy()
        if (local / "bin/qemu-system-aarch64").is_file():
            command = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
            env["LD_LIBRARY_PATH"] = str(local / "lib")
        command += ["-nodefaults", "-no-user-config", "-nographic", "-no-reboot", "-nic", "none",
                    "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
                    "-cpu", "cortex-a55", "-smp", "2", "-m", "512", "-kernel", linux / "arch/arm64/boot/Image",
                    "-initrd", rd, "-drive", f"if=none,file={self.path / 'flash'},format=raw,id=nand",
                    "-device", "virtio-blk-device,drive=nand", "-append",
                    f"console=ttyAMA0 loglevel=4 panic=1 rdinit=/guest-init rgtest={token} bootslot=b"]
        try:
            output = subprocess.check_output(command, env=env, stdin=subprocess.DEVNULL,
                                             stderr=subprocess.STDOUT, timeout=45)
        except subprocess.TimeoutExpired as exc:
            self.fail((exc.output or b"")[-3000:].decode(errors="replace"))
        self.assertIn(b"MED-PEER PASS final-pending on B38, PID 1 /sbin/procd", output,
                      output[-3000:].decode(errors="replace"))

    def test_real_ram_overlay_hides_rom_maintenance(self):
        # The private namespace never mounts or changes a host filesystem.
        gate = ["unshare", "-Ur", "-m", "--propagation", "private"]
        if not shutil.which("unshare") or subprocess.run([*gate, "true"],
                                                         stderr=subprocess.DEVNULL).returncode:
            self.skipTest("unprivileged private mount namespaces unavailable")
        model = self.pid1()
        code = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
#define CHECK(x) do {if (!(x)) {perror(#x);exit(1);}} while (0)
"""
        code += "\n".join(definition(model, name) for name in ("bind_peer_file", "prepare_peer_view"))
        code += r"""
int main(int argc,char **argv) {
    CHECK(argc==2 && !chroot(argv[1]) && !chdir("/"));
    CHECK(!mount("/new","/new",NULL,MS_BIND,NULL));
    prepare_peer_view();
    CHECK(access("/trial/etc/rc.d/S99rg-ab",F_OK)<0 && errno==ENOENT);
    CHECK(access("/trial/sbin/mount_root",F_OK)<0 && errno==ENOENT);
    CHECK(access("/trial/usr/sbin/rg-ab",F_OK)<0 && errno==ENOENT);
    const char *fixed[]={"/trial/rom/usr/sbin/rg-ab","/trial/rom/lib/rg500l/download-check",
                         "/trial/rom/etc/init.d/rg-ab"};
    for (unsigned i=0;i<3;i++) {
        struct stat st; char b[16]={}; int fd=open(fixed[i],O_RDONLY);
        CHECK(fd>=0 && read(fd,b,sizeof(b))==7 && !strcmp(b,"exit 1\n") && !close(fd));
        CHECK(!stat(fixed[i],&st) && !(st.st_mode&0111));
    }
    int fd=open("/trial/lib/preinit/80_mount_root",O_RDONLY);
    char b[16]={}; CHECK(fd>=0 && read(fd,b,sizeof(b))==8 && !strcmp(b,"new hook") && !close(fd));
}
"""
        binary = compile_c(self.path, "view", code)
        jail = self.path / "jail"
        for name in ("data", "new/rom", "new/overlay", "new/etc/init.d", "new/etc/rc.d",
                     "new/lib/rg500l", "new/lib/preinit", "new/usr/sbin", "new/sbin"):
            (jail / name).mkdir(parents=True, exist_ok=True)
        for name in ("etc/init.d/rg-ab", "lib/rg500l/download-check", "usr/sbin/rg-ab",
                     "sbin/mount_root", "lib/preinit/80_mount_root"):
            (jail / "new" / name).write_text("original")
        (jail / "new/etc/rc.d/S99rg-ab").symlink_to("../init.d/rg-ab")
        (jail / "new/etc/rc.d/S95done").symlink_to("../init.d/done")
        (jail / "resident-preinit").write_text("new hook")
        subprocess.run([*gate, binary, jail], check=True, timeout=5)
        self.assertEqual((jail / "new/usr/sbin/rg-ab").read_text(), "original")
