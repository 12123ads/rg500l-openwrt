import fcntl
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Radio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "work")
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name)
        lib = cls.path / "libqlril.so"
        fake = cls.path / "vendor.c"
        fake.write_text(r"""
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int ql_nw_init(int slot) { return slot; }
static int get(const char *key, int32_t *p) {
    fprintf(stderr, "get %s\n", key);
    int x = atoi(getenv(key));
    if (x == -99) return 1;
    *p = x;
    return 0;
}
int ql_nw_get_lte_4x4_mimo_mode(int32_t *p) { return get("LTE", p); }
int ql_nw_get_nr_4x4_mimo_mode(int32_t *p) { return get("NR", p); }
static int set(const char *key, const int32_t *p) {
    fprintf(stderr, "set %s %d\n", key, (int)*p);
    return atoi(getenv("SET_RC"));
}
int ql_nw_set_lte_4x4_mimo_mode(const int32_t *p) { return set("LTE", p); }
int ql_nw_set_nr_4x4_mimo_mode(const int32_t *p) { return set("NR", p); }
int ql_nw_get_endc_status(uint8_t *p) {
    p[0] = atoi(getenv("ENDC")); p[1] = atoi(getenv("DCNR")); return atoi(getenv("E_RC"));
}
static void (*complete)(const int32_t *);
static void *deliver(void *unused) {
    (void)unused;
    usleep(15000);
    int32_t record[4] = { atoi(getenv("PLMN_STATUS")), 9, 8, 7 };
    complete(record);
    return NULL;
}
int ql_nw_set_plmn_info(const uint8_t *request, void (*cb)(const int32_t *)) {
    for (unsigned i = 0; i < 13; i++) fprintf(stderr, "%02x", request[i]);
    fputc('\n', stderr);
    const char *kind = getenv("PLMN_REPLY");
    if (!strcmp(kind, "dispatch_error")) return 1;
    if (!strcmp(kind, "silent")) return 0;
    if (!strcmp(kind, "null")) { cb(NULL); return 0; }
    complete = cb;
    if (!strcmp(kind, "later")) {
        pthread_t worker;
        if (pthread_create(&worker, NULL, deliver, NULL)) return 1;
        pthread_detach(worker);
    } else {
        int32_t record[4] = { atoi(getenv("PLMN_STATUS")), 6, 5, 4 };
        cb(record);
    }
    return 0;
}
""")
        subprocess.run(["cc", "-shared", "-fPIC", "-pthread", "-o", lib, fake], check=True)
        src = ROOT / "firmware/packages/rg500l-modem/ril.c"
        source = cls.path / "ril.c"
        source.write_text(src.read_text().replace('"/usr/lib/libqlril.so"', json.dumps(str(lib))))
        subprocess.run(["cc", "-I", str(src.parent), "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-o", cls.path / "ril", source, "-ldl"], check=True)

    def call(self, command, data="", timeout=3, **values):
        env = dict(os.environ, LTE="0", NR="1", ENDC="1", DCNR="0", E_RC="0", SET_RC="0",
                   PLMN_REPLY="inline", PLMN_STATUS="0")
        env.update({key: str(value) for key, value in values.items()})
        return subprocess.run(["unshare", "--map-root-user", self.path / "ril", command],
                              input=data, env=env, capture_output=True, text=True, timeout=timeout)

    def test_read_modes(self):
        for lte, nr, expected in [(0,1,(0,1)), (1,0,(1,0)), (256,1,(None,1)), (0,-99,(0,None))]:
            result = self.call("mimo", LTE=lte, NR=nr)
            self.assertEqual(json.loads(result.stdout), {"ok":True,"LTE":expected[0],"NR":expected[1]})
        self.assertFalse(json.loads(self.call("mimo", LTE=-99, NR=2).stdout)["ok"])

    def test_endc_bytes(self):
        for a, r, expected in [(1,0,(1,0)), (0,1,(0,1)), (255,1,(None,1))]:
            data=json.loads(self.call("endc", ENDC=a, DCNR=r).stdout)
            self.assertEqual((data["endc_available"],data["dcnr_restricted"]),expected)
        self.assertFalse(json.loads(self.call("endc", E_RC=1).stdout)["ok"])

    def test_verified_set(self):
        for rat, value in [("LTE",0), ("NR",1)]:
            p=self.call("mimo_set",f"{rat} {value}\n")
            self.assertEqual(json.loads(p.stdout),{"ok":True,"accepted":True,"rat":rat,"mode":value})
            self.assertEqual(p.stderr.splitlines(),[f"set {rat} {value}",f"get {rat}"])
        for observed, expected in [(0,0),(-99,None),(257,None)]:
            p=self.call("mimo_set","NR 1",NR=observed)
            self.assertEqual(json.loads(p.stdout),{"ok":False,"accepted":True,"error":"unconfirmed","rat":"NR","mode":expected})
        for rat, rc in [("LTE", 1), ("NR", -1)]:
            p=self.call("mimo_set",f"{rat} 1",SET_RC=rc)
            self.assertEqual(json.loads(p.stdout),{"ok":False,"error":"unconfirmed","rat":rat,"mode":None})
            self.assertEqual(p.stderr.splitlines(),[f"set {rat} 1"])

    def test_plmn_abi_and_completion(self):
        for code, act in [("", 0), ("00101", 0), ("001001", 7), ("46001", 12), ("46001", 13)]:
            with self.subTest(code=code, act=act):
                line = f"manual {code} {act}" if code else "auto"
                wire = bytes([1, 2, act]) + code.encode().ljust(10, b"\0") if code else bytes(13)
                p = self.call("plmn_set", line + "\n", PLMN_REPLY="later" if code else "inline")
                self.assertEqual(p.stderr.splitlines(), [wire.hex()])
                self.assertEqual(json.loads(p.stdout), {"ok":True, "accepted":True, "callback_status":0})
        p = self.call("plmn_set", "auto", PLMN_STATUS=-257)
        self.assertEqual(json.loads(p.stdout), {"ok":False, "error":"callback_error", "callback_status":-257})
        for kind in ("null", "dispatch_error"):
            p = self.call("plmn_set", "auto", PLMN_REPLY=kind)
            self.assertEqual(p.stderr.splitlines(), [bytes(13).hex()])
            self.assertEqual(json.loads(p.stdout), {"ok":False, "error":"unconfirmed", "callback_status":None})
        for data in ("auto 7", "manual 1234 7", "manual 1234567 0", "manual 46001 11",
                     "manual 46001; 7", "manual 46001 07", "auto\0", "auto\nmanual 46001 0"):
            p = self.call("plmn_set", data)
            self.assertEqual(json.loads(p.stdout), {"ok":False, "error":"invalid"})
            self.assertEqual(p.stderr, "")

    def test_plmn_no_callback_hits_real_deadline_once(self):
        p = self.call("plmn_set", "auto", timeout=22, PLMN_REPLY="silent")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stderr.splitlines(), [bytes(13).hex()])
        self.assertEqual(json.loads(p.stdout), {"ok":False, "error":"unconfirmed", "callback_status":None})

    def test_invalid_writes(self):
        for data in ("NR 2","LTE -1","NR 01","AUTO 1","LTE 0 extra","NR 1\0",""):
            p=self.call("mimo_set",data)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(p.stderr,"")


