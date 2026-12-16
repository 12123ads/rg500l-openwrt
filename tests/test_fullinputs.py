"""Offline checks for the single-slot root and boot validators.

``make_root`` populates a fixture tree for ``fullimage.simulation_layout()``
with a simulation release key (the file name is its usign fingerprint) and
returns the page-aligned SquashFS.  It is reused by the package round-trip
test; nothing here touches a device or the MTK private key chain beyond the
simulated signature boundary.
"""
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from firmware import PRIVATE, TOP, WORK, fullimage as full, root, ubi, upgrade
from firmware.full import inputs
from kernel import mtk, pack

VERSION = upgrade.VERSION
MACS = (b"02:00:00:00:00:01\n", b"02:00:00:00:00:02\n")
PLATFORM = b"""#!/bin/sh
REQUIRE_IMAGE_METADATA=1
REQUIRE_IMAGE_SIGNATURE=1
platform_check_image() { /sbin/rgfull check "$1"; }
platform_do_upgrade() { exec /sbin/rgfull write "$1"; }
"""
RESTORE = b"""#!/bin/sh /etc/rc.common
START=10
STOP=90
start() {
	# RG-FULL restore failed leaves a bounded status
	:
}
"""
CONFIG = b"""rg_save_config() { :; }
rg_check_config() { :; }
rg_restore_config() { :; }
"""


def _write(folder, name, data, mode=0o644):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):
        path.unlink()
    path.write_bytes(data)
    path.chmod(mode)


def _populate(folder, keyname, key, *, version=None, modem=False, trial=False):
    folder.mkdir(parents=True, exist_ok=True)
    release = (f"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='SNAPSHOT'\n"
               f"DISTRIB_REVISION='{VERSION}'\nDISTRIB_TARGET='mediatek/mt6890'\n"
               f"DISTRIB_DESCRIPTION='OpenWrt SNAPSHOT {VERSION}'\n").encode()
    _write(folder, "etc/openwrt_release", release)
    _write(folder, "etc/openwrt_version", VERSION.encode() + b"\n")
    _write(folder, f"etc/rg500l/release-keys/{keyname}", key)
    if version is not None:
        _write(folder, "etc/rg500l-test-version", version.encode() + b"\n")
    _write(folder, "etc/rg500l/usb0", MACS[0])
    _write(folder, "etc/rg500l/host", MACS[1])

    _write(folder, "lib/upgrade/platform.sh", PLATFORM)
    _write(folder, "lib/rg500l/config.sh", CONFIG)
    _write(folder, "etc/init.d/rg-full-restore", RESTORE, 0o755)
    (folder / "etc/rc.d").mkdir(parents=True, exist_ok=True)
    link = folder / "etc/rc.d/S10rg-full-restore"
    if os.path.lexists(link):
        link.unlink()
    link.symlink_to("../init.d/rg-full-restore")
    _write(folder, "sbin/rgfull", b"\x7fELF" + bytes(4092), 0o755)

    _write(folder, "usr/sbin/dropbear", b"\x7fELF" + bytes(2047), 0o755)
    _write(folder, "usr/sbin/uhttpd", b"\x7fELF" + bytes(2047), 0o755)
    _write(folder, "www/luci-static/resources/luci.js",
           b"// LuCI fixture\n" + b"x" * 2048)
    _write(folder, "usr/share/rpcd/acl.d/luci-mod-system.json", b'{"luci-mod-system":{}}\n')

    if trial:
        _write(folder, "etc/rg500l-trial", b"RAM\n")
        _write(folder, "lib/preinit/01_rg500l_trial", b"exit 0\n")
    if modem:
        _write(folder, "lib/netifd/proto/rg500l.sh", b"#!/bin/sh\nexit 0\n", 0o755)
        _write(folder, "usr/libexec/rpcd/rg500l", b"#!/bin/sh\nexit 0\n", 0o755)
        _write(folder, "etc/init.d/rg-modem", b"#!/bin/sh /etc/rc.common\nSTART=90\n",
               0o755)
        _write(folder, "opt/rg500l/vendor/usr/bin/ql_datacall",
               b"\x7fELF" + bytes(4092), 0o755)


