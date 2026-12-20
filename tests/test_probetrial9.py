"""Run the serial-9 host protocol against isolated scripted USB boots and local receipts."""
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import probetrial9 as p

UIDS = [f"00000000-0000-4000-8000-{n:012x}" for n in range(1, 6)]
HEADER = "00414230ffffffff"
TAIL = "ff" * 16
DIGEST = "1" * 64
KEY_BYTES = b"same unit ROM public key\n"


def status():
    return dict(model=8, result="ok", active="b", serial=9, batch=p.BATCH, state="recovery",
                control=p.RECOVERY, trust="verified", phase="complete", reason="incomplete",
                evidence="receipt", matched_pairs=None, pair=None, online_upgrade=False)


def note(value):
    return struct.pack("<III", 4, len(value), 3) + b"GNU\0" + value


def learning(vid):
    return (f"predicted=18656 occupied=0 matches=0 rx=1 rxd4=0x2028ffff reason=0x03 "
            f"rx_index=32767 tx_vid={vid} discarded=0\n")


class Boot:
    def __init__(self, lab, n):
        self.lab = lab
        self.boot = UIDS[n]
        self.link = (str(n + 1), "usb-test", str(n + 10))
        self.slot = "a" if n % 2 else "b"
        self.control = p.BOOTED_A if self.slot == "a" else p.RECOVERY
        self.up = 15 if self.slot == "a" else 310
        self.pub = KEY_BYTES
        self.status = status()
        self.storage = dict(lab.pins)
        self.staging = "/tmp/rg-probetrial9.Abc123\n"
        self.pstore = p.SHA((self.boot + "console").encode()) + " 0"
        self.klog = DIGEST + " 0"
        self.build = p.BUILD_ID
        self.issued = []
        self.uploads = []
        self.commands = []
        self.media_error = None
        self.ack_override = None
        self.reboot_reply = b""
        self.sample_override = None

    def push(self, local, remote):
        self.uploads.append(remote)
        if local == p.CANDIDATE:
            self.lab.image_uploads += 1

    def read(self, script, timeout=90, *, before_dispatch=None):
        if before_dispatch is not None:
            before_dispatch()
        self.commands.append(script)
        if script == p.COPIES:
            return ((HEADER + self.control + TAIL + "\n") * 4).encode()
        if script == "cut -d. -f1 /proc/uptime":
            return f"{self.up}\n".encode()
        if script.startswith("if test -e /sys/bus/nvmem/"):
            return b"N" + bytes(800)
        if script == "cat " + p.ROM_KEY:
            return self.pub
        if script == "cat /rom/etc/rg500l/release":
            return p.abrelease.marker(9, p.BATCH, "b")
        if script.startswith("sha256sum "):
            return "".join(f"{self.storage[f]}  {f}\n" for f in script.split()[1:]).encode()
        if script == "/rom/usr/sbin/rg-ab status":
            return json.dumps(self.status).encode() + b"\n"
        if script == "/rom/usr/sbin/rg-ab check-seed":
            return f"installed {p.BATCH} {DIGEST}\n".encode()
        if script == p.abfield._LOGS:
            return f"{self.boot}\n{self.klog}\n{DIGEST} 0\nabsent\n{self.pstore}\n".encode()
        if "mktemp -d " in script:
            return self.staging.encode()
        if "./rg-abprobe9 " in script:
            op, boot, mode = script.split("./rg-abprobe9 ")[1].split()
            self.issued.append((op, mode))
            if self.media_error == op:
                raise ValueError("device acknowledgement lost")
            if op == "commit":
                self.control = p.trial.TRY_A
                if mode == "install":
                    self.lab.writes += 1
                if self.ack_override is not None:
                    return self.ack_override
            return f"RG-ABPROBE9 {op} {boot} {mode} {p.RECOVERY} {self.control}\n".encode()
        if "ubus call system reboot" in script:
            assert self.control == p.trial.TRY_A
            self.lab.reboots += 1
            return self.reboot_reply
        if script == "cat /sys/kernel/notes":
            return note(bytes.fromhex(self.build))
        if script == "cat /sys/class/net/eth0/device/rg_ppe":
            row = "submitted=0 misses=0 failed=0 slot=0 mib_valid=0 packets=0 fallback=0 rx_valid=0"
            return ("running=1 returned=0 discarded=0 collisions=0 bridge_submitted=0 same_flow=0\n"
                    f"up {row}\ndown {row}\n").encode()
        if " > " + p.ATTR in script:
            cmd = script.split(" > " + p.ATTR)[0].split()[-1]
            self.lab.frames.append((self.boot, cmd))
            return (self.sample_override or learning(7 if cmd == "learn-vlan" else 0)).encode()
        if any(marker in script for marker in
               (p.A_GUARD, p.returnb._ECC, p.returnb._TMP, "unconfirmed trial timeout")):
            return b""
        raise AssertionError(f"unexpected field operation: {script}")


