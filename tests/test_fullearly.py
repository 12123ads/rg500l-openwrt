"""Offline fixed-A DT and initramfs tests. No device access."""
import gzip
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, fullimage, image, root, ubi, upgrade
from firmware.full import early


class Early(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = fullimage.load_layout()
        temp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(temp.cleanup)
        cls.tmp = Path(temp.name)
        cls.src = cls.tmp / "root"
        # Exercise the real extraction and cross compiler without importing a unit root.
        staging = image.TREE / "staging_dir"
        libc, = staging.glob("toolchain-aarch64_*/aarch64-openwrt-linux-musl/lib/libc.so")
        elf = libc.read_bytes()
        for path in ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1", "sbin/rgfull",
                     "lib/upgrade/platform.sh"):
            dest = cls.src / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(Path(early.__file__).with_name("platform.sh").read_bytes()
                             if path.endswith(".sh") else elf)
            dest.chmod(0o755)
        cls.squash = cls.pack("production")
        cls.volume = cls.logical(cls.squash)

    @classmethod
    def pack(cls, name):
        out = cls.tmp / name
        subprocess.run([upgrade.HOST / "mksquashfs4", cls.src, out, "-processors", "1",
                        "-comp", "xz", "-noappend"], stdout=subprocess.DEVNULL, check=True)
        return root.aligned_squash(out.read_bytes())

    @staticmethod
    def logical(squash):
        return squash.ljust(((len(squash) + ubi.LEB - 1) // ubi.LEB) * ubi.LEB, b"\xff")

    def test_tree(self):
        layout = self.layout
        r, d = layout.capacity(len(self.volume))
        dtb = self.tmp / "boot.dtb"

        def get(node, prop):
            return subprocess.check_output(["fdtget", "-t", "s", dtb, node, prop], text=True).strip()

        for bridge in (True, False):
            dtb.write_bytes(early.tree(layout, "a" * 64, self.volume, bridge=bridge))
            self.assertEqual(get("/", "compatible").split()[0], layout.board)
            self.assertNotIn("ubi.", get("/chosen", "bootargs"))
            self.assertEqual(get("/nfi@11005000/nand@0", "rg500l,aonly"), "")
            for prop, value in (("action", "aonly-bridge" if bridge else "aonly"),
                                ("kernel-sha256", "a" * 64), ("layout-sha256", layout.digest),
                                ("root-sha256", hashlib.sha256(self.volume).hexdigest()),
                                ("root-lebs", str(r)), ("data-lebs", str(d))):
                self.assertEqual(get("/chosen", "rg500l," + prop), value)
            for _, start, _, writable in layout.parts:
                node = f"/nfi@11005000/nand@0/partitions/partition@{start:x}"
                props = subprocess.check_output(["fdtget", "-p", dtb, node], text=True)
                self.assertEqual("read-only" in props.split(), not writable)

    def test_resident_model_selector_and_write_boundary(self):
        from firmware import dual, ubiprobe
        volume = self.volume.ljust(24 * ubi.LEB, b"\xff")
        policy = dual.policy()
        dtb = self.tmp / "resident.dtb"
        dtb.write_bytes(early.resident_tree("b" * 64, volume, policy))

        def props(path):
            return subprocess.check_output(["fdtget", "-p", dtb, path], text=True).split()

        self.assertEqual([p for p in props(ubiprobe.NAND) if p.startswith("rg500l,")],
                         ["rg500l,resident"])
        self.assertEqual(subprocess.check_output(
            ["fdtget", "-t", "s", dtb, "/chosen", "rg500l,action"], text=True), "resident\n")
        self.assertEqual([name for name, addr, _, _ in policy
                          if "read-only" not in props(f"{ubiprobe.PARTITIONS}/partition@{addr:x}")],
                         ["misc", "rootfs_a"])
        for index in (25, 27, 28, 42):
            policy[index][3] = True
            with self.assertRaises(ValueError):
                early.resident_tree("b" * 64, volume, policy)
            policy[index][3] = False

    def test_binding(self):
        for layout, key, volume in ((fullimage.simulation_layout(), "a" * 64, self.volume),
                                    (self.layout, "A" * 64, self.volume),
                                    (self.layout, "a" * 64, self.volume[:-1])):
            with self.assertRaises(ValueError):
                early.tree(layout, key, volume)
        changed = self.volume[:96] + bytes([self.volume[96] ^ 1]) + self.volume[97:]
        with self.assertRaises(ValueError):
            early.initramfs(changed, self.squash, self.layout)
        for bridge, volume in ((True, changed), (False, self.volume)):
            archive = early.initramfs(volume, self.squash, self.layout, bridge=bridge)
            self.assertEqual(archive, early.initramfs(volume, self.squash, self.layout, bridge=bridge))
            raw = gzip.decompress(archive)
            self.assertIn(hashlib.sha256(volume).hexdigest().encode(), raw)
            self.assertEqual(self.squash in raw, bridge)
            self.assertEqual(b"/dev/loop0" in raw, bridge)
            self.assertIn(b"/dev/ubiblock0_0", raw)
            self.assertNotIn(b"resident-preinit", raw)

    def test_board_generation_keeps_released_v2_verifiable(self):
        original = early.tree(self.layout, "a" * 64, self.volume)
        for version in (2, 3):
            policy = fullimage.ModelPolicy("management", "generic", version, "$6$test$" + "a" * 86)
            dtb = early.tree(self.layout, "a" * 64, self.volume, model=policy)
            self.assertEqual(original == dtb, version == 2)
            if version == 3:
                path = self.tmp / "board.dtb"
                path.write_bytes(dtb)
                self.assertEqual(subprocess.check_output(
                    ["fdtget", "-t", "x", path, "/gpio-keys/button1", "linux,code"], text=True).strip(), "211")
                self.assertEqual(subprocess.check_output(
                    ["fdtget", path, "/usb@11201000", "maximum-speed"], text=True).strip(), "high-speed")
                self.assertEqual(subprocess.check_output(
                    ["fdtget", path, "/pcie@11280000", "status"], text=True).strip(), "disabled")

    def test_trial(self):
        marker = self.src / "etc/rg500l-trial"
        marker.parent.mkdir()
        marker.write_bytes(b"RAM\n")
        squash = self.pack("trial")
        with self.assertRaisesRegex(ValueError, "trial"):
            early.initramfs(self.volume, squash, self.layout, bridge=True)
