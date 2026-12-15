"""Offline M5 checks. No SSH, hardware, private credentials or host network."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from firmware import soak


BOOT = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
SECRET = "never-store-this"
PERIOD = 300


def snapshot(t=0, mode="candidate", boot=BOOT, wan="ccmni7", failed=4, packets=None):
    # Already up for over three days before observation starts.
    p = t + 100 if packets is None else packets
    counters = f"{p * 20} {p} 0 1 {p * 10} {p} 2 3"
    return f"""boot {boot} {mode} watchdog {400000 + t}.00 0
mem 512000 123456
intr 9876543210
irq dpmaif 100
irq ccif 50
ecc mtd27 0 0
ecc mtd28 0 2
ecc mtd29 {failed} {t + 30}
temp thermal_zone1 49000
link eth0 0
link eth1 1
net eth0 {counters}
net eth1 {counters}
net ccmni7 {counters}
net ccmni19 {counters}
wan {wan}
end
""".encode()


def observe(window, t, **kwargs):
    return window.observe(t, soak.parse(snapshot(t, **kwargs)), None)


class ProbeTests(unittest.TestCase):
    def test_fixed_script_against_local_fixture(self):
        # Redirect *all* fixed device paths to local fixtures. The two shell
        # functions stand in for OpenWrt utilities, including a private payload.
        script = re.sub(r"(?<!\w)/(?=(?:proc|sys|etc|tmp)/)", "./", soak.PROBE)
        script = r"""