class HostTrial(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.journal = root / "probetrial9"
        self.pins = {"/dev/mtd27ro": "2" * 64, "/dev/mtd40ro": "3" * 64,
                     "/dev/mtd41ro": "4" * 64, "/dev/mtd49ro": p.trial.PMT,
                     "/dev/ubi0_0": "5" * 64, "/overlay/rg-ab/current/manifest.json": p.RELEASE}
        media = {i: self.pins[f"/dev/mtd{i}ro"] for i in (40, 41, 49)}
        self.assets = p.Assets(dict(root_sha256="5" * 64), KEY_BYTES, "6" * 64, media,
                               self.pins["/dev/mtd27ro"], "7" * 64)
        self.build = stack.enter_context(patch.object(p.Assets, "helper", return_value="8" * 64))
        self.writes = self.image_uploads = self.reboots = 0
        self.frames = []
        self.clock = 1000
        self.boots = [Boot(self, n) for n in range(5)]
        self.boots[2].storage["/dev/mtd27ro"] = self.assets.candidate
        self.boots[4].storage["/dev/mtd27ro"] = self.assets.candidate
        self.index = 0
        for name, value in (("JOURNAL", self.journal), ("WORK", root)):
            stack.enter_context(patch.object(p, name, value))
        stack.enter_context(patch.object(p, "assets", return_value=self.assets))
        self.health = stack.enter_context(patch.object(p.trial, "check_host"))
        stack.enter_context(patch.object(p.resident, "exclusive", return_value=nullcontext()))
        stack.enter_context(patch.object(p.abbuild, "_unit", return_value=p.SHA(b"0" * 32)))
        stack.enter_context(patch.object(p, "_transport", return_value="10"))
        stack.enter_context(patch.object(p, "_link", return_value=("10", "usb-test", "2")))
        stack.enter_context(patch.object(p, "Device", side_effect=lambda _: self.boots[self.index]))
        stack.enter_context(patch.object(p, "_new_boot", side_effect=self.next_boot))
        stack.enter_context(patch.object(p.time, "monotonic", side_effect=lambda: self.clock))
        stack.enter_context(patch.object(p.time, "sleep", side_effect=self.advance))

    def next_boot(self, previous, deadline):
        self.index += 1
        self.clock += 15 if self.index % 2 else 305
        boot = self.boots[self.index]
        if boot.slot == "b":
            boot.up = 4
        return boot

    def advance(self, seconds):
        self.clock += seconds
        self.boots[self.index].up += seconds

    def test_default_authenticates_stable_b_without_upload_or_reservation(self):
        found = p.execute()
        self.assertEqual((found["next"], found["boot_id"]), ("learn", UIDS[0]))
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.build.called)
        self.assertFalse(self.boots[0].uploads or self.boots[0].issued or self.frames or self.reboots)
        self.assertTrue(any("/dev/mtd27ro" in cmd and "/dev/mtd49ro" in cmd
                            for cmd in self.boots[0].commands))

    def test_two_explicit_distinct_rounds_record_actual_bytes_and_return(self):
        first = p.execute("learn", UIDS[0])
        self.assertEqual(first["result"]["return"]["reason"], "option-header")
        self.assertEqual((first["return_boot_id"], self.writes, self.reboots), (UIDS[2], 1, 1))
        # The first return verifies fallback without rereading the just-written partition.
        self.assertFalse(any("/dev/mtd27ro" in cmd for cmd in self.boots[2].commands))
        self.assertEqual(p.execute()["mode"], "reuse")
        self.assertTrue(any("/dev/mtd27ro" in cmd for cmd in self.boots[2].commands))
        with self.assertRaises(ValueError):
            p.execute("learn-vlan", UIDS[0])
        second = p.execute("learn-vlan", UIDS[2])
        self.assertEqual((second["result"]["tx_vid"], second["return_boot_id"]), (7, UIDS[4]))
        self.assertEqual((self.writes, self.reboots, self.image_uploads), (1, 2, 2))
        self.assertEqual(self.frames, [(UIDS[1], "learn"), (UIDS[3], "learn-vlan")])
        for command, boot, vid in (("learn", UIDS[1], 0), ("learn-vlan", UIDS[3], 7)):
            sample = p.abfield._read(self.journal / f"{command}.sample.json")
            self.assertEqual((sample["boot_id"], sample["raw"]), (boot, learning(vid)))
        with self.assertRaisesRegex(ValueError, "already"):
            p.execute("learn-vlan", UIDS[4])

    def test_wrong_image_pmt_release_rom_chip_or_active_fault_before_staging(self):
        source = self.boots[0]
        with patch.dict(source.status, state="confirmed"), self.assertRaises(ValueError):
            p.execute("learn", source.boot)
        with patch.object(source, "pub", b"another key"), self.assertRaises(ValueError):
            p.execute("learn", source.boot)
        with patch.object(p.abbuild, "_unit", return_value="0" * 64), self.assertRaises(ValueError):
            p.execute("learn", source.boot)
        for path in self.pins:
            with self.subTest(path=path), patch.dict(source.storage, {path: DIGEST}), self.assertRaises(ValueError):
                p.execute("learn", source.boot)
        with patch.object(source, "klog", DIGEST + " 1"), self.assertRaises(ValueError):
            p.execute("learn", source.boot)
        with patch.object(source, "up", 300), self.assertRaises(ValueError):
            p.execute("learn", source.boot)
        self.assertFalse(self.build.called or self.journal.exists() or source.uploads)
        self.assertEqual(self.reboots, 0)

    def test_host_fault_and_wrong_order_never_reach_device(self):
        with self.assertRaises(ValueError):
            p.execute("learn-vlan", UIDS[0])
        self.health.side_effect = ValueError("tainted")
        with self.assertRaisesRegex(ValueError, "tainted"):
            p.execute("learn", UIDS[0])
        self.assertFalse(self.boots[0].commands or self.journal.exists())

    def test_bad_stage_and_check_cannot_dispatch_commit(self):
        self.boots[0].staging = "/tmp/rg-probetrial9.abc123/../../overlay\n"
        with self.assertRaisesRegex(ValueError, "staging"):
            p.execute("learn", UIDS[0])
        self.assertFalse(self.boots[0].uploads or self.boots[0].issued)
        self.assertFalse((self.journal / "learn.started.json").exists())
        self.assertEqual(p.execute()["boot_id"], UIDS[0])

    def test_failed_helper_check_stops_before_media_and_reboot(self):
        self.boots[0].media_error = "check"
        with self.assertRaises(ValueError):
            p.execute("learn", UIDS[0])
        self.assertEqual(self.boots[0].issued, [("check", "install")])
        self.assertEqual((self.writes, self.reboots), (0, 0))
        self.assertFalse((self.journal / "learn.started.json").exists())
        self.boots[0].media_error = None
        self.assertEqual(p.execute("learn", UIDS[0])["return_boot_id"], UIDS[2])

    def test_reboot_rejects_unexpected_output_without_resending(self):
        self.boots[0].reboot_reply = b"error\n"
        with self.assertRaisesRegex(ValueError, "reboot acknowledgement"):
            p.execute("learn", UIDS[0])
        self.assertEqual(self.reboots, 1)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.execute("learn", UIDS[0])
        self.assertFalse(self.frames)

    def test_lost_commit_receipt_never_reboots_or_resends(self):
        self.boots[0].ack_override = b"RG-ABPROBE9 commit\n"
        with self.assertRaisesRegex(ValueError, "receipt"):
            p.execute("learn", UIDS[0])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.execute("learn", UIDS[0])
        self.assertEqual(self.boots[0].issued, [("check", "install"), ("commit", "install")])
        self.assertEqual((self.writes, self.reboots), (1, 0))

    def test_different_running_kernel_stops_before_fixed_frame(self):
        self.boots[1].build = "fe" * 20
        with self.assertRaisesRegex(ValueError, "kernel"):
            p.execute("learn", UIDS[0])
        self.assertFalse(self.frames)
        self.assertEqual(self.reboots, 1)

    def test_wrong_vlan_sample_is_saved_and_never_resubmitted(self):
        self.boots[1].sample_override = learning(7)
        with self.assertRaisesRegex(ValueError, "another experiment"):
            p.execute("learn", UIDS[0])
        self.assertEqual(p.abfield._read(self.journal / "learn.sample.json")["raw"], learning(7))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.execute("learn", UIDS[0])
        self.assertEqual(self.frames, [(UIDS[1], "learn")])

    def test_fresh_boot_required_before_second_sample(self):
        p.execute("learn", UIDS[0])
        self.boots[3].boot = UIDS[1]
        with self.assertRaisesRegex(ValueError, "reused"):
            p.execute("learn-vlan", UIDS[2])
        self.assertEqual(self.frames, [(UIDS[1], "learn")])

    def test_new_pstore_fault_blocks_second_round(self):
        self.boots[2].pstore = DIGEST + " 1"
        with self.assertRaisesRegex(ValueError, "fault"):
            p.execute("learn", UIDS[0])
        self.assertFalse((self.journal / "learn.returned.json").exists())
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.execute("learn-vlan", UIDS[2])

    def test_unbaselined_pstore_fault_stops_before_sampling_or_staging(self):
        self.boots[0].pstore = DIGEST + " 1"
        with self.assertRaisesRegex(ValueError, "fault"):
            p.execute("learn", UIDS[0])
        self.assertFalse(self.boots[0].issued or self.journal.exists())

    def test_disagreeing_control_tail_is_not_an_accepted_mirror(self):
        line = HEADER + p.RECOVERY + TAIL + "\n"
        with self.assertRaises(ValueError):
            p._heads((line * 3 + line.replace(TAIL, "00" * 16)).encode(), p.RECOVERY)


