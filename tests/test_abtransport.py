import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from firmware import TOP, abtransport as da


class Transport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TOP / "work/firmware")
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        self.ctx = SimpleNamespace(run=self.run_dir, port="1-1.4", spft=self.run_dir)
        self.session = self.run_dir / "session"

    @unittest.skipUnless(os.environ.get("RG_SPFT_HOME"), "requires offline SPFT inputs")
    @patch.object(da, "_check_processes", lambda: None)
    def test_prepare(self):
        self.ctx.spft = Path(os.environ["RG_SPFT_HOME"])
        task = da.prepare(self.ctx, self.session)
        self.assertEqual(self.session.stat().st_mode & 0o777, 0o700)
        self.assertEqual(task.stat().st_mode & 0o777, 0o400)
        commands = ET.parse(task).find("commands")
        self.assertEqual([node.tag for node in commands], ["READ-PARTITION"] * 2 + ["REBOOT"])
        for node, name in zip(commands, ("pmt", "misc")):
            self.assertEqual(node.get("partition"), name)
            self.assertEqual(node.find("target-file").get("file_name"), "/work/" + name + ".bin")
        self.assertEqual(commands[2].get("action"), "IMMEDIATE")
        with self.assertRaises(FileExistsError):
            da.prepare(self.ctx, self.session)

    def test_conflicting_process(self):
        comm = self.run_dir / "comm"
        with patch.object(Path, "glob", return_value=[comm]):
            for name in ("SPFlashToolV6", "qemu-system-aar"):
                comm.write_text(name)
                with self.assertRaises(ValueError):
                    da._check_processes()

    def test_cleanup_on_trigger_error(self):
        self.session.mkdir()
        task = self.session / "read.xml"
        task.write_bytes(da.XML)
        (self.run_dir / "rg500l-spft.lock").touch(mode=0o600)
        with (patch.object(da, "prepare", return_value=task),
              patch.object(da, "_inputs", return_value=self.run_dir),
              patch.object(da, "_initial"),
              patch.object(da.socket, "socket"),
              patch.object(da.subprocess, "Popen") as launch,
              patch.object(da, "_scan", side_effect=RuntimeError("trigger failed"))):
            proc = launch.return_value
            proc.poll.return_value = None
            with self.assertRaisesRegex(RuntimeError, "trigger failed"):
                da.read_control(self.ctx, self.session, Mock())
            proc.kill.assert_called_once_with()
            proc.wait.assert_called_once_with()

    def test_legacy_reboot_is_monitored_before_vendor_launch(self):
        self.session.mkdir()
        task = self.session / "read.xml"
        task.write_bytes(da.XML)
        (self.run_dir / "rg500l-spft.lock").touch(mode=0o600)
        order = []
        def reboot():
            order.append("reboot")
        def removed(args, **kw):
            self.assertIn("--removed", args)
            self.assertEqual(args[-1], "/sys/bus/usb/devices/1-1.4")
            order.append("removed")
        with patch.object(da, "prepare", return_value=task), \
                patch.object(da, "_inputs", return_value=self.run_dir), \
                patch.object(da, "_initial", return_value="1d6b:0104"), \
                patch.object(da.socket, "socket") as monitor, \
                patch.object(da.subprocess, "run", side_effect=removed), \
                patch.object(da.subprocess, "Popen", side_effect=OSError):
            monitor.return_value.__enter__.return_value.bind.side_effect = lambda addr: order.append("armed")
            with self.assertRaises(OSError):
                da.read_control(self.ctx, self.session, reboot=reboot)
        self.assertEqual(order, ["armed", "reboot", "removed"])

    def test_lock(self):
        lock = self.run_dir / "rg500l-spft.lock"
        lock.touch(mode=0o600)
        with da._lock(self.ctx), self.assertRaises(RuntimeError):
            da.verify_tools(self.ctx)
        lock.chmod(0o620)
        with self.assertRaises(ValueError):
            with da._lock(self.ctx):
                self.fail()

    def test_misc(self):
        self.session.mkdir()
        pmt = (TOP / "private/firmware/original/mtd49").read_bytes()
        (self.session / "pmt.bin").write_bytes(pmt)
        misc = bytearray(1048576)
        control = "0f0201000e000100"
        for n in range(2048, len(misc), 262144):
            misc[n:n+16] = bytes.fromhex("00414230ffffffff" + control)
        path = self.session / "misc.bin"
        path.write_bytes(misc)
        trace = dict(port=self.ctx.port, handshake="brom", operation="read-pmt-misc", da_reboot_ack=True)
        with patch.object(da.downloadtrace, "report", return_value=trace):
            self.assertEqual(da._receipt(self.session, self.ctx.port)["control"], control)
            for key, value in (("port", "1-2"), ("operation", "write-record"), ("da_reboot_ack", False)):
                with patch.dict(trace, {key: value}), self.assertRaises(ValueError):
                    da._receipt(self.session, self.ctx.port)
            misc[2048+31] = 1
            path.write_bytes(misc)
            with self.assertRaises(ValueError):
                da._receipt(self.session, self.ctx.port)
            misc[2048+31] = 0
            for n in range(2048, len(misc), 262144):
                misc[n+9] = 7
            path.write_bytes(misc)
            with self.assertRaises(ValueError):
                da._receipt(self.session, self.ctx.port)

    def test_trigger_failure(self):
        monitor = Mock()
        monitor.recvmsg.side_effect = BlockingIOError
        proc = Mock()
        proc.poll.return_value = None
        trigger = Mock(side_effect=RuntimeError("stop"))
        with self.assertRaisesRegex(RuntimeError, "stop"):
            da._scan(proc, io.BytesIO(b"scan device START.\ncom port clue: COM://1-1.4.\n"),
                     monitor, self.ctx.port, [], trigger)
        trigger.assert_called_once_with()

    def test_physical_disconnect_before_scan(self):
        monitor = Mock()
        packet = (b"DEVTYPE=usb_device\0ACTION=remove\0DEVPATH=/devices/1-1.4\0"
                  b"PRODUCT=1d6b/104/618\0")
        monitor.recvmsg.side_effect = [(packet, [], 0, (0, 1)), BlockingIOError()]
        proc = Mock()
        proc.poll.side_effect = [None, 0]
        log = io.BytesIO(b"scan device START.\ncom port clue: COM://1-1.4.\n")
        events = []
        with patch.object(da.time, "time", return_value=123.4):
            da._scan(proc, log, monitor, self.ctx.port, events, None)
        self.assertEqual(events, [dict(time=123, action="remove", usb="1d6b:0104", port=self.ctx.port)])
        monitor.recvmsg.side_effect = BlockingIOError
        proc.poll.side_effect = [None]
        trigger = Mock()
        with self.assertRaises(ValueError):
            da._scan(proc, log, monitor, self.ctx.port, events, trigger)
        trigger.assert_not_called()

    def test_no_trigger_on_wrong_scan_port(self):
        monitor = Mock()
        monitor.recvmsg.side_effect = BlockingIOError
        proc = Mock()
        proc.poll.return_value = None
        trigger = Mock()
        for port in (b"", b"1-1.3"):
            log = b"scan device START.\ncom port clue: COM://" + port + b".\n"
            with self.assertRaisesRegex(ValueError, "unexpected scanner state"):
                da._scan(proc, io.BytesIO(log), monitor, self.ctx.port, [], trigger)
        trigger.assert_not_called()

    def test_old_b_independent_only(self):
        dev = self.run_dir / self.ctx.port
        dev.mkdir()
        vendor = dev / "idVendor"
        vendor.write_text("2c7c\n")
        (dev / "idProduct").write_text("7003\n")
        with patch.object(Path, "glob", return_value=[vendor]):
            self.assertEqual(da._initial(self.ctx.port, False), "2c7c:7003")
            with self.assertRaises(ValueError):
                da._initial(self.ctx.port, True)
            with self.assertRaises(ValueError):
                da._initial("1-1.3", False)

    def test_wrong_port(self):
        packet = b"DEVTYPE=usb_device\0ACTION=add\0DEVPATH=/devices/1-2\0PRODUCT=e8d/3/100\0"
        with self.assertRaises(ValueError):
            da._event(packet, self.ctx.port, [], 1)
