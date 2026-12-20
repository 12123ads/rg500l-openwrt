import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_cpupolicy import POWER, replay


def audit(records, valid=True):
    result = subprocess.run([sys.executable, "-B", "-m", "firmware.cooling"],
                            cwd=Path(__file__).resolve().parents[1], input=records,
                            text=True, capture_output=True)
    if (result.returncode == 0) != valid:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout


def md(temp, state, send="", other=0):
    return f"""zone md_5g {temp} 105000 2000
cooler md_5g mutt-pa1 {state} 8
zone md_4g {105000 if other else 90000} 105000 2000
cooler md_4g mutt-pa2 {other} 8
{send}
end
"""


class Cooling(unittest.TestCase):
    def test_raw_to_replay(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as tmp:
            thermal = Path(tmp) / "class/thermal"
            for i, (name, device, trip, maximum) in enumerate((
                ("md_5g", "mutt-pa1", 105000, 8), ("md_4g", "mutt-pa2", 105000, 8),
                ("nrpa_ntc", "tx-pwr-pa2", 90000, 3), ("ltepa_ntc", "tx-pwr-pa1", 90000, 3),
            )):
                zone = thermal / f"thermal_zone{i}"
                cooler = thermal / f"cooling_device{i}"
                zone.mkdir(parents=True)
                cooler.mkdir()
                for key, value in dict(type=name, temp=trip, trip_point_0_temp=trip,
                                       trip_point_0_hyst=2000, cdev0_trip_point=0,
                                       cdev1_trip_point=1).items():
                    (zone / key).write_text(f"{value}\n")
                for key, value in dict(type=device, cur_state=i, max_state=maximum).items():
                    (cooler / key).write_text(f"{value}\n")
                (zone / "cdev0").symlink_to(cooler)
                (zone / "cdev1").symlink_to(cooler)
            script = POWER.read_text().replace("/sys/", "./")
            raw = subprocess.check_output(["sh", "-c", script, "power", "raw"], cwd=tmp, text=True)
        out = audit(raw)
        self.assertIn("md_5g above-trip mutt-pa1 no-throttle-observed", out)
        self.assertIn("md_4g above-trip mutt-pa2 cached-active", out)
        for name, device, state in (("nrpa_ntc", "tx-pwr-pa2", 2), ("ltepa_ntc", "tx-pwr-pa1", 3)):
            self.assertIn(f"{name} above-trip {device} cached-active", out)
            self.assertIn(f"{name} {device} state={state}", replay(raw))
        self.assertNotIn("send-ok", out)

    def test_shared_release_needs_consistent_peer(self):
        release = "send mutt-pa1 0 0x103 0"
        out = audit(md(105000, 1, "send mutt-pa1 1 3 0", 1)
                    + md(90000, 0, release).replace("md_4g 90000", "md_4g 105000")
                    + md(90000, 0, release + "\nsend mutt-pa2 0 0x103 0"))
        self.assertEqual(out.count("shared-mutt-unverified"), 4)
        self.assertNotIn("send-ok", out)

    def test_pa_failed_release(self):
        def frame(temp, state, send=""):
            return (f"zone nrpa_ntc {temp} 90000 2000\ncooler nrpa_ntc tx-pwr-pa2 {state} 3\n"
                    f"{send}\nend\n")
        records = (frame(90000, 1) + frame(88000, 1)
                   + frame(87999, 1, "send tx-pwr-pa2 0 0x4000a -5")
                   + frame(87999, 1) + frame(87999, 0, "send tx-pwr-pa2 0 0x4000a 0"))
        out = audit(records)
        self.assertIn("2 nrpa_ntc above-trip", out)
        self.assertIn("3 nrpa_ntc exit tx-pwr-pa2 release-unobserved", out)
        self.assertIn("3 tx-pwr-pa2 send-error=-5", out)
        self.assertIn("4 tx-pwr-pa2 recovery-pending", out)
        self.assertIn("5 tx-pwr-pa2 send-ok cache-matched communication-recovered", out)
        self.assertEqual(replay(records).count("release-unobserved"), 2)

    def test_mutt_retry_and_release(self):
        records = (md(102999, 0) + md(105000, 0, "send mutt-pa1 2 0x10003 -5")
                   + md(104000, 0) + md(103000, 2, "send mutt-pa1 2 0x10003 0")
                   + md(102999, 0, "send mutt-pa1 0 0x103 0"))
        out = audit(records)
        for message in ("enter mutt-pa1 no-throttle-observed", "send-error=-5",
                        "recovery-pending", "communication-recovered",
                        "exit mutt-pa1 cached-idle"):
            self.assertIn(message, out)
        self.assertEqual(out.count("send-ok"), 2)

    def test_shared_and_inconsistent(self):
        out = audit(md(105000, 1, "send mutt-pa1 1 3 0", 2)
                    + md(90000, 0, "send mutt-pa1 0 0x103 0", 2)
                    + md(105000, 1, "send mutt-pa1 1 0x1000003 0")
                    + md(105000, 0, "send mutt-pa1 1 3 0")
                    + md(105000, 7, "send mutt-pa1 7 0x60003 0"))
        self.assertEqual(out.count("shared-mutt-unverified"), 2)
        self.assertIn("command-mismatch", out)
        self.assertIn("feedback-mismatch", out)
        self.assertIn("feedback-unavailable", out)
        self.assertNotIn("send-ok", out)

    def test_pa_and_critical_only(self):
        out = audit("""policy ? | ? | ? | ?
idle cpu0/state1 C1 1 1
zone md_rf 117000 117000 2000
zone rf_ntc 104000 105000 2000
zone nrpa_ntc 90000 90000 2000
cooler nrpa_ntc tx-pwr-pa2 2 3
send tx-pwr-pa2 2 0x604000a 0
zone ltepa_ntc 90000 90000 2000
cooler ltepa_ntc tx-pwr-pa1 1 3
send tx-pwr-pa1 1 0x403000a 0
end
zone md_rf 115000 117000 2000
zone rf_ntc ? 105000 2000
zone nrpa_ntc 88000 90000 2000
cooler nrpa_ntc tx-pwr-pa2 0 3
send tx-pwr-pa2 0 0x4000a 0
end
zone md_rf 114999 117000 2000
zone rf_ntc 105000 90000 2000
zone ltepa_ntc 87999 90000 2000
cooler ltepa_ntc tx-pwr-pa1 0 3
send tx-pwr-pa1 0 0x3000a 0
end
""")
        self.assertEqual(out.count("send-ok"), 3)
        for message in ("2 md_rf above-trip critical-only", "md_rf exit critical-only",
                        "rf_ntc hysteresis-unknown", "rf_ntc invalid-sample",
                        "rf_ntc trip-mismatch", "tx-pwr-pa2 feedback-mismatch"):
            self.assertIn(message, out)

    def test_refuse_unrelated_or_incomplete_records(self):
        for records in ("zone md_5g 105000 105000 2000\n",
                        "cooler md_rf scg-off-pa2 1 1\nend\n",
                        "send scg-off-pa2 1 8 0\nend\n",
                        md(90000, 0).replace("mutt-pa1", "mutt-pa2"),
                        md(90000, 0, "zone md_5g 90000 105000 2000")):
            audit(records, valid=False)


class Endpoints(unittest.TestCase):
    def test_shared_modem_and_pa_messages(self):
        from tests.test_nand_ubi import run_c
        from firmware import TOP, WORK
        header = TOP / "kernel/src/drivers/misc/mediatek/eccci/rg500l_radio.h"
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), '#include "' + str(header) + '"\n' + r"""
#include <assert.h>
static unsigned last, count;
static int result;
static int send(unsigned word)
{
    last=word; count++;
    return result;
}
int main(void)
{
    struct rg_requests s = {0};
    int temp;
    assert(!rg_rf_mc(0x4620,&temp) && temp==32000);
    assert(!rg_rf_mc(0xf6,&temp) && temp==-10000);
    assert(rg_rf_mc(0x80,&temp)==-ENODATA);
    assert(rg_rf_mc(0x7f,&temp)==-ENODATA);
    assert(rg_request(&s,4,0,send)==-EINVAL);
    assert(rg_request(&s,RG_MD5,7,send)==-EINVAL);
    assert(rg_request(&s,RG_NR_PA,4,send)==-EINVAL && !count);
    assert(!rg_request(&s,RG_MD4,5,send) && last==0x1040003);
    assert(!rg_request(&s,RG_MD5,2,send) && count==1);
    assert(!rg_request(&s,RG_MD5,0,send) && count==1);
    assert(!rg_request(&s,RG_MD5,3,send) && count==1);
    result=-EIO;
    assert(rg_request(&s,RG_MD4,0,send)==-EIO && s.level[RG_MD4]==5);
    result=0;
    assert(!rg_request(&s,RG_MD4,0,send) && last==0x20003);
    assert(!rg_request(&s,RG_MD5,0,send) && last==0x103);
    assert(!rg_request(&s,RG_NR_PA,3,send) && last==0x804000a);
    assert(!rg_request(&s,RG_LTE_PA,2,send) && last==0x603000a);
    result=1;
    assert(rg_request(&s,RG_LTE_PA,0,send)==-EIO && s.level[RG_LTE_PA]==2);
    result=0;
    assert(!rg_request(&s,RG_LTE_PA,0,send) && last==0x3000a);
    assert(!rg_request(&s,RG_NR_PA,0,send) && last==0x4000a);
}
""")
