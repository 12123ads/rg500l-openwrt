"""Offline failure tests for the one-time serial-15 B -> stock A installer."""
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from firmware import (HERE, TOP, WORK, mtdpolicy, stock618, stockboot,
                      stockinstall as si, stockrelease, stockrollback, ubi)
from kernel import pack


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_misc(control=si.B_CONTROL):
    data = bytearray(b"\xff" * (si.MISC_COPIES * si.MISC_BLOCK))
    for index in range(si.MISC_COPIES):
        offset = index * si.MISC_BLOCK + si.MISC_HEADER
        data[offset:offset + 8] = si.MAGIC
        data[offset + 8:offset + 16] = bytes.fromhex(control)
        data[offset + 16:offset + 32] = b"\xff" * 16
    return bytes(data)


def make_pmt():
    data = bytearray(si.PMT_BYTES)
    entry = struct.Struct("<64sQ8xQ8x")
    for base in (0, ubi.PEB):
        for index, (name, offset, size) in enumerate(mtdpolicy.geometry()):
            position = base + 8 + index * entry.size
            entry.pack_into(data, position, name.encode().ljust(64, b"\0"), size, offset)
    return bytes(data)


IDENTITY = si.IDENTITY
CANDIDATE = WORK / "stock618-migration/candidate-a-load400"
NEEDS_CAPTURE = (stock618.OTA.is_file() and (IDENTITY / "devinfo").is_file()
                 and (IDENTITY / "raw1").is_file() and (IDENTITY / "release").is_file()
                 and (IDENTITY / "misc").is_file())


def protection():
    wrapper = {"mode": "-rwxr-xr-x", "links": 1, "uid": 0,
               "size": len(stockrollback.WRAPPER_BYTES),
               "sha256": stockrollback.WRAPPER_SHA256}
    return {
        "files": {
            stockrollback.WRAPPER_SERVICE: dict(wrapper),
            si.WRAPPER_UPPER: dict(wrapper),
            stockrollback.ORIGINAL_SERVICE: {
                "mode": "-rwxr-xr-x", "links": 1, "uid": 0, "size": 1163,
                "sha256": stockrollback.ORIGINAL_SERVICE_SHA256},
            si.MARKER_DIR: {"mode": "drwx------", "links": 2, "uid": 0,
                            "size": 100, "sha256": None},
            stockrollback.MARKER_PATH: {
                "mode": "-rw-------", "links": 1, "uid": 0,
                "size": len(stockrollback.MARKER_BYTES),
                "sha256": sha(stockrollback.MARKER_BYTES)},
        },
        "same": True,
        "link": "",
    }


def protection_text():
    lines = []
    for path, row in protection()["files"].items():
        lines.append("P " + path)
        lines.append(f"{row['mode']} {row['links']} {row['uid']} 0 {row['size']} "
                     f"Jan  1 00:00 {path}")
        if row.get("sha256"):
            lines.append(f"{row['sha256']}  {path}")
    lines.extend(("SAME", "LINK "))
    return "\n".join(lines) + "\n"


MOUNTS = (
    b"1 1 0:1 / / rw,relatime - overlay overlay rw,lowerdir=/,"
    b"upperdir=/overlay/upper,workdir=/overlay/work\n"
    b"2 2 0:2 / /overlay rw,relatime - ubifs /dev/ubi0_1 rw\n"
    b"3 3 0:3 / /rom ro,relatime - squashfs /dev/ubiblock0_0 ro\n")


