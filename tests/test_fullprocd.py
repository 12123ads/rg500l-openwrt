"""Prove the single-slot procd handoff never reboots without a verified stage 2.

The locked procd source archive is unpacked into a private directory under
work/firmware, firmware/full/procd-failure.patch is applied with fuzz 0, and
the patched upgraded.c is compiled against the locked host libubox.  The test
harness wraps fork, execvp, chroot, getpid and reboot at link time, so the
source under test stays byte-for-byte the patch result.  A fake watchdog timer
runs in uloop: held failures keep ticking until the harness ends, while any
fallthrough to reboot() exits through the wrapper and is caught.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from firmware import WORK

TOP = Path(__file__).resolve().parents[1]
PATCH = TOP / "firmware/full/procd-failure.patch"
HARNESS = Path(__file__).with_name("fullprocd.c")
TICK = re.compile(r"^WATCHDOG (\d+) (\d+)$", re.M)
REBOOT = re.compile(r"^REBOOT (\d+) (\d+)$", re.M)
WORK.mkdir(parents=True, exist_ok=True)


def source_archive():
    """The locked procd tarball named by package/system/procd/Makefile."""
    makefile = WORK / "openwrt/package/system/procd/Makefile"
    try:
        text = makefile.read_text()
    except OSError:
        return None
    date = re.search(r"^PKG_SOURCE_DATE:=(\S+)$", text, re.M)
    version = re.search(r"^PKG_SOURCE_VERSION:=(\S+)$", text, re.M)
    if not date or not version:
        return None
    name = "procd-{}~{}".format(date.group(1).replace("-", "."),
                                version.group(1)[:8])
    for suffix in (".tar.zst", ".tar.gz", ".tar.xz", ".tar.bz2"):
        path = WORK / "openwrt/dl" / (name + suffix)
        if path.is_file():
            return path
    return None


def host_libubox():
    include = WORK / "openwrt/staging_dir/host/include"
    library = WORK / "openwrt/staging_dir/host/lib/libubox.a"
    if (include / "libubox/uloop.h").is_file() and library.is_file():
        return include, library
    return None


def archive_prefix(archive):
    for suffix in (".tar.zst", ".tar.gz", ".tar.xz", ".tar.bz2"):
        if archive.name.endswith(suffix):
            return archive.name[:-len(suffix)], suffix
    raise ValueError("unsupported procd archive")


READY = bool(shutil.which("cc") and shutil.which("tar") and
             shutil.which("patch") and HARNESS.is_file() and
             source_archive() and host_libubox())


@unittest.skipUnless(READY, "needs cc/tar/patch, the locked procd archive and host libubox")
class Handoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        root.chmod(0o700)
        env = dict(os.environ, TMPDIR=str(root))

        archive = source_archive()
        prefix, suffix = archive_prefix(archive)
        source_root = root / "src"
        source_root.mkdir()
        flags = {"zst": ["--zstd"], "gz": ["-z"], "xz": ["-J"],
                 "bz2": ["-j"]}[suffix.rsplit(".", 1)[1]]
        subprocess.run(
            ["tar", *flags, "-xf", str(archive), "-C", str(source_root),
             prefix + "/upgraded/upgraded.c", prefix + "/watchdog.h"],
            check=True, capture_output=True, text=True, env=env, timeout=60)
        procd = source_root / prefix

        applied = subprocess.run(
            ["patch", "-p1", "--batch", "--fuzz=0", "-i", str(PATCH)],
            cwd=procd, capture_output=True, text=True, env=env, timeout=30)
        if applied.returncode:
            raise AssertionError("procd-failure.patch does not apply: "
                                 + applied.stdout + applied.stderr)

        include, library = host_libubox()
        # A forced declaration keeps -Wmissing-declarations meaningful after
        # the harness renames main to the entry point it calls.
        seam = root / "seam.h"
        seam.write_text("int main(int argc, char **argv);\n")
        flags = ["cc", "-std=gnu99", "-Os", "-Wall", "-Wextra", "-Werror",
                 "-Wmissing-declarations", "-I", str(include)]
        upgraded = root / "upgraded.o"
        subprocess.run(
            [*flags, "-include", str(seam), "-Dmain=rg_upgraded_main", "-c",
             str(procd / "upgraded/upgraded.c"), "-o", str(upgraded)],
            check=True, capture_output=True, text=True, env=env, timeout=60)
        harness = root / "harness.o"
        subprocess.run(
            [*flags, "-c", str(HARNESS), "-o", str(harness)],
            check=True, capture_output=True, text=True, env=env, timeout=60)
        cls.binary = root / "fullprocd"
        subprocess.run(
            ["cc", "-o", str(cls.binary), str(upgraded), str(harness),
             str(library), "-Wl,--wrap=reboot", "-Wl,--wrap=getpid",
             "-Wl,--wrap=chroot", "-Wl,--wrap=fork", "-Wl,--wrap=execvp"],
            check=True, capture_output=True, text=True, env=env, timeout=60)

    def run_case(self, scenario, ticks, timeout=20):
        env = dict(os.environ, TMPDIR=self.folder.name,
                   RG_TEST_SCENARIO=scenario, RG_TEST_TICKS=str(ticks))
        return subprocess.run([str(self.binary)], env=env, text=True,
                              capture_output=True, timeout=timeout)

    def ticks(self, result):
        return [(int(count), int(elapsed))
                for count, elapsed in TICK.findall(result.stdout)]

    def assert_held(self, scenario, phase, count=6, stderr=()):
        result = self.run_case(scenario, count)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(REBOOT.findall(result.stdout), [])
        self.assertEqual([n for n, _ in self.ticks(result)],
                         list(range(1, count + 1)), result.stdout)
        self.assertNotIn("UNEXPECTED RETURN", result.stdout)
        self.assertIn("RG-FULL STOP " + phase, result.stderr)
        for text in stderr:
            self.assertIn(text, result.stderr)
        # The fake watchdog kept firing after the handoff failed.
        self.assertGreaterEqual(self.ticks(result)[-1][1], 400)
        return result

    def test_successful_stage2_reboots_once(self):
        result = self.run_case("ok", 5)
        self.assertEqual(result.returncode, 77, result.stderr)
        reboots = REBOOT.findall(result.stdout)
        self.assertEqual(len(reboots), 1)
        self.assertEqual(int(reboots[0][0]), 0x01234567)  # RB_AUTOBOOT
        self.assertNotIn("RG-FULL STOP", result.stderr)
        self.assertNotIn("UNEXPECTED RETURN", result.stdout)

    def test_nonzero_exit_does_not_reboot(self):
        self.assert_held("fail", "stage2", stderr=("return code: 42",))

    def test_signal_does_not_reboot(self):
        self.assert_held("signal", "signal", stderr=("signal: 9",))

    def test_exec_failure_does_not_reboot(self):
        self.assert_held("exec-fail", "exec",
                         stderr=("Failed to exec sysupgrade: Permission denied",))

    def test_fork_failure_does_not_reboot(self):
        self.assert_held("fork-fail", "fork",
                         stderr=("Failed to fork sysupgrade",))

    def test_lost_child_does_not_reboot(self):
        result = self.assert_held("lost", "lost", count=30,
                                  stderr=("sysupgrade process lost",))
        # The guard reports at 1s; uloop and the watchdog outlive that report.
        self.assertGreaterEqual(self.ticks(result)[-1][1], 2500)

    def test_patch_only_changes_upgraded_c(self):
        text = PATCH.read_text()
        self.assertEqual(re.findall(r"^\+\+\+ b/(.+)$", text, re.M),
                         ["upgraded/upgraded.c"])
        self.assertEqual(re.findall(r"^--- a/(.+)$", text, re.M),
                         ["upgraded/upgraded.c"])
