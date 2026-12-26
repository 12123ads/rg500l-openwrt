"""USB development image checks. No device passthrough or compiler."""
import gzip
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, TOP, PRIVATE, WORK, adb, disk, upgrade


class ADB(unittest.TestCase):
    def test_initramfs_loader(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            libc = folder / "lib/libc.so"
            upgrade.put(libc, b"library", 0o755)
            loader = libc.with_name("ld-musl-aarch64.so.1")

            def inspect():
                names = ["lib/libc.so"]
                if loader.is_symlink():
                    names.append("lib/" + loader.name)
                buf = subprocess.check_output(["cpio", "--quiet", "-o", "-H", "newc", "--owner=0:0"],
                                              cwd=folder, input=("\n".join(names) + "\n").encode())
                return adb.members(buf, ["lib/libc.so"], links={"lib/" + loader.name: b"libc.so"})

            with self.assertRaisesRegex(ValueError, "missing initramfs loader"):
                inspect()
            loader.symlink_to("other.so")
            with self.assertRaisesRegex(ValueError, "wrong initramfs link"):
                inspect()
            loader.unlink()
            loader.symlink_to("libc.so")
            self.assertEqual(inspect()["lib/libc.so"], b"library")
            libc.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "unsafe initramfs member"):
                inspect()

    def test_initramfs_program_modes(self):
        names = ("init", "bin/busybox", "resident-preinit")
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            for path in names:
                upgrade.put(folder / path, path.encode(), 0o444 if path == "resident-preinit" else 0o755)

            def members():
                raw = subprocess.check_output(["cpio", "-o", "-H", "newc", "--owner=0:0", "--quiet"],
                                              cwd=folder, input=("\n".join(names) + "\n").encode())
                return adb.members(raw, names)

            self.assertEqual(members(), {path: path.encode() for path in names})
            for path in ("init", "bin/busybox"):
                (folder / path).chmod(0o655)
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "unsafe initramfs member " + path):
                    members()
                (folder / path).chmod(0o755)

    @unittest.skipUnless((PRIVATE / "original/mtd29").exists(), "requires the local signed A")
    def test_factory_files(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            root = Path(name)
            (root / "sbin").mkdir(mode=0o700)
            private = root / "etc/dropbear"
            private.mkdir(parents=True, mode=0o700)
            mask = os.umask(0o077)
            try:
                adb.stage(root)
            finally:
                os.umask(mask)
            for folder in ("sbin", "usr/lib", "usr/lib/rg-adb", "etc/config"):
                self.assertEqual((root / folder).stat().st_mode & 0o777, 0o755)
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            files = {k: (root / k).read_bytes() for k in adb.PATHS}
            adb.verify(files)
            for k in adb.PATHS:
                with self.subTest(k=k), self.assertRaises(ValueError):
                    adb.verify({**files, k: files[k][:-1]})
            with self.assertRaises(ValueError):
                adb.verify({**files, adb.OBSOLETE[0]: b"old"})

    @unittest.skipUnless(all(os.environ.get(k) for k in
                             ("RG_ADB_LINUX", "RG_ADB_CLIENT_ROOT")),
                         "requires dummy_hcd, the signed root and an ARM64 USB host client")
    def test_functionfs(self):
        linux = Path(os.environ["RG_ADB_LINUX"]).absolute()
        client = Path(os.environ["RG_ADB_CLIENT_ROOT"]).resolve(strict=True)
        config = (linux / ".config").read_text().splitlines()
        for item in ("USB_DUMMY_HCD", "USB_CONFIGFS_F_FS", "USB_CONFIGFS_ECM",
                     "USB_CONFIGFS_ACM", "USB_NET_CDCETHER", "NET_NS"):
            self.assertIn(f"CONFIG_{item}=y", config)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            root = folder / "guest"
            adb.stage(root)
            init = root / adb.INIT
            init.write_text(init.read_text().replace("11201000.usb", "dummy_udc.0"))
            for path in ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1"):
                dest = root / path
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(upgrade.read((disk.TARGET_ROOT / path).resolve(), 4 << 20))
                dest.chmod(0o755)
            # The host client and its dependencies run in the guest only.
            for path in ("usr/bin/adb", "sbin/ip"):
                self.assertTrue((client / path).is_file())
            deps = [p for p in (client / "usr/lib").glob("*.so*") if p.is_file()]
            files = ["dir /dev 755 0 0", "dir /sys 755 0 0", "dir /proc 755 0 0",
                     "dir /tmp 1777 0 0", "nod /dev/console 600 0 0 c 5 1",
                     f"file /init {HERE}/sim/adb-check 755 0 0",
                     "dir /client 755 0 0", "dir /client/usr 755 0 0",
                     "dir /client/usr/bin 755 0 0", "dir /client/sbin 755 0 0",
                     "dir /client/usr/lib 755 0 0",
                     f"file /client/usr/bin/adb {client}/usr/bin/adb 755 0 0",
                     f"file /client/sbin/ip {client}/sbin/ip 755 0 0"]
            for dep in deps:
                self.assertTrue(dep.resolve().is_relative_to(client))
                files.append(f"file /client/usr/lib/{dep.name} {dep.resolve()} 755 0 0")
            for p in sorted(root.rglob("*")):
                rel = "/" + p.relative_to(root).as_posix()
                if p.is_dir():
                    files.append(f"dir {rel} 755 0 0")
                else:
                    files.append(f"file {rel} {p} {p.stat().st_mode & 0o777:o} 0 0")
            for alias in ("ld-musl-aarch64.so.1", "libc.musl-aarch64.so.1"):
                files.append(f"slink /lib/{alias} libc.so 777 0 0")
            files.append("slink /usr/libexec/rg-usb-at /bin/true 777 0 0")
            for app in ("sh cat mount umount grep mkdir rmdir sleep ln rm ls kill poweroff "
                        "tr stty ifconfig id uname seq cmp ping dd timeout true").split():
                files.append(f"slink /bin/{app} busybox 777 0 0")
            (folder / "list").write_text("\n".join(files) + "\n")
            data = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", folder / "list"])
            (folder / "rd").write_bytes(gzip.compress(data, compresslevel=1, mtime=0))
            env = dict(os.environ)
            cmd = ["qemu-system-aarch64"]
            local = TOP / "work/qemu/usr"
            if (local / "bin/qemu-system-aarch64").is_file():
                env["LD_LIBRARY_PATH"] = str(local / "lib")
                cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
            for superspeed in (False, True):
                with self.subTest(superspeed=superspeed):
                    self.ecm_guest(cmd, env, linux, folder, superspeed)

    def ecm_guest(self, cmd, env, linux, folder, superspeed):
        speed = "super-speed" if superspeed else "high-speed"
        bootargs = (f"console=ttyAMA0 loglevel=4 panic=1 dummy_hcd.is_super_speed={int(superspeed)} "
                    f"rg_at={int(superspeed)}")
        try:
            output = subprocess.check_output(
                [*cmd, "-no-user-config", "-nodefaults", "-nographic", "-no-reboot",
                 "-machine", "virt,gic-version=3", "-cpu", "cortex-a55", "-m", "768",
                 "-nic", "none", "-monitor", "none", "-serial", "stdio",
                 "-kernel", linux / "arch/arm64/boot/Image", "-initrd", folder / "rd",
                 "-append", bootargs], env=env, timeout=40, stdin=subprocess.DEVNULL,
                stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired as exc:
            self.fail((exc.output or b"")[-1800:].decode(errors="replace"))
        trace = output.decode(errors="replace")
        self.assertIn("RG-ADB-PASS", trace, trace[-1800:])
        self.assertEqual(trace.count("RG-ECM-DATA"), 2)
        self.assertIn(speed, trace)
        print(trace[-1100:])