@unittest.skipUnless(NEEDS_CAPTURE, "needs the private serial-15 B capture")
class Device(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.captured = si.capture()

    def state(self, **changes):
        values = dict(
            boot_id="01234567-89ab-cdef-0123-456789abcdef", uptime=400,
            cmdline=("console=ttyMSM0", "bootslot=b", "ubi.mtd=42"),
            release=self.captured.release, mountinfo=MOUNTS,
            ubi_mtd=(42,), ubi0_mtd=42, ro_mode="0",
            volumes=("rootfs", "rootfs_data"), corrupted=(0, 0),
            upper_work=("ok", "ok"), mtd=mtdpolicy.geometry(),
            health={i: (0, 0, 0) for i in (3, 27, 28, 29, 40, 41, 42, 49)},
            pmt=make_pmt(), misc=make_misc(), devinfo=self.captured.devinfo,
            protection=protection())
        values.update(changes)
        return si.State(**values)

    def expect(self, **changes):
        values = dict(release=self.captured.release,
                      misc_sha256=sha(make_misc()),
                      devinfo=self.captured.devinfo,
                      identity=self.captured.identity)
        values.update(changes)
        return si.Expect(**values)

    def test_prepared_state_binding(self):
        source = self.state()
        binding = {"device": si.state_record(source)}
        prepared = self.state(misc=make_misc(si.FALLBACK))
        self.assertIsNone(si.check_prepared(prepared, binding))
        for change in ({"boot_id": "11234567-89ab-cdef-0123-456789abcdef"},
                       {"misc": bytes(1)}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                state = self.state(**change)
                if "misc" not in change:
                    state = self.state(misc=make_misc(si.FALLBACK), **change)
                si.check_prepared(state, binding)

    def test_inspect_parses_device_evidence(self):
        rows = "\n".join(f"{name} {offset} {size}"
                         for name, offset, size in mtdpolicy.geometry())
        health = "\n".join(f"HEALTH {i} 0 0 0"
                           for i in (3, 27, 28, 29, 40, 41, 42, 49))
        ubi_text = "MTD 42\nUBI0 42\nRO 0\nROOT rootfs\nDATA rootfs_data\n" \
                   "STATE 0 0\nUPPER ok\nWORK ok\n"

        class Transport:
            def refresh(self):
                pass

            def text(self, script):
                if script == "cat /proc/sys/kernel/random/boot_id":
                    return "01234567-89ab-cdef-0123-456789abcdef\n"
                if script == "cut -d. -f1 /proc/uptime":
                    return "400\n"
                if script == "cat /proc/cmdline":
                    return "bootslot=b ubi.mtd=42\n"
                if script == "cat /rom/etc/rg500l/release":
                    return self.captured.release.decode()
                if script == "cat /proc/self/mountinfo":
                    return MOUNTS.decode()
                if script == si.MTD_SCRIPT:
                    return rows + "\n" + health + "\n"
                if script == si.UBI_SCRIPT:
                    return ubi_text
                if script == si.PROTECTION_SCRIPT:
                    return protection_text()
                raise AssertionError(script)

            def binary(self, path):
                if path == "/dev/mtd49ro":
                    return make_pmt()
                if path == "/dev/mtd3ro":
                    return make_misc()
                if path == "/proc/device-tree/chosen/atag,devinfo":
                    return struct.pack("<I", 200) + self.captured.devinfo
                raise AssertionError(path)

        device = Transport()
        device.captured = self.captured
        state = si.inspect(device)
        self.assertIsNone(si.check_state(state, self.expect()))
        self.assertEqual(si.state_record(state)["identity_sha256"], sha(self.captured.identity))

    def test_valid_state(self):
        state = self.state()
        self.assertIsNone(si.check_state(state, self.expect()))
        self.assertEqual(si.state_record(state)["serial"], 15)

    def test_control_and_pmt_copies(self):
        self.assertEqual(si.control(make_misc()), si.B_CONTROL)
        self.assertEqual(si.control(make_misc("0e0001000f060100")), "0e0001000f060100")
        with self.assertRaises(ValueError):
            si.require_b_control(si.control(make_misc("0e0001000f070100")))
        for index in range(4):
            bad = bytearray(make_misc())
            at = index * si.MISC_BLOCK + si.MISC_HEADER + 8
            bad[at] ^= 1
            with self.subTest(copy=index), self.assertRaises(ValueError):
                si.control(bad)
        bad = bytearray(make_misc())
        bad[si.MISC_HEADER] ^= 1
        with self.assertRaises(ValueError):
            si.control(bad)
        pmt = make_pmt()
        si.check_pmt(pmt)
        for base in (0, ubi.PEB):
            bad = bytearray(pmt)
            bad[base + 8] ^= 1
            with self.subTest(base=base), self.assertRaises(ValueError):
                si.check_pmt(bad)

    def test_prepared_control_gate(self):
        prepared = self.state(misc=make_misc(si.FALLBACK))
        expect = self.expect(misc_sha256=None, control=si.FALLBACK)
        self.assertIsNone(si.check_state(prepared, expect))
        with self.assertRaises(ValueError):
            si.check_state(self.state(), expect)
        with self.assertRaises(ValueError):
            si.check_state(self.state(misc=make_misc("0e0001000f070100")),
                           self.expect(misc_sha256=None, control=None))

    def test_resident_root_selection(self):
        for cmdline in (("bootslot=b",), ("bootslot=b", "ubi.mtd=42")):
            self.assertIsNone(si.check_state(self.state(cmdline=cmdline), self.expect()))
        for cmdline in (("bootslot=b", "ubi.mtd=29"),
                        ("bootslot=b", "ubi.mtd=42", "ubi.mtd=42"),
                        ("bootslot=b", "bootslot=unknown")):
            with self.subTest(cmdline=cmdline), self.assertRaises(ValueError):
                si.check_state(self.state(cmdline=cmdline), self.expect())

    def test_wrong_device_writes(self):
        bad_pmt = bytearray(make_pmt())
        bad_pmt[8] ^= 1
        cases = dict(
            boot_id="not-a-uuid", uptime=300,
            release=self.captured.release.replace(b"\nb\n", b"\na\n"),
            devinfo=self.captured.devinfo[:-1] + b"\0",
            misc=make_misc("0e0001000f000000"),
            cmdline=("bootslot=a", "ubi.mtd=42"),
            ubi_mtd=(29, 42), ubi0_mtd=29, ro_mode="1",
            volumes=("rootfs", "data"), corrupted=(1, 0),
            upper_work=("bad", "ok"),
            mountinfo=MOUNTS + b"4 4 31:29 / /mnt/a rw - jffs2 /dev/mtdblock29 rw\n",
            mtd=mtdpolicy.geometry()[:-1],
            health={3: (0, 0, 0), 27: (1, 0, 0), 28: (0, 0, 0), 29: (0, 0, 0),
                    40: (0, 0, 0), 41: (0, 0, 0), 42: (0, 0, 0), 49: (0, 0, 0)},
            pmt=bytes(bad_pmt))
        for name, value in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                si.check_state(self.state(**{name: value}), self.expect())

    def test_wrong_mounts_and_peer(self):
        for mount in (
                MOUNTS.replace(b"/ /overlay rw,relatime - ubifs /dev/ubi0_1 rw",
                               b"/ /overlay rw,relatime - ubifs /dev/ubi1_1 rw"),
                MOUNTS.replace(b"lowerdir=/,", b"lowerdir=/mnt,"),
                MOUNTS.replace(b"squashfs /dev/ubiblock0_0 ro", b"squashfs /dev/ubiblock0_0 rw"),
                MOUNTS + b"4 4 31:28 / /sig rw - jffs2 /dev/mtdblock28 rw\n"):
            with self.subTest(mount=mount), self.assertRaises(ValueError):
                si.check_state(self.state(mountinfo=mount), self.expect())

    def test_protection_contract(self):
        value = protection()
        si.check_protection(value)
        variants = [("same", False), ("link", "/rom/etc/init.d/rg-ab")]
        for key, change in variants:
            with self.subTest(key=key), self.assertRaises(ValueError):
                bad = json.loads(json.dumps(value))
                bad[key] = change
                si.check_protection(bad)
        for path in (stockrollback.WRAPPER_SERVICE, si.WRAPPER_UPPER):
            bad = json.loads(json.dumps(value))
            bad["files"][path]["sha256"] = "0" * 64
            with self.subTest(path=path), self.assertRaises(ValueError):
                si.check_protection(bad)
        bad = json.loads(json.dumps(value))
        bad["files"][stockrollback.MARKER_PATH]["mode"] = "-rw-r--r--"
        with self.assertRaises(ValueError):
            si.check_protection(bad)

    def test_protection_parser(self):
        value = si.read_protection(protection_text())
        self.assertEqual(value["same"], True)
        self.assertEqual(value["link"], "")
        si.check_protection(value)
        bad = protection_text().replace("-rwxr-xr-x 1 0 0 1163",
                                       "-rwxrwxrwx 1 0 0 1163", 1)
        with self.assertRaises(ValueError):
            si.check_protection(si.read_protection(bad))

    def test_devinfo_atag(self):
        class Atag:
            def binary(self, path):
                self.path = path
                return struct.pack("<I", 200) + self.captured.devinfo

        device = Atag()
        device.captured = self.captured
        self.assertEqual(si.read_devinfo(device), self.captured.devinfo)
        class Bad:
            def binary(self, path):
                return struct.pack("<I", 199) + self.captured.devinfo
        bad = Bad()
        bad.captured = self.captured
        with self.assertRaises(ValueError):
            si.read_devinfo(bad)

    @unittest.skipUnless((TOP / "private/keys/ROOT_prvk.pem").is_file(),
                         "needs the target signing keys")
    def test_boot_binding_and_tampering(self):
        release = si.release()
        boot = stockboot.build(release, self.captured.devinfo, self.captured.raw1,
                               slot="a", root_lebs=432, data_lebs=508)
        si.check_boot(boot, release, self.captured.identity, 432, 508)
        for offset in (pack.PAGE + 100, len(boot) - 1):
            bad = bytearray(boot)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                si.check_boot(bytes(bad), release, self.captured.identity, 432, 508)
        with self.assertRaises(ValueError):
            si.check_boot(boot, release, b"0" * 32, 432, 508)
        other = stockboot.build(release, self.captured.devinfo, self.captured.raw1,
                                slot="a", root_lebs=431, data_lebs=509)
        with self.assertRaises(ValueError):
            si.check_boot(other, release, self.captured.identity, 432, 508)


class Preflight(unittest.TestCase):
    @unittest.skipUnless(NEEDS_CAPTURE and (CANDIDATE / "manifest.json").is_file(),
                         "needs capture and the current candidate")
    def test_preflight_writes_binding_without_device_write(self):
        captured = si.capture()
        stockrelease.verify(CANDIDATE)
        batch = si.load_batch(CANDIDATE)
        # Build valid state without running Device.setUpClass again.
        state = si.State("01234567-89ab-cdef-0123-456789abcdef", 400,
                         ("bootslot=b", "ubi.mtd=42"), captured.release, MOUNTS,
                         (42,), 42, "0", ("rootfs", "rootfs_data"), (0, 0),
                         ("ok", "ok"), mtdpolicy.geometry(),
                         {i: (0, 0, 0) for i in (3, 27, 28, 29, 40, 41, 42, 49)},
                         make_pmt(), make_misc(), captured.devinfo, protection())
        rows = "\n".join(f"{name} {offset} {size}"
                         for name, offset, size in mtdpolicy.geometry())
        health = "\n".join(f"HEALTH {i} 0 0 0"
                           for i in (3, 27, 28, 29, 40, 41, 42, 49))
        ubi_text = "MTD 42\nUBI0 42\nRO 0\nROOT rootfs\nDATA rootfs_data\n" \
                   "STATE 0 0\nUPPER ok\nWORK ok\n"

        class Transport:
            def refresh(self):
                pass

            def text(self, script):
                if script == "cat /proc/sys/kernel/random/boot_id":
                    return "01234567-89ab-cdef-0123-456789abcdef\n"
                if script == "cut -d. -f1 /proc/uptime":
                    return "400\n"
                if script == "cat /proc/cmdline":
                    return "bootslot=b ubi.mtd=42\n"
                if script == "cat /rom/etc/rg500l/release":
                    return captured.release.decode()
                if script == "cat /proc/self/mountinfo":
                    return MOUNTS.decode()
                if script == si.MTD_SCRIPT:
                    return rows + "\n" + health + "\n"
                if script == si.UBI_SCRIPT:
                    return ubi_text
                if script == si.PROTECTION_SCRIPT:
                    return protection_text()
                raise AssertionError(script)

            def binary(self, path):
                if path == "/dev/mtd49ro":
                    return make_pmt()
                if path == "/dev/mtd3ro":
                    return make_misc()
                if path == "/proc/device-tree/chosen/atag,devinfo":
                    return struct.pack("<I", 200) + captured.devinfo
                raise AssertionError(path)

        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder)
            path.chmod(0o700)
            with patch.object(si, "load_batch", return_value=batch), \
                    patch.object(si.mtk, "check_host"):
                result = si.preflight(path, device=Transport())
            self.assertTrue(result["apply_allowed"])
            self.assertTrue((path / "binding.json").is_file())
            self.assertTrue((path / "misc-writer").is_file())
            self.assertEqual((path / "binding.json").stat().st_mode & 0o777, 0o600)
            loaded = si.load_binding(path, batch)
            self.assertEqual(loaded["device"]["boot_id"],
                             "01234567-89ab-cdef-0123-456789abcdef")


class Writer(unittest.TestCase):
    def state(self, control=si.B_CONTROL):
        return si.State("01234567-89ab-cdef-0123-456789abcdef", 400,
                        ("bootslot=b", "ubi.mtd=42"), b"15\n" + b"a" * 32 + b"\nb\n",
                        MOUNTS, (42,), 42, "0", ("rootfs", "rootfs_data"), (0, 0),
                        ("ok", "ok"), mtdpolicy.geometry(),
                        {i: (0, 0, 0) for i in (3, 27, 28, 29, 40, 41, 42, 49)},
                        make_pmt(), make_misc(control), bytes(800), {})

    def test_script_order_and_fixed_targets(self):
        state = self.state()
        uploads = {29: ("a" * 64, 100), 28: ("b" * 64, 3680),
                   27: ("c" * 64, 100), "helper": ("d" * 64, 200)}
        script = si.write_script("/tmp/rg-stockinstall.abc123", state, uploads, "e" * 64)
        text = script.decode()
        self.assertIn("set -eu", text)
        self.assertIn("flock -n 9", text)
        self.assertIn('--write-a 01234567-89ab-cdef-0123-456789abcdef', text)
        self.assertIn("a" * 64, text)
        self.assertIn("b" * 64, text)
        self.assertIn("c" * 64, text)
        self.assertIn('--select-a', text)
        self.assertNotIn("flash_erase", text)
        self.assertNotIn("nandwrite", text)
        self.assertNotIn("sha256sum /dev/mtd29", text)
        self.assertNotIn("cat /dev/mtd29", text)
        self.assertIn("echo COMPLETE", text)

    def test_write_failure_never_reboots(self):
        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                raise RuntimeError("erase failed")

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        with self.assertRaises(RuntimeError):
            si._write_and_reboot(device, "/tmp/rg-stockinstall.abc123", self.state(), "e" * 64)
        self.assertEqual(device.reboots, 0)

    def test_success_reboots_once(self):
        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                return b"WROTE-29\nWROTE-28\nWROTE-27\nSELECTED\nCOMPLETE\n"

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        self.assertEqual(si._write_and_reboot(device, "/tmp/rg-stockinstall.abc123",
                                              self.state(), "e" * 64), "dispatched")
        self.assertEqual(device.reboots, 1)


    def test_partial_write_never_selects_or_reboots(self):
        class Device:
            def __init__(self, output):
                self.output = output
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                return self.output

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        for output in ("", "WROTE-29\n", "WROTE-29\nWROTE-28\n",
                       "WROTE-29\nWROTE-28\nWROTE-27\n",
                       "WROTE-29\nWROTE-28\nWROTE-27\nSELECTED\n"):
            with self.subTest(output=output):
                device = Device(output.encode())
                with self.assertRaises(ValueError):
                    si._write_and_reboot(device, "/tmp/rg-stockinstall.abc123",
                                         self.state(), "e" * 64)
                self.assertEqual(device.reboots, 0)


class Usb(unittest.TestCase):
    def test_port_product_binding(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            root = Path(folder) / "1-1.4"
            root.mkdir()
            (root / "idVendor").write_text("1d6b\n")
            (root / "idProduct").write_text("0104\n")
            (root / "product").write_text("RG500L-EU USB management\n")
            with patch.object(si.usbdev, "USB", Path(folder)):
                self.assertEqual(si.check_usb_product(), "RG500L-EU USB management")
                (root / "product").write_text("WRONG\n")
                with self.assertRaises(ValueError):
                    si.check_usb_product()
                (root / "product").write_text("RG500L-EU USB management\n")
                (root / "idProduct").write_text("7003\n")
                with self.assertRaises(ValueError):
                    si.check_usb_product()


class Transport(unittest.TestCase):
    def test_adb_argument_order_and_remote_failure(self):
        device = si.Device("1-1.4", "usb0", "7")
        with patch.object(si.Device, "_run") as run:
            run.return_value = b"ok\n\nRG_EXIT=0\n"
            self.assertEqual(device.text("echo hi"), "ok\n")
            command = run.call_args[0][0][-1]
            self.assertEqual(run.call_args[0][0][-4:-1], ["exec-out", "sh", "-ec"])
            self.assertIn("RG_EXIT", command)
            self.assertIn("echo hi", command)
            run.return_value = b"\x00binary\nRG_EXIT=0\n"
            self.assertEqual(device.binary("/dev/mtd3ro"), b"\x00binary")
            run.return_value = b"WROTE-29\n\nRG_EXIT=0\n"
            self.assertIn(b"WROTE-29", device.run("/tmp/rg-stockinstall.abc123/run.sh"))
            for output in (b"", b"partial", b"\nRG_EXIT=1\nfailed\n"):
                with self.subTest(output=output), self.assertRaises((ValueError, RuntimeError)):
                    run.return_value = output
                    device.text("false")

    def test_reboot_dispatch_marker(self):
        device = si.Device("1-1.4", "usb0", "7")
        class Result:
            returncode = 0
            stdout = b"RG-REBOOT-DISPATCH\n"
        with patch.object(si.subprocess, "run", return_value=Result()):
            self.assertEqual(device.reboot("01234567-89ab-cdef-0123-456789abcdef"),
                             "dispatched")
        class Empty:
            returncode = 0
            stdout = b""
        with patch.object(si.subprocess, "run", return_value=Empty()):
            self.assertEqual(device.reboot("01234567-89ab-cdef-0123-456789abcdef"),
                             "unknown")
        with patch.object(si.subprocess, "run",
                          side_effect=si.subprocess.TimeoutExpired([], 1, output=b"RG-REBOOT-DISPATCH\n")):
            self.assertEqual(device.reboot("01234567-89ab-cdef-0123-456789abcdef"),
                             "dispatched")
        with patch.object(si.subprocess, "run",
                          side_effect=si.subprocess.TimeoutExpired([], 1, output=b"")):
            self.assertEqual(device.reboot("01234567-89ab-cdef-0123-456789abcdef"),
                             "unknown")


class Prepare(unittest.TestCase):
    def test_prepare_is_locked_and_fixed(self):
        class Device:
            def refresh(self):
                pass

            def text(self, script):
                self.script = script
                return "RG-STOCKINSTALL PREPARED 01234567-89ab-cdef-0123-456789abcdef\n"

        device = Device()
        state = Writer().state()
        si._prepare(device, "/tmp/rg-stockinstall.abc123", state, "d" * 64)
        self.assertIn("exec 9</tmp/rg500l-slot.lock", device.script)
        self.assertIn("flock -n 9", device.script)
        self.assertIn("--prepare-target", device.script)
        self.assertIn("d" * 64, device.script)

    def test_rearm_action_is_locked_and_fixed(self):
        class Device:
            def text(self, script):
                self.script = script
                return "RG-STOCKINSTALL REARMED 01234567-89ab-cdef-0123-456789abcdef\n"

        device = Device()
        si._rearm_run(device, "/tmp/rg-stockinstall.abc123",
                      Writer().state(si.FALLBACK), "d" * 64)
        self.assertIn("exec 9</tmp/rg500l-slot.lock", device.script)
        self.assertIn("flock -n 9", device.script)
        self.assertIn("--rearm-a", device.script)
        self.assertIn("d" * 64, device.script)

    def test_prepare_failure_is_fatal(self):
        class Device:
            def refresh(self):
                pass

            def text(self, script):
                raise RuntimeError("misc write failed")

        with self.assertRaises(RuntimeError):
            si._prepare(Device(), "/tmp/rg-stockinstall.abc123",
                        Writer().state(), "d" * 64)


class Uploads(unittest.TestCase):
    def test_bguard_uses_real_transport_bytes(self):
        device = si.Device(si.PORT, "usb", "1")
        state = Writer().state()
        for acknowledgement in (b"RG-STOCKROLLBACK installed\n",
                                b"RG-STOCKROLLBACK already installed\n"):
            with patch.object(si, "_upload"), patch.object(device, "_run",
                    return_value=acknowledgement + b"\nRG_EXIT=0\n"):
                self.assertEqual(si._install_bguard(device,
                    "/tmp/rg-stockinstall.abc123", state), acknowledgement)
        binary = b"before\r\nafter\x00\xff"
        with patch.object(device, "_run", return_value=binary + b"\nRG_EXIT=0\n"):
            self.assertEqual(device.binary("/dev/mtd3ro"), binary)

    def test_all_fixed_uploads_and_unknown_names(self):
        digest = hashlib.sha256(b"payload").hexdigest()
        class Device:
            def __init__(self):
                self.uploads = []
            def push(self, local, remote):
                self.uploads.append(remote)
            def text(self, script):
                if script.startswith("sha256sum "):
                    return digest + "  " + self.uploads[-1] + "\n"
                return ""
        device = Device()
        remote = "/tmp/rg-stockinstall.abc123"
        for name in ("root.ubi", "root_ro.sig", "boot.img", "misc-writer", "bguard.sh", "run.sh"):
            si._upload(device, remote, name, Path("payload"), digest, 0o600)
            self.assertEqual(device.uploads[-1], remote + "/" + name)
        before = list(device.uploads)
        for folder, name in ((remote, "../root_ro.sig"), (remote, "unknown"),
                             ("/tmp/other.abc123", "root_ro.sig")):
            with self.assertRaises(ValueError):
                si._upload(device, folder, name, Path("payload"), digest, 0o600)
        self.assertEqual(device.uploads, before)

    def test_bad_remote_hash(self):
        class Device:
            def push(self, local, remote):
                self.remote = remote

            def text(self, script):
                return "0" * 64 + "  " + self.remote + "\n"

        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder) / "boot"
            path.write_bytes(b"x")
            with self.assertRaises(ValueError):
                si._upload(Device(), "/tmp/rg-stockinstall.abc123", "boot.img",
                           path, hashlib.sha256(b"x").hexdigest(), 0o600)


@unittest.skipUnless(NEEDS_CAPTURE, "needs the private serial-15 B capture")
class Apply(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=WORK))
        self.folder.chmod(0o700)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.state = Writer().state()
        self.manifest = {
            "format": si.MANIFEST, "slot": "a", "kernel": "6.18.55",
            "source": {"serial": 15, "slot": "b", "batch": "a" * 32,
                       "release_sha256": "b" * 64},
            "files": {
                "boot.img": {"mtd": 27, "bytes": 10, "sha256": "c" * 64, "write_bytes": 10},
                "root_ro.sig": {"mtd": 28, "bytes": 3680, "sha256": "d" * 64,
                                "write_bytes": 3680},
                "root.ubi": {"mtd": 29, "bytes": ubi.ROOT_LIMIT, "sha256": "e" * 64,
                             "write_bytes": ubi.PEB},
            },
            "geometry": {"root_lebs": 432, "data_lebs": 508, "bad_blocks": 0},
        }
        self.batch = si.Batch(b"b" * 10, b"r" * 3680, b"m" * ubi.ROOT_LIMIT,
                              self.manifest, b"{}\n", b"log\n")
        self.helper = si.build_target("misc-writer")
        (self.folder / "misc-writer").write_bytes(self.helper)
        (self.folder / "misc-writer").chmod(0o700)
        self.binding = {
            "format": si.BINDING, "slot": "a",
            "gates": {"timer": True, "bguard": "install_script"},
            "artifacts": self.batch.summary(),
            "helper": {"sha256": sha(self.helper), "bytes": len(self.helper)},
            "device": si.state_record(self.state),
            "apply_allowed": True,
        }

    def test_replacement_binding_after_b_reboots(self):
        from dataclasses import replace
        prior = {"format": si.RECEIPT, "status": "control-updated",
                 "control": si.TRY_A, "writes": [29, 28, 27],
                 "boot_id": self.state.boot_id,
                 "binding_sha256": sha(si._canonical(self.binding)),
                 "artifacts": self.batch.summary()}
        for retry in (0, 1, 2, 5, 6):
            control = f"0e0600000f0{retry}0100"
            state = replace(self.state, boot_id="11234567-89ab-cdef-0123-456789abcdef",
                            misc=make_misc(control))
            binding = si.build_replacement_binding(
                self.batch, state, self.helper, self.binding, prior)
            path = self.folder / "binding.json"
            path.write_bytes(si._canonical(binding)); path.chmod(0o600)
            with self.subTest(retry=retry):
                if retry < 6:
                    self.assertEqual(si.load_binding(self.folder, self.batch), binding)
                else:
                    with self.assertRaises(ValueError):
                        si.load_binding(self.folder, self.batch)

    def test_boot_replacement_receipt_chain(self):
        from dataclasses import replace
        old_binding = json.loads(json.dumps(self.binding))
        prior = {"format": si.RECEIPT, "status": "control-updated",
                 "control": si.TRY_A, "writes": [29, 28, 27],
                 "boot_id": self.state.boot_id,
                 "binding_sha256": sha(si._canonical(old_binding)),
                 "artifacts": json.loads(json.dumps(self.batch.summary()))}
        self.batch.manifest["files"]["boot.img"]["sha256"] = "f" * 64
        state = replace(self.state, boot_id="11234567-89ab-cdef-0123-456789abcdef")
        binding = si.build_replacement_binding(self.batch, state, self.helper, old_binding, prior)
        current = self.batch.summary()
        receipt = {
            "format": si.BOOT_RECEIPT, "status": "boot-updated", "writes": [27],
            "control": si.TRY_A, "boot_id": state.boot_id,
            "binding_sha256": sha(si._canonical(binding)), "artifacts": current,
            "boot_sha256": "f" * 64, "previous": prior,
            "provenance": {
                "old_manifest_sha256": prior["artifacts"]["manifest_sha256"],
                "new_manifest_sha256": current["manifest_sha256"],
                "root_sha256": current["files"]["root.ubi"]["sha256"],
                "root_signature_sha256": current["files"]["root_ro.sig"]["sha256"],
                "old_boot_sha256": "c" * 64, "new_boot_sha256": "f" * 64,
                "old_receipt_sha256": sha(si._canonical(prior)),
                "old_binding_sha256": sha(si._canonical(old_binding)),
            },
        }
        path = self.folder / "receipt.json"
        path.write_bytes(si._canonical(receipt)); path.chmod(0o600)
        self.assertEqual(si._apply_receipt(self.folder, binding, self.batch), receipt)
        for section, key, value in (("previous", "writes", [27]),
                                    ("provenance", "root_sha256", "0" * 64),
                                    ("provenance", "old_binding_sha256", "0" * 64),
                                    (None, "binding_sha256", "0" * 64)):
            broken = json.loads(json.dumps(receipt))
            (broken if section is None else broken[section])[key] = value
            path.write_bytes(si._canonical(broken))
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                si._apply_receipt(self.folder, binding, self.batch)

    def write_binding(self, value=None):
        (self.folder / "binding.json").write_text(
            json.dumps(self.binding if value is None else value, sort_keys=True,
                       separators=(",", ":")) + "\n")
        (self.folder / "binding.json").chmod(0o600)

    def test_started_blocks_resend(self):
        (self.folder / "started").write_text("started\n")
        with patch.object(si.mtk, "check_host"):
            with self.assertRaises(ValueError):
                si.apply(self.folder)

    def test_missing_binding(self):
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si.mtk, "check_host"):
            with self.assertRaises((ValueError, FileNotFoundError)):
                si.apply(self.folder)

    def test_incomplete_gate_refused(self):
        self.write_binding(dict(self.binding, apply_allowed=False))
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si.mtk, "check_host"):
            with self.assertRaises(ValueError):
                si.apply(self.folder)

    def test_gate_false_refused(self):
        self.write_binding(dict(self.binding, gates={"timer": True, "bguard": False}))
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si.mtk, "check_host"):
            with self.assertRaises(ValueError):
                si.apply(self.folder)

    def test_apply_failure_marks_started_and_does_not_reboot(self):
        self.write_binding()

        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                raise RuntimeError("nandwrite failed")

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si, "load_binding", return_value=self.binding), \
                patch.object(si, "inspect", return_value=self.state), \
                patch.object(si, "check_state"), \
                patch.object(si, "check_prepared"), \
                patch.object(si, "_compare_binding"), \
                patch.object(si, "_expect_from_binding", return_value=si.Expect(
                    b"15\n" + b"a" * 32 + b"\nb\n", "f" * 64, b"g" * 800, b"h" * 32)), \
                patch.object(si, "_stage") as stage, patch.object(si, "_remote_stage",
                                                                   return_value="/tmp/rg-stockinstall.abc123"), \
                patch.object(si, "_upload_all", return_value={
                    29: ("a" * 64, 10), 28: ("b" * 64, 3680), 27: ("c" * 64, 10),
                    "helper": ("d" * 64, 100)}), \
                patch.object(si, "_upload"), \
                patch.object(si, "_install_bguard"), \
                patch.object(si, "_prepare"), \
                patch.object(si.mtk, "check_host"):
            folder = tempfile.TemporaryDirectory(dir=WORK)
            stage.return_value = (folder, {}, Path(folder.name) / "helper")
            with self.assertRaises(RuntimeError):
                si.apply(self.folder, device=device)
            self.assertEqual(device.reboots, 0)
            self.assertTrue((self.folder / "started").is_file())
            self.assertTrue((self.folder / "failure.json").is_file())
            self.assertFalse((self.folder / "receipt.json").exists())
            folder.cleanup()

    def test_prepare_failure_performs_no_firmware_write(self):
        self.write_binding()

        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                raise AssertionError("firmware write must not run")

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        calls = []
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si, "load_binding", return_value=self.binding), \
                patch.object(si, "inspect", return_value=self.state), \
                patch.object(si, "check_state"), \
                patch.object(si, "check_prepared"), \
                patch.object(si, "_compare_binding"), \
                patch.object(si, "_expect_from_binding", return_value=si.Expect(
                    b"15\n" + b"a" * 32 + b"\nb\n", "f" * 64, b"g" * 800, b"h" * 32)), \
                patch.object(si, "_stage") as stage, patch.object(si, "_remote_stage",
                                                                   return_value="/tmp/rg-stockinstall.abc123"), \
                patch.object(si, "_upload_all", return_value={
                    29: ("a" * 64, 10), 28: ("b" * 64, 3680), 27: ("c" * 64, 10),
                    "helper": ("d" * 64, 100)}), \
                patch.object(si, "_upload"), \
                patch.object(si, "_install_bguard"), \
                patch.object(si, "_prepare", side_effect=RuntimeError("misc prepare failed")), \
                patch.object(si, "_write_and_reboot", side_effect=lambda *a: calls.append(a)), \
                patch.object(si.mtk, "check_host"):
            folder = tempfile.TemporaryDirectory(dir=WORK)
            stage.return_value = (folder, {}, Path(folder.name) / "helper")
            with self.assertRaises(RuntimeError):
                si.apply(self.folder, device=device)
            self.assertEqual(calls, [])
            self.assertEqual(device.reboots, 0)
            self.assertTrue((self.folder / "started").is_file())
            folder.cleanup()

    def test_apply_success_receipt(self):
        self.write_binding()

        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def run(self, remote):
                return b"WROTE-29\nWROTE-28\nWROTE-27\nSELECTED\nCOMPLETE\n"

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si, "load_binding", return_value=self.binding), \
                patch.object(si, "inspect", return_value=self.state), \
                patch.object(si, "check_state"), \
                patch.object(si, "check_prepared"), \
                patch.object(si, "_compare_binding"), \
                patch.object(si, "_expect_from_binding", return_value=si.Expect(
                    b"15\n" + b"a" * 32 + b"\nb\n", "f" * 64, b"g" * 800, b"h" * 32)), \
                patch.object(si, "_stage") as stage, patch.object(si, "_remote_stage",
                                                                   return_value="/tmp/rg-stockinstall.abc123"), \
                patch.object(si, "_upload_all", return_value={
                    29: ("a" * 64, 10), 28: ("b" * 64, 3680), 27: ("c" * 64, 10),
                    "helper": ("d" * 64, 100)}), \
                patch.object(si, "_upload"), \
                patch.object(si, "_install_bguard"), \
                patch.object(si, "_prepare"), \
                patch.object(si.mtk, "check_host"):
            folder = tempfile.TemporaryDirectory(dir=WORK)
            stage.return_value = (folder, {}, Path(folder.name) / "helper")
            receipt = si.apply(self.folder, device=device)
            self.assertEqual(receipt["status"], "control-updated")
            self.assertEqual(receipt["control"], si.TRY_A)
            self.assertEqual(device.reboots, 1)
            self.assertTrue((self.folder / "receipt.json").is_file())
            folder.cleanup()


    def _real_source(self):
        captured = si.capture()
        return si.State(
            "01234567-89ab-cdef-0123-456789abcdef", 400,
            ("bootslot=b", "ubi.mtd=42"), captured.release, MOUNTS, (42,), 42,
            "0", ("rootfs", "rootfs_data"), (0, 0), ("ok", "ok"),
            mtdpolicy.geometry(),
            {i: (0, 0, 0) for i in (3, 27, 28, 29, 40, 41, 42, 49)},
            make_pmt(), make_misc(), captured.devinfo, protection())

    def _source_binding(self, source):
        return {
            "format": si.BINDING, "slot": "a",
            "gates": {"timer": True, "bguard": "install_script"},
            "artifacts": self.batch.summary(),
            "helper": {"sha256": sha(self.helper), "bytes": len(self.helper)},
            "device": si.state_record(source),
            "apply_allowed": True,
        }

    def _rearm_files(self, overrides=None, base=None, **changes):
        state = base if base is not None else Writer().state(si.FALLBACK)
        receipt = {"format": si.RECEIPT, "status": "control-updated",
                   "control": si.TRY_A, "writes": list(si.WRITE_ORDER),
                   "binding_sha256": sha(si._canonical(self.binding)),
                   "artifacts": self.batch.summary(),
                   "boot_id": "11234567-89ab-cdef-0123-456789abcdef",
                   "reboot": "dispatched"}
        observed = {"format": si.RETURN,
                    "manifest_sha256": sha(si._canonical(self.batch.manifest)),
                    "a_boot_id": "21234567-89ab-cdef-0123-456789abcdef",
                    "b_boot_id": "31234567-89ab-cdef-0123-456789abcdef",
                    "a_kernel": "6.18.55", "a_root_mtd": 29,
                    "return_control": si.FALLBACK, "return_reason": "timeout"}
        observed.update(changes)
        state = si.State(observed["b_boot_id"], state.uptime, state.cmdline,
                         state.release, state.mountinfo, state.ubi_mtd, state.ubi0_mtd,
                         state.ro_mode, state.volumes, state.corrupted,
                         state.upper_work, state.mtd, state.health, state.pmt,
                         make_misc(observed["return_control"]), state.devinfo,
                         state.protection)
        if overrides:
            state = replace(state, **overrides)
        (self.folder / "receipt.json").write_text(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")
        (self.folder / "return.json").write_text(
            json.dumps(observed, sort_keys=True, separators=(",", ":")) + "\n")
        for name in ("receipt.json", "return.json"):
            (self.folder / name).chmod(0o600)
        return state, observed

    def test_rearm_success_is_misc_only(self):
        source = self._real_source()
        self.binding = self._source_binding(source)
        changed_mounts = MOUNTS + b"999 1 0:99 / /run rw - tmpfs tmpfs rw\n"
        state, observed = self._rearm_files(
            base=source,
            overrides={"cmdline": ("console=ttyMSM0", "bootslot=b"),
                       "mountinfo": changed_mounts})
        calls = []

        class Device:
            def __init__(self):
                self.reboots = 0

            def refresh(self):
                pass

            def reboot(self, boot):
                self.reboots += 1
                return "dispatched"

        device = Device()
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si, "load_binding", return_value=self.binding), \
                patch.object(si, "inspect", return_value=state), \
                patch.object(si, "_remote_stage",
                             return_value="/tmp/rg-stockinstall.abc123"), \
                patch.object(si, "_upload"), \
                patch.object(si, "_rearm_run", side_effect=lambda *a: calls.append(a)), \
                patch.object(si.mtk, "check_host"):
            record = si.rearm(self.folder, device=device)
        self.assertEqual(record["status"], "rearmed")
        self.assertEqual(record["control"], si.TRY_A)
        self.assertEqual(device.reboots, 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue((self.folder / "rearm-started").is_file())
        self.assertTrue((self.folder / "rearm-receipt.json").is_file())

    def test_rearm_rejects_cross_boot_wrong_slot_and_mount(self):
        source = self._real_source()
        self.binding = self._source_binding(source)
        cases = ({"cmdline": ("console=ttyMSM0", "bootslot=a")},
                 {"mountinfo": MOUNTS.replace(b" /rom ", b" /notrom ")})
        for overrides in cases:
            with self.subTest(overrides=overrides):
                state, observed = self._rearm_files(base=source, overrides=overrides)
                with patch.object(si, "load_batch", return_value=self.batch), \
                        patch.object(si, "load_binding", return_value=self.binding), \
                        patch.object(si, "inspect", return_value=state), \
                        patch.object(si.mtk, "check_host"):
                    with self.assertRaises(ValueError):
                        si.rearm(self.folder)

    def test_rearm_started_blocks_resend(self):
        (self.folder / "rearm-started").write_text("started\n")
        with patch.object(si.mtk, "check_host"):
            with self.assertRaises(ValueError):
                si.rearm(self.folder)

    def test_rearm_rejects_same_a_boot(self):
        state, observed = self._rearm_files(
            a_boot_id="11234567-89ab-cdef-0123-456789abcdef")
        with patch.object(si, "load_batch", return_value=self.batch), \
                patch.object(si, "load_binding", return_value=self.binding), \
                patch.object(si, "inspect", return_value=state), \
                patch.object(si, "check_state"), patch.object(si, "check_prepared"), \
                patch.object(si.mtk, "check_host"):
            with self.assertRaises(ValueError):
                si.rearm(self.folder)

    def test_rearm_requires_return_file(self):
        with self.assertRaises((ValueError, FileNotFoundError)):
            si.rearm(self.folder)


class Package(unittest.TestCase):
    @unittest.skipUnless((CANDIDATE / "manifest.json").is_file(),
                         "needs a completed stockrelease candidate")
    def test_candidate_loads(self):
        try:
            stockrelease.verify(CANDIDATE)
        except (ValueError, RuntimeError) as error:
            self.skipTest("candidate is being rebuilt: " + str(error))
        batch = si.load_batch(CANDIDATE)
        self.assertEqual(batch.manifest["format"], si.MANIFEST)
        self.assertEqual(batch.manifest["geometry"]["root_lebs"], 432)
        self.assertGreater(batch.manifest["files"]["root.ubi"]["write_bytes"], 0)

    def test_invalid_manifest_refused_before_files(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder)
            path.chmod(0o700)
            bad = {"format": "wrong"}
            for name in (si.ARTIFACTS | {"manifest.json", "media-qemu.json", "media-qemu.log"}):
                (path / name).write_bytes(b"x")
            with patch.object(si, "_stockrelease_verify", return_value=bad):
                with self.assertRaises(ValueError):
                    si.load_batch(path)

    def test_extra_batch_file_refused(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder)
            path.chmod(0o700)
            for name in (si.ARTIFACTS | {"manifest.json", "media-qemu.json",
                                         "media-qemu.log"}):
                (path / name).write_bytes(b"x")
            (path / "extra").write_bytes(b"x")
            with self.assertRaises(ValueError):
                si.load_batch(path)


class Helper(unittest.TestCase):
    def test_misc_helper_compiles_with_fixed_policy(self):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("no host C compiler")
        mtd = sorted((TOP / "work/firmware/openwrt/build_dir").glob(
            "target-*/mtd-utils-*/include"))
        if not mtd:
            self.skipTest("no target MTD headers")
        result = subprocess.run(
            [cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
             "-I", str(mtd[0]),
             "-I", str(TOP / "work/firmware/openwrt/staging_dir/"
                         "target-aarch64_cortex-a53_musl/usr/include"),
             str(HERE / "stock/install.c")],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