class PrivateStaging(unittest.TestCase):
    def test_busybox_without_stat_hashes_uploads_and_rejects_hardlinks(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            ram, tools = root / "ram", root / "bin"
            ram.mkdir(mode=0o700)
            tools.mkdir()
            for applet in ("awk", "mktemp", "sha256sum", "chmod", "rm", "rmdir"):
                (tools / applet).symlink_to(shutil.which(applet))
            # Only the simulated uid/gid differ from the device root namespace.
            listing = shutil.which("ls")
            prelude = (
                f"""ls() {{ {listing} "$@" | awk '{{if ($3=={os.getuid()}) $3=0; """
                f"""if ($4=={os.getgid()}) $4=0; print}}'; }}\n"""
            )
            mounts = root / "mountinfo"
            mounts.write_text(f"10 1 0:1 / {ram} rw - tmpfs tmpfs rw\n")

            class Target:
                def read(self, script):
                    script = script.replace("/tmp", str(ram)).replace("/proc/self/mountinfo", str(mounts))
                    raw = subprocess.check_output(["/bin/sh", "-ec", prelude + script],
                                                  env={"PATH": str(tools), "LC_ALL": "C"})
                    return raw.replace(os.fsencode(ram), b"/tmp")

                def push(self, source, path):
                    shutil.copyfile(source, ram / Path(path).relative_to("/tmp"))

            candidate, helper = root / p.upgrade.BOOT, root / "rg-ab"
            candidate.write_bytes(b"fixed candidate")
            helper.write_bytes(b"fixed helper")
            target = Target()
            with patch.object(p, "CANDIDATE", candidate), patch.object(p, "PROBE", p.SHA(candidate.read_bytes())):
                with self.assertRaises(subprocess.CalledProcessError):
                    with p._stage(target, root, p.SHA(helper.read_bytes()), root / "intent") as head:
                        self.assertEqual(target.read(head + "printf ready"), b"ready")
                        staged, = ram.iterdir()
                        self.assertEqual((staged / p.upgrade.BOOT).stat().st_mode & 0o777, 0o600)
                        self.assertEqual((staged / p.HELPER).stat().st_mode & 0o777, 0o700)
                        os.link(staged / p.HELPER, root / "second-link")
                        target.read(head + "printf ready")
                self.assertTrue((root / "second-link").is_file())
                self.assertEqual(list(ram.iterdir()), [])


class Reenumeration(unittest.TestCase):
    """All USB paths, ADB replies, routes and time are local test fixtures."""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.usb, self.net = root / "usb", root / "net"
        self.usb.mkdir()
        self.net.mkdir()
        self.port = self.usb / p.PORT
        self.port.mkdir()
        self.driver = root / "cdc_ether"
        self.driver.mkdir()
        self.previous = p.Device(("7", "usb-old", "42"), boot=UIDS[0])
        self.tick = 0
        self.listing = "gadget device usb:1-1.4 transport_id:8"
        self.route = [{"dev": "usb-new"}]
        self.uuid = UIDS[1].encode() + b"\n" + p.DONE
        self.boot_rc = 0
        self.reads = []
        self.after_uuid = None
        self.on_advance = None
        for name, value in (("idVendor", "1d6b"), ("idProduct", "0104"), ("devnum", "43"),
                            ("product", "RG500L-EU USB management")):
            (self.port / name).write_text(value)
        stack.enter_context(patch.object(p.abaccept, "USB", self.usb))
        stack.enter_context(patch.object(p.abaccept, "NET", self.net))
        stack.enter_context(patch.object(p.trial, "check_host"))
        stack.enter_context(patch.object(p.abaccept, "_run", side_effect=self.devices))
        stack.enter_context(patch.object(p.subprocess, "run", side_effect=self.readonly))
        stack.enter_context(patch.object(p.time, "monotonic", side_effect=lambda: self.tick))
        stack.enter_context(patch.object(p.time, "sleep", side_effect=self.advance))

    def ecm(self, name="usb-new", bind=True):
        iface = self.net / name
        iface.mkdir()
        binding = self.port / (p.PORT + ":" + name)
        binding.mkdir()
        if bind:
            (binding / "driver").symlink_to(self.driver)
        (iface / "device").symlink_to(binding)
        return binding

    def devices(self, args, timeout):
        self.assertEqual(args, [*p.ADB, "devices", "-l"])
        return "List of devices attached\n" + self.listing

    def readonly(self, args, **kwargs):
        if args == ["ip", "-j", "-4", "route", "get", p.abaccept.dr.HOST]:
            return subprocess.CompletedProcess(args, 0, json.dumps(self.route).encode())
        self.assertEqual(args, [*p.ADB, "-t", "8", "exec-out", p.READ_BOOT_ID])
        self.reads.append(self.tick)
        if self.after_uuid:
            self.after_uuid()
        return subprocess.CompletedProcess(args, self.boot_rc, self.uuid)

    def advance(self, seconds):
        self.tick += seconds
        if self.on_advance:
            self.on_advance()

    def test_old_transport_new_gadget_driver_route_and_boot_id_arrive_separately(self):
        online = self.listing
        self.listing = "gadget device usb:1-1.4 transport_id:7"
        (self.port / "devnum").write_text("42")

        def progress():
            if self.tick == 1:
                self.listing = ""
                (self.port / "idProduct").unlink()
            elif self.tick == 2:
                self.listing = "gadget offline transport_id:7\n" + online
                (self.port / "idProduct").write_text("0104")
                (self.port / "devnum").write_text("43")
            elif self.tick == 3:
                self.listing = online
            elif self.tick == 4:
                self.binding = self.ecm(bind=False)
            elif self.tick == 5:
                (self.binding / "driver").symlink_to(self.driver)
                self.route = [{"dev": "uplink", "gateway": "192.0.2.1"}]
            elif self.tick == 6:
                self.route = [{"dev": "usb-new"}]
                self.boot_rc, self.uuid = 1, b""
            elif self.tick == 7:
                self.boot_rc, self.uuid = 0, UIDS[0].encode() + b"\n" + p.DONE
            elif self.tick == 8:
                self.uuid = UIDS[1].encode() + b"\n" + p.DONE
                self.after_uuid = lambda: setattr(self, "listing", "")
            elif self.tick == 9:
                self.after_uuid = None
                self.listing = online

        self.on_advance = progress
        target = p._new_boot(self.previous, 10)
        self.assertEqual((target.link, target.boot), (("8", "usb-new", "43"), UIDS[1]))
        self.assertEqual(self.reads, [6, 7, 8, 9])

    def test_offline_new_row_and_unacknowledged_shell_only_delay_discovery(self):
        self.ecm()
        self.listing = "gadget offline transport_id:8"

        def progress():
            self.listing = "gadget device usb:1-1.4 transport_id:8"
            self.uuid = (b"cat: boot ID unavailable\n" if self.tick == 1 else
                         UIDS[1].encode() + b"\n" + p.DONE)

        self.on_advance = progress
        self.assertEqual(p._new_boot(self.previous, 4).boot, UIDS[1])
        self.assertEqual(self.reads, [1, 2])

    def test_usb_descriptor_disappears_during_read(self):
        self.ecm()
        original = Path.read_text

        def read(path, *args, **kwargs):
            if path == self.port / "idProduct" and self.tick == 0:
                raise OSError(p.errno.ENODEV, "device removed", str(path))
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", read):
            self.assertEqual(p._new_boot(self.previous, 3).boot, UIDS[1])
        self.assertEqual(self.reads, [1])

    def test_permanent_route_failure_times_out_at_the_ecm_stage(self):
        self.ecm()
        self.route = []
        with self.assertRaisesRegex(TimeoutError, "direct ECM route.*usb-new"):
            p._new_boot(self.previous, 3)
        self.assertEqual(self.tick, 3)
        self.assertFalse(self.reads)

    def test_multiple_online_devices_and_wrong_usb_port_fail_immediately(self):
        online = self.listing
        for rows in (online + "\ngadget device usb:1-1.4 transport_id:7",
                     online + "\nother device usb:1-2 transport_id:9", "other offline usb:1-2 transport_id:7"):
            self.listing = rows
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "multiple ADB|foreign"):
                p._new_boot(self.previous, 5)
        self.listing = ""
        other = self.usb / "1-1.5"
        other.mkdir()
        (other / "idVendor").write_text("1d6b")
        (other / "idProduct").write_text("0104")
        with self.assertRaisesRegex(ValueError, "competing USB device on 1-1.5"):
            p._new_boot(self.previous, 5)
        self.assertEqual((self.tick, self.reads), (0, []))

    def test_wrong_driver_or_ambiguous_ecm_is_not_a_readiness_race(self):
        binding = self.ecm(bind=False)
        wrong = self.driver.parent / "wrong-driver"
        wrong.mkdir()
        (binding / "driver").symlink_to(wrong)
        with self.assertRaisesRegex(ValueError, "wrong ECM"):
            p._new_boot(self.previous, 3)
        self.ecm(name="other")
        with self.assertRaisesRegex(ValueError, "multiple network interfaces"):
            p._new_boot(self.previous, 3)
        self.assertEqual((self.tick, self.reads), (0, []))

    def test_malformed_identity_retains_its_location(self):
        self.ecm()
        self.uuid = b"not-a-boot-id\n" + p.DONE
        with self.assertRaisesRegex(ValueError, "malformed boot ID on ADB transport 8"):
            p._new_boot(self.previous, 3)
        self.assertEqual(self.reads, [0])