def _squash(folder):
    folder = Path(folder)
    tool = inputs._tool("mksquashfs4")
    output = folder.parent / (folder.name + ".sqfs")
    try:
        subprocess.run([tool, str(folder), str(output), "-noappend", "-processors", "1",
                        "-comp", "xz"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        return root.aligned_squash(output.read_bytes())
    finally:
        output.unlink(missing_ok=True)


def make_root(folder, pub, *, version="old"):
    """Create the simulation fixture in ``folder``; return aligned SquashFS."""
    folder, pub = Path(folder), Path(pub)
    key = pub.read_bytes()
    inputs._public_key(pub.name, key)
    folder.mkdir(parents=True, exist_ok=True)
    _populate(folder, pub.name, key, version=version)
    return _squash(folder)


def production_layout():
    parts = (("boot_a", 0, 32 << 20, True), ("rootfs_sig_a", 32 << 20, 1 << 20, True),
             ("rootfs_a", 33 << 20, 256 << 20, True))
    return full.Layout("rg500l", "mediatek/mt6890", parts, 0, 1, 2,
                       ubi.PAGE, ubi.PEB, root.BAD_PEBS)


@unittest.skipUnless(upgrade.USIGN.is_file() and (upgrade.HOST / "mksquashfs4").is_file(),
                     "requires OpenWrt host tools")
class Root(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not upgrade.USIGN.is_file():
            raise unittest.SkipTest("requires OpenWrt host usign")
        if not (upgrade.HOST / "mksquashfs4").is_file():
            raise unittest.SkipTest("requires OpenWrt host mksquashfs4")

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK,
                                                                     prefix="fullinputs-")))
        secret, generated = self.tmp / "secret", self.tmp / "generated.pub"
        subprocess.run([str(upgrade.USIGN), "-G", "-s", str(secret), "-p", str(generated)],
                       check=True)
        self.name = subprocess.check_output([str(upgrade.USIGN), "-F", "-p", str(generated)],
                                            text=True).strip()
        self.pub = self.tmp / self.name
        generated.rename(self.pub)
        self.key = self.pub.read_bytes()
        self.case = 0

    def fixture(self, *, version="old", modem=False, trial=False):
        self.case += 1
        folder = self.tmp / f"root{self.case}"
        _populate(folder, self.name, self.key, version=version, modem=modem, trial=trial)
        return folder, _squash(folder)

    def rebuilt(self, mutate, **kwargs):
        folder, _ = self.fixture(**kwargs)
        mutate(folder)
        return _squash(folder)

    def rejected(self, data, layout=None):
        with self.assertRaises(ValueError):
            inputs.inspect_root(data, layout or full.simulation_layout(), self.name, self.key)

    def test_migration_binding(self):
        folder, _ = self.fixture(version=None)
        hashed = "$6$test$" + "A" * 86
        _write(folder, "etc/shadow", f"root:{hashed}:0:0:99999:7:::\n".encode())
        _write(folder, "etc/rg500l/model", b"management\nmigrate\n1\n")
        _write(folder, "sbin/rgfull", b"\x7fELFRG500L-v2:management:1\0", 0o755)
        addresses = {name: f"02:00:00:00:00:{i:02x}"
                     for i, name in enumerate(("usb0", "host", "eth0", "eth1"), 1)}
        for name, value in addresses.items():
            _write(folder, "etc/rg500l/" + name, (value + "\n").encode())

        def inspect(expected):
            model = full.ModelPolicy("management", "migrate", 1, hashed, expected)
            return inputs.inspect_root(_squash(folder), full.load_layout(),
                                       self.name, self.key, model=model)

        self.assertEqual(inspect(addresses), (VERSION, full.sha(b"".join(MACS))))
        for port in addresses:
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, "migration identity"):
                inspect({**addresses, port: "02:00:00:00:00:ff"})
        _write(folder, "etc/rg500l/simulated", b"1\n")
        with self.assertRaisesRegex(ValueError, "simulation root"):
            inspect(addresses)

    def test_model_root(self):
        folder, _ = self.fixture()
        hashed = "$6$test$" + "A" * 86
        policy = full.ModelPolicy("management", "generic", 2, hashed)
        for port in ("usb0", "host"):
            (folder / "etc/rg500l" / port).unlink()
        _write(folder, "etc/shadow", f"root:{hashed}:0:0:99999:7:::\n".encode())
        _write(folder, "etc/rg500l/model", b"management\ngeneric\n2\n")
        _write(folder, "sbin/rgfull", b"\x7fELFRG500L-v2:management:2\0", 0o755)

        def inspect(model=policy):
            return inputs.inspect_root(_squash(folder), full.simulation_layout(),
                                       self.name, self.key, model=model)

        self.assertEqual(inspect(), (VERSION, None))
        for name in ("etc/rg500l/eth0", "etc/rg500l/host", "etc/dropbear/authorized_keys",
                     "etc/dropbear/dropbear_ed25519_host_key", "root/.ssh/authorized_keys",
                     "etc/rg500l/macs", "etc/rg500l/seed", "etc/uhttpd.key",
                     "opt/rg500l/vendor/usr/bin/ql_datacall"):
            with self.subTest(name=name):
                _write(folder, name, b"unexpected\n")
                with self.assertRaises(ValueError):
                    inspect()
                (folder / name).unlink()
        shutil.rmtree(folder / "opt")
        with self.assertRaises(ValueError):
            inspect(full.ModelPolicy("management", "generic", 2, "$6$test$" + "B" * 86))
        with self.assertRaises(ValueError):
            inspect(full.ModelPolicy("management", "generic", 3, hashed))
        with self.assertRaises(ValueError):
            full.ModelPolicy("management", "migrate", 2, hashed)
        for version in (True, 0, 1, 2147483648):
            with self.assertRaises(ValueError):
                full.ModelPolicy("management", "generic", version, hashed, installed_version=1)
        _write(folder, "etc/rg500l/model", b"cellular\ngeneric\n2\n")
        _write(folder, "sbin/rgfull", b"\x7fELFRG500L-v2:cellular:2\0", 0o755)
        with self.assertRaises(ValueError):
            full.ModelPolicy("cellular", "generic", 2, hashed)
        with self.assertRaises(ValueError):
            inspect(full.ModelPolicy("cellular", "generic", 2, hashed, runtime_source=self.tmp))

    @unittest.skipUnless((PRIVATE / "vendor.json").is_file() and
                         (PRIVATE / "vendor").is_dir(), "requires approved local runtime")
    def test_cellular_runtime(self):
        from firmware.full import runtime

        folder, _ = self.fixture(modem=True)
        for port in ("usb0", "host"):
            (folder / "etc/rg500l" / port).unlink()
        hashed = "$6$test$" + "A" * 86
        _write(folder, "etc/shadow", f"root:{hashed}:0:0:99999:7:::\n".encode())
        _write(folder, "etc/rg500l/model", b"cellular\ngeneric\n2\n")
        _write(folder, "sbin/rgfull", b"\x7fELFRG500L-v2:cellular:2\0", 0o755)
        dest = folder / inputs.VENDOR
        shutil.rmtree(dest)
        runtime.install(PRIVATE, dest)
        model = full.ModelPolicy("cellular", "generic", 2, hashed, runtime_source=PRIVATE)

        def inspect():
            return inputs.inspect_root(_squash(folder), full.simulation_layout(),
                                       self.name, self.key, model=model)

        self.assertEqual(inspect(), (VERSION, None))
        apn = dest / "etc/default_apn.json"
        apn.write_bytes(b"x" * apn.stat().st_size)
        with self.assertRaisesRegex(ValueError, "runtime digest"):
            inspect()

    def test_simulation_root(self):
        folder, data = self.fixture()
        made = make_root(self.tmp / "make", self.pub)
        self.assertEqual(inputs.inspect_root(made, full.simulation_layout(), self.name,
                                             self.key),
                         inputs.inspect_root(data, full.simulation_layout(), self.name, self.key))
        revision, unit = inputs.inspect_root(data, full.simulation_layout(), self.name, self.key)
        self.assertEqual(revision, VERSION)
        self.assertEqual(unit, hashlib.sha256(MACS[0] + MACS[1]).hexdigest())
        self.assertEqual(len(data) % ubi.PAGE, 0)
        self.assertEqual(data[:4], b"hsqs")
        for version in ("new",):
            folder, data = self.fixture(version=version)
            self.assertEqual(inputs.inspect_root(data, full.simulation_layout(), self.name,
                                                 self.key)[1], unit)

    def test_profile_and_trial(self):
        self.rejected(self.rebuilt(lambda f: _write(f, "etc/rg500l-test-version", b"other\n")))
        self.rejected(self.rebuilt(lambda f: (f / "etc/rg500l-test-version").unlink()))
        self.rejected(self.rebuilt(lambda f: _write(f, "etc/rg500l-trial", b"RAM\n")))
        folder, _ = self.fixture()
        _write(folder, "lib/preinit/01_rg500l_trial", b"exit 0\n")
        self.rejected(_squash(folder))

    def test_release_key_exact(self):
        other = self.rebuilt(
            lambda f: _write(f, f"etc/rg500l/release-keys/{self.name}", self.key + b"x"))
        self.rejected(other)
        extra = self.rebuilt(
            lambda f: _write(f, "etc/rg500l/release-keys/" + "0" * 16, self.key))
        self.rejected(extra)
        renamed = self.rebuilt(
            lambda f: (f / f"etc/rg500l/release-keys/{self.name}").rename(
                (f / "etc/rg500l/release-keys" / ("0" * 16))))
        self.rejected(renamed)
        with self.assertRaises(ValueError):
            inputs.inspect_root(self.fixture()[1], full.simulation_layout(), "0" * 16, self.key)

    def test_required_hooks(self):
        for name in ("lib/upgrade/platform.sh", "lib/rg500l/config.sh",
                     "etc/init.d/rg-full-restore", "sbin/rgfull"):
            self.rejected(self.rebuilt(lambda f, n=name: (f / n).unlink()))
        self.rejected(self.rebuilt(
            lambda f: _write(f, "lib/upgrade/platform.sh",
                             PLATFORM.replace(b"REQUIRE_IMAGE_SIGNATURE", b"#"))))
        self.rejected(self.rebuilt(lambda f: (f / "etc/init.d/rg-full-restore").chmod(0o644)))
        self.rejected(self.rebuilt(lambda f: (f / "etc/rc.d/S10rg-full-restore").unlink()))
        self.rejected(self.rebuilt(lambda f: _write(f, "sbin/rgfull", b"#!/bin/sh\n")))
        folder, _ = self.fixture()
        (folder / "lib/upgrade/platform.sh").unlink()
        (folder / "lib/upgrade/platform.sh").symlink_to("../../../sbin/rgfull")
        self.rejected(_squash(folder))

    def test_release_and_unit(self):
        self.rejected(self.rebuilt(
            lambda f: _write(f, "etc/openwrt_release",
                             (f / "etc/openwrt_release").read_bytes().replace(
                                 VERSION.encode(), b"r1-deadbeef00"))))
        self.rejected(self.rebuilt(lambda f: _write(f, "etc/rg500l/host", MACS[0])))
        self.rejected(self.rebuilt(lambda f: _write(f, "etc/rg500l/usb0", b"02:00:00:00:00\n")))

    def test_management_and_production(self):
        self.rejected(self.rebuilt(lambda f: (f / "usr/sbin/dropbear").unlink()))
        sim = self.fixture()[1]
        with self.assertRaises(ValueError):
            inputs.inspect_root(sim, production_layout(), self.name, self.key)

        folder, data = self.fixture(version=None, modem=True)
        self.assertEqual(inputs.inspect_root(data, production_layout(), self.name, self.key)[0],
                         VERSION)
        self.rejected(self.rebuilt(
            lambda f: (f / "opt/rg500l/vendor/usr/bin/ql_datacall").unlink(),
            version=None, modem=True), production_layout())
        self.rejected(self.rebuilt(
            lambda f: _write(f, "etc/rg500l-test-version", b"old\n"),
            version=None, modem=True), production_layout())


