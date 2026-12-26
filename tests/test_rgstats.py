import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


FILES = Path(__file__).resolve().parents[1] / "firmware/packages/rg500l-modem/files"
AWK = FILES / "usr/libexec/rg500l/history.awk"


def run(action, state="", **values):
    args = ["awk", "-v", "action=" + action]
    for key, value in values.items():
        args.extend(["-v", f"{key}={value}"])
    return subprocess.run(args + ["-f", AWK], input=state, text=True,
                          check=True, capture_output=True).stdout


def status(state, now, billing=1):
    return json.loads(run("status", state, now=now, billing=billing))


class Session:
    def __init__(self):
        self.state = ""
        self.now = 100

    def sample(self, rx, **overrides):
        self.now += 30
        params = dict(now=self.now, wall=1700000000 + self.now, up=self.now,
                      device="ccmni1", idx=5, rx=rx, tx=self.now, stamp=self.now,
                      csq=0, rat=11, persistent=0, day="2026-12-23", billing=1)
        params.update(overrides)
        self.state = run("sample", self.state, **params)
        return status(self.state, self.now, params["billing"])


class History(unittest.TestCase):
    def test_rpc(self):
        rpc = FILES / "usr/libexec/rpcd/rgstats"
        methods = json.loads(subprocess.check_output([rpc, "list"]))
        self.assertEqual(methods["status"], {"summary": False})
        self.assertEqual(methods["quota_calibrate"],
                         {"mode": "", "period": "", "revision": 0, "used": "", "confirm": False})
        self.assertFalse(json.loads(subprocess.check_output(
            [rpc, "call", "status"], input=b"{}\n"))["ready"])
        self.assertEqual(subprocess.run([rpc, "call", "reset"]).returncode, 2)

    def test_summary_and_legacy_radio_rows(self):
        # Real failure shape: awk -v consumed the escaped quote in a CC
        # label. The counters and independently parseable cells still belong
        # to the sample. The persisted base is from a previous boot.
        params = dict(now=30, device="ccmni2", idx=4, up=10, rx=100, tx=80,
                      day="2026-12-25", wall=1700000030, billing=1, persistent=1)
        old = run("sample", saved=run("restore", "800 900").strip(), **params)
        zero = status(old, 30)
        self.assertEqual((zero["boot_rx"], zero["boot_tx"]), ("0", "0"))
        header, row = old.splitlines()
        first = json.loads(row)
        del first["boot_rx"], first["boot_tx"]
        first.update(cells=[{"pci": 17}], carriers=[{"type": 'NR SCC 1"'}])
        damaged = json.dumps(first, separators=(",", ":")).replace(r'\"', '"')
        old = header + "\n" + damaged + "\n"
        with self.assertRaises(json.JSONDecodeError):
            json.loads(damaged)
        params.update(now=60, up=40, rx=113, tx=99, wall=1700000060)
        state = run("sample", old, **params)
        self.assertEqual(run("persist", state).split()[:2], ["813", "919"])
        # The RPC reads just the header and at most 256 trailing bytes.
        hdr, _, last = state.splitlines()
        summary = json.loads(run("summary", hdr + "\n" + last[-256:] + "\n", now=60))
        self.assertEqual((summary["boot_rx"], summary["boot_tx"]), ("13", "19"))
        self.assertEqual((summary["period_rx"], summary["period_tx"]), ("13", "19"))
        self.assertEqual(summary["samples"], [])
        self.assertFalse(json.loads(run("summary", hdr + "\n" + last + "\n", now=151))["ready"])
        self.assertNotIn("boot_rx", json.loads(run("summary", hdr + "\n" + hdr + "\n", now=60)))
        # If the original row has aged out, there is no boot baseline.
        partial = run("sample", old.replace('"gap":0', '"gap":30'), **params)
        self.assertNotIn("boot_rx", json.loads(partial.splitlines()[-1]))
        root = FILES.parents[3]
        host = root / "work/firmware/openwrt/staging_dir/hostpkg"
        with tempfile.TemporaryDirectory(dir=root / "work") as folder:
            raw = Path(folder) / "state"
            raw.write_text(state)
            recovered = subprocess.check_output(
                [host / "bin/ucode", "-L", host / "lib/ucode",
                 FILES / "usr/share/ucode/rg500l/history_rows.uc", raw], text=True)
            self.assertEqual(raw.read_text(), state)
        full = status(recovered, 60)
        self.assertEqual(full["samples"][0]["cells"], [{"pci": 17}])
        self.assertNotIn("carriers", full["samples"][0])
        self.assertEqual([r["rx"] for r in full["samples"]], ["0", "13"])
        self.assertEqual(full["boot_tx"], summary["boot_tx"])

    def test_sessions_and_restore(self):
        state = ""
        now = 100
        def sample(rx, **overrides):
            nonlocal state, now
            now += 30
            params = dict(now=now, wall=1700000000+now, up=now, device="ccmni1",
                          idx=5, rx=rx, tx=now, stamp=now, csq=0, rat=11,
                          persistent=0, day="2026-12-23", billing=1)
            params.update(overrides)
            state = run("sample", state, **params)
            return status(state, now, params["billing"])

        base = 2**64 - 100
        self.assertFalse(sample(base)["samples"][-1]["valid"])
        first = sample(base+1)
        self.assertEqual((first["rx"], first["tx"]), ("1", "30"))
        self.assertEqual(first["samples"][-1]["csq"], 0)
        self.assertEqual(first["day"], "2026-12-23")
        self.assertEqual(first["day_rx"], "1")
        self.assertEqual(first["period"], "2026-12")
        self.assertEqual(first["period_rx"], "1")
        self.assertEqual(first["daily"], [{"day":"2026-12-23", "rx":"1", "tx":"30"}])
        for changes in [dict(up=1), dict(device="ccmni2"), dict(idx=9), {},
                        dict(rx=0), dict(rx=""), dict(rx=2**64)]:
            row = sample(**({"rx": base+2, "csq": 99} | changes))["samples"][-1]
            self.assertFalse(row["valid"])
            self.assertEqual(row["csq"], -1)

        saved = run("persist", state).strip()
        self.assertEqual(run("restore", saved).strip(), saved)
        self.assertEqual(run("restore", "123 456").strip(), "123 456 - 0 0 - 0 0")
        self.assertEqual(run("restore", "123 456 2026-12-23 7 8 2026-12 9 10 "
                                         "2026-12-23:7:8").strip(),
                         "123 456 2026-12-23 7 8 2026-12 9 10 2026-12-23:7:8")
        with self.assertRaises(subprocess.CalledProcessError):
            run("restore", "1 bad")
        with self.assertRaises(subprocess.CalledProcessError):
            run("restore", "1 2 3")

        state = ""
        now += 30
        restored = run("sample", "", saved=saved, now=now, wall=1700000000+now,
                       up=now, device="ccmni1", idx=5, rx=100, tx=now, stamp=1,
                       csq=0, rat=11, persistent=1, day="2026-12-23", billing=1)
        state = restored
        result = status(state, now)
        self.assertEqual(result["rx"], "1")
        self.assertEqual(result["day_rx"], "1")
        self.assertEqual(result["samples"][0]["csq"], -1)
        self.assertFalse(result["samples"][0]["valid"])
        for i in range(120):
            result = sample(101+i)
        self.assertEqual(result["rx"], "121")
        self.assertEqual(len(result["samples"]), 121)
        self.assertFalse(result["samples"][0]["valid"])
        self.assertTrue(result["samples"][-1]["valid"])
        self.assertFalse(status(state, now+91)["ready"])

    def test_daily_and_billing(self):
        session = Session()
        session.sample(100)
        result = session.sample(200)
        self.assertEqual((result["rx"], result["day_rx"], result["period_rx"]),
                         ("100", "100", "100"))
        result = session.sample(210, day="2026-12-24")
        self.assertEqual((result["rx"], result["day"], result["day_rx"]),
                         ("110", "2026-12-24", "10"))
        self.assertEqual(result["daily"], [
            {"day":"2026-12-23", "rx":"100", "tx":"30"},
            {"day":"2026-12-24", "rx":"10", "tx":"30"}])

        session = Session()
        session.sample(100, day="2026-02-27", billing=31)
        result = session.sample(200, day="2026-02-27", billing=31)
        self.assertEqual((result["period"], result["period_rx"]), ("2026-01", "100"))
        result = session.sample(210, day="2026-02-28", billing=31)
        self.assertEqual((result["rx"], result["period"], result["period_rx"]),
                         ("110", "2026-02", "10"))

        session = Session()
        session.sample(100, day="2026-04-29", billing=31)
        result = session.sample(200, day="2026-04-29", billing=31)
        self.assertEqual(result["period"], "2026-03")
        result = session.sample(210, day="2026-04-30", billing=31)
        self.assertEqual((result["period"], result["period_rx"]), ("2026-04", "10"))

        session = Session()
        session.sample(100, day="2028-02-28", billing=31)
        result = session.sample(200, day="2028-02-28", billing=31)
        self.assertEqual(result["period"], "2028-01")
        result = session.sample(210, day="2028-02-29", billing=31)
        self.assertEqual((result["period"], result["period_rx"]), ("2028-02", "10"))

    def test_backward_clock_and_resets(self):
        session = Session()
        session.sample(100)
        result = session.sample(200)
        self.assertEqual(result["rx"], "100")
        result = session.sample(210, day="2026-12-22")
        self.assertEqual((result["rx"], result["day"], result["day_rx"]),
                         ("110", "2026-12-23", "110"))
        result = session.sample(220, day="2026-12-23")
        self.assertEqual((result["rx"], result["day_rx"]), ("120", "120"))
        self.assertEqual(result["daily"], [
            {"day":"2026-12-23", "rx":"120", "tx":"90"}])

        session = Session()
        session.sample(100)
        result = session.sample(200)
        self.assertEqual(result["rx"], "100")
        result = session.sample(0)
        self.assertEqual(result["rx"], "100")
        self.assertFalse(result["samples"][-1]["valid"])
        result = session.sample(5)
        self.assertEqual(result["rx"], "105")
        self.assertTrue(result["samples"][-1]["valid"])

        session = Session()
        session.sample(100)
        result = session.sample(200)
        result = session.sample(5000, device="ccmni2")
        self.assertEqual(result["rx"], "100")
        self.assertFalse(result["samples"][-1]["valid"])
        result = session.sample(5010, device="ccmni2")
        self.assertEqual(result["rx"], "110")

    def test_cpu_and_temperature_rows(self):
        state = run("sample", "", now=100, wall=1700000100, up=100, device="ccmni1",
                    idx=5, rx=100, tx=200, stamp=100, csq=0, rat=11,
                    persistent=0, day="2026-12-23", billing=1, cpu="", soc="", md="")
        row = status(state, 100)["samples"][-1]
        self.assertEqual((row["cpu"], row["soc_mc"], row["md_5g_mc"]), (None, None, None))
        base = dict(now=130, wall=1700000130, up=130, device="ccmni1", idx=5,
                    rx=110, tx=210, stamp=130, csq=0, rat=11, persistent=0,
                    day="2026-12-23", billing=1)
        state = run("sample", state, cpu=42, soc=41000, md=35000, **base)
        row = status(state, 130)["samples"][-1]
        self.assertEqual((row["cpu"], row["soc_mc"], row["md_5g_mc"]), (42, 41000, 35000))
        base.update(now=160, wall=1700000160, up=160, rx=120, tx=220, stamp=160)
        state = run("sample", state, cpu=101, soc=200000, md=-50000, **base)
        row = status(state, 160)["samples"][-1]
        self.assertEqual((row["cpu"], row["soc_mc"], row["md_5g_mc"]), (None, None, None))
        saved = run("persist", state).strip()
        self.assertEqual(run("restore", saved).strip(), saved)
        self.assertNotIn("cpu", saved)
        self.assertNotIn("soc_mc", saved)

    def test_persist_roundtrip_and_migration(self):
        session = Session()
        session.sample(100)
        session.sample(200)
        persist = run("persist", session.state).strip()
        self.assertEqual(run("restore", persist).strip(), persist)
        self.assertEqual(run("restore", "123 456").strip(), "123 456 - 0 0 - 0 0")
        old = "1 2 3 4 5 6 7 8 9\n"
        self.assertEqual(run("persist", old).strip(), "1 2 - 0 0 - 0 0")

        big = "18446744073709551616"
        saved = run("restore", f"{big} 0 2026-12-23 1 2 2026-12 1 2").strip()
        now = 500
        state = run("sample", "", saved=saved, now=now, wall=1700000000+now,
                    up=now, device="ccmni1", idx=5, rx=1000, tx=2000, stamp=now,
                    csq=0, rat=11, persistent=1, day="2026-12-23", billing=1)
        now += 30
        state = run("sample", state, now=now, wall=1700000000+now, up=now,
                    device="ccmni1", idx=5, rx=1010, tx=2010, stamp=now,
                    csq=0, rat=11, persistent=1, day="2026-12-23", billing=1)
        result = status(state, now)
        self.assertEqual(result["rx"], str(int(big) + 10))
        self.assertEqual(result["tx"], "10")
        self.assertEqual(result["period_rx"], "11")

        for bad in ("1 2 bad 0 0 - 0 0", "1 2 - x 0 - 0 0",
                    "1 2 - 0 0 bad 0 0", "x 2 - 0 0 - 0 0"):
            with self.assertRaises(subprocess.CalledProcessError):
                run("restore", bad)

    def test_billing_change_and_boundary_tail(self):
        session = Session()
        session.sample(100, day="2026-12-14")
        result = session.sample(200, day="2026-12-14")
        result = session.sample(210, day="2026-12-15")
        self.assertEqual((result["period"], result["period_start"],
                          result["period_from"], result["period_rx"]),
                         ("2026-12", "2026-12-01", "2026-12-14", "110"))
        result = session.sample(220, day="2026-12-15", billing=16)
        self.assertEqual((result["period"], result["period_start"],
                          result["period_from"], result["period_rx"]),
                         ("2026-11", "2026-11-16", "2026-12-14", "120"))
        result = session.sample(230, day="2026-12-15", billing=1)
        self.assertEqual((result["period"], result["period_start"],
                          result["period_from"], result["period_rx"]),
                         ("2026-12", "2026-12-01", "2026-12-14", "130"))

        session = Session()
        session.sample(100)
        result = session.sample(200)
        self.assertEqual(result["rx"], "100")
        result = session.sample(50, device="ccmni2", idx=9, tx=60, up=190,
                                lastrx=210, lasttx=170)
        self.assertEqual((result["rx"], result["tx"]), ("110", "40"))
        self.assertFalse(result["samples"][-1]["valid"])
        result = session.sample(60, device="ccmni2", idx=9, tx=70, up=220)
        self.assertEqual((result["rx"], result["tx"]), ("120", "50"))
        self.assertTrue(result["samples"][-1]["valid"])
        result = session.sample(40, device="ccmni3", idx=10, tx=50,
                                lastrx=30, lasttx=40)
        self.assertEqual(result["rx"], "120")

    def test_shell_boundary(self):
        script = FILES / "usr/libexec/rg500l/history"
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp)
            def put(path, data, mode=0o644):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
                path.chmod(mode)
            bins = fake / "bin"
            put(bins / "advance", """#!/bin/sh
dt=$1
for f in uptime wan.uptime radio.time wall; do
 read -r t < "$FAKE/$f"; echo $((t+dt)) > "$FAKE/$f"
done
set -- $(cat "$FAKE/stat")
printf 'cpu %s %s %s %s %s %s %s %s %s %s %s\\n' $(( $2 + dt )) $3 $4 $(( $5 + 9*dt )) $6 $7 $8 $9 ${10} ${11} > "$FAKE/stat"
""", 0o755)
            put(bins / "ubus", """#!/bin/sh
case "$*" in
 *"network.interface.wan status"*) echo '{}';;
 *"rg500l.mobile detail"*)
  advance 20
  echo detail > "$FAKE/detail"; echo '{}';;
esac
exit 0
""", 0o755)
            put(bins / "jsonfilter", """#!/bin/sh
case "$4" in
 @.up) cat "$FAKE/wan.up";;
 @.proto) cat "$FAKE/wan.proto";;
 @.l3_device) cat "$FAKE/wan.dev";;
 @.uptime) cat "$FAKE/wan.uptime";;
 @.time) cat "$FAKE/radio.time";;
 @.csq) echo 20;;
 @.rat) echo 11;;
  @.cells) cat "$FAKE/cells";;
 @.carriers) cat "$FAKE/carriers";;
 @.soc_mc) echo 41000;;
 @.md_5g_mc) echo 35000;;
esac
exit 0
""", 0o755)
            put(bins / "uci", """#!/bin/sh
case "$*" in *rg500l.stats.billing_day*) cat "$FAKE/billing";; esac
exit 0
""", 0o755)
            put(bins / "date", """#!/bin/sh
case "$1" in
 +%Y-%m-%d) cat "$FAKE/day";;
 +%s) cat "$FAKE/wall";;
esac
exit 0
""", 0o755)
            put(bins / "sleep", '#!/bin/sh\nexec advance "$1"\n', 0o755)
            put(fake / "quota", """#!/bin/sh
[ "$4" = 0 ] || exit 0
advance 15
phase=$(cat "$FAKE/phase" 2>/dev/null || echo 0)
phase=$((phase+1)); echo "$phase" > "$FAKE/phase"
if [ "$phase" -le 11 ]; then
 if [ "$phase" -le 10 ]; then
  rx=$(cat "$FAKE/net/ccmni1/statistics/rx_bytes")
  tx=$(cat "$FAKE/net/ccmni1/statistics/tx_bytes")
  echo $((rx+100)) > "$FAKE/net/ccmni1/statistics/rx_bytes"
  echo $((tx+100)) > "$FAKE/net/ccmni1/statistics/tx_bytes"
 else
  echo 1200 > "$FAKE/net/ccmni1/statistics/rx_bytes"
  echo 1300 > "$FAKE/net/ccmni1/statistics/tx_bytes"
  echo ccmni2 > "$FAKE/wan.dev"
  kill -TERM "$PPID"
 fi
fi
exit 0
""", 0o755)
            put(fake / "rg-ril", "#!/bin/sh\nexit 0\n", 0o755)
            put(fake / "rg/modem", "ready\n")
            put(fake / "rg/radio", "{}\n")
            put(fake / "uptime", "100\n")
            put(fake / "stat", "cpu 100 0 100 1000 0 0 0 0 0 0\n")
            put(fake / "sensors", "#!/bin/sh\nprintf '{\"soc_mc\":41000,\"md_5g_mc\":35000}\\n'\n", 0o755)
            put(fake / "wan.up", "true\n")
            put(fake / "wan.uptime", "100\n")
            put(fake / "wan.proto", "rg500l\n")
            put(fake / "wan.dev", "ccmni1\n")
            put(fake / "radio.time", "100\n")
            put(fake / "day", "2026-12-23\n")
            put(fake / "wall", "1700000000\n")
            put(fake / "billing", "1\n")
            put(fake / "cells", '[{"rat":"LTE","pci":1,"arfcn":100,"band":3,'
                                  '"rsrp":-90,"rsrq":-10,"sinr":5}]\n')
            put(fake / "carriers", json.dumps([{"rat": "LTE", "role": "PCC", "band": 3,
                                                "type": 'LTE PCC"', "pci": 1, "arfcn": 100}]) + "\n")
            put(fake / "net/ccmni1/ifindex", "5\n")
            put(fake / "net/ccmni1/statistics/rx_bytes", "100\n")
            put(fake / "net/ccmni1/statistics/tx_bytes", "200\n")
            put(fake / "net/ccmni2/ifindex", "9\n")
            put(fake / "net/ccmni2/statistics/rx_bytes", "50\n")
            put(fake / "net/ccmni2/statistics/tx_bytes", "60\n")

            text = script.read_text()
            for old, new in (
                ("/tmp/rg-history", str(fake / "run")),
                ("/etc/rgstats", str(fake / "rgstats")),
                ("/usr/libexec/rg500l/history.awk", str(AWK)),
                ("/sys/class/net", str(fake / "net")),
                ("/tmp/rg500l", str(fake / "rg")),
                ("/modemroot/usr/bin/rg-ril", str(fake / "rg-ril")),
                ("/proc/uptime", str(fake / "uptime")),
                ("/proc/stat", str(fake / "stat")),
                ("/usr/libexec/rg500l/sensors", str(fake / "sensors")),
                ("/usr/libexec/rg500l/quota", str(fake / "quota")),
            ):
                text = text.replace(old, new)
            path = fake / "history"
            path.write_text(text)
            path.chmod(0o755)
            env = dict(os.environ, PATH=str(bins) + os.pathsep + os.environ["PATH"],
                       FAKE=str(fake))
            proc = subprocess.Popen(["sh", str(path)], env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                _, err = proc.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill(); _, err = proc.communicate()
                self.fail(err)
            self.assertEqual(proc.returncode, 0, err)
            checkpoint = (fake / "rgstats").read_text().split()
            self.assertEqual(checkpoint[:2], ["1100", "1100"])
            rows = [json.loads(line) for line in
                    (fake / "run/state").read_text().splitlines() if line.startswith("{")]
            # With 20 s of detail and 15 s of quota work the second sample
            # starts immediately. Normal ticks spend the other 15 s asleep.
            self.assertEqual(rows[1]["gap"], 35)
            self.assertTrue(rows[1]["valid"])
            self.assertEqual([row["gap"] for row in rows[2:11]], [30] * 9)
            self.assertEqual(rows[-1]["gap"], 35)
            detail_rows = [row for row in rows if "cells" in row]
            self.assertEqual(len(detail_rows), 2)
            self.assertEqual(detail_rows[0]["carriers"][0]["type"], 'LTE PCC"')
            self.assertFalse(detail_rows[0]["valid"])
            self.assertTrue(detail_rows[1]["valid"])
            self.assertEqual((detail_rows[1]["rx"], detail_rows[1]["tx"]), ("100", "100"))
            self.assertEqual((rows[-1]["rx"], rows[-1]["tx"]), ("100", "100"))
            self.assertFalse(rows[-1]["valid"])
            self.assertTrue((fake / "detail").exists())
            self.assertIsNone(rows[0]["cpu"])
            self.assertEqual(rows[1]["cpu"], 10)
            self.assertEqual((rows[1]["soc_mc"], rows[1]["md_5g_mc"]), (41000, 35000))
            self.assertEqual((rows[-1]["soc_mc"], rows[-1]["md_5g_mc"]), (41000, 35000))
            self.assertNotIn("cpu", (fake / "rgstats").read_text())


if __name__ == "__main__":
    unittest.main()
