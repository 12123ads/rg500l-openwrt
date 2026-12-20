"""Boundary checks on the disposable QEMU medium and boot record."""
from pathlib import Path
import struct
import tempfile
import unittest

from firmware import mtdpolicy, ubi
from firmware.sim import ab, cycle


class SharedFlash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = Path(tmp.name)/"flash"
        self.token = "ab-test"
        self.stride = 4352
        self.first = sum(ab.PEBS[:3])*64
        self.record = bytes.fromhex("0e0001000f050000")
        with self.disk.open("xb") as f:
            f.truncate(cycle.SIZE)
            f.seek(cycle.META)
            f.write(self.token.encode()+b"\0")
            f.seek(cycle.META+64)
            f.write(struct.pack("<4I",4096,64,262144,self.stride))
            for n in range(4):
                page = self.first+n*64
                f.seek(page*self.stride+2048)
                f.write(b"\0AB0"+b"\xff"*4+self.record+b"\xff"*16)
                f.seek(cycle.META+4096+page//8)
                f.write(b"\1")

    def view(self):
        return cycle.Medium(self.disk,self.token)

    def test_early_rejection(self):
        good = b"RG-OVERLAY uninitialized\r\nRG-OVERLAY FAIL\r\n[ 1.58] reboot: Restarting system\n"
        cycle.early_rejection(good)
        for bad in (good + good, good.replace(b"uninitialized", b"root mismatch"),
                    b"CYCLE pre-attach b OK\n" + good, good + b"Kernel panic",
                    good + b"CYCLE-PENDING", good.partition(b"reboot:")[0]):
            with self.assertRaises(ValueError):
                cycle.early_rejection(bad)

    def test_lost_table_requires_intact_b(self):
        before = self.view().bitmap
        for record in (self.record, b"\0" * 8):
            with self.assertRaises(ValueError):
                cycle.lose_table(self.disk.parent, self.token, record)
        self.assertEqual(self.view().bitmap, before)

    def test_bounds(self):
        with self.assertRaises(ValueError):
            cycle.Medium(self.disk,"different")
        with self.assertRaises(ValueError):
            self.view().read(-1,4096)
        with self.assertRaises(ValueError):
            self.view().read(1<<30,1)
        self.assertEqual(self.view().read((1<<30)-1,1),b"\xff")
        for bad in ((4096,64,262144,0),(4096,64,262144,4096),(4096,64,262144,5121),
                    (2048,64,262144,4352),(4096,128,262144,4352)):
            with self.disk.open("r+b") as f:
                f.seek(cycle.META+64)
                f.write(struct.pack("<4I",*bad))
            with self.assertRaises(ValueError):
                self.view()

    def test_disagreement_and_erased_page(self):
        self.assertEqual(self.view().control(), self.record)
        with self.disk.open("r+b") as f:
            page=self.first+64
            f.seek(page*self.stride+2048+15)
            f.write(b"\1")
        with self.assertRaises(ValueError):
            self.view().control()
        with self.disk.open("r+b") as f:
            f.seek(cycle.META+4096+page//8)
            f.write(b"\0")
        self.assertEqual(self.view().read(page*4096+2048,32),b"\xff"*32)
        with self.assertRaises(ValueError):
            self.view().control()

    def test_offsets_and_oob(self):
        parts=mtdpolicy.geometry()
        for i, indices in ((3,[3]),(5,[27,28,29]),(9,[40,41,42])):
            for j, actual in enumerate(indices,i):
                self.assertEqual(parts[actual][1],sum(ab.PEBS[:j])*ubi.PEB)
                self.assertEqual(parts[actual][2],ab.PEBS[j]*ubi.PEB)
        view=self.view()
        before=view.extent_hash(28,4)
        with self.disk.open("r+b") as f:
            f.seek(self.first*self.stride+4096)
            f.write(b"\xaa")
        self.assertNotEqual(before,self.view().extent_hash(28,4))
        self.assertEqual(self.view().read(self.first*4096+4095,2),b"\0\xff")
        self.assertEqual(self.view().control(), self.record)

    def test_loader_receipt_and_pad(self):
        from firmware import abupdate
        part=mtdpolicy.geometry()
        bundle=abupdate.Bundle("b",b"media",b"sig",b"boot")
        def set_page(index, data):
            page=part[index][1]//4096
            with self.disk.open("r+b") as f:
                f.seek(cycle.META + 4096 + page//8)
                f.write(b"\1")
                f.seek(page*self.stride)
                f.write(data.ljust(4096,b"\xff"))
        set_page(41,b"sig")
        set_page(40,b"boot")
        self.view().verify_loader_input(bundle)
        set_page(40,b"boot\0")
        with self.assertRaisesRegex(ValueError, "wrong virtual boot_b"):
            self.view().verify_loader_input(bundle)
        set_page(41,b"bad")
        with self.assertRaisesRegex(ValueError, "wrong virtual rootfs_sig_b"):
            self.view().verify_loader_input(bundle)
        with self.assertRaises(ValueError):
            self.view().extent_hash(-1,1)

    def test_guard_profile(self):
        # Compile only the cache variant, never load it on the host.
        import os
        import subprocess
        from firmware import HERE
        for filename in ("cycle-check","cycle-migrate","cycle-watch"):
            subprocess.run(["sh","-n",HERE/"sim"/filename],check=True)
        if "RG_CYCLE_KERNEL" not in os.environ:
            return
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            token="ab-"+"f"*24
            cycle.prepare_simulator(path,Path(os.environ["RG_CYCLE_KERNEL"]),token)
            binary=(path/"nandsim.ko").read_bytes()
            self.assertIn(token.encode(),binary)
            self.assertIn(b"/dev/vda\0",binary)
            self.assertIn(b"linux,dummy-virt\0",binary)
            self.assertEqual((path/"flash").stat().st_size,cycle.SIZE)
            with self.assertRaises(ValueError):
                cycle.Medium(path/"flash",token)


class FieldLayout(unittest.TestCase):
    """Both real 39-PEB images have identical root and config bytes."""

    def test_resident_rejects_old_expanded_image_before_attach(self):
        import os
        import subprocess
        from firmware import abupdate, fullimage, ubiprobe, upgrade
        from firmware.full import install

        if not os.environ.get("RG_FIELD_TABLES"):
            self.skipTest("set RG_FIELD_TABLES to the private pre/post UBI directory")
        base = Path(os.environ["RG_FIELD_TABLES"]).absolute()
        bad = upgrade.read(base / "a-cellular-6/root.squashfs", 39 * ubi.PEB)
        good = upgrade.read(base / "a-prepared.ubi", 39 * ubi.PEB)
        self.assertEqual(fullimage.sha(bad), "c03123ba0c17bbe6e4bd935ae4611879340f8327ef707cc3ad6267bc5252f5a7")
        self.assertEqual(fullimage.sha(good), "a630b04ada431a502bd40abf72438f398b96f100d57531691e5133dc003ed7f0")
        self.assertTrue(good[2 * ubi.PEB:] == bad[2 * ubi.PEB:])
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            cc, env = ubiprobe.toolchain()
            usr = upgrade.HOST.parent.parent / install.TARGET / "usr"
            source = folder / "field.c"
            source.write_text(r"""
#define main unused_physical_main
#include "persistboot.c"
#undef main
/* A failed read must terminate only this user-mode guest. */
int __wrap_reboot(int event) { (void)event; _exit(90); }
void __wrap_sync(void) { }
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    check_root_mtd(0);
    if (!rootfs_data_mapping(0)) return 2;
    if (!strcmp(argv[1],"reject"))
        return volume_table_state(0) != TABLE_BAD;
    check_initialized(0);
    return 0;
}
""")
            subprocess.run([cc, "-std=gnu11", "-Os", "-static", "-Wall", "-Werror",
                            "-DRESIDENT", "-DRESIDENT_WRITABLE_MASK=0x20000008ULL",
                            f'-DROOT_DIGEST="{abupdate.A_VOLUME}"', "-DROOT_BYTES=6094848",
                            "-I", ubiprobe.SRC, "-I", usr / "include", source,
                            "-Wl,--wrap=reboot,--wrap=sync", "-L", usr / "lib", "-lmbedcrypto",
                            "-o", folder / "check"], check=True, env=env, timeout=45)
            with tempfile.TemporaryFile(dir=folder) as f:
                f.write(bad)
                for _ in range(39, 1024):
                    f.write(b"\xff" * ubi.PEB)
                for action in ("reject", "accept"):
                    if action == "accept":
                        f.seek(0)
                        f.write(good[:2 * ubi.PEB])
                    f.seek(0)
                    subprocess.run(["qemu-aarch64", folder / "check", action], stdin=f,
                                   check=True, timeout=30)
