"""Offline checks for root, kernel and configuration binding in the resident input."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from firmware import WORK, fullimage as full, root, ubi, upgrade
from firmware.full import inputs, runtime
from kernel import mtk, pack

VERSION = upgrade.VERSION
CREDENTIAL = b"$6$test$" + b"A" * 86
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


def _populate(folder, keyname, key):
    folder.mkdir(parents=True, exist_ok=True)
    release = (f"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='SNAPSHOT'\n"
               f"DISTRIB_REVISION='{VERSION}'\nDISTRIB_TARGET='mediatek/mt6890'\n"
               f"DISTRIB_DESCRIPTION='OpenWrt SNAPSHOT {VERSION}'\n").encode()
    _write(folder, "etc/openwrt_release", release)
    _write(folder, "etc/openwrt_version", VERSION.encode() + b"\n")
    _write(folder, f"etc/rg500l/release-keys/{keyname}", key)
    _write(folder, "etc/rg500l/model", b"cellular\ngeneric\n6\n")
    _write(folder, "etc/shadow", b"root:" + CREDENTIAL + b":0:0:99999:7:::\n")

    _write(folder, "lib/upgrade/platform.sh", PLATFORM)
    _write(folder, "lib/rg500l/config.sh", CONFIG)
    _write(folder, "etc/init.d/rg-full-restore", RESTORE, 0o755)
    (folder / "etc/rc.d").mkdir(parents=True, exist_ok=True)
    link = folder / "etc/rc.d/S10rg-full-restore"
    if os.path.lexists(link):
        link.unlink()
    link.symlink_to("../init.d/rg-full-restore")
    _write(folder, "sbin/rgfull", b"\x7fELFRG500L-v2:cellular:6\0", 0o755)

    _write(folder, "usr/sbin/dropbear", b"\x7fELF" + bytes(2047), 0o755)
    _write(folder, "usr/sbin/uhttpd", b"\x7fELF" + bytes(2047), 0o755)
    _write(folder, "www/luci-static/resources/luci.js",
           b"// LuCI fixture\n" + b"x" * 2048)
    _write(folder, "usr/share/rpcd/acl.d/luci-mod-system.json", b'{"luci-mod-system":{}}\n')

    _write(folder, "lib/netifd/proto/rg500l.sh", b"#!/bin/sh\nexit 0\n", 0o755)
    _write(folder, "usr/libexec/rpcd/rg500l", b"#!/bin/sh\nexit 0\n", 0o755)
    _write(folder, "etc/init.d/rg-modem", b"#!/bin/sh /etc/rc.common\nSTART=90\n", 0o755)
    vendor = folder / inputs.VENDOR
    for directory in runtime.MOUNTS | {"usr/lib"}:
        (vendor / directory).mkdir(parents=True, exist_ok=True)
    for name, target in runtime.ALIASES.items():
        (vendor / name).symlink_to(target)
    data = b"\x7fELF" + bytes(4092)
    _write(vendor, "usr/bin/ql_datacall", data, 0o755)
    meta = {"usr/bin/ql_datacall": dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())}
    return json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()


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


@unittest.skipUnless(upgrade.USIGN.is_file() and (upgrade.HOST / "mksquashfs4").is_file(),
                     "requires OpenWrt host tools")
class Root(unittest.TestCase):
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
        self.folder = self.tmp / "root"
        manifest = _populate(self.folder, self.name, self.key)
        shadow = (self.folder / "etc/shadow").read_bytes()
        self.enterContext(patch.object(inputs, "RELEASE_SHADOW", hashlib.sha256(shadow).hexdigest()))
        (self.tmp / "vendor.json").write_bytes(manifest)
        self.enterContext(patch.object(runtime, "MANIFEST_SHA256", hashlib.sha256(manifest).hexdigest()))

    def inspect(self, data, *, name=None):
        return inputs.inspect_root(data, full.load_layout(), name or self.name, self.key, self.tmp)

    def rebuilt(self, mutate):
        folder = self.tmp / "mutated"
        shutil.copytree(self.folder, folder, symlinks=True)
        try:
            mutate(folder)
            return _squash(folder)
        finally:
            shutil.rmtree(folder)

    def rejected(self, data):
        with self.assertRaises(ValueError):
            self.inspect(data)

    def test_signed_root_policy(self):
        data = _squash(self.folder)
        self.assertEqual(self.inspect(data), VERSION)
        for credential in (b"", b"$6$test$" + b"B" * 86):
            def replace_account(folder):
                shadow = folder / "etc/shadow"
                shadow.write_bytes(shadow.read_bytes().replace(CREDENTIAL, credential))
            with self.assertRaisesRegex(ValueError, "credentials"):
                self.inspect(self.rebuilt(replace_account))
        for marker in (b"cellular\ngeneric\n7\n", b"management\ngeneric\n6\n",
                       b"cellular\nmigrate\n6\n"):
            self.rejected(self.rebuilt(lambda f: _write(f, inputs.MODEL, marker)))
        for name in ("etc/rg500l/eth0", "etc/rg500l/host", "etc/dropbear/authorized_keys",
                     "etc/dropbear/dropbear_ed25519_host_key", "root/.ssh/authorized_keys",
                     "etc/rg500l/macs", "etc/rg500l/seed", "etc/uhttpd.key",
                     "etc/rg500l-test-version", "etc/rg500l/simulated", *inputs.TRIAL):
            with self.subTest(name=name):
                self.rejected(self.rebuilt(lambda f: _write(f, name, b"unexpected\n")))

    def test_cellular_runtime(self):
        name = inputs.VENDOR + "/usr/bin/ql_datacall"
        self.rejected(self.rebuilt(lambda f: (f / name).unlink()))
        damaged = self.rebuilt(lambda f: _write(f, name, b"\x7fELF" + b"x" * 4092, 0o755))
        with self.assertRaisesRegex(ValueError, "runtime digest"):
            self.inspect(damaged)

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
            self.inspect(_squash(self.folder), name="0" * 16)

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
        hook = self.folder / "lib/upgrade/platform.sh"
        hook.unlink()
        hook.symlink_to("../../../sbin/rgfull")
        self.rejected(_squash(self.folder))

    def test_release_and_management(self):
        self.rejected(self.rebuilt(lambda f: _write(f, "etc/openwrt_release",
                             (f / "etc/openwrt_release").read_bytes().replace(
                                 VERSION.encode(), b"r1-deadbeef00"))))
        self.rejected(self.rebuilt(lambda f: (f / "usr/sbin/dropbear").unlink()))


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
        layout = full.load_layout()
        self.assertEqual(inputs.check_boot(boot, sig, volume, layout, tree, initramfs, native), native)
        with self.assertRaisesRegex(ValueError, "release tree"):
            inputs.release_kernel(boot, sig, volume, layout)

    def test_chosen_identity(self):
        boot, sig, volume, tree, initramfs, native = self.bundle()
        for wrong in (self.dtb("0" * 64), self.dtb()):
            with self.assertRaisesRegex(ValueError, "chosen"):
                inputs.check_boot(self.boot(native, wrong), sig, volume, full.load_layout(),
                                  wrong, initramfs, native)

    def test_initramfs_binding(self):
        volume = self.root_volume()
        other = self.initramfs(volume, bind=False)
        native = self.image(other)
        tree = self.dtb(hashlib.sha256(native).hexdigest())
        boot = self.boot(native, tree)
        sig = self.sign(ubi.payload(volume), b"")
        with self.assertRaisesRegex(ValueError, "bind"):
            inputs.check_boot(boot, sig, volume, full.load_layout(), tree, other, native)
        bound = self.initramfs(volume)
        empty = self.image(b"x")
        dtb = self.dtb(hashlib.sha256(empty).hexdigest())
        with self.assertRaisesRegex(ValueError, "contain"):
            inputs.check_boot(self.boot(empty, dtb), sig, volume, full.load_layout(), dtb, bound, empty)

    def test_tampering(self):
        boot, sig, volume, tree, initramfs, native = self.bundle()
        damaged = bytearray(boot)
        damaged[pack.PAGE + 8] ^= 1
        layout = full.load_layout()
        with self.assertRaises((ValueError, InvalidSignature)):
            inputs.check_boot(bytes(damaged), sig, volume, layout, tree, initramfs, native)
        with self.assertRaisesRegex(ValueError, "signature"):
            inputs.check_boot(boot, sig[:-1], volume, layout, tree, initramfs, native)
        changed = bytearray(volume)
        changed[50] ^= 1
        with self.assertRaises((ValueError, InvalidSignature)):
            inputs.check_boot(boot, sig, bytes(changed), layout, tree, initramfs, native)
        dirty = bytearray(volume)
        dirty[-1] = 0
        with self.assertRaises(ValueError):
            inputs.check_boot(boot, sig, bytes(dirty), layout, tree, initramfs, native)


if __name__ == "__main__":
    unittest.main()
