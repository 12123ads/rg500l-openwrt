"""Exercise the mobile rpcd executable with isolated local transports only."""
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import select
import time
import struct
from contextlib import contextmanager
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip().replace('-', '')
BOOT_DASH = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
TARGET = ROOT / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
FILES = ROOT / "firmware/packages/rg500l-modem/files"
RPC = FILES / "usr/libexec/rpcd/rg500l.mobile"


class Mobile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sms-", dir=ROOT / "work")
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        self.cmd = ["qemu-aarch64", "-L", str(TARGET), "-E",
                    f"LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib",
                    TARGET / "usr/bin/ucode", "-L", TARGET / "usr/lib/ucode/*.so",
                    "-L", str(self.cwd/"modules/*.uc"), "mobile"]
        modules = self.cwd/"modules/rg500l"
        modules.mkdir(parents=True)
        for name in ("window.uc", "configwrite.uc", "cells.uc"):
            source = (FILES/"usr/share/ucode/rg500l"/name).read_text()
            for old,new in (("cursor()", "cursor('.', './delta', '')"),
                            ("/etc/config/rg_cell_schedule",str(self.cwd/"rg_cell_schedule")),
                            ("'/etc/config'",repr(str(self.cwd))),
                            ("/etc/rg500l","./etc"), ("/tmp/rg500l/","./"),
                            ("/proc/sys/kernel/random/boot_id","schedule-boot"),
                            ("/proc/uptime","schedule-uptime"), ("/rom/etc/openwrt_release","image-floor"),
                            ("let wall = time()", "let wall = int(fs.readfile('schedule-wall'))")):
                source=source.replace(old,new)
            (modules/name).write_text(source)
        source = RPC.read_text().replace("cursor()", "cursor('.', './delta', '')")
        source = source.replace("/tmp/rg500l/", "./").replace(
            "/etc/config/rg500l", str(self.cwd / "rg500l")).replace(
            "/proc/ccci_log", "ccci_log").replace("/modemroot/usr/bin/rg-ril", "./ril")
        source = source.replace("timeout -s KILL 19 chroot /modemroot /usr/bin/rg-ril", "./ril")
        source = source.replace("timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli", "./cli")
        source = source.replace("ubus call network.interface.wan status", "cat wan-state")
        source = source.replace("/etc/config/.rg-radio-", str(self.cwd/".rg-radio-"))
        source = source.replace("/usr/libexec/rg500l/reselect", "./reselect")
        source = source.replace("/usr/libexec/rg500l/rf", "./rf")
        source = source.replace("/proc/self/status", "effective-uid").replace("ubus -t 2 call service event", "./config-event")
        (self.cwd/"effective-uid").write_text("Uid:\t0\t0\t0\t0\n")
        (self.cwd/"modem.generation").write_text("00000000-0000-4000-8000-000000000001\n")
        (self.cwd/"config-event").write_text("#!/bin/sh\necho event >> config-events\n")
        (self.cwd/"config-event").chmod(0o700)
        source = source.replace("/etc/rg500l", "./etc")
        (self.cwd / "wan-state").write_text('{"up":true,"proto":"rg500l","autostart":true}\n')
        reselect = self.cwd / "reselect"
        reselect.write_text((FILES / "usr/libexec/rg500l/reselect").read_text().replace(
            "timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli", "./cli").replace(
            "/usr/libexec/rpcd/rg500l", "./redial").replace("sleep 2", ":").replace(
            "/usr/libexec/rg500l/quota dial", "test ! -f deny-wan").replace(
            "ubus -t 3 call network.interface.wan status","cat wan-state"))
        reselect.chmod(0o700)
        redial = self.cwd / "redial"
        redial.write_text('#!/bin/sh\necho redial >> rf-trace\n')
        redial.chmod(0o700)
        rf = self.cwd / "rf"
        rf.write_text("""#!/bin/sh
echo "$*" >> rf-trace
exec 9>at.lock
flock -n 9 || { printf '{"ok":false,"error":"busy"}\\n'; exit 0; }
case "$1" in
    plmn) if [ -f rf-plmn ]; then cat rf-plmn; else printf '{"ok":true,"mode":1,"plmn":"46001","act":7}\\n'; fi;;
    flight) if [ -f rf-flight ]; then cat rf-flight; else printf '{"ok":true,"desired":1,"cfun":1,"gate":true,"network":"registered"}\\n'; fi;;
    plmn_set) if [ -f rf-plmn-set ]; then cat rf-plmn-set; else printf '{"ok":true,"accepted":true,"callback_status":0}\\n'; fi;;
    flight_set) if [ -f rf-flight-set ]; then cat rf-flight-set; else printf '{"ok":true,"accepted":true,"desired":%s}\\n' "$2"; fi;;
    *) printf '{"ok":false,"error":"invalid"}\\n';;
esac
""")
        rf.chmod(0o700)
        self.assertNotIn("chroot", source)
        (self.cwd / "etc").mkdir()
        (self.cwd / "delta").mkdir(mode=0o700)
        loader = self.cwd / "bin"
        loader.mkdir()
        (loader / "fsync").write_text(
            f"#!/bin/sh\nexec qemu-aarch64 -L {TARGET} {TARGET}/bin/fsync \"$@\"\n")
        (loader / "fsync").chmod(0o700)
        (loader / "jsonfilter").write_text(f'#!/bin/sh\nexec qemu-aarch64 -L "{TARGET}" -E "LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib" "{TARGET}/usr/bin/jsonfilter" "$@"\n')
        (loader / "jsonfilter").chmod(0o700)
        self.env = dict(os.environ, PATH=f"{loader}:{os.environ['PATH']}")
        self.base = source
        (self.cwd / "mobile").write_text(source)
        (self.cwd / "modem").write_text("ready\n")
        for name in ("ril", "cli"):
            path = self.cwd / name
            path.write_text("""#!/bin/sh
echo "$*" >> trace
case "$1" in
    send) cat >> sent; if [ -f flight-after-first ] && [ ! -f flight-after-done ]; then : > flight-after-done; printf 'not ready\\n' > modem; printf "config mobile 'mobile'\\n option send '1'\\nconfig radio 'radio'\\n option flight_mode '1'\\n" > rg500l; fi; test ! -f fail;;
    lock|set_cells|set_bands) cat >> sent; test ! -f fail;;
    mimo) if [ -f mimo-silent ]; then exit 0; fi; cat mimo-state 2>/dev/null || printf '{"ok":true,"LTE":0,"NR":1}\\n';;
    endc) if [ -f endc-silent ]; then exit 0; fi; cat endc-state 2>/dev/null || printf '{"ok":true,"endc_available":1,"dcnr_restricted":0}\\n';;
    mimo_set) cat > mimo-input; test ! -f mimo-fail || exit 1; if [ -f mimo-partial ]; then printf '{"ok":true'; exit 0; fi; if [ -f mimo-result ]; then cat mimo-result; exit 0; fi; read -r rat mode < mimo-input; case "$rat" in LTE) printf '{"ok":true,"LTE":%s,"NR":1}\\n' "$mode" > mimo-state;; NR) printf '{"ok":true,"LTE":1,"NR":%s}\\n' "$mode" > mimo-state;; esac; printf '{"ok":true,"accepted":true,"rat":"%s","mode":%s}\\n' "$rat" "$mode";;
    sms_delete) read -r index; echo "$index" >> deleted; test ! -f fail-delete;;
    sms_store) echo '{"max":50,"used":2}';;
    --at_cmd)
        echo "$2" >> rf-trace
        case "$2" in
            'AT+CFUN?') printf '+CFUN: %s\\n\\nOK\\n' "$(cat radio-power 2>/dev/null || echo 1)";;
            'AT+CFUN=4') echo 4 > radio-power; if [ -f off-error ]; then echo ERROR; else echo OK; fi;;
            'AT+CFUN=1') if [ -f on-error ]; then rm on-error; echo ERROR; else echo 1 > radio-power; echo OK; fi;;
            'AT+CGCONTRDP') cat cgcontrdp 2>/dev/null || cat reply;;
            'AT+C5GQOSRDP=1') cat c5gqos1 2>/dev/null || cat reply;;
            'AT+C5GQOSRDP=2') cat c5gqos2 2>/dev/null; test ! -f fail-qos;;
            'AT+CGEQOSRDP=1') cat epsqos1 2>/dev/null || cat reply;;
            'AT+CGEQOSRDP=2') cat epsqos2 2>/dev/null; test ! -f fail-eps;;
            *) cat reply;;
        esac;;
    sms) cat inbox; test ! -f fail-sms;;
    *) cat reply;;
esac
""")
            path.chmod(0o700)

    def invoke(self, *args, data=None, env=None):
        p = subprocess.run(self.cmd + list(args), cwd=self.cwd, capture_output=True,
                           input=json.dumps(data or {}) + "\n", text=True, timeout=3,
                           check=True, env=env if env is not None else self.env)
        self.assertFalse(p.stderr, p.stderr)
        return json.loads(p.stdout)

    def call(self, method, env=None, **data):
        return self.invoke("call", method, data=data, env=env)

    def enqueue(self, **data):
        for _ in range(60):
            result = self.call("send", **data)
            if result.get("error") != "busy":
                return result
            time.sleep(0.05)
        return result

    @staticmethod
    def oid(nonce):
        return f"g1-{BOOT}-{nonce}"

    def write_watch(self, action):
        (self.cwd / "mobile").write_text(self.base.replace(
            "while (true) { sleep(30000); tick(); }", action))

    def watch_once(self, env=None, check=True):
        self.write_watch("tick();")
        return subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=check, timeout=5,
                              env=env if env is not None else self.env)

    def watch_ticks(self, count, env=None):
        self.write_watch(f"for (let i = 0; i < {count}; i++) tick();")
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=5,
                       env=env if env is not None else self.env)

    @contextmanager
    def watch_session(self, env=None):
        # Start the watcher before queueing so the startup conservative
        # recovery does not turn the test's own new operation unknown.
        (self.cwd / "watch-ready").unlink(missing_ok=True)
        self.write_watch("fs.writefile('watch-ready', '1');\n"
                         "while (true) { sleep(1000); tick(); }")
        process = subprocess.Popen(self.cmd + ["watch"], cwd=self.cwd,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=env if env is not None else self.env, text=True)
        try:
            for _ in range(100):
                if (self.cwd / "watch-ready").exists():
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("watch session did not start")
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def ucode(self, code):
        return subprocess.run(self.cmd[:-1] + ["-e", code], cwd=self.cwd,
                              capture_output=True, text=True, check=True,
                              env=self.env, timeout=5).stdout

    def wait_status(self, operation, expected, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self.call("send_status", operation=operation)
            if result.get("status") in expected:
                return result
            time.sleep(0.25)
        self.fail(f"operation {operation} never reached {expected}: {result}")

    def uci(self, *args):
        cmd = self.cmd[:5] + [TARGET / "sbin/uci", "-c", str(self.cwd), "-C", "", "-t", str(self.cwd/"delta")]
        return subprocess.check_output(cmd + list(args), cwd=self.cwd, env=self.env, text=True, timeout=3).strip()

    @contextmanager
    def stepped_sender(self):
        # Replace only the watchdog clock. Signal actual contention after a
        # real flock attempt fails so the test can commit while that lock is held.
        observe = "if (i == 0 && wait && path == ops_path) { fs.stdout.write('waiting\\n'); fs.stdout.flush(); }"
        src = self.base.replace("if (i + 1 < attempts) sleep(50);", observe + "\n\t\tif (i + 1 < attempts) sleep(50);")
        loop = """fs.stdout.write('ready\\n'); fs.stdout.flush();
            while (true) {
                let cmd = fs.stdin.read('line');
                if (!cmd) break;
                if (trim(cmd) == 'scan') tick(); else process_sends();
                fs.stdout.write('done\\n'); fs.stdout.flush();
            }"""
        (self.cwd/"mobile").write_text(src.replace("while (true) { sleep(30000); tick(); }", loop))
        with subprocess.Popen(self.cmd + ["watch"], cwd=self.cwd, env=self.env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            def expect(message):
                readable, _, _ = select.select([proc.stdout], [], [], 4)
                self.assertTrue(readable, f"sender did not reach {message}")
                self.assertEqual(proc.stdout.readline().strip(), message)
            def step(command="next"):
                proc.stdin.write(command + "\n")
                proc.stdin.flush()
            try:
                expect("ready")
                yield step, expect
            finally:
                proc.stdin.close()
                proc.wait(timeout=4)

    def test_sms_policy_reads_only_committed_uci(self):
        config = self.cwd/"rg500l"
        config.write_text("config mobile 'mobile'\n option send '0'\nconfig radio 'radio'\n option flight_mode '0'\n")
        original = config.read_bytes()
        self.uci("set", "rg500l.mobile.send=1")
        self.assertEqual(self.uci("get", "rg500l.mobile.send"), "1")
        self.assertEqual(config.read_bytes(), original)
        operation = self.oid("0000000000000001")
        args = dict(number="+12025550123", text="A", operation=operation, confirm=True)
        self.assertEqual(self.call("send", **args), {"ok":False, "error":"disabled"})
        self.uci("set", "rg500l.radio.flight_mode=1")
        self.uci("commit", "rg500l")
        self.assertIn("option flight_mode '1'", config.read_text())
        self.uci("set", "rg500l.radio.flight_mode=0")
        self.assertEqual(self.uci("get", "rg500l.radio.flight_mode"), "0")
        self.assertEqual(self.call("send", **args), {"ok":False, "error":"disabled", "reason":"flight_mode"})
        self.assertFalse((self.cwd/"etc/sms-ops.json").exists())
        self.uci("commit", "rg500l")
        self.assertEqual(self.call("send", **args)["status"], "queued")

    def test_dispatch_rechecks_committed_permission_after_ops_lock(self):
        config = self.cwd/"rg500l"
        config.write_text("config mobile 'mobile'\n option send '1'\nconfig radio 'radio'\n option flight_mode '0'\n")
        nonce = self.oid("0000000000000002")
        with self.stepped_sender() as (step, expect):
            self.assertTrue(self.call("send", number="+12025550123", text="A", operation=nonce, confirm=True)["ok"])
            with (self.cwd/"etc/sms-ops.json.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                step()
                expect("waiting")
                self.uci("set", "rg500l.radio.flight_mode=1")
                self.uci("commit", "rg500l")
                self.assertIn("option flight_mode '1'", config.read_text())
            expect("done")
            waiting = self.call("send_status", operation=nonce)
            self.assertEqual((waiting["status"],waiting["results"],waiting.get("waiting")), ("queued",[],True))
            self.assertFalse((self.cwd/"sent").exists())
            self.uci("set", "rg500l.radio.flight_mode=0")
            self.uci("commit", "rg500l")
            with (self.cwd/"etc/sms-ops.json.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                step()
                expect("waiting")
                self.uci("set", "rg500l.mobile.send=0")
                self.uci("commit", "rg500l")
                self.assertIn("option send '0'", config.read_text())
            expect("done")
            cancelled = self.call("send_status", operation=nonce)
            self.assertEqual((cancelled["status"], cancelled["results"]), ("cancelled", ["cancelled"]))
            self.assertFalse((self.cwd/"sent").exists())

    def test_live_forward_rechecks_ready_and_route_at_dispatch(self):
        (self.cwd/"rg500l").write_text("config mobile 'mobile'\n option send '1'\n option forward '1'\n"
                                       " option from '+12345'\n option to '+54321'\n")
        inbox = self.cwd/"inbox"
        inbox.write_text("")
        with self.stepped_sender() as (step, expect):
            step("scan")
            expect("done")
            # Drop modem readiness after the new forward enters its real
            # durable queue, before this scan can dispatch it.
            fsync = self.cwd/"bin/fsync"
            real = fsync.read_text()
            fsync.write_text("#!/bin/sh\nif [ ! -f went-offline ]; then : > went-offline; "
                             "echo offline > modem; fi\n" + real)
            inbox.write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
            step("scan")
            expect("done")
            fsync.write_text(real)
            rows = self.call("send_list")["operations"]
            self.assertEqual([(row["source"],row["status"]) for row in rows], [("forward","queued")])
            nonce = rows[0]["operation"]
            (self.cwd/"modem").write_text("ready\n")
            with (self.cwd/"etc/sms-ops.json.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                step()
                expect("waiting")
                (self.cwd/"modem").write_text("offline\n")
            expect("done")
            state = self.call("send_status", operation=nonce)
            self.assertEqual((state["status"],state["results"]), ("queued",[]))
            (self.cwd/"modem").write_text("ready\n")
            with (self.cwd/"etc/sms-ops.json.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                step()
                expect("waiting")
                self.uci("set", "rg500l.mobile.to=+54322")
                self.uci("commit", "rg500l")
            expect("done")
            self.assertEqual(self.call("send_status", operation=nonce)["status"], "cancelled")
            self.assertFalse((self.cwd/"sent").exists())

    def test_failed_enqueue_and_rollback_cannot_dispatch_in_live_watcher(self):
        nonce = self.oid("0000000000000003")
        sync = self.cwd/"bin/fsync"
        real_sync = sync.read_text()
        # The live candidate is already renamed. A directory at the temporary
        # path then makes the real rollback open fail even after fsync recovers.
        sync.write_text("#!/bin/sh\nif [ -f fail-once ]; then rm fail-once; "
                        "mkdir etc/sms-ops.json.new || exit 3; exit 1; fi\n" + real_sync)
        args = dict(number="+12025550123", text="A", operation=nonce, confirm=True)
        ledger = self.cwd/"etc/sms-ops.json"
        with self.stepped_sender() as (step, expect):
            (self.cwd/"fail-once").touch()
            self.assertEqual(self.call("send", **args), {"ok":False, "error":"save_failed"})
            visible = json.loads(ledger.read_text())["ops"][0]
            self.assertEqual((visible["id"], visible["status"]), (nonce, "queued"))
            step()
            expect("done")  # Same watcher remains alive even while recovery cannot write.
            self.assertFalse((self.cwd/"sent").exists())
            (self.cwd/"etc/sms-ops.json.new").rmdir()
            step()
            expect("done")
            self.assertFalse((self.cwd/"sent").exists(), "a failed submission reached the modem")
            self.assertEqual(self.call("send_status", operation=nonce)["status"], "unknown")
            self.assertEqual(self.call("send", **args)["status"], "unknown")
            step()
            expect("done")
            self.assertFalse((self.cwd/"sent").exists())
            other = self.oid("0000000000000004")
            self.assertEqual(self.call("send", **(args | {"operation":other}))["status"], "queued")
            step()
            expect("done")
            self.assertEqual(self.call("send_status", operation=other)["results"], ["accepted"])
            self.assertEqual((self.cwd/"trace").read_text().splitlines().count("send"), 1)
        self.watch_once()
        self.assertEqual(self.call("send_status", operation=nonce)["status"], "unknown")

    def test_enqueue_durable_failure_no_accept(self):
        operation = self.oid("5555555555555555")
        ops = self.cwd / "etc/sms-ops.json"
        fsync = self.cwd / "bin/fsync"
        real = fsync.read_text()
        fsync.write_text("#!/bin/sh\nexit 1\n")
        try:
            result = self.enqueue(number="+12345", text="A", operation=operation, confirm=True)
            self.assertEqual(result, {"ok": False, "error": "save_failed"})
        finally:
            fsync.write_text(real)
        stored = json.loads(ops.read_text()) if ops.exists() else {"ops": []}
        self.assertEqual([op for op in stored.get("ops", []) if op["id"] == operation], [])
        self.watch_once()
        self.assertFalse((self.cwd / "sent").exists())
        self.assertEqual(self.call("send_status", operation=operation)["error"], "not_found")

    def test_enqueue_record_limit(self):
        now = int(time.time())
        def state(n):
            records = [dict(id=f"old-{i:04d}", gen=1, boot=BOOT, created=now, updated=now,
                            source="user", forward_from=None, forward_to=None,
                            number="+1", text="x", ref=0, parts=["0011"],
                            results=["accepted"], status="done") for i in range(n)]
            return {"version": 1, "generation": 1, "ops": records,
                    "forwarded": [], "next_ref": 1}
        ops = self.cwd / "etc/sms-ops.json"
        ops.write_text(json.dumps(state(255)))
        accepted = self.enqueue(number="+12345", text="A",
                                operation=self.oid("7777777777777777"), confirm=True)
        self.assertTrue(accepted["ok"])
        self.assertEqual(len(json.loads(ops.read_text())["ops"]), 256)
        ops.write_text(json.dumps(state(256)))
        full = self.enqueue(number="+12345", text="A",
                            operation=self.oid("8888888888888888"), confirm=True)
        self.assertEqual(full, {"ok": False, "error": "full"})
        self.assertEqual(len(json.loads(ops.read_text())["ops"]), 256)

    def test_enqueue_candidate_size_full(self):
        now = int(time.time())
        record = dict(id="old-9999", gen=1, boot=BOOT, created=now, updated=now,
                      source="user", forward_from=None, forward_to=None,
                      number="+1", text="x" * (1024 * 1024 - 4096), ref=0,
                      parts=[], results=["accepted"], status="done")
        state = {"version": 1, "generation": 1, "ops": [record],
                 "forwarded": [], "next_ref": 1}
        state_path = self.cwd / "state.json"
        state_path.write_text(json.dumps(state))
        code = ("import * as fs from 'fs';"
                "print(length(sprintf('%J', json(fs.readfile('state.json')))));")
        size = int(self.ucode(code))
        adjust = (1024 * 1024 - 256) - size
        self.assertGreater(adjust, 0)
        record["text"] = "x" * (len(record["text"]) + adjust)
        state_path.write_text(json.dumps(state))
        self.assertEqual(int(self.ucode(code)), 1024 * 1024 - 256)
        ops = self.cwd / "etc/sms-ops.json"
        ops.write_text(json.dumps(state))
        result = self.enqueue(number="+12345", text="A",
                              operation=self.oid("9999999999999999"), confirm=True)
        self.assertEqual(result, {"ok": False, "error": "full"})
        self.assertEqual(len(json.loads(ops.read_text())["ops"]), 1)

    def test_ui_operation_reaches_send(self):
        resources = ROOT / "firmware/packages/luci-app-rg500l/files/www/luci-static/resources"
        env = {**os.environ, "TEST_BOOT": BOOT}
        run = subprocess.run(["node", str(ROOT / "tests/sms_view.mjs"), str(resources),
                              "--emit-send"], capture_output=True, text=True, env=env,
                             check=True, timeout=30)
        line = next(item for item in run.stdout.splitlines() if item.startswith("SEND_ARGS "))
        number, text, operation, confirm = json.loads(line[len("SEND_ARGS "):])
        assert re.fullmatch(r"g1-[0-9a-f]{32}-[0-9a-f]{16}", operation)
        queued = self.enqueue(number=number, text=text, operation=operation,
                           confirm=confirm)
        assert queued["ok"] is True and queued["status"] == "queued"
        assert queued["operation"] == operation and queued["parts"] >= 1
        again = self.enqueue(number=number, text=text, operation=operation,
                          confirm=confirm)
        assert again == queued
        ops = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        assert [record["id"] for record in ops["ops"]] == [operation]
        assert ops["ops"][0]["number"] == number and ops["ops"][0]["text"] == text
        assert not (self.cwd / "sent").exists()
        wrong = self.enqueue(number=number, text=text,
                          operation="g1-" + "0" * 32 + "-" + "a" * 16, confirm=True)
        assert wrong.get("error") == "stale_generation"
        long = self.enqueue(number=number, text=text,
                         operation="g1-" + BOOT + "-" + "b" * 17, confirm=True)
        assert long.get("error") in ("invalid", "stale_generation")

    def test_whitelist_and_lock(self):
        self.assertEqual(set(self.invoke("list")),
                         {"detail", "query", "sms", "smsc", "send", "lock", "diagnostics", "capabilities",
                          "controls", "set_mode", "set_cells", "set_bands", "cell_schedule", "cell_schedule_set", "send_status",
                          "sms_delete", "sms_store", "send_generation", "send_list", "send_ack", "archive",
                          "archive_delete", "archive_read", "mimo", "endc", "mimo_set",
                          "plmn", "flight", "plmn_set", "flight_set"})
        (self.cwd / "reply").write_text('+COPS: 0,0,"private",11\r\nOK\n')
        self.assertFalse(self.call("query", name="AT+COPS?")["ok"])
        with (self.cwd / "at.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.call("query", name="rat")["error"], "busy")
        self.assertFalse((self.cwd / "trace").exists())
        self.assertEqual(self.call("query", name="rat"), {"ok": True, "value": "11"})
        (self.cwd / "reply").write_text("+CSQ: 99,99\n")
        self.assertFalse(self.call("query", name="csq")["ok"])
        (self.cwd / "ccci_log").write_text("private timeout\nfailed 123456\n")
        self.assertEqual(self.call("diagnostics"), dict(ok=True, records=2, errors=1, timeouts=1))

    def test_send(self):
        operation = self.oid("1234567890abcdef")
        args = dict(number="+12345", text="中文", operation=operation, confirm=True)
        for change in (dict(confirm=False), dict(confirm=1), dict(number="12;34"),
                       dict(text="x"*537), dict(text="\U0001f600"), dict(operation="bad id")):
            self.assertFalse(self.enqueue(**(args | change))["ok"])
        self.assertFalse((self.cwd / "trace").exists())
        caps = self.call("capabilities")
        self.assertTrue(caps["send"])
        self.assertFalse(caps["forwarding"])
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option send '0'\n")
        self.assertFalse(self.call("capabilities")["send"])
        self.assertEqual(self.enqueue(**args)["error"], "disabled")
        (self.cwd / "rg500l").unlink()
        with self.watch_session():
            queued = self.enqueue(number="+12345", text="A", operation=self.oid("aaaaaaaaaaaaaaaa"), confirm=True)
            self.assertEqual(queued, dict(ok=True, operation=self.oid("aaaaaaaaaaaaaaaa"), parts=1,
                                          status="queued", results=[]))
            again = self.enqueue(number="+12345", text="A", operation=self.oid("aaaaaaaaaaaaaaaa"),
                                 confirm=True)
            self.assertEqual(again["operation"], queued["operation"])
            self.assertEqual(again["parts"], queued["parts"])
            self.assertEqual(self.enqueue(number="+12345", text="B", operation=self.oid("aaaaaaaaaaaaaaaa"),
                                       confirm=True)["error"], "conflict")
            long = "中" * 536
            self.assertEqual(self.enqueue(number="+12345", text=long, operation=self.oid("bbbbbbbbbbbbbbbb"),
                                       confirm=True)["parts"], 8)
            self.assertFalse(self.enqueue(number="+12345", text=long + "中",
                                       operation=self.oid("cccccccccccccccc"), confirm=True)["ok"])
            a = self.wait_status(self.oid("aaaaaaaaaaaaaaaa"), ("done",))
            self.assertEqual(a["results"], ["accepted"])
            b = self.wait_status(self.oid("bbbbbbbbbbbbbbbb"), ("done",))
            self.assertEqual(b["results"], ["accepted"] * 8)
            sent = (self.cwd / "sent").read_bytes().hex()
            self.assertEqual(sent.count("00110005912143f50008aa020041"), 1)
            (self.cwd / "fail").touch()
            self.assertTrue(self.enqueue(number="+12345", text="C",
                                      operation=self.oid("dddddddddddddddd"), confirm=True)["ok"])
            self.wait_status(self.oid("dddddddddddddddd"), ("unknown",))
            before = (self.cwd / "sent").read_bytes()
        (self.cwd / "fail").unlink()
        with self.watch_session():
            c = self.wait_status(self.oid("dddddddddddddddd"), ("unknown",))
            self.assertEqual(c["status"], "unknown")
            self.assertEqual((self.cwd / "sent").read_bytes(), before)
        data = dict(version=1, ops=[dict(
            id=self.oid("eeeeeeeeeeeeeeee"), boot="stale-boot", created=1, updated=1,
            number="+12345", parts=["00110005912143f50008aa020043"],
            results=["dispatching"], status="sending")])
        (self.cwd / "etc/sms-ops.json").write_text(json.dumps(data))
        self.watch_once()
        self.assertEqual(self.call("send_status", operation=self.oid("eeeeeeeeeeeeeeee"))["status"], "unknown")
        self.assertEqual((self.cwd / "sent").read_bytes(), before)

    def test_qos(self):
        # Dual-stack repeats cid 1; both flows of cid 1 must survive, and a
        # response line for another cid must not leak into cid 1's answer.
        (self.cwd / "cgcontrdp").write_text(
            '+CGCONTRDP: 1,,"test.apn","",""\n'
            '+CGCONTRDP: 1,,"test.apn","",""\n'
            '+CGCONTRDP: 2,,"ims","",""\nOK\n')
        (self.cwd / "c5gqos1").write_text(
            '+C5GQOSRDP: 1,6\n+C5GQOSRDP: 1,9\n+C5GQOSRDP: 2,7\nOK\n')
        (self.cwd / "c5gqos2").write_text('+C5GQOSRDP: 2,8\nOK\n')
        self.assertEqual(self.call("query", name="5qi"), {"ok": True, "value": [
            {"cid": 1, "value": "6"}, {"cid": 1, "value": "9"}, {"cid": 2, "value": "8"}]})
        trace = (self.cwd / "trace").read_text()
        self.assertEqual(trace.count("AT+C5GQOSRDP=1"), 1)
        self.assertEqual(trace.count("AT+C5GQOSRDP=2"), 1)
        self.assertNotIn("AT+C5GQOSRDP\n", trace)
        (self.cwd / "epsqos1").write_text('OK\n')
        (self.cwd / "epsqos2").write_text('OK\n')
        self.assertEqual(self.call("query", name="qci")["error"], "not_reported")
        (self.cwd / "epsqos1").write_text('+CME ERROR: 100\n')
        self.assertEqual(self.call("query", name="qci")["error"], "unavailable")
        (self.cwd / "epsqos1").write_text('+CGEQOSRDP: 1,9\nOK\n')
        self.assertEqual(self.call("query", name="qci"),
                         {"ok": True, "value": [{"cid": 1, "value": "9"}]})
        # A later transport failure must not yield the rows already collected.
        (self.cwd / "fail-qos").touch()
        self.assertEqual(self.call("query", name="5qi")["error"], "unavailable")
        (self.cwd / "fail-qos").unlink()
        (self.cwd / "cgcontrdp").write_text("ERROR\n")
        self.assertEqual(self.call("query", name="5qi")["error"], "unavailable")
        (self.cwd / "cgcontrdp").write_text("OK\n")
        self.assertEqual(self.call("query", name="5qi")["error"], "not_reported")

    def test_sms(self):
        (self.cwd / "inbox").write_text(
            "2 000005912143f5000800000000000000044e2d6587\n"
            "3 000005912143f500000000000000000005e8329bfd06\n"
            "4 0001\n")
        result = self.call("sms")
        self.assertTrue(result["ok"])
        self.assertEqual([(m["number"], m["text"], m["concat"], len(m["parts"]))
                          for m in result["messages"]],
                         [("+12345", "中文", False, 1), ("+12345", "hello", False, 1)])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["pending"], [])
        self.assertTrue((self.cwd / "etc/sms-archive.json").exists())

    @staticmethod
    def bcd(value):
        return int(f"{value:02d}"[::-1], 16)

    def pdu(self, seq, ref, text=None, second=0, total=3, udh16=False, number="+12345",
            when=None, tz=0x00, dcs=8, ud_hex=None):
        digits = number.lstrip("+") + ("f" if len(number.lstrip("+")) % 2 else "")
        swapped = "".join(digits[i + 1] + digits[i] for i in range(0, len(digits), 2))
        address = bytes([len(number.lstrip("+")), 0x91]) + bytes.fromhex(swapped)
        text = text if text is not None else chr(64 + seq)
        body = (bytes.fromhex(ud_hex) if ud_hex is not None else
                bytes.fromhex("".join(f"{ord(char):04x}" for char in text)))
        if total > 1:
            udh = (bytes([6, 8, 4, ref >> 8, ref & 255, total, seq]) if udh16
                   else bytes([5, 0, 3, ref & 255, total, seq]))
        else:
            udh = b""
        when = when or (26, 12, 24, 12, 0, second)
        scts = bytes([self.bcd(when[0]), self.bcd(when[1]), self.bcd(when[2]),
                      self.bcd(when[3]), self.bcd(when[4]), self.bcd(when[5]), tz])
        ud = udh + body
        return (b"\x00" + bytes([0x40 if udh else 0]) + address +
                b"\x00" + bytes([dcs]) + scts + bytes([len(ud)]) + ud).hex()

    def test_sms_concat_pending_conflict(self):
        (self.cwd / "inbox").write_text(
            f"2 {self.pdu(2, 7, 'B', 1, tz=0x23)}\n"
            f"3 {self.pdu(1, 7, 'A', 0, tz=0x23)}\n"
            f"4 {self.pdu(3, 7, 'C', 2, tz=0x23)}\n")
        result = self.call("sms")
        self.assertEqual(len(result["messages"]), 1)
        message = result["messages"][0]
        self.assertEqual((message["text"], message["time"], message["concat"]),
                         ("ABC", "2026-12-24 12:00:00 +08:00", True))
        self.assertEqual([part["id"] for part in message["parts"]], [3, 2, 4])
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["archive"], {"added": 1, "full": False})
        again = self.call("sms")
        self.assertEqual((len(again["messages"]), again["archive"]["added"]), (1, 0))
        (self.cwd / "inbox").write_text(
            f"5 {self.pdu(1, 8, 'A', 0)}\n"
            f"6 {self.pdu(3, 8, 'C', 2)}\n")
        missing = self.call("sms")
        self.assertFalse(missing["messages"])
        self.assertEqual([(row["total"], row["received"], row["conflict"], row["reason"])
                          for row in missing["pending"]],
                         [(3, 2, False, "incomplete")])
        (self.cwd / "inbox").write_text(
            f"7 {self.pdu(1, 9, 'A', 0)}\n"
            f"8 {self.pdu(2, 9, 'B', 1)}\n"
            f"9 {self.pdu(2, 9, 'X', 1)}\n")
        conflict = self.call("sms")
        self.assertFalse(conflict["messages"])
        self.assertTrue(any(row["total"] == 3 and row["conflict"] and
                            row["reason"] == "conflict" for row in conflict["pending"]))
        # A clean snapshot with the conflicting part removed assembles again;
        # no prior conflict or pending group survives.
        (self.cwd / "inbox").write_text(
            f"10 {self.pdu(1, 9, 'A', 0)}\n"
            f"11 {self.pdu(2, 9, 'B', 1)}\n"
            f"12 {self.pdu(3, 9, 'C', 2)}\n")
        repaired = self.call("sms")
        self.assertEqual([(m["text"], m["concat"]) for m in repaired["messages"]],
                         [("ABC", True)])
        self.assertEqual(repaired["pending"], [])
        (self.cwd / "inbox").write_text(
            f"13 {self.pdu(1, 10, 'A', 0, 2)}\n"
            f"14 {self.pdu(1, 10, 'B', 0, 2, True)}\n")
        width = self.call("sms")
        self.assertFalse(width["messages"])
        self.assertEqual(sorted((row["total"], row["received"], row["conflict"])
                                for row in width["pending"]),
                         [(2, 1, False), (2, 1, False)])
        (self.cwd / "inbox").write_text(f"15 {self.pdu(1, 11, 'A', 0)}\n")
        fresh = self.call("sms")
        self.assertFalse(fresh["messages"])
        self.assertEqual([(row["total"], row["received"], row["conflict"], row["reason"])
                          for row in fresh["pending"]],
                         [(3, 1, False, "incomplete")])

    def test_sms_old_long_sms_no_ttl(self):
        (self.cwd / "inbox").write_text(
            f"1 {self.pdu(1, 5, 'A', 0, 2, when=(24, 1, 2, 3, 4, 0))}\n"
            f"2 {self.pdu(2, 5, 'B', 1, 2, when=(24, 1, 2, 3, 4, 1))}\n")
        result = self.call("sms")
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual((result["messages"][0]["text"], result["messages"][0]["time"]),
                         ("AB", "2024-01-02 03:04:00 +00:00"))
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["archive"]["added"], 1)

    def test_sms_slot_reuse_current_index(self):
        pdu = self.pdu(1, 0, 'A', 0, 1)
        (self.cwd / "inbox").write_text(f"5 {pdu}\n")
        message = self.call("sms")["messages"][0]
        self.assertEqual([part["id"] for part in message["parts"]], [5])
        (self.cwd / "inbox").write_text(f"9 {pdu}\n")
        current = self.call("sms")["messages"][0]
        self.assertEqual([part["id"] for part in current["parts"]], [9])
        stale = self.call("sms_delete", messages=[dict(id=5, fingerprint=pdu)], confirm=True)
        self.assertEqual(stale["results"], [dict(id=5, status="changed")])
        self.assertFalse((self.cwd / "deleted").exists())
        fresh = self.call("sms_delete", messages=[dict(id=9, fingerprint=pdu)], confirm=True)
        self.assertEqual(fresh["results"], [dict(id=9, status="deleted")])
        self.assertEqual((self.cwd / "deleted").read_text().strip(), "9")

    def test_sms_truncated_recovery_dedup(self):
        one = self.pdu(1, 5, 'A', 0, 2)
        two = self.pdu(2, 5, 'B', 1, 2)
        (self.cwd / "inbox").write_text(f"#truncated 2\n1 {one}\n2 {two}\n")
        truncated = self.call("sms")
        self.assertTrue(truncated["truncated"])
        self.assertEqual([(m["text"], m["concat"]) for m in truncated["messages"]],
                         [("AB", True)])
        self.assertEqual(truncated["archive"]["added"], 1)
        (self.cwd / "inbox").write_text(f"1 {one}\n2 {two}\n")
        recovered = self.call("sms")
        self.assertEqual([(m["text"], m["concat"]) for m in recovered["messages"]],
                         [("AB", True)])
        self.assertEqual(recovered["archive"]["added"], 0)
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        (self.cwd / "inbox").write_text(f"#truncated 2\n1 {one}\n2 {two}\n")
        self.watch_ticks(1)
        self.assertFalse((self.cwd / "sent").exists())
        (self.cwd / "inbox").write_text(f"1 {one}\n2 {two}\n")
        self.watch_ticks(1)
        self.assertFalse((self.cwd / "sent").exists())

    def test_sms_grouping_rules(self):
        (self.cwd / "inbox").write_text(
            f"1 {self.pdu(1, 12, 'A', 0, 2, when=(26, 0, 24, 12, 0, 0))}\n"
            f"2 {self.pdu(2, 12, 'B', 1, 2, when=(26, 0, 24, 12, 0, 1))}\n")
        bad = self.call("sms")
        self.assertEqual(bad["messages"], [])
        self.assertEqual([(row["received"], row["reason"]) for row in bad["pending"]],
                         [(2, "no_scts")])
        (self.cwd / "inbox").write_text(
            f"3 {self.pdu(1, 0, 'A', 0, 1, when=(26, 0, 24, 12, 0, 0))}\n")
        single = self.call("sms")
        self.assertEqual([(m["text"], m["time"]) for m in single["messages"]],
                         [("A", "")])
        (self.cwd / "inbox").write_text(
            f"4 {self.pdu(1, 13, 'A', 0, 2, when=(26, 12, 24, 12, 0, 0))}\n"
            f"5 {self.pdu(2, 13, 'B', 1, 2, when=(26, 12, 24, 12, 11, 0))}\n")
        far = self.call("sms")
        self.assertEqual(far["messages"], [])
        self.assertEqual([(row["received"], row["ambiguous"], row["reason"])
                          for row in far["pending"]], [(2, True, "ambiguous")])
        (self.cwd / "inbox").write_text(
            f"6 {self.pdu(1, 14, 'A', 0, 2, when=(26, 12, 24, 12, 0, 0))}\n"
            f"7 {self.pdu(2, 14, 'B', 1, 2, when=(26, 12, 24, 12, 10, 0))}\n")
        edge = self.call("sms")
        self.assertEqual([(m["text"], m["concat"]) for m in edge["messages"]],
                         [("AB", True)])
        (self.cwd / "inbox").write_text(
            f"8 {self.pdu(2, 15, 'B', 1, 2, when=(26, 12, 24, 12, 0, 1))}\n"
            f"9 {self.pdu(1, 15, 'A', 0, 2, when=(26, 12, 24, 12, 0, 0))}\n")
        ordered = self.call("sms")
        self.assertEqual([(m["text"], m["parts"][0]["id"], m["parts"][1]["id"])
                          for m in ordered["messages"]], [("AB", 9, 8)])

    def test_bidirectional_archive_peer_and_paging_do_not_dispatch(self):
        peer="+12345"
        other="+123456"
        db=self.cwd/"etc/sms-archive.json"
        db.write_text(json.dumps({"version":1,"revision":1,"messages":[
            {"id":"legacy","number":peer,"text":"legacy body","time":"2001-01-01 09:00:00 +08:00","parts":1,"read":False}],
            "suppressed":[]}))
        incoming = self.pdu(1,0,"new incoming",total=1,number=peer,when=(24,1,1,0,0,0))
        (self.cwd/"inbox").write_text(f"1 {incoming}\n")
        self.call("sms")
        first, second=self.oid("1010101010101010"),self.oid("2020202020202020")
        with self.stepped_sender() as (step, expect):
            for number,op in [(peer,first),(other,second)]:
                self.assertTrue(self.call("send",number=number,text="outgoing "+peer,operation=op,confirm=True)["ok"])
            ledger=self.cwd/"etc/sms-ops.json"
            before=ledger.read_bytes()
            page=self.call("archive",query="",limit=2,offset=0,peer=peer)
            self.assertTrue(page["outgoing_sync"]["ok"])
            self.assertEqual((page["total"], [r["direction"] for r in page["messages"]]),
                             (3,["outgoing","incoming"]))
            out=page["messages"][0]
            self.assertEqual((out["id"],out["operation"],out["number"],out["status"],out["read"]),
                             ("out:"+first,first,peer,"queued",True))
            legacy=self.call("archive",query="",limit=2,offset=2,peer=peer)["messages"][0]
            self.assertEqual((legacy["direction"],legacy["epoch"]),("incoming",978310800))
            self.assertTrue(self.call("archive_read",ids=[out["id"]],read=False)["ok"])
            self.assertEqual(self.call("archive",query="outgoing",limit=10,offset=0)["total"],2)
            self.assertEqual(ledger.read_bytes(),before)
            self.assertFalse((self.cwd/"sent").exists())
            step(); expect("done")
            done=self.call("archive",query="outgoing",limit=2,offset=0,peer=peer)["messages"][0]
            self.assertEqual((done["status"],done["results"],done["read"]),("accepted",["accepted"],False))
            sent=(self.cwd/"sent").read_bytes()
            for _ in range(2):
                self.assertEqual(self.call("archive",query="",limit=1,offset=0,peer=peer)["messages"][0]["id"],
                                 "out:"+first)
            self.assertEqual((self.cwd/"sent").read_bytes(),sent)

    def test_watcher_projects_equal_size_and_time_ledger_replacements(self):
        ledger = self.cwd / "etc/sms-ops.json"
        archive = self.cwd / "etc/sms-archive.json"
        stamp = 1700000000
        images = []
        for label in ("a", "b"):
            op = {"id": self.oid(label * 16), "number": "+12345", "text": label, "parts": ["01"],
                  "results": ["accepted"], "status": "done", "boot": BOOT_DASH,
                  "created": stamp, "updated": stamp}
            images.append(json.dumps({"version": 1, "generation": 1, "ops": [op], "forwarded": []}).encode())
        ledger.write_bytes(images[0])
        (self.cwd / "modem").write_text("offline\n")
        with self.stepped_sender() as (step, expect):
            def scan():
                step("scan")
                expect("done")

            scan()
            scan()  # Cache the view after the watcher's own first archive replacement.
            self.assertEqual([r["text"] for r in json.loads(archive.read_bytes())["messages"]], ["a"])
            # The target exposes ctime in whole seconds. If the clock ticks
            # between the two renames, prepare a fresh pair before scanning b.
            for _ in range(4):
                stats = []
                for i, data in enumerate(images):
                    candidate = self.cwd / "replacement"
                    candidate.write_bytes(data)
                    os.utime(candidate, (stamp, stamp))
                    candidate.replace(ledger)
                    stats.append(ledger.stat())
                    if i == 0:
                        scan()
                first, second = stats
                if first.st_ctime_ns // 10**9 == second.st_ctime_ns // 10**9:
                    break
            else:
                self.fail("could not arrange two replacements with the same target ctime")
            self.assertEqual((first.st_size, first.st_mtime_ns), (second.st_size, second.st_mtime_ns))
            self.assertNotEqual(first.st_ino, second.st_ino)
            scan()
            rows = json.loads(archive.read_bytes())["messages"]
            self.assertEqual(sorted((r["text"], r["status"]) for r in rows),
                             [("a", "accepted"), ("b", "accepted")])
            self.assertEqual(ledger.read_bytes(), images[1])
            self.assertFalse((self.cwd / "sent").exists())

    def test_outbound_archive_rejects_partial_done_and_orphaned_queue(self):
        now=int(time.time())
        ids=[self.oid(f"{n:016x}") for n in range(1,5)]
        def op(i,status,results):
            return {"id":ids[i],"status":status,"results":results,"parts":["01","02"],"boot":BOOT_DASH,
                    "text":str(i),"number":"+12345","created":now+i,"updated":now+i,"source":"user"}
        raw={"version":1,"generation":7,"forwarded":[],"ops":[
            op(0,"done",["accepted","accepted"]),op(1,"done",["accepted"]),
            op(2,"unknown",["accepted","dispatching"]),op(3,"queued",[])]}
        ledger=self.cwd/"etc/sms-ops.json"
        ledger.write_text(json.dumps(raw))
        before=ledger.read_bytes()
        rows=self.call("archive",query="",limit=25,offset=0)["messages"]
        self.assertEqual([r["status"] for r in rows],["queued","unknown","unknown","accepted"])
        self.assertEqual(rows[1]["results"],["accepted","unknown"])
        self.assertEqual(ledger.read_bytes(),before)
        ledger.unlink()  # archive-only upgrade/restore, irrespective of modem configuration
        (self.cwd/"rg500l").write_text("config mobile 'bad\n")
        page=self.call("archive",query="",limit=25,offset=0)
        self.assertEqual([r["status"] for r in page["messages"]],["unknown","unknown","unknown","accepted"])
        self.assertFalse(ledger.exists())
        self.assertFalse((self.cwd/"sent").exists())

    def test_peer_delete_covers_all_pages_and_unmirrored_operations(self):
        peer,other="+12345","+54321"
        one=self.pdu(1,0,"one",total=1,number=peer)
        two=self.pdu(1,0,"two",total=1,number=other)
        (self.cwd/"inbox").write_text(f"1 {one}\n2 {two}\n")
        self.call("sms")
        ids=[self.oid(f"{n+30:016x}") for n in range(3)]
        for number,op in zip([peer,other],ids):
            self.call("send",number=number,text="sent",operation=op,confirm=True)
        found=self.call("archive",query="one",limit=1,offset=0,peer=peer)
        self.assertEqual(found["total"],1)
        self.call("send",number=peer,text="outside search and never projected",operation=ids[2],confirm=True)
        ledger=self.cwd/"etc/sms-ops.json"
        paid=ledger.read_bytes()
        denied=self.call("archive_delete",ids=[],all=True,confirm=False,peer=peer)
        self.assertFalse(denied["ok"])
        dropped=self.call("archive_delete",ids=[],all=True,confirm=True,peer=peer)
        self.assertEqual(dropped,{"ok":True,"deleted":2,"all":True,"peer":peer})
        self.assertEqual(self.call("sms")["archive"]["added"],0)
        self.assertEqual(self.call("archive",query="",limit=25,offset=0,peer=peer)["total"],0)
        remaining=self.call("archive",query="",limit=25,offset=0,peer=other)
        self.assertEqual({r["direction"] for r in remaining["messages"]},{"incoming","outgoing"})
        self.assertEqual(ledger.read_bytes(),paid)
        self.assertFalse((self.cwd/"sent").exists())
        self.assertFalse((self.cwd/"deleted").exists())

    def test_archive_full_or_write_failure_never_changes_paid_result(self):
        db=self.cwd/"etc/sms-archive.json"
        seed={"version":1,"revision":0,"messages":[],"suppressed":[]}
        db.write_text(json.dumps(seed | {"messages":[{"id":str(i),"number":"+9","text":"x","parts":1}
                                                      for i in range(2000)]}))
        ledger=self.cwd/"etc/sms-ops.json"
        nonce=self.oid("3030303030303030")
        with self.stepped_sender() as (step,expect):
            self.assertTrue(self.call("send",number="+12345",text="A",operation=nonce,confirm=True)["ok"])
            prev=ledger.read_bytes()
            page=self.call("archive",query="",limit=1,offset=0)
            self.assertTrue(page["ok"])
            self.assertEqual(page["outgoing_sync"]["error"],"full")
            self.assertEqual(ledger.read_bytes(),prev)
            step(); expect("done")
            self.assertEqual(self.call("send_status",operation=nonce)["status"],"done")
            self.assertTrue(self.call("send_ack",operation=nonce,confirm=True)["ok"])
            self.assertEqual(self.call("archive",query="",limit=1,offset=0)["outgoing_sync"]
                             ["last_retention_warning"]["error"],"full")
            db.write_text(json.dumps(seed))
            gen=self.call("send_generation")
            another=f'g{gen["generation"]}-{gen["boot"]}-4040404040404040'
            self.assertTrue(self.call("send",number="+12345",text="B",operation=another,confirm=True)["ok"])
            obstruction=self.cwd/"etc/sms-archive.json.new"
            obstruction.mkdir()
            prev=ledger.read_bytes()
            self.assertEqual(self.call("archive",query="",limit=1,offset=0)["outgoing_sync"]["error"],"save_failed")
            self.assertEqual(ledger.read_bytes(),prev)
            step(); expect("done")
            self.assertEqual(self.call("send_status",operation=another)["results"],["accepted"])
            obstruction.rmdir()
            self.assertEqual(self.call("archive",query="",limit=1,offset=0)["messages"][0]["status"],"accepted")
            self.assertEqual((self.cwd/"trace").read_text().splitlines().count("send"),2)

    def test_busy_archive_or_queue_still_reads_saved_history_without_paid_mutation(self):
        oid=self.oid("4545454545454545")
        self.call("send",number="+12345",text="waiting",operation=oid,confirm=True)
        self.assertEqual(self.call("archive",query="",limit=1,offset=0)["messages"][0]["status"],"queued")
        ledger=self.cwd/"etc/sms-ops.json"
        original=ledger.read_bytes()
        for name in ("sms-ops.json.lock","sms-archive.json.lock"):
            with (self.cwd/"etc"/name).open("a") as guard:
                fcntl.flock(guard,fcntl.LOCK_EX)
                page=self.call("archive",query="",limit=1,offset=0)
                self.assertTrue(page["ok"])
                self.assertEqual((page["outgoing_sync"]["error"],page["messages"][0]["operation"]),("busy",oid))
                self.assertEqual(ledger.read_bytes(),original)
                self.assertFalse((self.cwd/"sent").exists())

    def test_ack_and_ageout_archive_terminal_before_removing_paid_record(self):
        nonce=self.oid("5050505050505050")
        with self.stepped_sender() as (step,expect):
            self.call("send",number="+12345",text="confirmed",operation=nonce,confirm=True)
            step(); expect("done")
            self.assertFalse((self.cwd/"etc/sms-archive.json").exists())
            self.assertTrue(self.call("send_ack",operation=nonce,confirm=True)["acknowledged"])
        db=self.cwd/"etc/sms-ops.json"
        raw=json.loads(db.read_text())
        older=self.oid("6060606060606060")
        now=int(time.time())-90000
        raw["ops"]=[{"id":older,"status":"cancelled","results":["cancelled"],"parts":["01"],"number":"+12345",
                     "text":"cancelled before reclaim","created":now,"updated":now,"boot":BOOT_DASH}]
        db.write_text(json.dumps(raw))
        sent=(self.cwd/"sent").read_bytes()
        self.assertEqual(self.call("send_generation")["records"],0)
        rows=self.call("archive",query="",limit=25,offset=0,peer="+12345")["messages"]
        self.assertEqual([(r["operation"],r["status"]) for r in rows],[(nonce,"accepted"),(older,"cancelled")])
        self.assertEqual((self.cwd/"sent").read_bytes(),sent)

    def test_deleted_forward_history_stays_hidden_while_source_mark_survives(self):
        (self.cwd/"rg500l").write_text("config mobile 'mobile'\n option forward '1'\n option from '+12345'\n option to '+54321'\n")
        (self.cwd/"inbox").write_text("")
        (self.cwd/"next-inbox").write_text(f"3 {self.pdu(1,0,'new',total=1)}\n")
        self.write_watch('tick(); fs.writefile("inbox",fs.readfile("next-inbox")); tick();')
        subprocess.run(self.cmd+["watch"],cwd=self.cwd,env=self.env,check=True,timeout=5)
        row=self.call("archive",query="",limit=25,offset=0,peer="+54321")["messages"][0]
        self.assertEqual((row["direction"],row["source"],row["status"]),("outgoing","forward","accepted"))
        sent=(self.cwd/"sent").read_bytes()
        self.assertEqual(self.call("archive_delete",ids=[row["id"]],all=False,confirm=True)["deleted"],1)
        self.assertEqual(self.call("archive",query="",limit=25,offset=0,peer="+54321")["total"],0)
        self.call("send_ack",operation=row["operation"],confirm=True)
        self.call("sms")
        self.assertEqual(self.call("archive",query="",limit=25,offset=0,peer="+54321")["total"],0)
        arc=json.loads((self.cwd/"etc/sms-archive.json").read_text())
        self.assertIn(row["id"],[m["id"] for m in arc["suppressed"]])
        (self.cwd/"inbox").write_text("")
        self.watch_once()
        self.assertEqual((self.cwd/"sent").read_bytes(),sent)
        arc=json.loads((self.cwd/"etc/sms-archive.json").read_text())
        self.assertNotIn(row["id"],[m["id"] for m in arc["suppressed"]])

    def test_archive_handles_full_sixteen_part_sim_key(self):
        pdus=[self.pdu(i,4,"A"*67,i-1,16) for i in range(1,17)]
        self.assertTrue(all(len(pdu)<=510 for pdu in pdus))
        (self.cwd/"inbox").write_text("".join(f"{i} {pdu}\n" for i,pdu in enumerate(pdus,1)))
        rows=self.call("sms")["messages"]
        self.assertEqual(len(rows),1)
        key=rows[0]["id"]
        self.assertEqual(rows[0]["parts"][0]["fingerprint"],pdus[0])
        self.assertGreater(len(key),5000)
        self.assertTrue(self.call("archive_read",ids=[key],read=True)["ok"])
        self.assertTrue(self.call("archive",query="",limit=1,offset=0)["messages"][0]["read"])
        self.assertEqual(self.call("archive_delete",ids=[key],all=False,confirm=True)["deleted"],1)
        self.assertEqual(self.call("sms")["archive"]["added"],0)
        self.assertFalse((self.cwd/"deleted").exists())

    def test_sms_archive(self):
        (self.cwd / "inbox").write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
        first = self.call("sms")
        message_id = first["messages"][0]["id"]
        self.call("sms")
        page = self.call("archive", query="", limit=25, offset=0)
        self.assertEqual((page["total"], len(page["messages"])), (1, 1))
        self.assertEqual(page["messages"][0]["text"], "A")
        self.assertTrue(self.call("archive_read", ids=[message_id], read=True)["ok"])
        self.assertTrue(self.call("archive", query="", limit=25, offset=0)["messages"][0]["read"])
        self.assertTrue(self.call("archive_delete", ids=[message_id], all=False,
                                  confirm=True)["ok"])
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 0)
        suppressed = self.call("sms")
        self.assertEqual(suppressed["archive"], {"added": 0, "full": False})
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 0)
        entries = [dict(id=f"x{i}", number="+12345", text="m", time="", epoch=i,
                        parts=1, read=False) for i in range(2000)]
        entries[-1]["text"] = "needle"
        (self.cwd / "etc/sms-archive.json").write_text(json.dumps(
            {"version": 1, "revision": 1, "messages": entries, "suppressed": []}))
        (self.cwd / "inbox").write_text(f"2 {self.pdu(1, 0, 'Z', 0, 1)}\n")
        full = self.call("sms")
        self.assertEqual(full["archive"], {"added": 0, "full": True})
        self.assertEqual(full["messages"][0]["text"], "Z")
        page = self.call("archive", query="", limit=25, offset=25)
        self.assertEqual((page["total"], len(page["messages"])), (2000, 25))
        self.assertEqual(self.call("archive", query="needle", limit=25, offset=0)["total"], 1)

    def test_sms_delete_and_store(self):
        (self.cwd / "inbox").write_text(f"7 {self.pdu(1, 0, 'A', 0, 1)}\n")
        message = self.call("sms")["messages"][0]
        self.assertTrue(self.call("sms_delete", messages=message["parts"], confirm=True)["ok"])
        self.assertEqual((self.cwd / "deleted").read_text().strip(), "7")
        (self.cwd / "inbox").write_text(f"7 {self.pdu(1, 0, 'B', 0, 1)}\n")
        changed = self.call("sms_delete", messages=message["parts"], confirm=True)
        self.assertEqual(changed["results"], [{"id": 7, "status": "changed"}])
        self.assertEqual(self.call("sms_store"), {"ok": True, "max": 50, "used": 2})
        acl = json.loads((ROOT / "firmware/packages/rg500l-modem/files/usr/share/rpcd/"
                          "acl.d/rg500l-mobile.json").read_text())
        read = acl["rg500l-sms"]["read"]["ubus"]["rg500l.mobile"]
        self.assertIn("smsc", read)
        self.assertNotIn("set_smsc", read)
        methods = acl["rg500l-sms"]["write"]["ubus"]["rg500l.mobile"]
        self.assertTrue({"send", "send_status", "sms_delete", "archive", "archive_delete",
                         "archive_read", "sms_store", "send_generation", "send_list", "send_ack"} <= set(methods))
        self.assertFalse({"smsc", "set_smsc"} & set(methods))

    def test_smsc_read_only(self):
        trace = self.cwd / "rf-trace"
        (self.cwd / "reply").write_text('+CSCA: "+8613800100500",145\n\nOK\n')
        self.assertEqual(self.call("smsc"),
                         {"ok": True, "address": "+8613800100500", "type": 145})
        self.assertEqual(trace.read_text().splitlines(), ["AT+CSCA?"])
        (self.cwd / "reply").write_text('+CSCA: "+12345", 145\r\nOK\r\n')
        self.assertEqual(self.call("smsc"), {"ok": True, "address": "+12345", "type": 145})
        for reply, error in (
                ("ERROR\n", "unavailable"),
                ("+CME ERROR: 10\n", "unavailable"),
                ("+CSCA: \"+8613800100500\",145\n", "unconfirmed"),
                ("+CSCA: +8613800100500,145\nOK\n", "unconfirmed"),
                ("+CSCA: \"12;34\",145\nOK\n", "invalid"),
                ("+CSCA: \"\",145\nOK\n", "invalid"),
                ("+CSCA: \"+12345\",999\nOK\n", "unconfirmed"),
                ("OK\n", "unconfirmed")):
            with self.subTest(reply=reply):
                (self.cwd / "reply").write_text(reply)
                self.assertEqual(self.call("smsc"), {"ok": False, "error": error})
        self.assertTrue(all(line == "AT+CSCA?" for line in trace.read_text().splitlines()))

    def test_generation_reclaim_and_stale_token(self):
        now = int(time.time())
        records = [dict(id=f"old-{i:04d}", boot="old-boot", created=now, updated=now,
                        number="+1", text="x", parts=["0011"], results=["accepted"],
                        status="done") for i in range(256)]
        (self.cwd / "etc/sms-ops.json").write_text(json.dumps(
            {"version": 1, "generation": 1, "ops": records, "forwarded": []}))
        state = self.call("send_generation")
        self.assertEqual((state["ok"], state["generation"], state["full"]), (True, 1, True))
        old = self.oid("aaaaaaaaaaaaaaaa")
        self.assertEqual(self.enqueue(number="+12345", text="A", operation=old,
                                      confirm=True)["error"], "full")
        ack = self.call("send_ack", operation="old-0000", confirm=True)
        self.assertTrue(ack["ok"])
        self.assertEqual(ack["generation"], 2)
        self.assertFalse(self.call("send_generation")["full"])
        self.assertEqual(self.enqueue(number="+12345", text="A", operation=old,
                                      confirm=True)["error"], "stale_generation")
        new = f"g2-{BOOT}-{'b' * 16}"
        self.assertTrue(self.enqueue(number="+12345", text="A", operation=new,
                                     confirm=True)["ok"])

    def test_restart_marks_active_unknown(self):
        for state, results, nonce in (("queued", [], "1111111111111111"),
                                      ("sending", ["dispatching"], "2222222222222222")):
            with self.subTest(state=state):
                operation = self.oid(nonce)
                (self.cwd / "etc/sms-ops.json").write_text(json.dumps(
                    {"version": 1, "generation": 1, "ops": [dict(
                        id=operation, boot="old-boot", created=1, updated=1,
                        number="+12345", text="A",
                        parts=["00110005912143f50008aa020041"],
                        results=results, status=state)]}))
                self.watch_once()
                status = self.call("send_status", operation=operation)
                self.assertEqual(status["status"], "unknown")
                self.assertFalse((self.cwd / "sent").exists())

    def test_sms_bounded_and_errors(self):
        line = "1 " + self.pdu(1, 0, "A", 0, 1) + "\n"
        (self.cwd / "inbox").write_text(line * 1200)
        result = self.call("sms")
        self.assertTrue(result["ok"])
        self.assertTrue(result["truncated"])
        self.assertGreater(len(result["messages"]), 0)
        self.assertLess(len(result["messages"]), 1200)
        self.assertEqual(result["skipped"], 0)
        (self.cwd / "inbox").write_text(line)
        (self.cwd / "fail-sms").touch()
        self.assertEqual(self.call("sms"), {"ok": False, "error": "unavailable"})
        (self.cwd / "fail-sms").unlink()
        (self.cwd / "inbox").write_text(line + "2 nothex\n")
        partial = self.call("sms")
        self.assertEqual((partial["ok"], len(partial["messages"]), partial["skipped"]), (True, 1, 1))
        (self.cwd / "inbox").write_text("#truncated 123\n" + line)
        marked = self.call("sms")
        self.assertEqual((marked["ok"], marked["truncated"], marked["total"]), (True, True, 123))

    def test_send_marker_failure(self):
        operation = self.oid("ffffffffffffffff")
        etc = self.cwd / "etc"
        with self.watch_session() as session:
            self.assertTrue(self.enqueue(number="+12345", text="A",
                                         operation=operation, confirm=True)["ok"])
            etc.chmod(0o500)
            session.wait(timeout=5)
        etc.chmod(0o700)
        self.assertFalse((self.cwd / "sent").exists())
        saved = json.loads((etc / "sms-ops.json").read_text())
        self.assertEqual((saved["ops"][0]["status"], saved["ops"][0]["results"]),
                         ("queued", []))
        self.watch_once()
        self.assertFalse((self.cwd / "sent").exists())
        status = self.call("send_status", operation=operation)
        self.assertEqual((status["status"], status["results"]), ("unknown", []))

    def test_send_fsync_failure(self):
        operation = self.oid("9999999999999999")
        fsync = self.cwd / "bin/fsync"
        real = fsync.read_text()
        try:
            with self.watch_session() as session:
                self.assertEqual(self.enqueue(number="+12345", text="中" * 80,
                                              operation=operation, confirm=True)["parts"], 2)
                fsync.write_text("#!/bin/sh\nexit 1\n")
                session.wait(timeout=5)
            self.assertFalse((self.cwd / "sent").exists())
            saved = json.loads((self.cwd / "etc/sms-ops.json").read_text())
            self.assertEqual((saved["ops"][0]["status"], saved["ops"][0]["results"]),
                             ("sending", ["dispatching"]))
        finally:
            fsync.write_text(real)
        self.watch_once()
        self.assertFalse((self.cwd / "sent").exists())
        status = self.call("send_status", operation=operation)
        self.assertEqual((status["status"], status["results"]), ("unknown", ["unknown"]))

    def test_state_parse_failure(self):
        operation = self.oid("7777777777777777")
        ops = self.cwd / "etc/sms-ops.json"
        ops.write_text("{broken")
        self.assertEqual(self.enqueue(number="+12345", text="A",
                                   operation=operation, confirm=True)["error"], "state")
        self.assertEqual(ops.read_text(), "{broken")
        result = self.watch_once(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.cwd / "sent").exists())
        self.assertEqual(ops.read_text(), "{broken")
        self.assertEqual(self.call("send_status", operation=operation)["error"], "state")
        (self.cwd / "inbox").write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
        archive = self.cwd / "etc/sms-archive.json"
        archive.write_text("{broken")
        result = self.call("sms")
        self.assertTrue(result["ok"])
        self.assertEqual(result["archive"]["error"], "state")
        self.assertEqual(archive.read_text(), "{broken")
        self.assertEqual(self.call("archive", query="", limit=25, offset=0),
                         {"ok": False, "error": "state"})
        self.assertEqual(self.call("archive_delete", ids=[], all=True, confirm=True)["error"],
                         "state")
        self.assertEqual(self.call("archive_read", ids=["x"], read=True)["error"], "state")
        self.assertEqual(archive.read_text(), "{broken")

    def test_sms_scts_and_history(self):
        (self.cwd / "inbox").write_text(
            f"1 {self.pdu(1, 0, 'N', 0, 1, tz=0x32)}\n"
            f"2 {self.pdu(1, 0, 'W', 0, 1, tz=0x0A)}\n"
            f"3 {self.pdu(1, 0, 'X', 0, 1, when=(26, 2, 30, 12, 0, 0))}\n"
            f"4 {self.pdu(1, 0, 'L', 0, 1, when=(24, 2, 29, 12, 0, 0))}\n")
        times = [item["time"] for item in self.call("sms")["messages"]]
        self.assertEqual(times, ["2026-12-24 12:00:00 +05:45",
                                 "2026-12-24 12:00:00 -05:00", "",
                                 "2024-02-29 12:00:00 +00:00"])
        (self.cwd / "inbox").write_text(
            f"5 {self.pdu(3, 77, 'C', 2, when=(26, 12, 17, 12, 0, 2), tz=0x23)}\n"
            f"6 {self.pdu(1, 77, 'A', 0, when=(26, 12, 17, 12, 0, 0), tz=0x23)}\n"
            f"7 {self.pdu(2, 77, 'B', 1, when=(26, 12, 17, 12, 0, 1), tz=0x23)}\n")
        old = self.call("sms")
        self.assertEqual(len(old["messages"]), 1)
        self.assertEqual((old["messages"][0]["text"], old["messages"][0]["time"]),
                         ("ABC", "2026-12-17 12:00:00 +08:00"))
        self.assertEqual(old["archive"]["added"], 1)
        self.assertEqual(old["pending"], [])

    def test_sms_archive_capacity_exact(self):
        entries = [dict(id=f"x{i}", number="+12345", text="m", time="", epoch=i,
                        parts=1, read=False) for i in range(1999)]
        (self.cwd / "etc/sms-archive.json").write_text(json.dumps(
            {"version": 1, "revision": 1, "messages": entries, "suppressed": []}))
        (self.cwd / "inbox").write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
        first = self.call("sms")
        self.assertEqual(first["archive"], {"added": 1, "full": True})
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 2000)
        (self.cwd / "inbox").write_text(f"2 {self.pdu(1, 0, 'B', 0, 1)}\n")
        second = self.call("sms")
        self.assertEqual(second["archive"], {"added": 0, "full": True})
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 2000)

    def test_sms_archive_clear_tombstone(self):
        (self.cwd / "inbox").write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
        self.assertEqual(self.call("sms")["archive"]["added"], 1)
        cleared = self.call("archive_delete", ids=[], all=True, confirm=True)
        self.assertEqual(cleared, {"ok": True, "deleted": 1, "all": True})
        again = self.call("sms")
        self.assertEqual(again["archive"], {"added": 0, "full": False})
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 0)

    def test_archive_save_failure(self):
        (self.cwd / "inbox").write_text(f"1 {self.pdu(1, 0, 'A', 0, 1)}\n")
        first = self.call("sms")["messages"][0]
        archive = self.cwd / "etc/sms-archive.json"
        before = archive.read_text()
        (self.cwd / "inbox").write_text(f"2 {self.pdu(1, 0, 'B', 0, 1)}\n")
        (self.cwd / "etc").chmod(0o500)
        try:
            result = self.call("sms")
            self.assertTrue(result["ok"])
            self.assertEqual(result["archive"]["error"], "save_failed")
            self.assertEqual(archive.read_text(), before)
            failed = self.call("archive_delete", ids=[first["id"]], all=False, confirm=True)
            self.assertEqual(failed["error"], "save_failed")
            self.assertEqual(archive.read_text(), before)
            failed = self.call("archive_read", ids=[first["id"]], read=True)
            self.assertEqual(failed["error"], "save_failed")
            self.assertEqual(archive.read_text(), before)
        finally:
            (self.cwd / "etc").chmod(0o700)

    def test_send_refs_and_retry(self):
        operation = self.oid("2000000000000000")
        text = "中" * 80
        first = self.enqueue(number="+12345", text=text, operation=operation, confirm=True)
        self.assertEqual(first["parts"], 2)
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        parts = stored["ops"][0]["parts"]
        time.sleep(1.1)
        again = self.enqueue(number="+12345", text=text, operation=operation, confirm=True)
        self.assertTrue(again["ok"])
        self.assertEqual(again["parts"], 2)
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        self.assertEqual(stored["ops"][0]["parts"], parts)
        self.enqueue(number="+12345", text="甲" * 80, operation=self.oid("3000000000000000"), confirm=True)
        self.enqueue(number="+12345", text="乙" * 80, operation=self.oid("4000000000000000"), confirm=True)
        ops = [op for op in json.loads((self.cwd / "etc/sms-ops.json").read_text())["ops"]
               if op["id"] in (self.oid("3000000000000000"), self.oid("4000000000000000"))]
        self.assertEqual(len(ops), 2)
        self.assertNotEqual(ops[0]["ref"], ops[1]["ref"])

    def test_send_at_lock_busy(self):
        operation = self.oid("1000000000000000")
        with (self.cwd / "at.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.watch_session():
                self.assertEqual(self.enqueue(number="+12345", text="中" * 80,
                                              operation=operation, confirm=True)["parts"], 2)
                parts = json.loads((self.cwd / "etc/sms-ops.json").read_text())["ops"][0]["parts"]
                time.sleep(2.5)
                self.assertFalse((self.cwd / "sent").exists())
                saved = json.loads((self.cwd / "etc/sms-ops.json").read_text())["ops"][0]
                self.assertEqual((saved["status"], saved["results"]), ("queued", []))
                fcntl.flock(lock, fcntl.LOCK_UN)
                self.wait_status(operation, ("done",))
                self.assertEqual((self.cwd / "sent").read_bytes().hex(), "".join(parts))


    def test_sms_dcs_groups(self):
        (self.cwd / "inbox").write_text(
            f"1 {self.pdu(1, 0, ud_hex='41', total=1, dcs=0x00)}\n"
            f"2 {self.pdu(1, 0, ud_hex='41', total=1, dcs=0x20)}\n"
            f"3 {self.pdu(1, 0, ud_hex='41', total=1, dcs=0x04)}\n"
            f"4 {self.pdu(1, 0, ud_hex='41', total=1, dcs=0x0C)}\n"
            f"5 {self.pdu(1, 0, 'M', 1, total=1, dcs=0x18)}\n"
            f"6 {self.pdu(1, 0, ud_hex='41', total=1, dcs=0xF0)}\n"
            f"7 {self.pdu(1, 0, ud_hex='42', total=1, dcs=0x10)}\n")
        result = self.call("sms")
        self.assertEqual([(item["number"], item["text"]) for item in result["messages"]],
                         [("+12345", "A"), ("+12345", "M"), ("+12345", "B")])
        self.assertEqual(result["skipped"], 4)


    def test_background_baseline_and_queue(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                           " option from '+12345'\n option to '+54321'\n")
        self.assertTrue(self.call("capabilities")["forwarding"])
        self.write_watch("""
            for (let suffix in ['1','2','2','2']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """)
        first = "1 000005912143f5000800000000000000020041\n"
        (self.cwd / "inbox1").write_text(first)
        (self.cwd / "inbox2").write_text(first +
            "2 000005912143f5000800000000000000020042\n"
            "3 000005912143f5000800000000000000020043\n"
            "4 000005919999f9000800000000000000020044\n")
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=3, env=self.env)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa02004200110005914523f10008aa020043")

    def test_flight_mode_rejects_and_waits_between_parts(self):
        ops = self.cwd / "etc/sms-ops.json"
        sent = self.cwd / "sent"
        operation = self.oid("aaaaaaaaaaaaaaaa")
        long = "中" * 536
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option send '1'\n"
                                         "config radio 'radio'\n option flight_mode '1'\n")
        self.assertEqual(self.call("send", number="+12345", text=long,
                                   operation=operation, confirm=True),
                         {"ok": False, "error": "disabled", "reason": "flight_mode"})
        self.assertFalse(ops.exists())
        self.assertFalse(sent.exists())

        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option send '1'\n"
                                         "config radio 'radio'\n option flight_mode '0'\n")
        # A quota/WAN pause is not an SMS or SIM/RF readiness gate.
        (self.cwd / "wan-state").write_text('{"up":false}\n')
        (self.cwd / "flight-after-first").touch()
        with self.watch_session():
            queued = self.enqueue(number="+12345", text=long, operation=operation, confirm=True)
            self.assertEqual(queued["operation"], operation)
            self.assertEqual(queued["parts"], 8)
            deadline = time.time() + 10
            status = {}
            while time.time() < deadline:
                status = self.call("send_status", operation=operation)
                if status.get("results") and status["results"][0] == "accepted":
                    break
                time.sleep(0.05)
            self.assertEqual(status.get("results"), ["accepted"])
            self.assertTrue(status.get("waiting"))
            self.assertEqual(status.get("reason"), "flight_mode")
            first = sent.read_bytes()
            self.assertTrue(first)
            time.sleep(1.2)
            self.assertEqual(sent.read_bytes(), first)
            recent = self.call("send_list")
            row = next(row for row in recent["operations"] if row["operation"] == operation)
            self.assertTrue(row.get("waiting"))
            self.assertEqual(row.get("reason"), "flight_mode")
            (self.cwd / "modem").write_text("ready\n")
            (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option send '1'\n"
                                             "config radio 'radio'\n option flight_mode '0'\n")
            self.wait_status(operation, ("done",))
            self.assertEqual(len(sent.read_bytes()), len(first) * 8)

    def test_send_disabled_cancels_queued(self):
        operation = self.oid("3333333333333333")
        with self.watch_session():
            self.assertTrue(self.enqueue(number="+12345", text="A",
                                         operation=operation, confirm=True)["ok"])
            (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option send '0'\n")
            status = self.wait_status(operation, ("cancelled",))
            self.assertEqual(status["results"], ["cancelled"])
            self.assertFalse((self.cwd / "sent").exists())
        self.assertEqual(self.enqueue(number="+12345", text="B",
                                      operation=self.oid("4444444444444444"),
                                      confirm=True)["error"], "disabled")

    def test_forward_truncated_does_not_imply_absence(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        self.write_watch("""
            for (let suffix in ['1','2','3','4']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """)
        one = "1 000005912143f5000800000000000000020041\n"
        two = "2 000005912143f5000800000000000000020042\n"
        three = "3 000005912143f5000800000000000000020043\n"
        (self.cwd / "inbox1").write_text(one)
        (self.cwd / "inbox2").write_text("#truncated 2\n" + one + two)
        (self.cwd / "inbox3").write_text(one + two)
        (self.cwd / "inbox4").write_text(one + two + three)
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=3, env=self.env)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020043")

    def test_forward_enqueue_durable_failure_no_accept(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        one = self.pdu(1, 0, 'A', 0, 1)
        two = self.pdu(1, 0, 'B', 0, 1)
        (self.cwd / "inbox1").write_text(f"1 {one}\n")
        (self.cwd / "inbox2").write_text(f"1 {one}\n2 {two}\n")
        self.write_watch("""
            for (let suffix in ['1','2']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """)
        fsync = self.cwd / "bin/fsync"
        real = fsync.read_text()
        fsync.write_text("#!/bin/sh\nexit 1\n")
        try:
            failed = subprocess.run(self.cmd + ["watch"], cwd=self.cwd, timeout=5,
                                    env=self.env, capture_output=True, text=True)
        finally:
            fsync.write_text(real)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((self.cwd / "sent").exists())
        stored = (json.loads((self.cwd / "etc/sms-ops.json").read_text())
                  if (self.cwd / "etc/sms-ops.json").exists() else {"ops": [], "forwarded": []})
        self.assertEqual(stored.get("ops", []), [])
        self.assertEqual(stored.get("forwarded", []), [])
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=5, env=self.env)
        expected = hashlib.sha256(("+12345\n+54321\n" + two).encode()).hexdigest()
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        self.assertEqual([op["id"] for op in stored["ops"]], [expected])
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020042")

    def test_forward_full_pending_until_ack(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        one = self.pdu(1, 0, 'A', 0, 1)
        two = self.pdu(1, 0, 'B', 0, 1)
        now = int(time.time())
        records = [dict(id=f"old-{i:04d}", gen=1, boot=BOOT, created=now, updated=now,
                        source="user", forward_from=None, forward_to=None,
                        number="+1", text="x", ref=0, parts=["0011"],
                        results=["accepted"], status="done") for i in range(256)]
        (self.cwd / "inbox").write_text(f"1 {one}\n")
        with self.watch_session():
            time.sleep(1.4)
            (self.cwd / "etc/sms-ops.json").write_text(json.dumps(
                {"version": 1, "generation": 1, "ops": records,
                 "forwarded": [], "next_ref": 1}))
            (self.cwd / "inbox").write_text(f"1 {one}\n2 {two}\n")
            time.sleep(1.4)
            stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
            self.assertEqual(len(stored["ops"]), 256)
            self.assertFalse((self.cwd / "sent").exists())
            for _ in range(20):
                ack = self.call("send_ack", operation="old-0000", confirm=True)
                if ack.get("error") != "busy":
                    break
                time.sleep(0.05)
            self.assertTrue(ack["ok"])
            for _ in range(40):
                if (self.cwd / "sent").exists():
                    break
                time.sleep(0.1)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020042")
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        self.assertEqual([op["text"] for op in stored["ops"] if op.get("source") == "forward"], ["B"])

    def test_forward_lock_busy_pending(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        one = self.pdu(1, 0, 'A', 0, 1)
        two = self.pdu(1, 0, 'B', 0, 1)
        (self.cwd / "inbox").write_text(f"1 {one}\n")
        with self.watch_session():
            time.sleep(1.4)
            lock = (self.cwd / "etc/sms-ops.json.lock").open("w")
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                (self.cwd / "inbox").write_text(f"1 {one}\n2 {two}\n")
                time.sleep(1.4)
                self.assertFalse((self.cwd / "sent").exists())
                stored = (json.loads((self.cwd / "etc/sms-ops.json").read_text())
                          if (self.cwd / "etc/sms-ops.json").exists() else {"ops": []})
                self.assertEqual([op for op in stored.get("ops", [])
                                  if op.get("source") == "forward"], [])
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
                lock.close()
            for _ in range(40):
                if (self.cwd / "sent").exists():
                    break
                time.sleep(0.1)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020042")

    def test_forward_active_busy_pending(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        one = self.pdu(1, 0, 'A', 0, 1)
        two = self.pdu(1, 0, 'B', 0, 1)
        now = int(time.time())
        active = [dict(id=f"act-{i:04d}", gen=1, boot=BOOT_DASH, created=now, updated=now,
                       source="user", forward_from=None, forward_to=None,
                       number="+1", text="x", ref=0, parts=["0011"],
                       results=["dispatching"], status="sending") for i in range(8)]
        (self.cwd / "inbox").write_text(f"1 {one}\n")
        with self.watch_session():
            time.sleep(1.4)
            (self.cwd / "etc/sms-ops.json").write_text(json.dumps(
                {"version": 1, "generation": 1, "ops": active,
                 "forwarded": [], "next_ref": 1}))
            (self.cwd / "inbox").write_text(f"1 {one}\n2 {two}\n")
            time.sleep(1.2)
            self.assertFalse((self.cwd / "sent").exists())
            stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
            self.assertEqual([op for op in stored["ops"] if op.get("source") == "forward"], [])
            done = [dict(op, status="done", results=["accepted"]) for op in active]
            (self.cwd / "etc/sms-ops.json").write_text(json.dumps(
                {"version": 1, "generation": 1, "ops": done,
                 "forwarded": [], "next_ref": 1}))
            for _ in range(40):
                if (self.cwd / "sent").exists():
                    break
                time.sleep(0.1)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020042")

    def test_prune_keeps_tombstone_for_any_part(self):
        one = self.pdu(1, 7, 'A', 0, 2)
        two = self.pdu(2, 7, 'B', 1, 2)
        inbox = self.cwd / "inbox"
        inbox.write_text(f"1 {one}\n2 {two}\n")
        self.assertEqual(self.call("sms")["archive"]["added"], 1)
        archive = json.loads((self.cwd / "etc/sms-archive.json").read_text())
        archived = archive["messages"][0]["id"]
        self.call("archive_delete", ids=[archived], all=False, confirm=True)
        archive = json.loads((self.cwd / "etc/sms-archive.json").read_text())
        self.assertEqual(len(archive["suppressed"]), 1)
        inbox.write_text(f"1 {one}\n")
        self.assertEqual(self.call("sms")["archive"]["added"], 0)
        archive = json.loads((self.cwd / "etc/sms-archive.json").read_text())
        self.assertEqual(len(archive["suppressed"]), 1)
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 0)
        inbox.write_text(f"1 {one}\n2 {two}\n")
        self.assertEqual(self.call("sms")["archive"]["added"], 0)
        self.assertEqual(self.call("archive", query="", limit=25, offset=0)["total"], 0)

        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                          " option from '+12345'\n option to '+54321'\n")
        (self.cwd / "inbox0").write_text("")
        (self.cwd / "inbox1").write_text(f"1 {one}\n2 {two}\n")
        self.write_watch("""
            for (let suffix in ['0','1']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """)
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=5, env=self.env)
        sent = (self.cwd / "sent").read_bytes()
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        forward = [op for op in stored["ops"] if op.get("source") == "forward"]
        self.assertEqual(len(forward), 1)
        self.assertEqual(len(stored["forwarded"]), 1)
        ack = self.call("send_ack", operation=forward[0]["id"], confirm=True)
        self.assertTrue(ack["ok"])
        inbox.write_text(f"1 {one}\n")
        self.watch_ticks(1)
        self.assertEqual((self.cwd / "sent").read_bytes(), sent)
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        self.assertEqual(len(stored["forwarded"]), 1)
        self.assertEqual([op for op in stored["ops"] if op.get("source") == "forward"], [])
        inbox.write_text(f"1 {one}\n2 {two}\n")
        self.watch_ticks(1)
        self.assertEqual((self.cwd / "sent").read_bytes(), sent)
        stored = json.loads((self.cwd / "etc/sms-ops.json").read_text())
        self.assertEqual(len(stored["forwarded"]), 1)

    def test_maintain_in_enqueue_paths(self):
        now = int(time.time())
        old = [dict(id=f"old-{i:04d}", gen=1, boot=BOOT, created=now - 90000,
                    updated=now - 90000, source="user", forward_from=None,
                    forward_to=None, number="+1", text="x", ref=0,
                    parts=["0011"], results=["accepted"], status="done")
               for i in range(256)]
        ops = self.cwd / "etc/sms-ops.json"
        ops.write_text(json.dumps({"version": 1, "generation": 1, "ops": old,
                                   "forwarded": [], "next_ref": 1}))
        stale = self.enqueue(number="+12345", text="A",
                             operation=self.oid("aaaaaaaaaaaaaaaa"), confirm=True)
        self.assertEqual(stale.get("error"), "stale_generation")
        state = json.loads(ops.read_text())
        self.assertEqual((state["ops"], state["generation"]), ([], 2))
        generation = self.call("send_generation")
        self.assertEqual(generation["generation"], 2)
        token = f"g2-{BOOT}-{'c' * 16}"
        self.assertTrue(self.enqueue(number="+12345", text="A", operation=token,
                                     confirm=True)["ok"])

        ops.write_text(json.dumps({"version": 1, "generation": 1, "ops": old,
                                   "forwarded": [], "next_ref": 1}))
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option forward '1'\n"
                                         " option from '+12345'\n option to '+54321'\n")
        one = self.pdu(1, 0, 'A', 0, 1)
        (self.cwd / "inbox0").write_text("")
        (self.cwd / "inbox1").write_text(f"1 {one}\n")
        self.write_watch("""
            for (let suffix in ['0','1']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """)
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=5, env=self.env)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa020041")
        state = json.loads(ops.read_text())
        self.assertLess(len(state["ops"]), 256)
        self.assertEqual(state["generation"], 2)

    def test_maintain_keeps_unknown_and_window(self):
        now = int(time.time())
        def record(i, status, updated):
            return dict(id=f"old-{i:04d}", gen=1, boot=BOOT, created=updated,
                        updated=updated, source="user", forward_from=None,
                        forward_to=None, number="+1", text="x", ref=0,
                        parts=["0011"], results=["accepted"] if status == "done" else [],
                        status=status)
        records = [record(i, "done", now - 90000) for i in range(254)]
        records.append(record(254, "unknown", now - 90000))
        records.append(record(255, "done", now - 60))
        ops = self.cwd / "etc/sms-ops.json"
        ops.write_text(json.dumps({"version": 1, "generation": 1, "ops": records,
                                   "forwarded": [], "next_ref": 1}))
        result = self.enqueue(number="+12345", text="A",
                              operation=self.oid("bbbbbbbbbbbbbbbb"), confirm=True)
        self.assertEqual(result.get("error"), "stale_generation")
        state = json.loads(ops.read_text())
        self.assertEqual(len(state["ops"]), 2)
        self.assertEqual({op["status"] for op in state["ops"]}, {"unknown", "done"})

        recent = [record(i, "done", now - 60) for i in range(256)]
        ops.write_text(json.dumps({"version": 1, "generation": 1, "ops": recent,
                                   "forwarded": [], "next_ref": 1}))
        full = self.enqueue(number="+12345", text="A",
                            operation=self.oid("cccccccccccccccc"), confirm=True)
        self.assertEqual(full, {"ok": False, "error": "full"})
        self.assertEqual(len(json.loads(ops.read_text())["ops"]), 256)

    def test_detail_fallback(self):
        (self.cwd / "ril").unlink()
        (self.cwd / "reply").write_text("RAT 5G, RSRP=-108\nprivate\n")
        self.assertEqual(self.call("detail"), dict(ok=True, cells=[dict(rat="NR", rsrp=-108)]))
        self.assertFalse(self.call("query", name="csq", command="AT")["ok"])

    def test_mobile_view(self):
        resources = ROOT / "firmware/packages/luci-app-rg500l/files/www/luci-static/resources"
        subprocess.run(["node", Path(__file__).with_name("mobile_view.mjs"), resources,
                        Path(__file__).with_name("carrier-detail.json")], check=True)

    def test_sms_view(self):
        resources = ROOT / "firmware/packages/luci-app-rg500l/files/www/luci-static/resources"
        subprocess.run(["node", Path(__file__).with_name("sms_view.mjs"), resources], check=True)

    def install_ril_fixture(self):
        # Compile the actual helper against a local ABI fixture. No dynamic
        # loading, modem device, network or vendor binary can be reached.
        source = (FILES.parent / "ril.c").read_text()
        source = source.replace("geteuid()", "0").replace(
            'dlopen("/usr/lib/libqlril.so", RTLD_NOW | RTLD_LOCAL)', "(void *)1")
        source = source.replace("dlsym(lib, name)", "lookup(name)")
        self.assertNotIn("dlopen(", source)
        self.assertNotIn("dlsym(", source)
        source = "static void *lookup(const char *);\n" + source + r"""
static int init(int flag) { return flag; }
static int reply_from(const char *path, void *data, size_t size) {
    FILE *f = fopen(path, "rb");
    if (!f) return 1;
    int ok = fread(data, 1, size, f) == size && fgetc(f) == EOF;
    fclose(f);
    return !ok;
}
static int cells(void *data) {
    return reply_from("cell-info", data, 2248);
}
static int nr_measurements(void *data) {
    FILE *calls = fopen("neighbor-calls", "a");
    if (!calls) abort();
    fputc('N', calls);
    fclose(calls);
    return reply_from("nr-report", data, 820) || !access("neighbor-error", F_OK);
}
static int component_carriers(void *data) {
    unsigned char *p = data;
    if (!access("short-budget", F_OK)) {
        struct itimerval remaining = { .it_value = { .tv_sec = 5, .tv_usec = 500000 } };
        if (setitimer(ITIMER_REAL, &remaining, NULL)) abort();
    }
    if (!access("ca-wire", F_OK)) return reply_from("ca-wire",data,1312);
    if (!access("ca-error", F_OK)) return 2;
    if (!access("ca-empty", F_OK)) return 0;
    if (!access("ca-invalid", F_OK)) { p[72] = 9; return 0; }
    /* Original get_cainfo uses offsets 0/72 and 656/728 for the counts. */
    memcpy(p+8,"LTE PCC",7); memcpy(p+664,"NR PCC",6); memcpy(p+736,"NR SCC 2",8);
    memset(p+32,0xff,36); memset(p+688,0xff,36); memset(p+768,0xff,36);
    p[656] = 1; p[674] = 78; p[676] = 33; p[680] = 240;
    if (!access("sa-pcc-only", F_OK)) return 0;
    p[0] = p[728] = 1;
    p[18] = 3; p[20] = 42; p[24] = 250;
    p[746] = 2; p[748] = 78; p[752] = 33; p[760] = 200;
    return 0;
}
static int serving(void *data) {
    if (!access("band-report",F_OK)) return reply_from("band-report",data,128);
    uint16_t *bands = data;
    bands[0] = 3; bands[1] = 78;
    uint32_t dl = 250;
    memcpy((char *)data+44,&dl,4);
    dl = 240;
    memcpy((char *)data+52,&dl,4);
    return 0;
}
static int signal_report(void *data, int *level) { *level=3; return reply_from("signal-report",data,600); }
static int measurements(void *data) { return reply_from("meas-report",data,476); }
static int registration_report(void *data) { return reply_from("reg-report",data,64); }
static int operator_report(void *data) { return reply_from("names-report",data,138); }
static int tdd_report(void *data) { return reply_from("tdd-report",data,48); }
static int csi_report(void *data) { return reply_from("csi-report",data,36); }
static int bands(void *data) {
    struct bands *b = data;
    if (b->mode == 1) {
        b->lte[0] = 1u | 4u | 16u;
        b->nr[2] = (1u << 13) | 3u;
    } else if (b->mode == 0) {
        FILE *f = fopen("current-mask", "r");
        if (f) {
            int ok = fscanf(f, "%u %u", &b->lte[0], &b->nr[2]) == 2;
            fclose(f);
            if (!ok) return 1;
        } else {
            b->lte[0] = 1u | 4u;
            b->nr[2] = (1u << 13) | 1u;
        }
    } else return 1;
    return 0;
}
static int set_band(void *data) {
    struct bands *b = data;
    if (b->mode != 1 && b->mode != 2) return 1;
    FILE *f = fopen("current-mask", "w");
    if (!f) return 1;
    fprintf(f, "%u %u", b->lte[0], b->nr[2]);
    return fclose(f);
}
static int get_cell(void *data) {
    struct cell_lock *c = data;
    c->opt = 1; c->act = 11; c->arfcn = 630000; c->pci = 42; c->mode = 3;
    return 0;
}
static int set_list(void *data) {
    struct frequency_list *l = data;
    if (!l->enabled) return l->lte_count || l->nr_count;
    return l->lte_count != 1 || l->nr_count != 1 ||
        l->lte[0].arfcn != 1200 || l->lte[0].pci != 0 ||
        l->nr[0].cell.arfcn != 620640 || l->nr[0].cell.pci != 677 || l->nr[0].band;
}
static int set_cell(void *data) {
    struct cell_lock *c = data;
    return c->opt != 1 || c->act != 11 || c->arfcn != 630000 || c->pci != 42 || c->mode != 3;
}
static int read_sms(struct sms_request *req, struct sms_reply *res) {
    unsigned char bytes[] = {0,0,5,0x91,0x21,0x43,0xf5,0,8,0,0,0,0,0,0,0,2,0,65};
    if (!req->mode) { res->count = 1; res->indices[0] = 8; return 0; }
    if (req->mode != 1 || req->index != 8) return 1;
    res->index = 8; res->size = sizeof(bytes);
    memcpy(res->data, bytes, sizeof(bytes));
    return 0;
}
static int send_pdu(void *data) {
    struct submit *s = data;
    return s->format != 6 || s->size != 14 || s->data[13] != 65;
}
static void *lookup(const char *name) {
    if (!strcmp(name, "ql_sms_init") || !strcmp(name, "ql_nw_init")) return init;
    if (!strcmp(name, "ql_nw_get_cell_info")) return cells;
    if (!strcmp(name, "ql_nw_get_signal_strength")) return signal_report;
    if (!strcmp(name, "ql_nw_get_meas_info")) return measurements;
    if (!strcmp(name, "ql_nw_get_data_reg_status")) return registration_report;
    if (!strcmp(name, "ql_nw_get_mobile_operator_name")) return operator_report;
    if (!strcmp(name, "ql_nw_get_nr_tdd_config")) return tdd_report;
    if (!strcmp(name, "ql_nw_get_csi_report_config")) return csi_report;
    if (!strcmp(name, "ql_nw_get_ca_info")) return component_carriers;
    if (!strcmp(name, "ql_nw_get_errc_nr_meas_info")) return nr_measurements;
    if (!strcmp(name, "ql_nw_get_band_info")) return serving;
    if (!strcmp(name, "ql_nw_get_band_mode")) return bands;
    if (!strcmp(name, "ql_nw_set_band_mode")) return set_band;
    if (!strcmp(name, "ql_nw_set_cell_arfcn_lock")) return set_cell;
    if (!strcmp(name, "ql_nw_get_cell_arfcn_lock")) return get_cell;
    if (!strcmp(name, "ql_nw_set_cell_arfcn_list_lock")) return set_list;
    if (!strcmp(name, "ql_sms_read_pdu")) return read_sms;
    if (!strcmp(name, "ql_sms_send_pdu")) return send_pdu;
    return NULL;
}
"""
        subprocess.run(["cc", "-I", str(FILES.parent), "-x", "c", "-", "-o", "ril"], cwd=self.cwd,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.cwd)},
                       input=source, text=True, check=True)
        cells = bytearray(2248)
        cells[0] = 19  # QL_NW_RADIO_TECH_NSA5G with both LTE and NR groups.
        cells[452:454] = bytes([1, 1])
        struct.pack_into("<HH", cells, 474, 42, 250)
        struct.pack_into("<iii", cells, 480, -99, -11, 12)
        nr = [(33, 240, -99, -11, 12), (33, 200, -112, -15, 3),
              (44, 200, -119, -20, -4), (44, 627264, -109, -16, 0)]
        cells[1280:1282] = bytes([1, len(nr)])
        for i, (pci, arfcn, rsrp, rsrq, sinr) in enumerate(nr):
            struct.pack_into("<II", cells, 1308 + 48 * i, pci, arfcn)
            struct.pack_into("<iii", cells, 1320 + 48 * i, rsrp, rsrq, sinr)
        (self.cwd / "cell-info").write_bytes(cells)
        return cells

    def test_ril_layout(self):
        cells = self.install_ril_fixture()
        fixture = json.loads(Path(__file__).with_name("carrier-detail.json").read_text())
        # Independent wire bytes. The positive NR match is cell 8 of frequency 6.
        frequencies = [(240, [33]), (200, [33, 300]), (250, [42]), (627260, []),
                       (627262, []), (627264, [1, 2, 3, 4, 5, 6, 7, 44])]
        report = bytearray(820)
        report[0:2] = bytes([1, len(frequencies)])
        for i, (arfcn, pcis) in enumerate(frequencies):
            struct.pack_into("<IB", report, 4 + 136 * i, arfcn, len(pcis))
            for j, pci in enumerate(pcis):
                struct.pack_into("<H", report, 12 + 136 * i + 16 * j, pci)

        path = self.cwd / "nr-report"
        calls = self.cwd / "neighbor-calls"

        def detail(expected_calls=1):
            calls.unlink(missing_ok=True)
            result = self.call("detail")
            self.assertEqual(calls.read_text() if calls.exists() else "", "N" * expected_calls)
            return result

        path.write_bytes(report)
        self.assertEqual(detail(), fixture["available"])
        baseline = fixture["available"]
        del baseline["cells"][-1]["role"]
        with self.subTest(rat=18):
            cells[0] = 18
            (self.cwd / "cell-info").write_bytes(cells)
            (self.cwd / "sa-pcc-only").touch()
            self.assertEqual(detail(0), {"ok": True, "carriers": [baseline["carriers"][1]],
                                         "cells": [baseline["cells"][1], *fixture["empty"]["cells"][2:]]})
            (self.cwd / "sa-pcc-only").unlink()
            cells[0] = 19
            (self.cwd / "cell-info").write_bytes(cells)
        for case, offset, value in (("unmeasured", 0, 0), ("unknown flag", 0, 2),
                                    ("no frequencies", 1, 0), ("seven frequencies", 1, 7),
                                    ("nine cells", 8 + 136, 9)):
            with self.subTest(case=case):
                invalid = bytearray(report)
                invalid[offset] = value
                path.write_bytes(invalid)
                self.assertEqual(detail(), baseline)

        path.write_bytes(report)
        for mode, expected_calls in (("neighbor-error", 1), ("short-budget", 0)):
            with self.subTest(mode=mode):
                state = self.cwd / mode
                state.touch()
                self.assertEqual(detail(expected_calls), baseline)
                state.unlink()

        cells[1281] = 2  # Only the NR PCC and SCC are measured.
        (self.cwd / "cell-info").write_bytes(cells)
        self.assertEqual(detail(0), {**baseline, "cells": baseline["cells"][:3]})
        cells[1281] = 4
        (self.cwd / "cell-info").write_bytes(cells)
        (self.cwd / "ca-empty").touch()
        self.assertEqual([c.get("role") for c in detail()["cells"]],
                         [None, "neighbor", "neighbor", None, "neighbor"])
        cells[0] = 4  # LTE-only with a tuple also present in the NR report.
        (self.cwd / "cell-info").write_bytes(cells)
        self.assertEqual(detail(0), {**fixture["empty"], "cells": fixture["empty"]["cells"][:1]})
        (self.cwd / "ca-empty").unlink()
        cells[0] = 19
        (self.cwd / "cell-info").write_bytes(cells)
        path.unlink()
        for mode, expected in (("ca-empty", "empty"), ("ca-error", "unavailable"), ("ca-invalid", "unavailable")):
            state = self.cwd / mode
            state.touch()
            self.assertEqual(detail(), fixture[expected])
            state.unlink()

    def test_v121_measurements(self):
        cells = self.install_ril_fixture()
        ca = bytearray(1312)
        ca[0] = ca[656] = ca[728] = 1
        ca[8:15], ca[664:670], ca[736:745] = b"LTE PCC", b"NR PCC", b'NR SCC 3"'
        struct.pack_into("<HIQ", ca, 18, 3, 42, 250)
        struct.pack_into("<HIQ", ca, 674, 78, 33, 240)
        struct.pack_into("<H", ca, 748, 78)
        struct.pack_into("<IQ", ca, 752, 33, 0)
        struct.pack_into("<Q", ca, 760, 200)
        ca[747] = 0
        struct.pack_into("<HH", ca, 32, 0, 5)
        struct.pack_into("<HH", ca, 688, 14, 11)
        struct.pack_into("<HHHH", ca, 768, 11, 11, 4, 2)
        struct.pack_into("<H", ca, 768+28, 7)
        struct.pack_into("<h", cells, 456+22, -83)
        struct.pack_into("<i", cells, 456+32, -1)
        struct.pack_into("<Q", cells, 1288, 0x123456789)
        cells[1296:1302] = b"001001"
        struct.pack_into("<I", cells, 1288+16, 1234)
        struct.pack_into("<h", cells, 1288+28, -76)
        struct.pack_into("<i", cells, 1288+40, 0)
        struct.pack_into("<I", cells, 1288+44, 11)
        (self.cwd / "cell-info").write_bytes(cells)
        for state, active in [(0,False), (1,False), (2,True), (255,None)]:
            ca[746] = state
            (self.cwd / "ca-wire").write_bytes(ca)
            result = self.call("detail", part="live")
            pcc, nr, scc = result["carriers"]
            self.assertEqual((pcc["dl_bandwidth"],nr["dl_bandwidth"],nr["ul_bandwidth"]), (1.4,70,100))
            self.assertEqual((scc["type"],scc["rat_index"],scc.get("active"),scc["dl_tput"]),
                             ("NR SCC 3",3,active,7*8192))
            self.assertEqual(scc.get("configured"), None if state==255 else state in (1,2))
            self.assertFalse(any(k in scc for k in ("ul_bandwidth","ul_mimo","ul_tput","pucch_tx_pwr")))
            lte, serving = result["cells"][:2]
            self.assertEqual((lte["rssi"], lte["sinr"], serving["rssi"], serving["sinr"]), (-83,-1,-76,0))
            self.assertEqual((serving["cell_id"],serving["tac"],serving["timing_advance"],serving["broadcast_plmn"]),
                             (0x123456789,1234,11,"001001"))
        signal = bytearray(600)
        signal[188] = signal[198] = 1
        struct.pack_into("<hhhh",signal,190,-76,-10,-89,-1)
        signal[200:206] = b"NR PCC"
        struct.pack_into("<hhhh",signal,210,-82,-255,-80,-77)
        struct.pack_into("<hhhh",signal,218,-1,10,20,0)
        struct.pack_into("<hhhh",signal,226,-100,-90,-92,-95)
        (self.cwd/"signal-report").write_bytes(signal)
        native = self.call("detail",part="signal")["topics"]["radio.signal"]["nr"]
        paths = native["carriers"][0]
        self.assertEqual((native["rssi"],native["snr"],paths["carrier_slot"]),(-76,-1,0))
        self.assertEqual(paths["rssi_rx"],[{"rx":0,"value":-82},{"rx":2,"value":-80},{"rx":3,"value":-77}])
        self.assertEqual([r["value"] for r in paths["ssb_snr_rx"]],[-1,10,20,0])
        meas = bytearray(476)
        meas[184] = 1
        meas[186:192] = b"NR PCC"
        meas[196:198] = bytes([102, 3])
        struct.pack_into("<hhh",meas,198,413,-89,-11)
        (self.cwd/"meas-report").write_bytes(meas)
        report = self.call("detail",part="measurements")["topics"]["radio.measurements"]["carriers"][0]
        self.assertEqual((report["path_loss_raw"],report["brsrp_raw"],report["rank_indicator"]), (102,413,3))
        self.assertNotIn("path_loss",report)
        self.assertNotIn("brsrp",report)
        meas[196] = 255
        struct.pack_into("<h",meas,198,-9999)
        (self.cwd/"meas-report").write_bytes(meas)
        report = self.call("detail",part="measurements")["topics"]["radio.measurements"]["carriers"][0]
        self.assertNotIn("path_loss_raw",report)
        self.assertNotIn("brsrp_raw",report)
        band = bytearray(128)
        struct.pack_into("<H",band,2,78)
        band[20:26], band[28:34] = b"100MHz", b"65535\x00"
        band[66:74], band[81:89] = b"150 Mbps", b"250 Kbps"
        (self.cwd/"band-report").write_bytes(band)
        self.assertEqual(self.call("query",name="ambr")["rates"], {"net_ambr_dl_mbps":150,"net_ambr_ul_mbps":0.25})
        reported = self.call("detail",part="band")["topics"]["radio.band"]["nr"]
        self.assertEqual(reported["dl_bandwidth"],100)
        self.assertNotIn("ul_bandwidth",reported)
        self.assertNotIn("ul_bandwidth_raw",reported)
        band[28:36]=b"tokenX\x00\x00"
        (self.cwd/"band-report").write_bytes(band)
        reported = self.call("detail",part="band")["topics"]["radio.band"]["nr"]
        self.assertEqual(reported["ul_bandwidth_raw"],"tokenX")
        self.assertNotIn("ul_bandwidth",reported)
        reg = bytearray(64)
        struct.pack_into("<i",reg,4,18)
        struct.pack_into("<i",reg,16,6)
        reg[20:23], reg[24:26] = b"001",b"01"
        struct.pack_into("<Q",reg,32,123456)
        struct.pack_into("<I",reg,48,235)
        (self.cwd/"reg-report").write_bytes(reg)
        r = self.call("plmn",part="registration")["topics"]["network.registration"]
        self.assertEqual((r["roaming"],r["mcc"],r["mnc"],r["plmn"],r["cid"],r["tac"]), (1,"001","01","00101",123456,235))
        (self.cwd/"tdd-report").write_bytes(struct.pack("<12i",1,3,6,2,10,2,0,0,0,0,0,0))
        tdd=self.call("detail",part="tdd")["topics"]["diagnostics.tdd"]["patterns"]
        self.assertEqual((tdd[0]["number_of_dl_slot"],tdd[1]),(6,{"valid":0}))
        self.assertEqual(self.call("detail",part="counters"),{"ok":False,"error":"invalid"})

    def test_combined_context(self):
        (self.cwd/"cgcontrdp").write_text('+CGCONTRDP: 1,,"test"\n+CGCONTRDP: 1,,"test"\n+CGCONTRDP: 2,,"ims"\nOK\n')
        (self.cwd/"c5gqos1").write_text("+C5GQOSRDP: 1,6,,,,,2048000,204800\n+C5GQOSRDP: 1,9\nOK\n")
        (self.cwd/"c5gqos2").write_text("ERROR\n")
        (self.cwd/"epsqos1").write_text("+CGEQOSRDP: 1,8,,,,,0,\nOK\n")
        (self.cwd/"epsqos2").write_text("OK\n")
        self.assertEqual(self.call("query",name="qos")["qos"],[
            {"cid":1,"five_qi":6,"ambr_downlink_mbps":2048,"ambr_uplink_mbps":204.8},
            {"cid":1,"five_qi":9},{"cid":1,"qci":8}])
        (self.cwd/"reply").write_text("+CSCON: 4,0,9,5,1\n+CSCON: 4,1,7,4,0\nOK\n")
        rrc=self.call("plmn",part="rrc")["topics"]["network.rrc"]
        self.assertEqual(rrc["con_status"],{"mode":0,"state":9,"access":5,"core_network":1})
        self.assertEqual(rrc["connections"][1]["state"],7)

    def test_ril_controls_and_sms(self):
        self.install_ril_fixture()
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '1'\n option send '1'\n")
        message = self.call("sms")["messages"][0]
        self.assertEqual((message["number"], message["text"]), ("+12345", "A"))
        self.assertEqual(message["parts"], [dict(id=8, fingerprint="000005912143f5000800000000000000020041")])
        with self.watch_session():
            self.assertTrue(self.enqueue(number="+12345", text="A",
                                         operation=self.oid("1234567890abcdef"), confirm=True)["ok"])
            self.wait_status(self.oid("1234567890abcdef"), ("done",))
        self.assertTrue(self.call("lock", rat="NR", band=78, arfcn=630000, pci=42, confirm=True)["ok"])
        self.assertTrue(self.call("lock", rat="NR", band=78, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertFalse(self.call("lock", rat="NR", band=79, arfcn=-1, pci=-1, confirm=True)["ok"])
        (self.cwd / "reply").write_text("RAT Mode Value: 21\nCurrent: 3/4/5G\n")
        state = self.call("controls")
        self.assertEqual(state["single"]["pci"], 42)
        self.assertEqual(state["mode"]["current"], "auto")
        self.assertEqual(state["bands"]["NR"], [78])
        self.assertEqual(state["supported_bands"]["NR"], [65, 66, 78])
        self.assertTrue(state["can_restore_bands"]["NR"])
        self.assertIsNone(state["list"])
        self.assertTrue(self.call("lock", rat="NR", band=66, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertTrue(self.call("lock", rat="NR", band=0, arfcn=-1, pci=-1, confirm=True)["ok"])
        restored = self.call("controls")
        self.assertEqual(restored["bands"]["NR"], [65, 78])
        self.assertFalse(restored["can_restore_bands"]["NR"])
        cells = [dict(rat="LTE", arfcn=1200, pci=0), dict(rat="NR", arfcn=620640, pci=677)]
        self.assertTrue(self.call("set_cells", cells=cells, confirm=True)["ok"])
        saved = self.call("controls")["list"]
        self.assertEqual(saved["source"], "accepted")
        self.assertEqual(saved["cells"], cells)
        self.assertFalse(self.call("set_cells", cells=cells + cells[:1], confirm=True)["ok"])
        self.assertFalse(self.call("set_cells", cells=[dict(rat="NR", arfcn=620640, pci=n)
                              for n in range(33)], confirm=True)["ok"])
        self.assertTrue(self.call("set_cells", cells=[], confirm=True)["ok"])
        self.assertEqual(self.call("controls")["list"]["enabled"], False)
        (self.cwd / "reply").write_text("nw_set_rat fail. result: 3\n")
        self.assertEqual(self.call("set_mode", mode="lte", confirm=True)["error"], "modem_error")
        self.assertFalse(self.call("set_mode", mode="21; echo", confirm=True)["ok"])
        (self.cwd / "reply").write_text("nw_set_rat success, rat = 3\n")
        self.assertTrue(self.call("set_mode", mode="lte", confirm=True)["ok"])

    def test_band_whitelist(self):
        self.install_ril_fixture()
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '1'\n")
        mask = self.cwd / "current-mask"
        # An empty whitelist cannot mean "disable this RAT"; set_mode owns that.
        self.assertEqual(self.call("set_bands", rat="NR", bands=[], confirm=True),
                         {"ok": False, "error": "invalid"})
        for bands in (["78"], [78, "66"], [78.5], [True], [0], [79]):
            with self.subTest(bands=bands):
                self.assertEqual(self.call("set_bands", rat="NR", bands=bands, confirm=True),
                                 {"ok": False, "error": "invalid"})
        self.assertFalse(mask.exists())
        for change in (dict(rat="GSM"), dict(confirm=False)):
            self.assertFalse(self.call("set_bands", **(dict(rat="NR", bands=[78], confirm=True) | change))["ok"])
        self.assertFalse(mask.exists())
        # Duplicates merge; the fixture records the written NR mask. Bands 66
        # and 78 are bits 1 and 13 of nr[2]: (1 << 1) | (1 << 13).
        self.assertTrue(self.call("set_bands", rat="NR", bands=[78, 66, 66], confirm=True)["ok"])
        self.assertEqual(mask.read_text(), "0 " + str(2 | 8192))
        state = self.call("controls")
        self.assertEqual(state["bands"]["NR"], [66, 78])
        self.assertTrue(state["can_restore_bands"]["NR"])
        # A later restriction keeps the first saved mask (65 + 78).
        self.assertTrue(self.call("set_bands", rat="NR", bands=[66], confirm=True)["ok"])
        self.assertEqual(mask.read_text(), "0 2")
        self.assertTrue(self.call("lock", rat="NR", band=0, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertEqual(mask.read_text(), "0 " + str(1 | 8192))
        restored = self.call("controls")
        self.assertEqual(restored["bands"]["NR"], [65, 78])
        self.assertFalse(restored["can_restore_bands"]["NR"])
        # An empty set stays invalid and does not touch the modem.
        mask.unlink()
        self.assertEqual(self.call("set_bands", rat="NR", bands=[], confirm=True)["error"], "invalid")
        self.assertFalse(mask.exists())
        # LTE uses the same path with the LTE flag; the saved masks are per RAT.
        self.assertTrue(self.call("set_bands", rat="LTE", bands=[5, 1, 1], confirm=True)["ok"])
        self.assertEqual(mask.read_text().split()[0], str(1 | 16))
        self.assertTrue(self.call("controls")["can_restore_bands"]["LTE"])
        self.assertTrue(self.call("lock", rat="LTE", band=0, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertEqual(mask.read_text().split()[0], str(1 | 4))
        lte = self.call("controls")
        self.assertEqual(lte["bands"]["LTE"], [1, 3])
        self.assertEqual(lte["can_restore_bands"], {"LTE": False, "NR": False})

    def test_band_write_failure_keeps_saved_mask(self):
        # The mask to restore is persisted before the write, so a failed write
        # still leaves the pre-change mask available for one restore.
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '1'\n")
        (self.cwd / "reply").write_text(
            '{"bands":{"LTE":[],"NR":[65,78]},'
            '"supported_bands":{"LTE":[],"NR":[65,66,78]},"single":{"enabled":false}}\n')
        (self.cwd / "fail").touch()
        self.assertEqual(self.call("set_bands", rat="NR", bands=[66], confirm=True),
                         {"ok": False, "error": "unconfirmed"})
        self.assertEqual((self.cwd / "sent").read_text(), "1 1 66")
        self.assertTrue(self.call("controls")["can_restore_bands"]["NR"])
        (self.cwd / "fail").unlink()
        (self.cwd / "sent").unlink()
        self.assertTrue(self.call("lock", rat="NR", band=0, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertEqual((self.cwd / "sent").read_text(), "1 2 65 78")

    def test_mimo_endc_rpc(self):
        self.assertEqual(self.call("mimo"), {"ok": True, "LTE": 0, "NR": 1})
        self.assertEqual(self.call("endc"), {"ok": True, "endc_available": 1, "dcnr_restricted": 0})
        (self.cwd / "mimo-state").write_text('{"ok":false,"error":"not_reported"}\n')
        self.assertEqual(self.call("mimo"), {"ok": False, "error": "not_reported"})
        (self.cwd / "mimo-state").write_text('{"ok":true,"LTE":1')
        self.assertEqual(self.call("mimo"), {"ok": False, "error": "unavailable"})
        (self.cwd / "mimo-state").unlink()
        (self.cwd / "mimo-silent").touch()
        self.assertEqual(self.call("mimo"), {"ok": False, "error": "unavailable"})
        (self.cwd / "mimo-silent").unlink()
        (self.cwd / "endc-state").write_text('{"ok":true,"endc_available":1')
        self.assertEqual(self.call("endc"), {"ok": False, "error": "unavailable"})
        (self.cwd / "endc-state").unlink()

        for change in (dict(rat="GSM"), dict(mode=2), dict(mode=True), dict(confirm=False)):
            self.assertEqual(self.call("mimo_set", **(dict(rat="LTE", mode=1, confirm=True) | change)),
                             {"ok": False, "error": "invalid"})
        self.assertFalse((self.cwd / "mimo-input").exists())
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '0'\n")
        self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True),
                         {"ok": False, "error": "disabled"})
        self.assertFalse((self.cwd / "mimo-input").exists())
        (self.cwd / "rg500l").unlink()

        with (self.cwd / "at.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True),
                             {"ok": False, "error": "busy"})
            self.assertEqual(self.call("mimo"), {"ok": False, "error": "busy"})
            self.assertFalse((self.cwd / "mimo-input").exists())

        self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True),
                         {"ok": True, "accepted": True, "rat": "LTE", "mode": 1})
        self.assertEqual((self.cwd / "mimo-input").read_text(), "LTE 1\n")
        self.assertEqual(self.call("mimo"), {"ok": True, "LTE": 1, "NR": 1})
        self.assertEqual(self.call("mimo_set", rat="NR", mode=0, confirm=True),
                         {"ok": True, "accepted": True, "rat": "NR", "mode": 0})
        self.assertEqual((self.cwd / "mimo-input").read_text(), "NR 0\n")
        self.assertEqual(self.call("mimo"), {"ok": True, "LTE": 1, "NR": 0})

        (self.cwd / "mimo-fail").touch()
        self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True),
                         {"ok": False, "error": "unconfirmed"})
        (self.cwd / "mimo-fail").unlink()
        (self.cwd / "mimo-partial").touch()
        self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True),
                         {"ok": False, "error": "unconfirmed"})
        (self.cwd / "mimo-partial").unlink()
        explicit = {"ok": False, "error": "unconfirmed", "accepted": True,
                    "rat": "LTE", "mode": None}
        (self.cwd / "mimo-result").write_text(json.dumps(explicit) + "\n")
        self.assertEqual(self.call("mimo_set", rat="LTE", mode=1, confirm=True), explicit)

    def test_plmn_flight_rpc(self):
        for change in (dict(mode=0, plmn="46001", act=0),
                       dict(mode=0, plmn="", act=7),
                       dict(mode=1, plmn="4600", act=7),
                       dict(mode=1, plmn="4600111", act=7),
                       dict(mode=1, plmn="46001a", act=7),
                       dict(mode=1, plmn="46001", act=1),
                       dict(mode=1, plmn="46001", act=8),
                       dict(mode=2, plmn="46001", act=7),
                       dict(mode=True, plmn="46001", act=7),
                       dict(confirm=False)):
            self.assertEqual(self.call("plmn_set", **(dict(mode=0, plmn="", act=0,
                                                           confirm=True) | change)),
                             {"ok": False, "error": "invalid"})
        for change in (dict(enabled=2), dict(enabled=True), dict(confirm=False)):
            self.assertEqual(self.call("flight_set", **(dict(enabled=1, confirm=True) | change)),
                             {"ok": False, "error": "invalid"})
        self.assertFalse((self.cwd / "rf-trace").exists())

        self.assertEqual(self.call("plmn"), {"ok": True, "mode": 1, "plmn": "46001",
                                             "act": 7})
        self.assertEqual(self.call("flight"), {"ok": True, "desired": 1, "cfun": 1,
                                               "gate": True, "network": "registered"})
        self.assertEqual(self.call("plmn_set", mode=0, plmn="", act=0, confirm=True),
                         {"ok": True, "accepted": True, "callback_status": 0})
        self.assertEqual(self.call("plmn_set", mode=1, plmn="46001", act=7, confirm=True),
                         {"ok": True, "accepted": True, "callback_status": 0})
        self.assertEqual(self.call("plmn_set", mode=1, plmn="460011", act=0, confirm=True),
                         {"ok": True, "accepted": True, "callback_status": 0})
        self.assertEqual(self.call("plmn_set", mode=1, plmn="46001", act=13, confirm=True),
                         {"ok": True, "accepted": True, "callback_status": 0})
        self.assertEqual(self.call("flight_set", enabled=1, confirm=True),
                         {"ok": True, "accepted": True, "desired": 1})
        self.assertEqual(self.call("flight_set", enabled=0, confirm=True),
                         {"ok": True, "accepted": True, "desired": 0})
        self.assertEqual((self.cwd / "rf-trace").read_text().splitlines(), [
            "plmn", "flight",
            "plmn_set auto",
            "plmn_set manual 46001 7",
            "plmn_set manual 460011 0",
            "plmn_set manual 46001 13",
            "flight_set 1", "flight_set 0"])

        (self.cwd / "rf-plmn").write_text('{"ok":false,"error":"disabled"}\n')
        self.assertEqual(self.call("plmn"), {"ok": False, "error": "disabled"})
        (self.cwd / "rf-plmn").write_text("")
        self.assertEqual(self.call("plmn"), {"ok": False, "error": "unavailable"})
        (self.cwd / "rf-plmn").write_text('{"ok":true,"mode":1')
        self.assertEqual(self.call("plmn"), {"ok": False, "error": "unavailable"})
        (self.cwd / "rf-plmn").unlink()
        (self.cwd / "rf-flight").write_text("")
        self.assertEqual(self.call("flight"), {"ok": False, "error": "unavailable"})
        (self.cwd / "rf-flight").unlink()
        (self.cwd / "rf-plmn-set").write_text("")
        self.assertEqual(self.call("plmn_set", mode=0, plmn="", act=0, confirm=True),
                         {"ok": False, "error": "unconfirmed"})
        (self.cwd / "rf-plmn-set").write_text('{"ok":true')
        self.assertEqual(self.call("plmn_set", mode=0, plmn="", act=0, confirm=True),
                         {"ok": False, "error": "unconfirmed"})
        explicit = {"ok": False, "error": "unconfirmed", "callback_status": None}
        (self.cwd / "rf-plmn-set").write_text(json.dumps(explicit) + "\n")
        self.assertEqual(self.call("plmn_set", mode=0, plmn="", act=0, confirm=True),
                         explicit)
        (self.cwd / "rf-plmn-set").unlink()
        (self.cwd / "rf-flight-set").write_text(
            '{"ok":false,"error":"unconfirmed","desired":null}\n')
        self.assertEqual(self.call("flight_set", enabled=1, confirm=True),
                         {"ok": False, "error": "unconfirmed", "desired": None})
        (self.cwd / "rf-flight-set").unlink()

        # The rf helper owns at.lock. Holding it proves these calls run before
        # the generic lock and still reach the helper, which reports busy.
        with (self.cwd / "at.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.call("plmn_set", mode=0, plmn="", act=0, confirm=True),
                             {"ok": False, "error": "busy"})
            self.assertEqual(self.call("plmn"), {"ok": False, "error": "busy"})
        self.assertEqual((self.cwd / "rf-trace").read_text().splitlines()[-2:],
                         ["plmn_set auto", "plmn"])

        # Read-back is independent: a write success does not fabricate the
        # current PLMN; a later read returns what the helper reports.
        (self.cwd / "rf-plmn").write_text('{"ok":true,"mode":0,"plmn":null,"act":null}\n')
        self.assertEqual(self.call("plmn"), {"ok": True, "mode": 0, "plmn": None,
                                             "act": None})

    def test_radio_bookkeeping_cannot_commit_sms_or_flight_drafts(self):
        path = self.cwd/"rg500l"
        path.write_text("config mobile 'mobile'\n option send '1'\n option rf '1'\n"
                        "config radio 'radio'\n option flight_mode '0'\n option accepted_cells '[]'\n")
        self.script_radio_fixture()
        original = path.read_bytes()
        self.uci("set","rg500l.mobile.send=0")
        self.uci("set","rg500l.radio.flight_mode=1")
        self.uci("set","rg500l.radio.saved_NR=[77]")
        self.uci("set",'rg500l.radio.accepted_cells=[{"rat":"NR","arfcn":111,"pci":1}]')
        changes = self.uci("changes","rg500l")
        state = self.call("controls")
        self.assertEqual(state["list"]["cells"], [])
        self.assertFalse(state["can_restore_bands"]["NR"])
        cell = {"rat":"NR","arfcn":620640,"pci":677}
        for method, args in (("set_bands",dict(rat="NR",bands=[78])),
                             ("lock",dict(rat="NR",band=0,arfcn=-1,pci=-1)),
                             ("set_cells",dict(cells=[cell]))):
            self.assertEqual(self.call(method,confirm=True,**args), {"ok":False,"error":"config_pending"})
        self.assertFalse((self.cwd/"writes").exists())
        self.assertEqual((path.read_bytes(), self.uci("changes","rg500l")), (original, changes))
        self.uci("revert","rg500l")
        self.assertTrue(self.call("set_bands",rat="NR",bands=[78],confirm=True)["ok"])
        self.assertEqual(json.loads(self.uci("get","rg500l.radio.saved_NR")), [65,78])
        self.assertTrue(self.call("lock",rat="NR",band=0,arfcn=-1,pci=-1,confirm=True)["ok"])
        self.assertFalse(self.call("controls")["can_restore_bands"]["NR"])
        self.assertTrue(self.call("set_cells",cells=[cell],confirm=True)["ok"])
        self.assertEqual(self.call("controls")["list"]["cells"], [cell])
        self.assertEqual((self.uci("get","rg500l.mobile.send"),self.uci("get","rg500l.radio.flight_mode")),
                         ("1","0"))
        self.assertEqual(self.uci("changes","rg500l"), "")
        self.assertFalse(list(self.cwd.glob(".rg-radio-*")))

    def script_radio_fixture(self):
        (self.cwd/"ril").write_text("""#!/bin/sh
case "$1" in
 controls) echo controls >> queries; cat hw-controls 2>/dev/null || echo '{"single":{"enabled":false},"bands":{"NR":[65,78]},"supported_bands":{"NR":[65,77,78]}}';;
 set_cells|set_bands|lock) printf '%s ' "$1" >> writes; cat >> writes; echo >> writes;
   if [ -p dispatch-start ]; then echo ready > dispatch-start; read -r release < dispatch-finish; fi
   if [ -x ./on-radio-write ]; then ./on-radio-write || exit 1; fi
   test ! -e reject-write;;
 *) exit 1;;
esac
""")
        (self.cwd/"ril").chmod(0o700)
        (self.cwd/"reply").write_text("RAT Mode Value: 21\nCurrent: 4G/5G\n")

    def test_list_reselect_recovery(self):
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '1'\n")
        (self.cwd / "on-error").touch()
        reply = self.call("set_cells", cells=[], confirm=True)
        self.assertEqual(reply["registration"], {"off": True, "on": True,
                                                 "restore": True, "redial": True})
        self.assertEqual((self.cwd / "radio-power").read_text().strip(), "1")
        self.assertEqual((self.cwd / "rf-trace").read_text().splitlines(),
                         ["AT+CFUN?", "AT+CFUN=4", "AT+CFUN=1", "AT+CFUN?", "AT+CFUN=1", "redial"])
        (self.cwd / "off-error").touch()
        reply = self.call("set_cells", cells=[], confirm=True)
        self.assertFalse(reply["ok"])
        self.assertTrue(reply["accepted"])
        self.assertFalse(reply["registration"]["off"])
        self.assertTrue(reply["registration"]["on"])
        (self.cwd / "wan-state").write_text('{"up":false}\n')
        (self.cwd / "off-error").unlink()
        self.assertIsNone(self.call("set_cells", cells=[], confirm=True)["registration"]["redial"])
    def test_rf(self):
        args = dict(rat="NR", band=78, arfcn=630000, pci=42, confirm=True)
        self.assertTrue(self.call("capabilities")["rf"])
        (self.cwd / "rg500l").write_text("config mobile 'mobile'\n option rf '0'\n")
        self.assertFalse(self.call("capabilities")["rf"])
        self.assertEqual(self.call("lock", **args)["error"], "disabled")
        (self.cwd / "rg500l").unlink()
        for change in (dict(pci=1008), dict(arfcn=-1), dict(confirm=False), dict(rat="GSM")):
            self.assertFalse(self.call("lock", **(args | change))["ok"])
        self.assertFalse((self.cwd / "trace").exists())
        self.assertTrue(self.call("lock", **args)["ok"])
        self.assertEqual((self.cwd / "sent").read_bytes(), b"1 78 630000 42")
        (self.cwd / "rg500l").write_text("config mobile 'mobile\n")
        self.assertFalse(self.call("lock", **args)["ok"])
        self.assertEqual((self.cwd / "trace").read_text(), "lock\n")