ubus() { printf 'never-store-this\n'; }
jsonfilter() { cat >/dev/null; printf 'true\nccmni7\n'; }
""" + script
        self.assertNotRegex(soak.PROBE, r"\b(?:uci|reboot -|fw_setenv|sysupgrade|mount |redial|logread|dmesg)\b")
        with tempfile.TemporaryDirectory() as td:
            def put(path, content):
                target = Path(td) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content + "\n")

            def probe(code=0):
                p = subprocess.run(["sh"], input=script.encode(), capture_output=True, cwd=td)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertNotIn(SECRET.encode(), p.stdout)
                if code == 0:
                    return soak.parse(p.stdout)[1]

            put("tmp/sysinfo/board_name", "cyber,rg500l-eu-aa")
            put("proc/cmdline", "bootslot=a bootreason=wdt serial=" + SECRET)
            put("proc/mounts", "/dev/root /rom squashfs ro,relatime 0 0\nubi0:rootfs_data /overlay ubifs rw,noatime 0 0")
            put("sys/class/ubi/ubi0/mtd_num", "29")
            put("proc/sys/kernel/random/boot_id", BOOT)
            put("proc/sys/kernel/tainted", "128")
            put("proc/uptime", "123.45 22.00")
            put("proc/meminfo", "MemTotal: 1000 kB\nMemAvailable: 456 kB")
            put("proc/stat", "intr 111 2 3")
            put("proc/interrupts", " 7: 1 2 GIC DPMAIF\n 8: 3 4 GIC dpmaif\n 9: 5 6 GIC ccif")
            put("sys/class/thermal/thermal_zone1/temp", "-2000")
            put("sys/class/mtd/mtd29/ecc_failures", "0")
            put("sys/class/mtd/mtd29/corrected_bits", "9")
            for dev in ("eth0", "eth1"):
                put(f"sys/class/net/{dev}/carrier", "1")
            put("proc/net/dev", "\n".join(" " + dev + ":123456789012 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16"
                                          for dev in ("eth0", "eth1", "ccmni7", SECRET)))
            data = probe()
            self.assertEqual(data["mode"], "candidate")
            self.assertEqual(data["boot_reason"], "watchdog")
            self.assertTrue(data["kernel_oops"])
            self.assertEqual(data["uptime_cs"], 12345)
            self.assertEqual(data["irq"], {"dpmaif": 10, "ccif": 11})
            self.assertEqual(data["wan"], "ccmni7")
            self.assertEqual(list(data["net"]["ccmni7"].values()), [123456789012, 2, 3, 4, 9, 10, 11, 12])
            self.assertEqual(data["ecc"]["mtd29"]["corrected_bits"], 9)
            self.assertEqual(data["temperature_mc"]["thermal_zone1"], -2000)
            put("proc/cmdline", "bootslot=b bootreason=" + SECRET)
            self.assertEqual(probe()["mode"], "unverified")
            put("proc/cmdline", "bootslot=a")
            put("etc/rg500l-trial", "")
            self.assertEqual(probe()["mode"], "trial")
            put("tmp/sysinfo/board_name", "other")
            probe(42)

    def test_closed_schema(self):
        for old, new in [(b"end", b""), (b"end", b"mem 5 6\nend"),
                         (b"end", b"imei 123\nend"), (b"ccmni7", b"ccmni21"),
                         (b"mtd29", b"mtd29292929"), (b"watchdog", b"serial"),
                         (b"512000", b"0"), (b"123456", b"-1"), (b"400000.00", b"nan"),
                         (BOOT.encode(), b"unknown"), (b"wan ccmni7", b"wan ccmni1"),
                         (b"123456", b"1" * 40), (b"49000", b"\xff")]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                soak.parse(snapshot().replace(old, new))


class WindowTests(unittest.TestCase):
    def test_duration_and_time_are_independent(self):
        for duration, mode, issue in [(60, "candidate", "short_run"),
                                      (soak.REQUIRED, "trial", "trial"),
                                      (soak.REQUIRED, "unverified", "unverified")]:
            window = soak.Window(PERIOD, duration)
            for t in range(0, soak.REQUIRED + 1, PERIOD):
                observe(window, t, mode=mode)
            self.assertEqual(window.summary()["status"], "incomplete")
            self.assertIn(issue, window.summary()["issues"])

    def test_gap_missed_poll_and_stopped_traffic(self):
        window = soak.Window(PERIOD, soak.REQUIRED)
        observe(window, 0)
        observe(window, PERIOD)
        window.observe(2 * PERIOD, None, "timeout")
        row = observe(window, soak.REQUIRED - PERIOD)
        self.assertIn("sampling_gap", row["events"])
        self.assertNotIn("rates_bps", row)
        observe(window, soak.REQUIRED, packets=soak.REQUIRED - PERIOD + 100)
        summary = window.summary()
        self.assertEqual(summary["missed"], 1)
        self.assertEqual(summary["status"], "incomplete")
        self.assertTrue({"sampling_gap", "missed_sample", "wan_traffic_unconfirmed"} <= set(summary["issues"]))

    def test_sparse_samples_cannot_prove_continuity(self):
        window = soak.Window(PERIOD, soak.REQUIRED)
        for t in range(0, soak.REQUIRED + 1, 360):
            observe(window, t)
        self.assertEqual(window.summary()["issues"], ["too_few_samples"])
        self.assertEqual(window.summary()["status"], "incomplete")

    def test_reboot_ecc_and_oops_are_sticky(self):
        window = soak.Window(PERIOD, soak.REQUIRED)
        observe(window, 0)
        self.assertFalse(window.failures)  # baseline ECC errors predate the run
        row = observe(window, PERIOD, failed=5)
        self.assertIn("mtd29_ecc_failure", row["events"])
        boot = BOOT[:-1] + "2"
        row = observe(window, PERIOD * 2, boot=boot)
        self.assertIn("reboot", row["events"])  # even when uptime increases
        raw = snapshot(PERIOD * 3, boot=boot).replace(b".00 0\n", b".00 128\n")
        window.observe(PERIOD * 3, soak.parse(raw), None)
        observe(window, PERIOD * 4, boot=boot)
        summary = window.summary()
        self.assertEqual(summary["status"], "failed")
        self.assertEqual(summary["reboots"], 1)
        self.assertIsNone(summary["uptime_delta_s"])
        self.assertEqual(summary["failures"], ["kernel_oops", "new_uncorrectable_ecc", "reboot"])

    def test_lost_counters_sensors_and_time_regression(self):
        for old, new, issue in [
            (b"400300.00", b"10.00", "uptime_discontinuity"),
            (b"mtd29 4", b"mtd29 0", "ecc_counter_reset"),
            (b"ecc mtd29 4 330\n", b"", "missing_ecc"),
            (b"temp thermal_zone1 49000\n", b"", "missing_temperature"),
            (b"link eth1 1", b"link eth1 unknown", "missing_carrier"),
            (b"wan ccmni7", b"wan unknown", "unknown_wan"),
            (b"net ccmni7 8000", b"net ccmni7 0", "network_counter_reset"),
        ]:
            window = soak.Window(PERIOD, soak.REQUIRED)
            observe(window, 0)
            window.observe(PERIOD, soak.parse(snapshot(PERIOD).replace(old, new)), None)
            self.assertIn(issue, window.summary()["issues"])

    def test_recovered_redial_needs_new_bidirectional_traffic(self):
        window = soak.Window(PERIOD, soak.REQUIRED)
        observe(window, 0)
        row = observe(window, PERIOD)
        self.assertEqual(row["rates_bps"]["ccmni7"], {"rx": 160.0, "tx": 80.0})
        observe(window, 2 * PERIOD, wan="down")
        observe(window, 3 * PERIOD, wan="down")
        self.assertEqual(window.summary()["wan_outages"], 1)
        row = observe(window, 4 * PERIOD, wan="ccmni19")
        self.assertNotIn("ccmni19", row["rates_bps"])
        self.assertIn("wan_traffic_unconfirmed", window.summary()["issues"])
        observe(window, 5 * PERIOD, wan="ccmni19")
        self.assertNotIn("wan_traffic_unconfirmed", window.summary()["issues"])


class ControllerTests(unittest.TestCase):
    def setUp(self):
        # Every call to the actual connection boundary is mocked.
        patch = mock.patch.object(soak.subprocess, "run")
        self.ssh = patch.start()
        self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hosts = Path(tmp.name) / "known_hosts"
        self.hosts.write_text("synthetic host key")
        self.output = Path(tmp.name) / "observations"
        self.argv = ["--known-hosts", str(self.hosts), "--host", "192.0.2.5",
                     "--output", str(self.output), "--interval", str(PERIOD)]

    def cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = soak.main([*self.argv, *args])
        text = self.output.read_text() if self.output.exists() else ""
        for private in (BOOT, "192.0.2.5", str(self.hosts), SECRET):
            self.assertNotIn(private, text + buf.getvalue())
        return code, [json.loads(line) for line in text.splitlines()]

    def test_pinned_host_and_private_journal(self):
        self.ssh.return_value = subprocess.CompletedProcess([], 0, snapshot())
        code, records = self.cli("--duration", "0", "--bind", "usb0")
        self.assertEqual(code, 1)
        self.assertEqual(records[-1]["status"], "incomplete")
        self.assertEqual(records[-1]["observed_s"], 0)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        cmd, = self.ssh.call_args.args
        self.assertEqual(cmd[-2:], ["root@192.0.2.5", soak.PROBE])
        for option in ("StrictHostKeyChecking=yes", "GlobalKnownHostsFile=/dev/null",
                       "UserKnownHostsFile=" + str(self.hosts.resolve()), "IdentityFile=none",
                       "UpdateHostKeys=no", "BatchMode=yes", "ForwardAgent=no",
                       "ClearAllForwardings=yes", "-B", "usb0"):
            self.assertIn(option, cmd)
        self.assertNotIn("accept-new", str(cmd))
        self.assertEqual(self.ssh.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(self.cli("--duration", "0"), (2, records))
        self.ssh.assert_called_once()

    def test_invalid_setup_never_connects(self):
        for opt, value in [("--host", "-bad.example"), ("--bind", "bad bind"),
                           ("--interval", "0"), ("--interval", "259200"), ("--duration", "-1")]:
            code, rows = self.cli(opt + "=" + value)
            self.assertEqual((code, rows), (2, []))
        self.hosts.write_text("")
        self.assertEqual(self.cli(), (2, []))
        self.hosts.unlink()
        self.assertEqual(self.cli(), (2, []))
        self.ssh.assert_not_called()

    def test_untrusted_transport_output_is_never_logged(self):
        for response, reason in [
            (subprocess.CompletedProcess([], 255, SECRET.encode(), SECRET), "ssh_or_probe"),
            (subprocess.CompletedProcess([], 42, SECRET.encode()), "wrong_board"),
            (subprocess.CompletedProcess([], 0, SECRET.encode()), "invalid_sample"),
            (subprocess.TimeoutExpired(SECRET, 1, output=SECRET), "timeout"),
            (OSError(SECRET), "transport"),
        ]:
            self.ssh.side_effect = [response]
            code, rows = self.cli()
            self.assertEqual(code, 1)
            self.assertEqual(rows[1]["error"], reason)
            self.assertEqual(rows[-1]["status"], "incomplete")
            self.output.unlink()

    def test_monotonic_full_window_and_slow_last_response(self):
        for slow in (False, True):
            def reply(cmd, **kwargs):
                raw = snapshot(now[0])
                if slow and now[0] == soak.REQUIRED:
                    raw = raw.replace(b"659200.00", b"659199.99")
                return subprocess.CompletedProcess([], 0, raw)

            now = [0]
            self.ssh.side_effect = reply
            with mock.patch.object(soak.time, "monotonic", side_effect=lambda: now[0]), \
                    mock.patch.object(soak.time, "sleep", side_effect=lambda s: now.__setitem__(0, now[0]+s)):
                code, rows = self.cli()
            report = rows[-1]
            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "observed_72h")
            self.assertEqual(report["m5"], "manual_review_required")
            self.assertEqual(report["attempts"], 865 + slow)
            self.assertEqual(report["observed_s"], 259200 + PERIOD * slow)
            self.output.unlink()

    def test_interrupted_after_timeout(self):
        self.ssh.side_effect = [subprocess.CompletedProcess([], 0, snapshot()),
                                subprocess.TimeoutExpired(SECRET, 1)]
        with mock.patch.object(soak.time, "sleep", side_effect=[None, KeyboardInterrupt()]):
            code, rows = self.cli()
        self.assertEqual(code, 1)
        self.assertEqual(rows[2]["error"], "timeout")
        self.assertEqual(rows[-1]["missed"], 1)
        self.assertIn("interrupted", rows[-1]["issues"])

    def test_ssh_latency_does_not_accumulate(self):
        self.ssh.side_effect = [subprocess.CompletedProcess([], 0, snapshot(t)) for t in (0, 305, 605)]
        with mock.patch.object(soak.time, "monotonic", side_effect=[0, 0, 305, 305, 605]), \
                mock.patch.object(soak.time, "sleep") as sleep:
            code, rows = self.cli("--duration", "600")
        self.assertEqual(sleep.call_args_list, [mock.call(300), mock.call(295)])
        self.assertEqual(code, 1)
        self.assertEqual(rows[-1]["observed_s"], 605)
