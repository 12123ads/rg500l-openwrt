"""Run the standard sysupgrade backup builder with hostile caller umasks."""
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "work/firmware/openwrt/package/base-files/files/sbin/sysupgrade"
PATCH = ROOT / "firmware/target/sysupgrade-backup-umask.patch"


def backup_function(script):
    start = script.index("create_backup_archive() {")
    return script[start:script.index("\n}\n", start) + 3]


@unittest.skipUnless(SOURCE.is_file(), "requires the prepared OpenWrt source")
class BackupMode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "work/firmware")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "etc/config/network"
        self.config.parent.mkdir(parents=True)
        self.config.write_text("config interface 'lan'\n\toption proto 'static'\n")
        (self.root / "etc/init.d").mkdir()
        (self.root / "etc/rc.d").mkdir()
        self.list = self.root / "conffiles"
        self.unpatched = self.root / "sysupgrade.unpatched"
        shutil.copyfile(SOURCE, self.unpatched)
        self.patched = self.root / "sysupgrade.patched"
        subprocess.run(["patch", "-s", "--batch", "--fuzz=0", "-o", str(self.patched),
                        str(SOURCE), "-i", str(PATCH)], check=True)

    def run_backup(self, script, mode):
        out = self.root / f"backup-{mode}.tgz"
        out.unlink(missing_ok=True)
        self.list.write_text(str(self.config) + "\n")
        body = script.replace("/etc/init.d/", str(self.root / "etc/init.d") + "/")
        body = body.replace("/etc/rc.d", str(self.root / "etc/rc.d"))
        harness = self.root / f"run-{mode}.sh"
        harness.write_text("\n".join([
            "#!/bin/bash",
            "rootfs_type() { echo squashfs; }",
            "run_hooks() { :; }",
            "ask_bool() { return 1; }",
            "v() { :; }",
            "tar_print_member() { :; }",
            "noop() { :; }",
            "sysupgrade_init_conffiles=noop",
            f"CONFFILES={shlex.quote(str(self.list))}",
            "SAVE_INSTALLED_PKGS=0",
            "VERBOSE=0",
            body,
            f"umask {mode}",
            f"create_backup_archive {shlex.quote(str(out))}",
            "rc=$?",
            "umask",
            "exit $rc",
        ]) + "\n")
        result = subprocess.run(["bash", str(harness)], text=True,
                                capture_output=True, check=True)
        return out, result.stdout.strip()

    def assert_content(self, out):
        with tarfile.open(out, "r:gz") as archive:
            member = next(m for m in archive.getmembers()
                          if m.name.endswith("etc/config/network"))
            self.assertEqual(archive.extractfile(member).read(), self.config.read_bytes())

    def test_backup_is_private_for_any_umask(self):
        script = backup_function(self.patched.read_text())
        for mode in ("0000", "0022"):
            with self.subTest(mode=mode):
                out, restored = self.run_backup(script, mode)
                self.assertEqual(restored, mode)
                self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
                self.assert_content(out)

    def test_unpatched_backup_reproduces_system_mode(self):
        script = backup_function(self.unpatched.read_text())
        for mode, expected in (("0000", 0o666), ("0022", 0o644)):
            with self.subTest(mode=mode):
                out, restored = self.run_backup(script, mode)
                self.assertEqual(restored, mode)
                self.assertEqual(stat.S_IMODE(out.stat().st_mode), expected)
                self.assert_content(out)
