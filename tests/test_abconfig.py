import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


BATCH = "ab" * 16
RESET = hashlib.sha256(b"reset\n").hexdigest()
TEMPLATE = "root:new:1:0:99999:7:::\nservice:!:2:0:99999:7:::\n"


class Restore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="work/firmware")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = self.root / "overlay/rg-ab"
        self.seed = self.base / "config"
        self.marker = self.base / "applied"
        self.system = self.root / "etc/config/system"
        self.shadow = self.root / "etc/shadow"
        for name in ("overlay/rg-ab", "etc", "rom/etc", "rom/usr/sbin", "rom/lib/rg500l", "rom/bin"):
            (self.root / name).mkdir(parents=True)
        self.shadow.write_text(TEMPLATE)
        (self.root / "rom/etc/shadow").write_text(TEMPLATE)
        self.base.chmod(0o700)
        (self.root / "overlay/upper").mkdir()
        (self.root / "overlay/upper").chmod(0o755)
        transaction = self.base / "transaction.json"
        transaction.write_text("{}\n")
        transaction.chmod(0o600)
        self.mounts = []
        if target := os.environ.get("RG_AB_BUSYBOX_ROOT"):
            tree = Path(target).resolve()
            self.mounts = ["--ro-bind", tree / "lib", "/target/lib",
                           "--ro-bind", tree / "bin/busybox", "/target/busybox"]
            for applet in "sh awk ls cat cmp chmod mkdir rm sha256sum mv".split():
                (self.root / "rom/bin" / applet).write_text(
                    f'#!/usr/bin/sh\nexec /usr/bin/qemu-aarch64 -L /target -0 {applet} /target/busybox "$@"\n')
                (self.root / "rom/bin" / applet).chmod(0o755)
        else:
            (self.root / "rom/bin/sh").symlink_to("/usr/bin/sh")
        self.program("bin/sync", "/usr/bin/sync -f /etc")
        self.program("usr/sbin/rg-ab", '[ "$1" = check-seed ] && cat /reply')
        # Stand in for the separate validator, retaining real checksum checks.
        self.program("lib/rg500l/ab-config-data", """
if [ "$1" = export ]; then printf '%s\\n' "$2"; exit; fi
[ "$1" = check ]
cd "$2"
sha256sum -c SHA256SUMS >/dev/null
sha256sum SHA256SUMS | cut -d' ' -f1
""")

    def program(self, name, body):
        path = self.root / "rom" / name
        path.write_text("#!/rom/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)

    def invoke(self, *args, success=True):
        entry = "/rom/lib/rg500l/ab-config"
        result = subprocess.run([
            "bwrap", "--unshare-user", "--uid", "0", "--gid", "0",
            "--unshare-net", "--bind", self.root, "/", *self.mounts,
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--symlink", "/usr/bin", "/rom/usr/bin",
            "--dev", "/dev", "--ro-bind", Path("firmware/native/ab-config").resolve(), entry,
            "--chdir", "/", entry, *args,
        ], capture_output=True, text=True, timeout=45)
        self.assertNotIn("bwrap:", result.stderr)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def boot(self, mode, digest, success=True):
        (self.root / "reply").write_text(f"{mode} {BATCH} {digest}\n")
        self.assertEqual(self.invoke("restore", success=success), "")

    def snapshot(self):
        lines = []
        for name, value in (("etc/config/system", "saved\n"), ("etc/shadow.root", "$6$salt$test\n"),
                            ("etc/dropbear/dropbear_ed25519_host_key", "fixture\n")):
            path = self.seed / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
            path.chmod(0o600)
            lines.append(f"{hashlib.sha256(value.encode()).hexdigest()}  {name}\n")
        manifest = "".join(lines)
        (self.seed / "SHA256SUMS").write_text(manifest)
        self.seed.chmod(0o700)
        (self.seed / "SHA256SUMS").chmod(0o600)
        return hashlib.sha256(manifest.encode()).hexdigest()

    def test_reset_and_installed(self):
        self.boot("installed", RESET, False)
        self.boot("reset", RESET)
        self.assertEqual(self.marker.read_text(), f"{BATCH} {RESET}\n")
        self.assertEqual(self.shadow.read_text(), TEMPLATE)
        self.shadow.write_text("changed")
        self.boot("installed", RESET)
        self.assertEqual(self.shadow.read_text(), "changed")

    def test_interrupted_keep_and_reboot(self):
        digest = self.snapshot()
        self.shadow.unlink()
        self.shadow.symlink_to("/rom/etc/shadow")
        self.boot("keep", digest, False)
        self.assertEqual(self.system.read_text(), "saved\n")
        self.assertFalse(self.marker.exists())
        self.shadow.unlink()
        (self.root / "etc/.rg-ab-new").write_text("partial")
        self.boot("keep", digest)
        self.assertEqual(self.shadow.read_text(), TEMPLATE.replace("new", "$6$salt$test"))
        self.assertEqual(self.shadow.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / "etc/dropbear/dropbear_ed25519_host_key").read_text(), "fixture\n")
        for name, mode in (("etc", 0o755), ("etc/config", 0o755), ("etc/rg500l", 0o755),
                           ("etc/dropbear", 0o700)):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, mode)
        self.system.write_text("later")
        self.boot("keep", digest)
        (self.seed / "etc/config/system").write_text("tampered")
        self.boot("keep", digest, False)
        self.boot("installed", digest)
        self.assertEqual(self.system.read_text(), "later")

    def test_corruption_before_publication(self):
        digest = self.snapshot()
        self.program("bin/mv", """
/usr/bin/mv "$@"
if [ "$3" = /etc/shadow ]; then echo damaged >/etc/config/system; fi
""")
        self.boot("keep", digest, False)
        self.assertEqual(self.system.read_text(), "damaged\n")
        self.assertFalse(self.marker.exists())
        (self.root / "rom/bin/mv").unlink()
        self.boot("keep", digest)
        self.assertEqual(self.system.read_text(), "saved\n")
        self.assertEqual(self.marker.read_text(), f"{BATCH} {digest}\n")

    def test_linked_transaction(self):
        digest = self.snapshot()
        (self.base / "alias").hardlink_to(self.base / "transaction.json")
        self.boot("keep", digest, False)
        self.assertFalse(self.system.exists())
        self.assertFalse(self.marker.exists())

    def test_bad_seed_and_stale_marker(self):
        digest = self.snapshot()
        self.assertEqual(self.invoke("export", "/path with spaces"), "/path with spaces\n")
        self.assertEqual(self.invoke("check", "/overlay/rg-ab/config"), digest + "\n")
        self.marker.write_text(f"{BATCH} {RESET}\n")
        self.marker.chmod(0o600)
        self.boot("keep", digest, False)
        self.marker.unlink()
        self.boot("keep", RESET, False)
        (self.seed / "etc/shadow.root").write_text("broken")
        self.boot("keep", digest, False)
        self.boot("reset", RESET, False)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.system.exists())
        self.assertEqual(self.shadow.read_text(), TEMPLATE)
