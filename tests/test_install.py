"""First install and recovery with synthetic snapshots and no device transport."""
import gzip
import hashlib
import io
from pathlib import Path
import re
import tarfile
import tempfile
import unittest
from unittest.mock import call, patch

from firmware import backup, install
from kernel import trial


START = b"01234567-89ab-cdef-0123-456789abcdef"
CONFIRMED = "0e0600000f010100"
TMP = "/tmp/rg500l.12345678"
MOUNTS = ("10 1 0:21 / /tmp rw - tmpfs tmpfs rw\n"
          "11 1 0:22 / /overlay rw - ubifs ubi0:rootfs_data rw\n")
SIZES = {i: 64 for i in (3, 49, 27, 28, 29, 40, 41, 42)}
OLD = {i: bytes([i]) * size for i, size in SIZES.items()}
NEW = {29: b"new rootfs", 28: b"new signature", 27: b"new boot"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Install(unittest.TestCase):
    def setUp(self):
        self.taint = self.enterContext(patch.object(trial, "HOST_TAINT"))
        self.taint.read_text.return_value = "0\n"
        self.enterContext(patch("builtins.print"))
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.snapshot = self.work / "original"
        self.snapshot.mkdir()
        for i, data in OLD.items():
            (self.snapshot / f"mtd{i}").write_bytes(data)
        self.config = self.snapshot / "b-config.tar.gz"
        with tarfile.open(self.config, "w:gz") as tar:
            info = tarfile.TarInfo("etc/config/network")
            info.size = 3
            tar.addfile(info, io.BytesIO(b"lan"))
        self.manifest = self.snapshot / "SHA256SUMS"
        self.manifest.write_text("".join(f"{digest(p.read_bytes())}  {p.name}\n"
                                         for p in self.snapshot.iterdir()))
        self.enterContext(patch.object(install, "WORK", self.work))
        self.enterContext(patch.object(backup, "SIZES", SIZES))
        self.enterContext(patch.object(backup, "ORIGINAL", self.snapshot))
        self.verify = self.enterContext(patch.object(backup, "verify"))
        self.candidate = self.enterContext(patch.object(install, "candidate", return_value=NEW))

        # Run the actual kernel.trial.guard against simulated sysfs readings.
        self.flash = OLD.copy()
        self.written = []
        self.upload = None
        self.commands = []
        self.replies = {}
        self.read = self.enterContext(patch.object(trial, "read", return_value=START))
        self.control = self.enterContext(patch.object(trial, "control", return_value=CONFIRMED))
        self.enterContext(patch.object(trial, "shell", side_effect=self.shell))
        self.running = self.enterContext(patch.object(trial, "check_running"))
        self.choose = self.enterContext(patch.object(trial, "choose_a"))
        self.run = self.enterContext(patch.object(install.subprocess, "run", side_effect=self.transport))

    def transport(self, args, *, check):
        self.assertTrue(check)
        self.assertEqual(args[0], trial.DEV)
        if args[1] == "push":
            self.assertEqual(args[3], TMP)
            self.upload = args[2].read_bytes()
        else:
            self.assertEqual(args[1:], ["reboot"])
            self.choose.assert_called_once_with(CONFIRMED)

    def shell(self, cmd):
        self.commands.append(cmd)
        for key, value in self.replies.items():
            if key in cmd:
                return value
        if cmd == "cat /sys/class/ubi/ubi*/mtd_num":
            return "42 48"
        if cmd == "cat /sys/class/ubi/ubi0/mtd_num":
            return "42"
        if cmd == "sha256sum /dev/mtd49ro":
            return trial.PMT + "  /dev/mtd49ro"
        if cmd.startswith("cat /sys/class/mtd/mtd28/name "):
            return "rootfs_sig_a 324009984 1048576 4096 262144 0 0"
        for i, (name, offset, size) in trial.GEOMETRY.items():
            if cmd.startswith(f"cat /sys/class/mtd/mtd{i}/name "):
                return f"{name} {offset} {size} 4096 262144 0 0"
        if cmd == "cat /proc/self/mountinfo":
            return MOUNTS
        if cmd == ("ls -ln /dev/mtd29 /dev/mtd29ro /dev/mtd28 "
                   "/dev/mtd28ro /dev/mtd27 /dev/mtd27ro"):
            return "\n".join(f"crw------- 1 0 0 90,  {i} Dec 14 20:21 /dev/mtd{i//2}"
                             + ("ro" if i%2 else "") for i in range(54,60))
        if m := re.fullmatch(r"sha256sum (/dev/mtd(27|28|29|40|41)ro)", cmd):
            return f"{digest(self.flash[int(m[2])])}  {m[1]}"
        if cmd.startswith("df -k /tmp "):
            return "65536"
        if cmd == "mktemp /tmp/rg500l.XXXXXXXX":
            return TMP
        if cmd == "sha256sum " + TMP:
            return f"{digest(self.upload)}  {TMP}"
        if cmd == "rm -f " + TMP:
            self.upload = None
            return ""
        if "flash_erase" in cmd:
            i = int(re.search(r"/dev/mtd(\d+)", cmd)[1])
            self.assertIn(i, (29, 28, 27))
            self.assertEqual(cmd, f'test "$(cat /proc/sys/kernel/random/boot_id)" = {START.decode()} && '
                             f"test -c /dev/mtd{i} && test ! -L /dev/mtd{i} && "
                             f"flash_erase -q /dev/mtd{i} 0 0 && nandwrite -q -p -k /dev/mtd{i} {TMP} && sync")
            self.written.append(i)
            self.write(i)
            return ""
        self.fail(cmd)

    def write(self, i):
        self.flash[i] = self.upload.ljust(SIZES[i], b"\xff")

    def assert_no_trial(self):
        self.choose.assert_not_called()
        self.assertNotIn(call([trial.DEV, "reboot"], check=True), self.run.call_args_list)

    def test_read_only_by_default_even_for_recovery(self):
        install.install()
        install.install(restore=True)
        self.assertEqual(self.verify.call_args_list, [call(self.snapshot)] * 2)
        self.candidate.assert_called_once_with(install.disk.OUTPUT)
        self.assertEqual(self.running.call_count, 2)
        self.assertFalse(any("mktemp" in cmd or "rm -f" in cmd for cmd in self.commands))
        self.run.assert_not_called()
        self.assert_no_trial()

    def test_host_oops_between_upload_and_erase(self):
        def upload(*args, **kwargs):
            self.transport(*args, **kwargs)
            self.taint.read_text.return_value = "12928"
        with patch.object(install.subprocess, "run", side_effect=upload), self.assertRaisesRegex(
                ValueError, "host kernel fault"):
            install.install(write=True)
        self.assert_no_trial()

    def test_reuse_complete_set_without_flash(self):
        self.flash.update({i:data.ljust(SIZES[i], b"\xff") for i,data in NEW.items()})
        install.install(reuse=True)
        self.run.assert_not_called()
        self.assert_no_trial()
        for i in NEW:
            good = self.flash[i]
            self.flash[i] = good[:-1]+b"x"
            with self.subTest(mtd=i), self.assertRaisesRegex(ValueError, "refusing to reuse"):
                install.install(write=True,reuse=True)
            self.flash[i] = good
        self.assert_no_trial()
        self.run.assert_not_called()
        install.install(write=True,reuse=True)
        self.assertEqual(self.written, [])
        self.run.assert_called_once_with([trial.DEV,"reboot"],check=True)
        self.choose.assert_called_once_with(CONFIRMED)

    def test_incomplete_duplicate_and_linked_manifest(self):
        lines = self.manifest.read_text().splitlines()
        for line in lines:
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "incomplete"):
                self.manifest.write_text("\n".join(x for x in lines if x != line))
                install.install(write=True, restore=True)
        self.manifest.write_text("\n".join(lines + [lines[0]]))
        with self.assertRaisesRegex(ValueError, "invalid recovery"):
            install.install(write=True)
        self.manifest.rename(self.work / "other")
        self.manifest.symlink_to(self.work / "other")
        with self.assertRaisesRegex(ValueError, "unsafe recovery"):
            install.install(write=True)
        self.read.assert_not_called()

    def test_failed_snapshot_verification_and_empty_configuration(self):
        self.verify.side_effect = ValueError("bad root signature")
        with self.assertRaisesRegex(ValueError, "bad root signature"):
            install.install(write=True)
        self.verify.side_effect = None
        with tarfile.open(self.config, "w:gz"):
            pass
        with self.assertRaisesRegex(ValueError, "empty B configuration"):
            install.install(write=True, restore=True)
        self.read.assert_not_called()

    def test_restored_bytes_must_still_match_verified_snapshot(self):
        for data in (b"x" * SIZES[27], OLD[27][:-1]):
            with self.subTest(size=len(data)), self.assertRaisesRegex(ValueError, "mtd27"):
                (self.snapshot / "mtd27").write_bytes(data)
                install.install(write=True, restore=True)
        self.read.assert_not_called()

    def test_fallback_identity_and_all_backed_up_a_partitions(self):
        for i, restore in [(27, False), (28, False), (29, False), (40, False), (41, True)]:
            with (self.subTest(i=i), patch.dict(self.flash, {i: b"unknown"}),
                  self.assertRaisesRegex(ValueError, f"mtd{i}")):
                install.install(write=True, restore=restore)
        self.running.side_effect = ValueError("wrong device")
        with self.assertRaisesRegex(ValueError, "wrong device"):
            install.install(write=True, restore=True)
        self.run.assert_not_called()
        self.assert_no_trial()

    def test_non_target_and_oversize_rejected_before_transfer(self):
        for bad in (NEW | {40: b"B"}, {29: b"x"}, NEW | {27: b"x" * 65}, NEW | {28: b""}):
            self.candidate.return_value = bad
            with self.subTest(parts=bad), self.assertRaises(ValueError):
                install.install(write=True)
        self.read.assert_not_called()
        self.run.assert_not_called()

    def test_attached_mounted_or_wrong_nodes(self):
        for dev, source in [("31:29", "/dev/root"), ("0:32", "/dev/mtd27ro"),
                            ("0:33", "/dev/mtdblock28"), ("0:34", "mtd:rootfs_a"),
                            ("0:35", "/dev/block/by-name/boot_a")]:
            self.replies = {"mountinfo": MOUNTS + f"12 1 {dev} / /mnt ro - jffs2 {source} ro"}
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "mounted"):
                install.install(write=True, restore=True)
        for cmd, reply in (("ubi*/mtd_num", "42 27"), ("ubi*/mtd_num", "42 28"),
                           ("ubi*/mtd_num", "42 29"), ("mountinfo", ""),
                           ("mountinfo", MOUNTS.replace("tmpfs", "ubifs")),
                           ("ls -ln", "crw------- 1 0 0 90, 80 Dec 14 20:21 /dev/mtd27"),
                           ("mtd28/name", "rootfs_sig_a 324009984 1048576 4096 262144 0 1"),
                           ("mtd28/name", "rootfs_sig_b 324009984 1048576 4096 262144 0 0"),
                           ("mtd49ro", "wrong PMT")):
            self.replies = {cmd: reply}
            with self.subTest(cmd=cmd, reply=reply), self.assertRaises(ValueError):
                install.install(write=True)
        self.run.assert_not_called()
        self.assert_no_trial()

    def test_device_node_substitution(self):
        listing = self.shell("ls -ln /dev/mtd29 /dev/mtd29ro /dev/mtd28 "
                             "/dev/mtd28ro /dev/mtd27 /dev/mtd27ro")
        for wrong in (listing.replace("90,", "91,"), listing.replace(" 54 ", " 55 "),
                      listing.replace("crw", "brw"), listing.replace("mtd29ro", "mtd29"),
                      listing.replace("mtd29ro", "mtd42ro"), listing.split("\n", 1)[1],
                      listing + "\n" + listing.splitlines()[0]):
            self.replies = {"ls -ln": wrong}
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "device node"):
                install.install(write=True)
        self.run.assert_not_called()
        self.assert_no_trial()

    def test_unconfirmed_b_or_boot_change(self):
        self.control.return_value = trial.TRY_A
        with self.assertRaisesRegex(ValueError, "confirmed B"):
            install.install(write=True)
        self.control.return_value = CONFIRMED
        self.read.side_effect = [START, START, b"b" * 36]
        with self.assertRaisesRegex(ValueError, "boot changed"):
            install.install(write=True)
        self.run.assert_not_called()
        self.assert_no_trial()

    def test_bad_upload_never_erases(self):
        self.replies = {"sha256sum " + TMP: digest(b"bad") + "  " + TMP}
        with self.assertRaisesRegex(ValueError, "upload"):
            install.install(write=True)
        self.assertIsNone(self.upload)
        self.assertFalse(self.written)
        self.assert_no_trial()

    def test_changes_while_uploading_stop_before_erase(self):
        def mutate(args, *, check):
            self.transport(args, check=check)
            self.flash[29] = b"concurrent change"

        self.run.side_effect = mutate
        for restore in (False, True):
            self.flash = OLD | ({29: b"partial"} if restore else {})
            with self.subTest(restore=restore), self.assertRaisesRegex(ValueError, "during transfer"):
                install.install(write=True, restore=restore)
            self.assertFalse(self.written)
            self.assertIsNone(self.upload)
            self.assert_no_trial()

    def test_new_ubi_attachment_after_upload_blocks_erase(self):
        def attach(args, *, check):
            self.transport(args, check=check)
            self.replies = {"ubi*/mtd_num": "42 28"}

        self.run.side_effect = attach
        with self.assertRaisesRegex(ValueError, "attached"):
            install.install(write=True)
        self.assertFalse(self.written)
        self.assertIsNone(self.upload)
        self.assert_no_trial()

    def test_successful_trial_without_post_write_reads(self):
        install.install(write=True)
        self.assertEqual(self.written, [29, 28, 27])
        for i in self.written:
            written = next(n for n, cmd in enumerate(self.commands)
                           if f"flash_erase -q /dev/mtd{i} " in cmd)
            self.assertNotIn(f"sha256sum /dev/mtd{i}ro", self.commands[written + 1:])
        self.assertEqual(self.flash, OLD | {i: data.ljust(64, b"\xff") for i, data in NEW.items()})
        self.choose.assert_called_once_with(CONFIRMED)
        self.assertEqual(self.run.call_args_list[-1], call([trial.DEV, "reboot"], check=True))

    def test_write_error_stops_before_slot_selection(self):
        with patch.object(self, "write", side_effect=ValueError("device command failed")):
            with self.assertRaisesRegex(ValueError, "device command failed"):
                install.install(write=True)
        self.assertEqual(self.written, [29])
        self.assertIsNone(self.upload)
        self.assert_no_trial()

    def test_interrupted_install_and_interrupted_restore(self):
        def interrupt(i):
            if i == 28:
                self.flash[i] = self.upload[:3]
                raise KeyboardInterrupt
            normal(i)

        normal = self.write
        with patch.object(self, "write", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                install.install(write=True)
            self.assertEqual(self.written, [29, 28])
            with self.assertRaisesRegex(ValueError, "unbacked"):
                install.install(write=True)
            with self.assertRaises(KeyboardInterrupt):
                install.install(write=True, restore=True)
            self.assertEqual(self.written, [29, 28, 29, 28])
        self.candidate.side_effect = AssertionError("recovery must not need a candidate")
        install.install(write=True, restore=True)
        install.install(write=True, restore=True)
        self.assertEqual(self.written, [29, 28, 29, 28, 28])
        self.assertEqual(self.flash, OLD)
        self.assertIsNone(self.upload)
        self.assert_no_trial()

    def test_failed_selection_does_not_reboot(self):
        self.choose.side_effect = ValueError("boot control readback")
        with self.assertRaisesRegex(ValueError, "boot control readback"):
            install.install(write=True)
        self.assertNotIn(call([trial.DEV, "reboot"], check=True), self.run.call_args_list)


class Candidate(unittest.TestCase):
    def test_signed_boot_must_bind_verified_root(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        package = work / "package"
        package.mkdir()
        lines = []
        for i, data in NEW.items():
            name = install.SLOTS[i]
            (package / name).write_bytes(data)
            lines.append(f"{digest(data)}  {name}\n")
        (package / "SHA256SUMS").write_text("".join(lines))
        root_hash = digest(b"signed volume")
        initramfs = gzip.compress(root_hash.encode())
        native = b"kernel" + initramfs
        for name, data in (("usr/initramfs_inc_data", initramfs), ("arch/arm64/boot/Image", native)):
            path = work / name
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
        with (patch.object(install.disk, "KERNEL", work),
              patch.object(install.root, "verify", return_value=root_hash) as verify,
              patch.object(install.image, "device_tree", return_value=b"tree"),
              patch.object(install.image, "validated", return_value=native) as validated,
              patch.object(install.image, "check_kernel")):
            self.assertEqual(install.candidate(package), NEW)
            verify.assert_called_once_with(NEW[29], NEW[28])
            validated.assert_called_once_with(NEW[27], b"tree")
            verify.return_value = digest(b"other signed volume")
            with self.assertRaisesRegex(ValueError, "not bound"):
                install.candidate(package)
            (package / install.SLOTS[27]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "artifact digest"):
                install.candidate(package)
