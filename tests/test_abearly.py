"""Offline, synthetic release roots. Never access a physical MTD."""
import gzip
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import abrelease, dual, image, mtdpolicy, root, ubi, ubiprobe
from firmware.full import inputs


class Early(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def squash(self, slot, serial=8):
        stage = self.tmp / slot
        target = next((image.TREE / "build_dir").glob("target-aarch64*/root-mediatek"))
        for name in ("lib/libc.so", "lib/libgcc_s.so.1", "bin/busybox"):
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(target / name, stage / name)
        (stage / "lib/upgrade").mkdir()
        shutil.copy(ubiprobe.SRC.parent / "files/lib/upgrade/platform.sh", stage / "lib/upgrade")
        (stage / dual.HOOK).parent.mkdir()
        (stage / dual.HOOK).write_bytes(b"true\n")
        (stage / inputs.MODEL).parent.mkdir(parents=True)
        (stage / inputs.MODEL).write_bytes(abrelease.MODEL)
        (stage / "etc/rg500l/release").write_bytes(abrelease.marker(serial, "a" * 32, slot))
        out = stage.with_suffix(".sqfs")
        subprocess.run([inputs._tool("mksquashfs4"), stage, out, "-comp", "xz", "-processors",
                        "1", "-all-root", "-noappend"], stdout=subprocess.DEVNULL, check=True)
        return root.aligned_squash(out.read_bytes())

    def test_release(self):
        roots = {slot: self.squash(slot) for slot in "ab"}
        for slot, count, rollback, allowed in (
                ("a", 24, False, [3, 29, 40, 41, 42]),
                ("b", 25, False, [3, 27, 28, 29, 42]),
                ("a", 32, True, [3, 29])):
            with self.subTest(slot=slot, count=count):
                squash = roots[slot]
                volume = squash.ljust(count * ubi.LEB, b"\xff")
                folder = self.tmp / str(count)
                folder.mkdir()
                result = dual.release_initramfs(folder, ubi.payload(volume), volume, slot,
                                                rollback=rollback)
                archive = gzip.decompress(result)
                self.assertIn((folder / "preinit").read_bytes(), archive)
                self.assertIn((folder / "init").read_bytes(), archive)
                self.assertEqual((folder / "init").read_bytes()[18:20], b"\xb7\0")
                mask = sum(1 << i for i in allowed)
                self.physical_gate(folder, slot, count, mask)
                self.locked_start(folder, slot, rollback)
                self.assertEqual(mtdpolicy.mask(mtdpolicy.boot_policy(
                    mtdpolicy.release_action(slot, rollback))), f"0x{mask:016x}ULL")
                if count == 24:
                    other = self.tmp / "rebuild"
                    other.mkdir()
                    self.assertEqual(result, dual.release_initramfs(other, squash, volume, slot))
                    with self.assertRaises(ValueError):
                        dual.release_initramfs(other, squash, volume, "b")

    def test_resident_recovery_timer(self):
        squash = self.squash("a", 13)
        volume = squash.ljust(28 * ubi.LEB, b"\xff")
        folder = self.tmp / "resident"
        folder.mkdir()
        dual.release_initramfs(folder, squash, volume, "a")
        self.locked_start(folder, "a", False)

    def physical_gate(self, folder, slot, count, mask):
        code = f"""
#define PERSIST_HOST_POLICY
#define RG_AB_PID1
#define RESIDENT
#define RESIDENT_WRITABLE_MASK {mask}ULL
#define ROOT_BYTES {count * ubi.LEB}
#define ROOT_DIGEST "{'0' * 64}"
#include "model.c"
#include <assert.h>
int main(void) {{
    assert(ROOT_LEBS == {count} && DATA_LEBS == {940 - count});
    assert(SLOT_MTD == {29 if slot == 'a' else 42});
    assert(overlay_cmdline_physical("console=ttyS0 bootslot={slot}"));
    assert(!overlay_cmdline_physical("bootslot={'b' if slot == 'a' else 'a'}"));
    assert(!overlay_cmdline_physical("bootslot={slot} bootslot={slot}"));
    assert(!overlay_cmdline_physical("ubi.mtd=42 bootslot={slot}"));
    assert(!overlay_cmdline_physical("bootslot={slot} rgtest=x"));
}}
"""
        subprocess.run(["cc", "-I", folder, "-x", "c", "-", "-o", folder / "gate"],
                       input=code, text=True, cwd=self.tmp, check=True)
        subprocess.run(["./gate"], cwd=folder, check=True)

    def locked_start(self, folder, slot, rollback):
        hook = (folder / "preinit").read_text().replace("/dev/mtd3ro", "misc")
        hook = hook.replace("-c misc", "-f misc").replace("/proc/cmdline", "cmdline")
        hook = hook.replace("/sys/class/mtd/mtd3/", "").replace("/tmp/", "./")
        hook = hook.replace("/proc/sys/kernel/random/boot_id", "boot_id")
        hook = hook.replace("/etc/rg500l/release", f"../{slot}/etc/rg500l/release")
        hooks = subprocess.check_output(["sh", "-c", 'boot_hook_add() { echo "$@"; }\n' + hook],
                                        text=True)
        self.assertNotIn("preinit_mount_root rg_ab_hold", hooks.splitlines())
        script = "boot_hook_add() { :; }\n" + hook + "\nrg_ab_begin 9>>lock"
        for name in ("ecc_failures", "corrected_bits", "bad_blocks"):
            (folder / name).write_text("0\n")
        (folder / "cmdline").write_text(f"bootslot={slot}\n")
        (folder / "boot_id").write_text("id\n")
        for count, corrupt in ((5, False), (6, False), (5, True), (0, False)):
            active = f"0f0{count}0{int(count == 0)}00"
            control = active + "0e000100" if slot == "a" else "0e000100" + active
            with (folder / "misc").open("wb") as misc:
                for i in range(4):
                    misc.seek(i * ubi.PEB + 2048)
                    misc.write(bytes.fromhex("00414230ffffffff" + control) + bytes(15)
                               + bytes([int(corrupt and i == 3)]))
            run = subprocess.run(["sh", "-c", script], cwd=folder, capture_output=True, text=True)
            reject = corrupt or (rollback and not count)
            self.assertEqual(run.returncode, int(reject), run.stderr)
            self.assertEqual(run.stdout, "" if reject or not count else f"id {control}\n")

    def test_invalid(self):
        for slot, count, rollback in (("b", 24, True), ("x", 24, False),
                                      ("a", 23, False), ("a", 33, False)):
            with self.assertRaises(ValueError):
                dual.release_initramfs(self.tmp, b"", bytes(count * ubi.LEB), slot,
                                       rollback=rollback)