class Boot(unittest.TestCase):
    FEATURES = """ARM64 RELOCATABLE ARCH_MEDIATEK COMMON_CLK_MT6890 MEDIATEK_WATCHDOG
        PSTORE_CONSOLE MTD_RAW_NAND MTD_NAND_MTK MTD_UBI MTD_UBI_BLOCK YAFFS_FS
        JFFS2_LZMA PINCTRL_MT6880 NET_MEDIATEK_SOC REALTEK_PHY MTK_ECCCI_DRIVER
        MTK_NET_CCMNI USB_MTU3 USB_CONFIGFS_ECM OVERLAY_FS BLK_DEV_INITRD
        VIRTIO_NET VIRTIO_MMIO SERIAL_AMBA_PL011_CONSOLE""".split()

    @classmethod
    def setUpClass(cls):
        if not shutil.which("dtc") or not shutil.which("fdtget"):
            raise unittest.SkipTest("requires dtc and fdtget")
        cls.tmp = tempfile.TemporaryDirectory(dir=WORK, prefix="fullboot-")
        cls.enterClassContext(patch.object(mtk, "check_pair", cls.check_pair))

    @staticmethod
    def sign(data, header):
        return (mtk.sha(header) + mtk.sha(data)).ljust(3680, b"\0")

    @classmethod
    def check_pair(cls, signature, data, header):
        if signature != cls.sign(data, header):
            raise InvalidSignature

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def image(self, initramfs, *, extra=b""):
        config = "".join(f"CONFIG_{name}=y\n" for name in self.FEATURES)
        config += 'CONFIG_INITRAMFS_SOURCE="/fixture"\n'
        raw = bytearray(1024)
        struct.pack_into("<QQQ", raw, 8, 0, 1 << 20, 2)
        raw[56:60] = b"ARM\x64"
        raw += b"Linux version 6.18.67 fixture\n"
        raw += b"IKCFG_ST" + gzip.compress(config.encode(), mtime=0) + b"IKCFG_ED"
        raw += initramfs + extra
        self.assertLess(len(raw), 1 << 20)
        return bytes(raw)

    def dtb(self, digest=None):
        path = Path(self.tmp.name) / f"board{len(list(Path(self.tmp.name).iterdir()))}.dtb"
        chosen = ("" if digest is None else
                  f'chosen {{ rg500l,kernel-sha256 = "{digest}"; }};')
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(path), "-"],
                       input=f"/dts-v1/;\n/ {{ {chosen} }};\n".encode(), check=True)
        return path.read_bytes()

    def root_volume(self):
        squash = bytearray(ubi.PAGE)
        squash[:4] = b"hsqs"
        struct.pack_into("<Q", squash, 40, 96)
        return bytes(squash) + b"\xff" * (ubi.LEB - ubi.PAGE)

    def initramfs(self, volume, *, bind=True):
        digest = hashlib.sha256(volume if bind else b"other").hexdigest()
        cpio = b"070701" + bytes(16) + digest.encode() + b"\0" + b"TRAILER!!!"
        return gzip.compress(cpio, mtime=0)

    def boot(self, native, dtb):
        header, payload = pack.unsigned(gzip.compress(native, mtime=0), dtb)
        return header + payload + self.sign(payload, header)

    def bundle(self, *, chosen=None, initramfs=None, bind=True):
        volume = self.root_volume()
        native = self.image(initramfs if initramfs is not None else self.initramfs(volume))
        digest = hashlib.sha256(native).hexdigest() if chosen is None else chosen
        tree = self.dtb(digest)
        return (self.boot(native, tree), self.sign(ubi.payload(volume), b""),
                volume, tree, initramfs if initramfs is not None else self.initramfs(volume),
                native)

    def test_signed_boot(self):
        boot, sig, volume, tree, initramfs, native = self.bundle()
        self.assertEqual(inputs.check_boot(boot, sig, volume, production_layout(), tree,
                                           initramfs), native)

    def test_production_only(self):
        boot, sig, volume, tree, initramfs, _ = self.bundle()
        with self.assertRaisesRegex(ValueError, "production"):
            inputs.check_boot(boot, sig, volume, full.simulation_layout(), tree, initramfs)

    def test_chosen_identity(self):
        boot, sig, volume, tree, initramfs, native = self.bundle()
        wrong = self.dtb("0" * 64)
        with self.assertRaisesRegex(ValueError, "chosen"):
            inputs.check_boot(self.boot(native, wrong), sig, volume, production_layout(),
                              wrong, initramfs)
        missing = self.dtb()
        with self.assertRaisesRegex(ValueError, "chosen"):
            inputs.check_boot(self.boot(native, missing), sig, volume, production_layout(),
                              missing, initramfs)

    def test_initramfs_binding(self):
        volume = self.root_volume()
        other = self.initramfs(volume, bind=False)
        native = self.image(other)
        tree = self.dtb(hashlib.sha256(native).hexdigest())
        boot = self.boot(native, tree)
        sig = self.sign(ubi.payload(volume), b"")
        with self.assertRaisesRegex(ValueError, "bind"):
            inputs.check_boot(boot, sig, volume, production_layout(), tree, other)
        bound = self.initramfs(volume)
        empty = self.image(b"x")
        with self.assertRaisesRegex(ValueError, "contain"):
            inputs.check_boot(self.boot(empty, self.dtb(hashlib.sha256(empty).hexdigest())),
                              sig, volume, production_layout(),
                              self.dtb(hashlib.sha256(empty).hexdigest()), bound)

    def test_tampering(self):
        boot, sig, volume, tree, initramfs, _ = self.bundle()
        damaged = bytearray(boot)
        damaged[pack.PAGE + 8] ^= 1
        with self.assertRaises((ValueError, InvalidSignature)):
            inputs.check_boot(bytes(damaged), sig, volume, production_layout(), tree, initramfs)
        with self.assertRaisesRegex(ValueError, "signature"):
            inputs.check_boot(boot, sig[:-1], volume, production_layout(), tree, initramfs)
        changed = bytearray(volume)
        changed[50] ^= 1
        with self.assertRaises((ValueError, InvalidSignature)):
            inputs.check_boot(boot, sig, bytes(changed), production_layout(), tree, initramfs)
        dirty = bytearray(volume)
        dirty[-1] = 0
        with self.assertRaises(ValueError):
            inputs.check_boot(boot, sig, bytes(dirty), production_layout(), tree, initramfs)


if __name__ == "__main__":
    unittest.main()