class BoundTransport(unittest.TestCase):
    def test_foreign_usb_and_network_transport_rejected(self):
        for rows in ("net:5555 device transport_id:1", "ser device usb:1-2 transport_id:1",
                     "one device usb:1-1.4 transport_id:1\ntwo device usb:1-2 transport_id:2"):
            with self.subTest(rows=rows), patch.object(p.trial, "check_host"), patch.object(
                    p.abaccept, "_run", return_value="List of devices attached\n" + rows):
                with self.assertRaises(RuntimeError):
                    p._transport()

    def test_reenumeration_before_command_prevents_dispatch(self):
        with patch.object(p, "_transport", return_value="3"), patch.object(p, "_link") as link, patch.object(
                p.subprocess, "check_output", return_value=UIDS[0].encode() + b"\n" + p.DONE) as run:
            link.return_value = ("3", "usb-test", "1")
            dev = p.Device(link.return_value)
            link.return_value = ("3", "usb-test", "2")
            reservations = []
            with self.assertRaisesRegex(ValueError, "transport changed"):
                dev.read("ubus call system reboot", before_dispatch=lambda: reservations.append(dev.boot))
            self.assertEqual(run.call_count, 1)
            self.assertFalse(reservations)

    def test_truncated_or_duplicate_kernel_notes_refused(self):
        good = note(bytes.fromhex(p.BUILD_ID))
        p._kernel_notes(good)
        for bad in (good[:-1], good + b"x", good + good):
            with self.assertRaises(ValueError):
                p._kernel_notes(bad)
