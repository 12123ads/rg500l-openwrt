"""Offline only. No transport discovery, network, or firmware execution."""
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from firmware import abaccept as field


class Acceptance(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir="work/firmware")
        self.addCleanup(folder.cleanup)
        self.batch = "a"*32
        self.kernel = "b"*64
        self.ctx = SimpleNamespace(run=Path(folder.name).resolve(), release=(
            dict(batch=self.batch, serial=8, slots={s: dict(kernel=self.kernel) for s in "ab"}), ()))
        self.status = dict(model=8, result="ok", state="confirmed", active="a", batch=self.batch,
                           serial=8, phase="await-return", matched_pairs=13, reason="",
                           trust="verified", control="0f0101000e000100",
                           online_upgrade=False, pair=None)

    def sample(self, **changes):
        status = dict(self.status, **changes)
        header = "00414230ffffffff" + status["control"] + "0"*32
        key = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0 " + bytes(range(32))).decode()
        return "\n".join(["8", self.batch, status["active"], json.dumps(status), *([header]*4),
                          "211", "table inet rg_management {", "chain input {",
                          "type filter hook input priority filter - 10; policy accept;",
                          'iifname "lo" accept', 'iifname "usb0" accept', 'iifname "br-lan" accept',
                          "tcp dport { 22, 80, 443 } drop", "}", "}", "END_RULES", key,
                          "c"*64 + "  /etc/uhttpd.crt", "d"*64 + "  -",
                          "01234567-89ab-cdef-0123-456789abcdef 301.42 " + self.kernel +
                          " " + "e"*64 + " ccmni0 11", ""])

    def test_evidence(self):
        current = field._parse(self.ctx, "a", self.sample())[0]
        self.assertEqual(current["uptime"], 301)
        self.assertIn("reboot_download", field._action(current, "download"))
        with self.assertRaises(RuntimeError):
            field._action(current, "finish-bootstrap")
        with self.assertRaises(RuntimeError):
            field._action(dict(current, uptime=300), "download")
        returned = dict(current, control="0f0201000e000100")
        self.assertTrue(field._action(returned, "finish-bootstrap").endswith(current["boot_id"]))
        with self.assertRaises(RuntimeError):
            field._same(current, returned, reboot=True)
        for key in ("config_sha256", "key", "identity_sha256", "batch"):
            with self.assertRaises(RuntimeError):
                field._same(current, dict(current, boot_id="another", **{key:"changed"}), reboot=True)
        for bad in (self.sample(phase="writing"), self.sample(state="pending"),
                    self.sample(online_upgrade=True), self.sample(pair={}),
                    self.sample(batch="1"*32), self.sample(control="0f0101000e000000"),
                    self.sample().replace("0"*32+"\n", "0"*31+"1\n", 1),
                    self.sample().replace("443 } drop", "443 } accept"),
                    self.sample().replace(self.kernel, "f"*64), self.sample().replace(" 11\n", " 7\n")):
            with self.assertRaises(RuntimeError):
                field._parse(self.ctx, "a", bad)

    def test_peer(self):
        data = dict(active="b", control="0e0001000f000100", phase="complete")
        with self.assertRaises(RuntimeError):
            field._parse(self.ctx, "b", self.sample(**data, matched_pairs=15))
        self.assertEqual(field._parse(self.ctx, "b", self.sample(**data, matched_pairs=16))[0]["active"], "b")
        receipt = self.sample(**data, matched_pairs=None, evidence="receipt")
        self.assertIsNone(field._parse(self.ctx, "b", receipt)[0]["matched_pairs"])
        with self.assertRaises(RuntimeError):
            field._parse(self.ctx, "b", self.sample(**data, matched_pairs=None))

    def test_transport(self):
        row = "unit device usb:1-1.4 transport_id:22\n"
        head = "List of devices attached\n"
        self.assertEqual(field._transport(head + row, "1-1.4"), "22")
        for bad in (row*2, row.replace("1-1.4", "1-1.5"), row.replace("device", "offline"),
                    row.replace("transport_id:22", ""), row.replace("usb:", "model:")):
            with self.assertRaises(RuntimeError):
                field._transport(head + bad, "1-1.4")
        with self.assertRaises(RuntimeError):
            field.request(self.ctx, {}, "arbitrary")

    def test_invalid_readiness_window(self):
        for args in (("a", "complete", 0), ("b", "await-return", 10),
                     ("a", "writing", 10), ("a", "complete", 241)):
            with self.assertRaisesRegex(RuntimeError, "invalid readiness"):
                field.wait_ready(self.ctx, *args)

    def test_wait_confirmed_on_stable_transport(self):
        boot = "01234567-89ab-cdef-0123-456789abcdef"
        ready = f"confirmed\n8\n{self.batch}\na\n{boot}\n231.42\n"
        first, second = [("usb", ["adb", "-t", tid]) for tid in ("1", "2")]
        with patch.object(field, "_connect", side_effect=[first, first, second, second, second]), \
                patch.object(field.time, "sleep"), patch.object(field, "_run", side_effect=[
                    ready.replace("confirmed", "pending"), ready, ready]) as run:
            result = field.wait_ready(self.ctx, "a", "await-return", 240)
        self.assertEqual(result, dict(active="a", batch=self.batch, serial=8, boot_id=boot, uptime=231))
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            self.assertNotIn("rg-ab status", call.args[0][-1])

    def test_login_control_copies(self):
        record = field._parse(self.ctx, "a", self.sample())[0]
        release = self.ctx.run / "release"
        release.write_text(f"8\n{self.batch}\na\n")
        command = field._login_guard(record).replace("/rom/etc/rg500l/release", str(release))
        shell = """
id() { echo 0; }
cat() { case "$1" in */boot_id) echo "$BOOT";; *) echo confirmed;; esac; }
hexdump() { if [ "$3" = 788480 ]; then echo "$LAST"; else echo "$HEADER"; fi; }
"""
        header = self.sample().splitlines()[4]
        for last in (header, header[:-1] + "1"):
            result = subprocess.run(["sh", "-c", shell + command],
                                    env=dict(BOOT=record["boot_id"], HEADER=header, LAST=last))
            self.assertEqual(result.returncode == 0, last == header)

    def test_management_probe(self):
        # Run the shell checks with the model's UCI settings and no non-model WAN rule.
        checks = field.PROBE.split("/proc/net/tcp6\n", 1)[1].split("echo END_RULES", 1)[0]
        shell = """set -eu
uci() {
    case "$2" in
        network.usb.device) echo usb0;;
        network.usb.ipaddr) echo 192.168.77.1;;
        network.lan.ipaddr) echo 192.168.78.1;;
        network.wan.proto) echo "$WAN";;
        *) exit 1;;
    esac
}
nft() { echo "$@"; }
"""
        for wan in ("rg500l", "dhcp"):
            result = subprocess.run(["/bin/sh", "-c", shell + checks], env={"WAN": wan},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, wan == "rg500l")
            if not result.returncode:
                self.assertIn("list table inet rg_management", result.stdout)

    def test_request_once(self):
        from firmware.abfield import Context
        self.ctx.pin = "a"*64
        self.ctx.journal = self.ctx.run / "field"
        self.ctx.journal.mkdir(mode=0o700)
        self.ctx.event = lambda *a, **kw: Context.event(self.ctx, *a, **kw)
        self.ctx.old_hosts = self.ctx.run / "old"
        self.ctx.old_hosts.write_text(f"{field.dr.HOST} ssh-ed25519 old\n")
        for slot, phase, control in (("a", "await-return", "0f0001000e000100"),
                                     ("b", "complete", "0e0001000f000100")):
            sample = field._parse(self.ctx, slot, self.sample(
                active=slot, phase=phase, control=control, matched_pairs=13 if slot=="a" else 16))
            field._pin(self.ctx, sample[1])
            expected = dict(sample[0], public_https=True)
            with patch.object(field, "_secret"), patch.object(field, "_connect", return_value=("usb", [])), \
                    patch.object(field, "_sample", return_value=sample), \
                    patch.object(field, "_ssh", side_effect=OSError) as send:
                with self.assertRaisesRegex(RuntimeError, "do not resend"):
                    field.request(self.ctx, expected, "reboot")
                with self.assertRaises(RuntimeError):
                    field.request(self.ctx, expected, "reboot")
                send.assert_called_once()
        with self.assertRaises(RuntimeError):
            field._action(self.status, "reboot")

    def test_mirror_submission_precedes_manager_exit(self):
        # Keep the child blocked until the dispatching shell has exited.
        manager = self.ctx.run / "manager"
        fifo = self.ctx.run / "gate"
        os.mkfifo(fifo)
        os.mkfifo(self.ctx.run / "result")
        manager.write_text('#!/bin/sh\nread -r line <gate\nprintf "%s\\n" "$@" >result\n')
        manager.chmod(0o700)
        boot = "01234567-89ab-cdef-0123-456789abcdef"
        with patch.object(field, "MANAGER", str(manager)):
            args = dict(active="a", batch=self.batch, control="0f0201000e000100",
                        phase="await-return", uptime=301, boot_id=boot)
            command = field._submit_mirror(field._action(args, "finish-bootstrap"))
        command = command.replace("/dev/console", "/dev/null")
        with fifo.open("r+b", buffering=0) as gate:
            try:
                ack = subprocess.check_output(["sh", "-ec", command], cwd=self.ctx.run,
                                              stderr=subprocess.PIPE, timeout=4)
                self.assertRegex(ack, rb"^rg-ab submitted [1-9][0-9]*\n$")
            finally:
                gate.write(b"continue\n")
            result = subprocess.check_output(["cat", "result"], cwd=self.ctx.run, timeout=3, text=True)
        self.assertEqual(result.splitlines(),
                         ["finish-bootstrap", self.batch, boot])

    def test_public(self):
        def sample(count, dev="ccmni12", ra=None):
            route = [dict(dst="default", dev=dev)]
            ipv6 = route + [dict(dst="default", dev=ra, protocol="ra")] if ra else route
            data = [dict(device=dev, modem="ready", sim="ready", state="online", rat="13",
                         rx=str(count), tx=str(count)), dict(up=True, l3_device=dev), route, ipv6]
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b"")

        def page():
            return subprocess.CompletedProcess([], 0, b"Example Domain", b"")

        for last, valid in ((sample(3), True), (sample(3, ra="ccmni12"), True),
                            (sample(3, ra="eth0"), False), (sample(2), False),
                            (sample(3, "ccmni1"), False)):
            replies = [sample(1), page(), sample(2), page(), last]
            with patch.object(field, "_ssh", side_effect=replies) as ssh:
                args = self.ctx, "usb", dict(boot_id="test")
                if valid:
                    field._public(*args)
                    for index, family in ((1, 4), (3, 6)):
                        self.assertIn(f"uclient-fetch -{family}", ssh.call_args_list[index].args[3])
                else:
                    with self.assertRaises(RuntimeError):
                        field._public(*args)

    def test_ssh_rejection(self):
        (self.ctx.run / "hosts").write_text("test")
        with patch.object(field.identity, "trial_secret", return_value=field.identity.DEFAULT_LOGIN), \
                patch.object(field, "_prompt") as prompt, patch.object(subprocess, "run") as run:
            proc = run.return_value
            proc.returncode = 255
            for stderr in (b"Permission denied (publickey).", b"Host key verification failed."):
                proc.stderr = stderr
                with self.assertRaises(RuntimeError):
                    field._ssh(self.ctx, field.LAN, "eth0", "true", reject=True)
            proc.stderr = b"Permission denied (publickey,password).\n"
            field._ssh(self.ctx, field.LAN, "eth0", "true", reject=True)
            args = run.call_args.args[0]
            self.assertIn("HostKeyAlias=" + field.dr.HOST, args)
            self.assertIn("StrictHostKeyChecking=yes", args)
            self.assertEqual(args[-4:-1], ["-B", "eth0", "root@" + field.LAN])
            wrong = prompt.call_args.args[1]
            proc.returncode = 0
            field._ssh(self.ctx, field.LAN, "eth0", "true")
            accepted = prompt.call_args.args[1]
            self.assertTrue(accepted == field.identity.DEFAULT_LOGIN and wrong != accepted)

    def test_luci(self):
        login, overview = Mock(status=302), Mock(status=200)
        login.read.return_value = b""
        overview.read.return_value = b"luci-static"
        # An explicit login may equal the ordinary rejection probe.
        override = "rg-ab-invalid-login"
        with patch.object(field.identity, "trial_secret", return_value=override), \
                patch.object(field.http.client.HTTPSConnection, "request") as request, \
                patch.object(field.http.client.HTTPSConnection, "getresponse") as response:
            response.side_effect = [login, overview, login, login]
            login.getheaders.return_value = [("Set-Cookie", "sysauth_https=abc; Secure")]
            field._luci(field.LAN, "eth0", "test", False)
            accepted = parse_qs(request.call_args_list[0].args[2])["luci_password"][0]
            self.assertTrue(accepted == override)
            login.getheaders.return_value = [("Set-Cookie", "sysauth_https=; Secure")]
            with self.assertRaises(RuntimeError):
                field._luci(field.LAN, "eth0", "test", False)
            login.getheaders.return_value = []
            login.status = 403
            login.getheader.return_value = "yes"
            field._luci(field.LAN, "eth0", "test", True)
            wrong = parse_qs(request.call_args.args[2])["luci_password"][0]
            self.assertTrue(wrong != accepted and wrong != field.identity.DEFAULT_LOGIN)

    def test_prompt(self):
        saved = dict(os.environ)
        value = os.urandom(20).hex()
        with self.assertRaisesRegex(RuntimeError, "interrupt"):
            with field._prompt(self.ctx, value):
                path = Path(os.environ["SSH_ASKPASS"])
                self.assertNotIn(value, path.read_text())
                self.assertEqual(subprocess.check_output([path], timeout=3), value.encode()+b"\n")
                raise RuntimeError("interrupt")
        self.assertEqual(dict(os.environ), saved)
        self.assertFalse(path.exists())
