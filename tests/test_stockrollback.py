"""Offline evidence for valid A trial, B reconcile and the B init wrapper."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image, stockrollback, ubiprobe, upgrade
from firmware.full import install
from tests import test_preloader


class Control(unittest.TestCase):
    def test_valid_states(self):
        self.assertEqual(stockrollback.parse(stockrollback.TRIAL),
                         (15, 5, 0, 0, 14, 0, 1, 0))
        self.assertEqual(stockrollback.parse(stockrollback.RETRY6),
                         (15, 6, 0, 0, 14, 0, 1, 0))
        self.assertEqual(stockrollback.parse(stockrollback.FALLBACK),
                         (14, 6, 0, 0, 15, 0, 1, 0))
        for control in (stockrollback.TRIAL, stockrollback.RETRY6,
                        stockrollback.FALLBACK, stockrollback.FALLBACK_WDT):
            fields = stockrollback.parse(control)
            self.assertEqual((fields[3], fields[7]), (0, 0))
            self.assertEqual(fields[stockrollback.B_SUCCESS], 1)
        self.assertEqual(stockrollback.MARKER_SHA256,
                         "d449607a1d27a80c48836bd603d3dcaf618befec3d8fd30e173925fff8b6f588")
        stockrollback.check_trial()
        stockrollback.check_retry6()
        stockrollback.check_fallback()
        stockrollback.check_fallback(stockrollback.FALLBACK_WDT)
        recovery = stockrollback.state()["b_protection"]["recovery"]
        self.assertIn("atomically restore", recovery)
        self.assertIn("0755 uid 0", recovery)
        self.assertIn("never delete the wrapper", recovery)
        self.assertNotIn("remove the marker and wrapper", recovery)

    def test_rejects_invalid_states(self):
        for control in (
                "0f0502000e000100",  # deliberate invalid A success 2
                "0f0500000e000000",  # B success cleared
                "0f0500010e000100",  # update byte changed
                "0f0500000f000100"):  # priorities exchanged
            with self.subTest(control=control):
                with self.assertRaises(ValueError):
                    stockrollback.check_trial(control)


class Manager(unittest.TestCase):
    """Run the actual v2 reconcile and show the unprotected repair path."""

    def test_unprotected_reconcile_repairs_a(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            try:
                cc, env = ubiprobe.toolchain()
            except (OSError, ValueError):
                self.skipTest("requires the OpenWrt target toolchain")
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            if not usr.is_dir():
                self.skipTest("requires the OpenWrt target staging tree")
            env["TMPDIR"] = tmp
            source = r'''
#define _GNU_SOURCE
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "."
#define main device_entry
#include "abmanager.c"
#undef main
#include <assert.h>

static struct ab_live saved;
static unsigned repairs, calls;

int ab_control(const struct ab_live *l,const char *next) { (void)l; (void)next; calls++; return -1; }
int ab_factory_control(const struct ab_live *l,const char *next) { (void)l; (void)next; calls++; return -1; }
int ab_live_read(struct ab_live *l) { *l=saved; return 0; }
int ab_restart(void) { calls++; return 0; }
int ab_services(const struct ab_live *l) { (void)l; return 0; }
int ab_complete(const struct ab_live *l,const struct ab_package *p) { (void)l; (void)p; calls++; return 0; }
int ab_fault(const struct ab_live *l,const struct ab_package *p) { (void)l; (void)p; repairs++; return 0; }
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *h)
{ (void)l; (void)r; (void)h; return 0; }
int ab_load(const char *path,struct ab_package *p) { (void)path; (void)p; return -1; }
void ab_close_payloads(struct ab_payloads *p) { (void)p; }
int ab_check_endc(const char *s) { (void)s; return 0; }

int main(void)
{
    struct ab_package p={0};
    struct ab_txn t={0};
    p.r.version=2;
    p.r.serial=13;
    saved.active=1;
    saved.serial=13;
    strcpy(saved.state,"confirmed");
    strcpy(saved.control,"0e0600000f000100");
    assert(ab_factory_slots(saved.control,'b'));
    assert(!reconcile(&saved,&p,&t));
    assert(repairs==1 && calls==0);
    return 0;
}
'''
            binary = folder / "manager"
            subprocess.run([cc, "-std=gnu11", "-Os", "-Werror", "-Wall", "-Wextra",
                            "-static", "-ffunction-sections", "-Wl,--gc-sections",
                            "-I", HERE / "nand", "-I", usr / "include",
                            "-x", "c", "-", HERE / "nand/abtxn.c",
                            "-L", usr / "lib", "-lmbedcrypto", "-o", binary],
                           cwd=folder, env=env, input=source, text=True,
                           check=True, timeout=60)
            subprocess.run(["qemu-aarch64", binary], cwd=folder, check=True, timeout=10)


@unittest.skipUnless(os.environ.get("RG_PRELOADER"), "set RG_PRELOADER to the audited GFH binary")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_preloader.Preloader.setUpClass()
        cls.addClassCleanup(test_preloader.Preloader.doClassCleanups)
        cls.replay = test_preloader.Preloader(methodName="runTest")

    def test_trial_control(self):
        loader, state, flag = self.replay.replay(bytes.fromhex(stockrollback.TRIAL))
        self.assertEqual((loader, state.hex(), flag), ("loader_ext_a", stockrollback.TRIAL, 0))

    def test_normal_reset_at_retry5_repeats_a(self):
        loader, state, _ = self.replay.replay(bytes.fromhex(stockrollback.TRIAL))
        self.assertEqual((loader, state.hex()), ("loader_ext_a", stockrollback.TRIAL))
        loader, state, _ = self.replay.replay(state)
        self.assertEqual((loader, state.hex()), ("loader_ext_a", stockrollback.TRIAL))

    def test_normal_entry_returns_b_after_retry6(self):
        state = bytes.fromhex(stockrollback.TRIAL)
        loader, state, _ = self.replay.replay(state)
        self.assertEqual((loader, state.hex()), ("loader_ext_a", stockrollback.TRIAL))
        loader, state, _ = self.replay.replay(state, status=2, mode=0x2000)
        self.assertEqual((loader, state.hex()), ("loader_ext_a", stockrollback.RETRY6))
        loader, state, _ = self.replay.replay(state)
        self.assertEqual((loader, state.hex()), ("loader_ext_b", stockrollback.FALLBACK))
        loader, state, _ = self.replay.replay(state)
        self.assertEqual((loader, state.hex()), ("loader_ext_b", stockrollback.FALLBACK))

    def test_wdt_entry_returns_b_after_one_a_boot(self):
        state = bytes.fromhex(stockrollback.TRIAL)
        loader, state, _ = self.replay.replay(state, status=2, mode=0x2000)
        self.assertEqual((loader, state.hex()), ("loader_ext_a", stockrollback.RETRY6))
        loader, state, _ = self.replay.replay(state, status=2, mode=0x2000)
        self.assertEqual((loader, state.hex()), ("loader_ext_b", stockrollback.FALLBACK_WDT))
        loader, state, _ = self.replay.replay(state)
        self.assertEqual((loader, state.hex()), ("loader_ext_b", stockrollback.FALLBACK_WDT))


class Protection(unittest.TestCase):
    def test_preflight_checks_exact_files(self):
        original = upgrade.read(HERE / "native/rg-ab", 8192)
        stockrollback.check_b_protection(stockrollback.WRAPPER_BYTES,
                                         stockrollback.MARKER_BYTES, original)
        for wrapper, marker, service in (
                (stockrollback.WRAPPER_BYTES + b"\n", stockrollback.MARKER_BYTES, original),
                (stockrollback.WRAPPER_BYTES, stockrollback.MARKER_BYTES + b"x", original),
                (stockrollback.WRAPPER_BYTES, stockrollback.MARKER_BYTES, original + b"\n")):
            with self.subTest():
                with self.assertRaises(ValueError):
                    stockrollback.check_b_protection(wrapper, marker, service)

    def test_installed_files_and_modes(self):
        folder = Path(tempfile.mkdtemp(dir=WORK))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        marker = folder / "marker/active"
        marker.parent.mkdir(mode=0o700)
        marker.parent.chmod(0o700)
        wrapper = folder / "rg-ab"
        wrapper.write_bytes(stockrollback.WRAPPER_BYTES)
        wrapper.chmod(0o755)
        marker.write_bytes(stockrollback.MARKER_BYTES)
        marker.chmod(0o600)
        original = folder / "rom-rg-ab"
        original.write_bytes(upgrade.read(HERE / "native/rg-ab", 8192))
        original.chmod(0o755)
        stockrollback.check_b_files(wrapper, marker, original, owner=os.geteuid())
        wrapper.chmod(0o777)
        with self.assertRaises(ValueError):
            stockrollback.check_b_files(wrapper, marker, original, owner=os.geteuid())

    def _setup(self):
        folder = Path(tempfile.mkdtemp(dir=WORK))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        log = folder / "calls"
        original = folder / "rom-rg-ab"
        original.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$RG_LOG"\n')
        original.chmod(0o755)
        marker = folder / "marker/active"
        marker.parent.mkdir(mode=0o700)
        marker.parent.chmod(0o700)
        wrapper = folder / "rg-ab"
        wrapper.write_bytes(stockrollback.wrapper(str(original), str(marker), os.geteuid()))
        wrapper.chmod(0o755)
        return folder, log, original, marker, wrapper

    def _run(self, wrapper, log, *args):
        return subprocess.run(["sh", str(wrapper), *args],
                              env=dict(os.environ, RG_LOG=str(log)),
                              capture_output=True, timeout=5)

    def test_without_marker_runs_original(self):
        _, log, _, _, wrapper = self._setup()
        result = self._run(wrapper, log, "start")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(log.read_text(), "start\n")

    def test_marker_blocks_two_reboot_cycles(self):
        _, log, _, marker, wrapper = self._setup()
        marker.write_text(stockrollback.MARKER_TEXT + "\n")
        marker.chmod(0o600)
        for _ in range(2):
            for command in ("start", "boot", "restart", "reload"):
                result = self._run(wrapper, log, command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b"automatic reconcile disabled", result.stderr)
        self.assertFalse(log.exists())

    def test_invalid_marker_fails_closed(self):
        _, log, _, marker, wrapper = self._setup()
        marker.write_text("wrong\n")
        marker.chmod(0o600)
        result = self._run(wrapper, log, "start")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"invalid B protection marker", result.stderr)
        self.assertFalse(log.exists())

    def test_symlink_marker_fails_closed(self):
        _, log, _, marker, wrapper = self._setup()
        target = marker.parent / "target"
        target.write_text(stockrollback.MARKER_TEXT + "\n")
        target.chmod(0o600)
        marker.symlink_to(target)
        result = self._run(wrapper, log, "start")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(log.exists())


class Installation(unittest.TestCase):
    """Run the generated installer against a real shell and a private root."""

    def _fixture(self, release_serial=15, release_slot="b"):
        temporary = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        upper = root / "overlay/upper/etc/init.d"
        upper.mkdir(parents=True)
        (root / "etc").symlink_to(root / "overlay/upper/etc", target_is_directory=True)
        original = root / "rom/etc/init.d/rg-ab"
        original.parent.mkdir(parents=True)
        source = (HERE / "native/rg-ab").read_bytes()
        original.write_bytes(source)
        original.chmod(0o755)
        effective = upper / "rg-ab"
        effective.write_bytes(source)
        effective.chmod(0o755)
        release = root / "rom/etc/rg500l/release"
        release.parent.mkdir(parents=True)
        release.write_bytes(f"{release_serial}\n{'a' * 32}\n{release_slot}\n".encode())
        boot = root / "proc/sys/kernel/random/boot_id"
        boot.parent.mkdir(parents=True)
        boot_id = "11111111-2222-3333-4444-555555555555"
        boot.write_text(boot_id + "\n")
        (root / "proc/mounts").write_text("ubi0_1 /overlay ubifs rw,relatime 0 0\n")
        misc = root / "dev/mtd3ro"
        misc.parent.mkdir(parents=True)
        misc.write_bytes(b"initial misc image")
        (root / "tmp").mkdir()
        (root / "tmp/rg500l-slot.lock").write_bytes(b"")
        marker = root / "overlay/rg500l-protect/active"
        wrapper = stockrollback.wrapper(
            original=str(original), marker=str(marker), owner=os.geteuid())
        script = stockrollback._install_script(
            boot_id, hashlib.sha256(release.read_bytes()).hexdigest(),
            hashlib.sha256(misc.read_bytes()).hexdigest(), root=str(root),
            wrapper_data=wrapper, owner=os.geteuid())
        return root, original, release, boot, boot_id, misc, wrapper, script

    def _run(self, root, script, name="rg-stockinstall.fixture"):
        path = root / "tmp" / name
        path.write_bytes(script)
        return subprocess.run(["sh", path], cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=False)

    def _verify(self, root, original, wrapper):
        marker = root / "overlay/rg500l-protect/active"
        backup = root / "overlay/rg500l-protect/rg-ab.original"
        effective = root / "etc/init.d/rg-ab"
        upper = root / "overlay/upper/etc/init.d/rg-ab"
        self.assertEqual(effective.read_bytes(), wrapper)
        self.assertEqual(upper.read_bytes(), wrapper)
        self.assertEqual(marker.read_bytes(), stockrollback.MARKER_BYTES)
        self.assertEqual(backup.read_bytes(), original.read_bytes())
        self.assertEqual(effective.stat().st_uid, os.geteuid())
        self.assertEqual(marker.stat().st_uid, os.geteuid())
        self.assertEqual(backup.stat().st_uid, os.geteuid())
        self.assertEqual(marker.parent.stat().st_uid, os.geteuid())
        self.assertEqual(effective.stat().st_mode & 0o7777, 0o755)
        self.assertEqual(marker.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(backup.stat().st_mode & 0o7777, 0o755)
        self.assertEqual(marker.parent.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(marker.stat().st_nlink, 1)
        self.assertEqual(backup.stat().st_nlink, 1)
        self.assertEqual(effective.stat().st_nlink, 1)
        for folder in (effective.parent, marker.parent):
            self.assertFalse(list(folder.glob("rg-ab.new.*")))
            self.assertFalse(list(folder.glob(".*.new.*")))
            self.assertFalse(list(folder.glob(".active.*")))
            self.assertFalse(list(folder.glob(".rg-ab.original.*")))

    def test_shell_installs_exact_wrapper_and_marker(self):
        root, original, _, _, _, _, wrapper, script = self._fixture()
        result = self._run(root, script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"RG-STOCKROLLBACK installed", result.stdout)
        self._verify(root, original, wrapper)

    def test_second_run_is_read_only(self):
        root, original, _, _, _, _, wrapper, script = self._fixture()
        self.assertEqual(self._run(root, script).returncode, 0)
        paths = [root / "etc/init.d/rg-ab", root / "overlay/rg500l-protect/active",
                 root / "overlay/rg500l-protect/rg-ab.original"]
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
        result = self._run(root, script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"already installed", result.stdout)
        self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns)
                          for path in paths}, before)

    def test_bindings_reject_without_writes(self):
        for change in ("boot", "release", "misc", "serial", "slot"):
            with self.subTest(change=change):
                root, original, release, boot, boot_id, misc, wrapper, script = self._fixture(
                    release_serial=14 if change == "serial" else 15,
                    release_slot="a" if change == "slot" else "b")
                args = [boot_id, hashlib.sha256(release.read_bytes()).hexdigest(),
                        hashlib.sha256(misc.read_bytes()).hexdigest()]
                if change == "boot":
                    args[0] = "99999999-2222-3333-4444-555555555555"
                elif change == "release":
                    args[1] = "0" * 64
                elif change == "misc":
                    args[2] = "0" * 64
                bad = stockrollback._install_script(
                    *args, root=str(root), wrapper_data=wrapper, owner=os.geteuid())
                result = self._run(root, bad, f"rg-stockinstall.{change}")
                self.assertNotEqual(result.returncode, 0, change)
                self.assertEqual((root / "etc/init.d/rg-ab").read_bytes(), original.read_bytes())
                self.assertFalse((root / "overlay/rg500l-protect/active").exists())

    def test_unknown_original_or_marker_rejected(self):
        for change in ("original", "marker"):
            with self.subTest(change=change):
                root, original, _, _, _, _, wrapper, script = self._fixture()
                if change == "original":
                    (root / "etc/init.d/rg-ab").write_bytes(b"unexpected service\n")
                else:
                    marker = root / "overlay/rg500l-protect/active"
                    marker.parent.mkdir(parents=True)
                    marker.write_text("wrong\n")
                    marker.chmod(0o600)
                result = self._run(root, script, f"rg-stockinstall.{change}")
                self.assertNotEqual(result.returncode, 0, change)
                self.assertEqual((root / "etc/init.d/rg-ab").read_bytes(),
                                 original.read_bytes() if change == "marker" else b"unexpected service\n")
                self.assertFalse((root / "overlay/rg500l-protect/rg-ab.original").exists())

    def test_partial_installation_rejected(self):
        root, original, _, _, _, _, wrapper, script = self._fixture()
        self.assertEqual(self._run(root, script).returncode, 0)
        (root / "overlay/rg500l-protect/active").unlink()
        result = self._run(root, script)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((root / "etc/init.d/rg-ab").read_bytes(), wrapper)
        self.assertEqual((root / "overlay/upper/etc/init.d/rg-ab").read_bytes(), wrapper)
        self.assertFalse((root / "overlay/rg500l-protect/active").exists())

    def test_lock_contention_rejected(self):
        root, original, _, _, _, _, wrapper, script = self._fixture()
        with (root / "tmp/rg500l-slot.lock").open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self._run(root, script, "rg-stockinstall.lock")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((root / "etc/init.d/rg-ab").read_bytes(), original.read_bytes())
        self.assertFalse((root / "overlay/rg500l-protect/active").exists())

    def test_install_script_input_validation(self):
        with self.assertRaises(ValueError):
            stockrollback.install_script("not-a-boot-id", "a" * 64, "b" * 64)
        with self.assertRaises(ValueError):
            stockrollback.install_script(
                "11111111-2222-3333-4444-555555555555", "A" * 64, "b" * 64)
        with self.assertRaises(ValueError):
            stockrollback.install_script(
                "11111111-2222-3333-4444-555555555555", "a" * 64, "short")

    def test_script_contains_no_a_or_nand_write(self):
        script = stockrollback.install_script(
            "11111111-2222-3333-4444-555555555555", "a" * 64, "b" * 64)
        for token in (b"/dev/mtd27", b"/dev/mtd28", b"/dev/mtd29", b"/dev/mtd40",
                      b"/dev/mtd41", b"/dev/mtd42",
                      b"flash_erase", b"nandwrite", b"ab_image_sync"):
            self.assertNotIn(token, script)
        self.assertIn(stockrollback.WRAPPER_BYTES[:-1], script)
        self.assertIn(stockrollback.MARKER_BYTES[:-1], script)


if __name__ == "__main__":
    unittest.main()
