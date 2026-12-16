"""Exercise the installer with disposable copies of the pinned package inputs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from firmware import TOP, WORK, upgrade
from firmware.full import install


class FullInstall(unittest.TestCase):
    def setUp(self):
        upgrade.directory(WORK)
        folder = WORK / "full"
        folder.mkdir(exist_ok=True)
        upgrade.directory(folder)
        temp = tempfile.TemporaryDirectory(dir=folder)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src = self.base / "src"
        work = self.src / "work/firmware"
        self.tree = work / "openwrt"
        self.luci = work / "luci"
        self.root = self.tree / "files"
        for package in ("firmware", "kernel"):
            (self.src / package).mkdir(parents=True)
            for path in (TOP / package).glob("*.py"):
                shutil.copy(path, self.src / package)
        shutil.copytree(install.FULL, self.src / "firmware/full")
        shutil.copytree(TOP / "firmware/files", self.root)
        shutil.copytree(TOP / "firmware/packages/luci-app-rg500l/files", self.tree / install.APP)
        shutil.copy(TOP / "firmware/config", self.tree / ".config")
        module = "modules/luci-mod-system/"
        for path in install.BASE_HASHES:
            dest = self.tree / install.BASE / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(WORK / "openwrt" / install.BASE / path, dest)
        for path in (module + "htdocs/" + install.FLASH, module + "root/" + install.ACL):
            dest = self.luci / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(WORK / "luci" / path, dest)
        self.public = self.base / "release.pub"
        subprocess.run([upgrade.USIGN, "-G", "-p", self.public, "-s", self.base / "secret"], check=True)
        self.env = dict(os.environ, RG_FULL_PROFILE="sim", RELEASE_PUBLIC=str(self.public),
                        TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")

    def invoke(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", "-m", "firmware.full.install", *args],
                                cwd=self.src, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
        if not success:
            self.assertIn("STOP:", result.stderr)
        return result.stderr

    def test_install_and_link(self):
        self.invoke()
        self.invoke()
        for path in install.TRIAL:
            self.assertFalse((self.root / path).exists())
        app = self.tree / install.APP
        for path in install.OLD:
            self.assertFalse((app / path).exists())
        self.assertEqual(set(json.loads((app / install.MENU).read_bytes())),
                         {"admin/network/rg500l", "admin/rg500l",
                          "admin/network/rg500l-mobile", "admin/network/rg500l-sms"})
        self.assertTrue((self.root / "etc/rc.d/S10rg-full-restore").samefile(
            self.root / "etc/init.d/rg-full-restore"))
        self.assertNotIn("reboot", (self.root / "lib/upgrade/do_stage2").read_text())
        self.assertIn("rg500l-sim", (self.root / "lib/upgrade/fwtool.sh").read_text())
        self.assertIn("CONFIG_PACKAGE_ucert=y", (self.tree / ".config").read_text().splitlines())
        # Reuse only the already-built tools and SDK as read-only compiler inputs.
        staging = self.tree / "staging_dir"
        staging.mkdir()
        sdk = WORK / "openwrt/staging_dir"
        for path in [sdk / "host", sdk / install.TARGET, *sdk.glob("toolchain-aarch64_*")]:
            (staging / path.name).symlink_to(path)
        self.invoke("--link")
        install.dependencies(self.root, [self.root / "sbin/rgfull"])
        self.assertIn("expected directory", self.invoke("--check", success=False))
        (self.root / install.KEYS[0] / "extra").write_bytes(self.public.read_bytes())
        self.assertIn("unexpected trusted key", self.invoke("--link", success=False))

    def test_lan_opens_only_in_failsafe_before_netifd(self):
        self.invoke()
        hooks = WORK / "openwrt" / install.BASE / "lib/functions/preinit.sh"
        preinit = self.root / "lib/preinit"
        # Exercise the installed hook order with no access to the host network.
        script = r"""
. "$1"
boot_hook_init preinit_main
boot_hook_init failsafe
. "$2/05_set_preinit_iface"
. "$2/10_indicate_preinit"
set_state() { echo "state $1"; }
preinit_config_board() { echo board; }
preinit_ip_config() { echo "configure $1"; }
preinit_net_echo() { :; }
ip() { echo "unexpected ip" >&2; }
boot_run_hook preinit_main
pi_ifname=eth0
preinit_ip_event
echo enter-failsafe
boot_run_hook failsafe
"""
        result = subprocess.run(["bash", "-c", script, "preinit", hooks, preinit],
                                env={"PATH": os.defpath}, capture_output=True, text=True, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(),
                         ["state preinit", "enter-failsafe", "configure eth0"])

    def test_package_accounts_do_not_replace_root(self):
        original, installed = self.base / "initial", self.base / "installed"
        account = b"root:$6$salt$test:0:0:99999:7:::\n"
        service = b"ubus:x:0:0:99999:7:::\n"
        original.write_bytes(account)
        installed.write_bytes(account + service)
        installed.chmod(0o600)
        install.check_shadow(original, installed)
        for bad in (service, account * 2, account.replace(b"test", b"other")):
            installed.write_bytes(bad)
            with self.assertRaises(ValueError):
                install.check_shadow(original, installed)

    def test_reject_offset(self):
        path = self.tree / install.BASE / "sbin/sysupgrade"
        path.write_bytes(b"\n" + path.read_bytes())
        self.assertIn("sysupgrade.patch", self.invoke(success=False))
        self.assertTrue((self.root / install.TRIAL[0]).exists())

    def test_reject_wrong_profile_and_key(self):
        self.env["RG_FULL_PROFILE"] = "aonly"
        self.assertIn("A-only baseline unavailable", self.invoke(success=False))
        self.env["RG_FULL_PROFILE"] = "sim"
        self.env["RELEASE_PUBLIC"] = str(self.base / "secret")
        self.assertIn("release key", self.invoke(success=False))
        self.assertFalse((self.tree / install.PATCH).exists())
