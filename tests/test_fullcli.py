"""Exercise the pinned option parser and dispatch inside a disposable root."""
import hashlib
import subprocess

from firmware import HERE, fullimage
from tests.test_fullupgrade import Base


class Dispatch(Base):
    def setUp(self):
        super().setUp()
        original = fullimage.TREE / "package/base-files/files/sbin/sysupgrade"
        patched = subprocess.check_output(["patch", "--fuzz=0", "-s", "-o", "-", original],
                                          input=(HERE / "full/sysupgrade.patch").read_bytes())
        # /usr is the read-only sandbox toolchain mount.
        patched = patched.replace(b"/usr/share/libubox/jshn.sh", b"/lib/functions.sh")
        patched = patched.replace(b"/usr/libexec/validate_firmware_image", b"/sbin/validate")
        self.s.write("sbin/sysupgrade", patched, 0o700)
        self.s.write("sbin/validate", b"#!/bin/sh\necho 1\n", 0o700)
        self.s.write("sbin/rgfull", b"""#!/bin/sh
case "$1" in
 check) sha256sum "$2" | cut -d' ' -f1 ;;
 prepare) cp "$2" /tmp/rg500l-full/image.bin ;;
 *) exit 99 ;;
esac
""", 0o700)
        self.s.write("lib/functions/system.sh", b"\n")
        self.s.write("lib/functions.sh", b"""
RAM_ROOT=/tmp/root
include() { . /lib/platform.sh; }
json_load() { valid=$1; }
json_get_var() { test "$valid" = 1; }
json_init() { : > /tmp/request; }
json_add_string() { echo "$1=$2" >> /tmp/request; }
json_add_object() { :; }
json_add_int() { :; }
json_close_object() { :; }
json_dump() { cat /tmp/request; }
ubus() { echo "$*" >> /tmp/sent; return 10; }
v() { :; }
install_bin() { mkdir -p /tmp/root/sbin; touch /tmp/root/sbin/upgraded; chmod 700 /tmp/root/sbin/upgraded; }
""")
        self.s.write("lib/platform.sh", (HERE / "full/platform.sh").read_bytes())
        self.s.write("tmp/firmware.bin", b"candidate")
        self.image = "/tmp/firmware.bin"
        self.digest = hashlib.sha256(b"candidate").hexdigest()

    def call(self, *args, code=1):
        result = self.s.bwrap('sh /sbin/sysupgrade "$@"', *args)
        self.s.assert_code(result, code)
        return result.stdout

    def test_test_and_confirm(self):
        out = self.call("--test", self.image, code=0)
        self.assertEqual(out, f"RG-FULL SHA256={self.digest}\n")
        for path in ("tmp/rg500l-full", "tmp/sysupgrade.tgz", "tmp/sent"):
            self.assertFalse((self.s.root / path).exists())
        self.s.write("tmp/firmware.bin", b"other signed package")
        self.call("--rg-sha256=" + self.digest, self.image)
        self.assertFalse((self.s.root / "tmp/sent").exists())
        self.s.write("tmp/firmware.bin", b"candidate")
        self.call("--rg-sha256=" + self.digest, self.image, code=10)
        dispatched = self.s.read("tmp/sent")
        self.assertIn(b"backup=/tmp/sysupgrade.tgz", dispatched)
        self.assertIn(b"path=/tmp/rg500l-full/image.bin", dispatched)
        self.call("-n", self.image)
        self.assertEqual(dispatched, self.s.read("tmp/sent"))

    def test_reset_and_options(self):
        for opt in ("-i", "-c", "-o", "-p", "-P", "--no-provisioning", "-k", "-u",
                    "-s", "-F", "--force", "--ignore-minor-compat-version",
                    "--rg-sha256=" + "a" * 63, "--rg-sha256=" + "A" * 64):
            self.call(opt, self.image)
        self.call("-f", self.image, self.image)
        self.call("https://invalid.example/image")
        self.call("-T", self.image, "extra")
        self.assertFalse((self.s.root / "tmp/sent").exists())
        self.s.write("tmp/sysupgrade.tgz", b"obsolete")
        self.call("-n", "--rg-sha256=" + self.digest, self.image, code=10)
        self.assertFalse((self.s.root / "tmp/sysupgrade.tgz").exists())
        self.assertNotIn(b"backup=", self.s.read("tmp/sent"))

    def test_platform_failure_is_not_forceable(self):
        for sig, board in ((0, 1), (1, 0), (1, 1)):
            p = self.s.bwrap("""
. /lib/platform.sh
notify_firmware_test_result() { echo "$1=$2"; }
FWTOOL_SIGNATURE=$1 FWTOOL_DEVICE_MATCH=$2
platform_check_image /tmp/firmware.bin
""", sig, board)
            self.s.assert_code(p, 74)
            self.assertEqual(p.stdout, "rg500l_aonly=1\n")