class RadioControl(unittest.TestCase):
    generation = "de2dc18a-b0d7-4056-ac7c-bfc3fd1ed3b3"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "work")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        (self.path / "delta").mkdir()
        (self.path / "run").mkdir()
        (self.path / "run/modem").write_text("ready\n")
        (self.path / "run/modem.generation").write_text(self.generation + "\n")
        (self.path / "rg500l").write_text("config mobile 'mobile'\n\toption rf '1'\n")
        (self.path / "cfun").write_text("1\n")
        (self.path / "trace").touch()
        target = ROOT / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
        self.cmd = ["qemu-aarch64", "-L", target, "-E", f"LD_LIBRARY_PATH={target}/usr/lib:{target}/lib",
                    target / "usr/bin/ucode", "-L", target / "usr/lib/ucode/*.so", "rf"]
        source = (ROOT / "firmware/packages/rg500l-modem/files/usr/libexec/rg500l/rf").read_text()
        for old, new in (
            ("'/tmp/rg500l/'", "'./run/'"), ("'/etc/config/rg500l'", "'./rg500l'"),
            ("cursor()", "cursor('.', './delta', '')"),
            ("cursor('/etc/config', directory, '')", "cursor('.', directory, '')"),
            ("timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli --at_cmd", "./at"),
            ("timeout -s KILL 19 chroot /modemroot /usr/bin/rg-ril", "./ril"),
            ("'/modemroot/usr/bin/rg-ril'", "'./ril'"), ("'/usr/libexec/rg500l/quota '", "'./quota '")
        ):
            source = source.replace(old, new)
        (self.path / "rf").write_text(source)
        self.script("at", r"""
printf '%s\n' "$1" >> trace
printf 'AT response:\r\n'
case "$1" in
    'AT+COPS?') cat cops;;
    'AT+CFUN?')
        printf '+CFUN: %s\r\n\r\nOK\r\n' "$(cat cfun)"
        if [ -e next-generation ]; then mv next-generation run/modem.generation; fi;;
    AT+CFUN=4|AT+CFUN=1)
        [ -e ignore-write ] || printf '%s\n' "$1" | cut -d= -f2 > cfun
        [ ! -e lost-ack ] || exit 1
        printf 'OK\r\n';;
    *) exit 1;;
esac
""")
        self.script("ril", r"""
read -r line || exit 1
printf '%s %s\n' "$1" "$line" >> trace
printf '{"ok":true,"accepted":true,"callback_status":0}\n'
""")
        self.script("quota", r"""
printf 'quota %s\n' "$1" >> trace
exec 9>>run/at.lock
flock -nx 9 || exit 2
cat policy
test ! -f policy-fail
""")

    def script(self, name, body):
        p = self.path / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o700)

    def rf(self, *args, rc=0):
        p = subprocess.run(self.cmd + list(args), cwd=self.path, capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, rc, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def traced(self):
        p = self.path / "trace"
        lines = p.read_text().splitlines()
        p.write_text("")
        return lines

    def policy(self, enabled, gate, network, ok=True):
        (self.path / "policy").write_text(json.dumps(dict(ok=ok, flight_mode=enabled, gate=gate, network=network)))

    def test_stored_flight_survives_write_disable_and_default_preserves_rf(self):
        (self.path / "cfun").write_text("4")
        self.assertEqual(self.rf("restore", self.generation)["desired"], 0)
        self.assertEqual(self.traced(), [])
        delta = self.path / "delta/rg500l"
        delta.write_text("rg500l.radio='radio'\nrg500l.radio.flight_mode='1'\n")
        self.assertEqual(self.rf("restore", self.generation)["desired"], 0)
        self.assertEqual(self.traced(), [])
        delta.unlink()
        (self.path / "cfun").write_text("1")
        self.policy(1, "hold", "pending")
        on = self.rf("flight_set", "1")
        self.assertEqual((on["ok"], on["saved"], on["desired"], on["cfun"], on["network"]), (True, True, 1, 4, "pending"))
        self.assertEqual(self.traced(), ["AT+CFUN?", "AT+CFUN=4", "AT+CFUN?", "quota reconcile"])

        config = self.path / "rg500l"
        config.write_text(config.read_text().replace("option rf '1'", "option rf '0'"))
        (self.path / "cfun").write_text("1")
        self.assertEqual(self.rf("flight_set", "0")["error"], "disabled")
        self.assertTrue(self.rf("restore", "489a23fc-15d2-4d62-8dde-7606d8c78788")["ok"])
        with (self.path / "run/at.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.rf("restore", self.generation, rc=75)["error"], "busy")
        self.assertEqual(self.traced(), [])
        new_generation = "5523bcb0-9002-4f4f-ba30-9da907cc3ee6"
        (self.path / "next-generation").write_text(new_generation)
        self.assertTrue(self.rf("restore", self.generation)["ok"])
        self.assertEqual(self.traced(), ["AT+CFUN?"])
        self.policy(1, "hold", "paused")
        restored = self.rf("restore", new_generation)
        self.assertEqual((restored["ok"], restored["desired"], restored["cfun"], restored["network"]), (True, 1, 4, "paused"))
        self.assertEqual(self.traced(), ["AT+CFUN?", "AT+CFUN=4", "AT+CFUN?", "quota reconcile"])

        config.write_text(config.read_text().replace("option rf '0'", "option rf '1'"))
        self.policy(0, "hold", "paused")
        off = self.rf("flight_set", "0")
        self.assertEqual((off["ok"], off["desired"], off["cfun"], off["gate"], off["network"]), (True, 0, 1, "hold", "paused"))
        self.assertEqual(self.traced(), ["AT+CFUN?", "AT+CFUN=1", "AT+CFUN?", "quota reconcile"])
        (self.path / "cfun").write_text("4")
        self.assertEqual(self.rf("restore", new_generation)["desired"], 0)
        self.assertEqual(self.traced(), [])

    def test_ready_watcher_reapplies_only_saved_off_intent(self):
        files = ROOT / "firmware/packages/rg500l-modem/files/usr/libexec/rg500l"
        watcher = (files / "modem").read_text().replace("work=/tmp/rg500l", "work=./run")
        watcher = watcher.replace("/sys/kernel/ccci/boot", "./boot-state")
        (self.path / "watcher").write_text(watcher.replace("/usr/libexec/rg500l/rf restore", "./rf-entry restore"))
        (self.path / "boot-state").write_text("md1:4")
        (self.path / "bin").mkdir()
        self.script("rf-entry", "exec " + shlex.join(map(str, self.cmd)) + ' "$@"\n')
        self.script("bin/pidof", "echo 123\n")
        self.script("bin/logger", "exit 0\n")
        self.script("bin/sleep", "if [ -e sampled ]; then touch run/stop; else touch sampled; fi\n")
        env = dict(os.environ, PATH=f"{self.path}/bin:{os.environ['PATH']}")
        config = self.path / "rg500l"
        config.write_text("config mobile 'mobile'\n option rf '0'\nconfig radio 'radio'\n option flight_mode '1'\n")
        self.policy(1, "hold", "pending")
        subprocess.run(["sh", "watcher", "watch"], cwd=self.path, env=env, check=True, timeout=5)
        self.assertEqual((self.path / "cfun").read_text().strip(), "4")
        self.assertEqual(self.traced(), ["AT+CFUN?", "AT+CFUN=4", "AT+CFUN?", "quota reconcile"])
        (self.path / "run/stop").unlink()
        (self.path / "sampled").unlink()
        config.write_text("config mobile 'mobile'\n option rf '0'\n")
        subprocess.run(["sh", "watcher", "watch"], cwd=self.path, env=env, check=True, timeout=5)
        self.assertEqual((self.path / "cfun").read_text().strip(), "4")
        self.assertEqual(self.traced(), [])

    def test_flight_ack_readback_and_reconcile_are_independent(self):
        (self.path / "lost-ack").touch()
        uncertain = self.rf("flight_set", "1")
        self.assertEqual((uncertain["error"], uncertain["desired"], uncertain["cfun"]), ("unconfirmed", 0, 4))
        self.assertEqual(self.traced(), ["AT+CFUN?", "AT+CFUN=4", "AT+CFUN?"])
        (self.path / "lost-ack").unlink()
        self.policy(1, "hold", "unavailable", ok=False)
        (self.path / "policy-fail").touch()
        failed = self.rf("flight_set", "1")
        self.assertEqual((failed["error"], failed["saved"], failed["desired"], failed["cfun"], failed["network"]),
                         ("policy_unconfirmed", True, 1, 4, None))
        self.assertEqual(self.traced(), ["AT+CFUN?", "quota reconcile"])
        (self.path / "ignore-write").touch()
        mismatch = self.rf("flight_set", "0")
        self.assertEqual((mismatch["error"], mismatch["desired"], mismatch["cfun"]), ("unconfirmed", 1, 4))
        attempted = self.traced()
        self.assertEqual(attempted, ["AT+CFUN?", "AT+CFUN=1", "AT+CFUN?"])

    def test_bounded_numeric_operator_and_independent_setter(self):
        for text, expected in [
            ('+COPS: 0,2,"46001",11', (0, "46001", 11)),
            ('+COPS: 1,2,"001001",7', (1, "001001", 7)),
            ('+COPS: 1,0,"Operator",7', (1, None, 7)), ("+COPS: 0", (0, None, None)),
        ]:
            (self.path / "cops").write_bytes((text + "\r\n\r\nOK\r\n").encode())
            data = self.rf("plmn")
            self.assertEqual((data["mode"], data["plmn"], data["act"]), expected)
        for reply in ('+COPS: 1,2,"46001",11\nERROR\n', '+COPS: 0\n+COPS: 1\nOK\n', "x"*4096 + "\n+COPS: 0\nOK\n"):
            (self.path / "cops").write_text(reply)
            self.assertEqual(self.rf("plmn")["error"], "not_reported")
        self.traced()
        for args in [("manual", "46001", "11"), ("manual", "4600\n", "7"), ("auto", "0")]:
            self.assertEqual(self.rf("plmn_set", *args)["error"], "invalid")
        self.assertEqual(self.rf("plmn_set", "manual", "001001", "12"), {"ok":True, "accepted":True, "callback_status":0})
        self.assertEqual(self.traced(), ["plmn_set manual 001001 12"])
