import subprocess
import unittest
from pathlib import Path

POWER = Path(__file__).resolve().parents[1] / "firmware/packages/rg500l-modem/files/usr/libexec/rg500l/power"


def replay(records):
    return subprocess.run([POWER, "replay"], input=records, text=True,
                          capture_output=True, check=True).stdout


class CpuPolicy(unittest.TestCase):
    def test_trip_and_feedback(self):
        out = replay("""zone md_5g 105000 105000 2000
cooler md_5g mutt 1 3
zone md_rf 105000 117000 2000
end
zone md_5g ? 105000 2000
cooler md_5g mutt ? 3
zone md_rf 117000 117000 2000
end
zone md_5g 104000 105000 2000
cooler md_5g mutt 0 3
zone md_rf 115500 117000 2000
end
zone md_5g 102999 105000 2000
cooler md_5g mutt 0 3
zone md_rf 114999 117000 2000
end
""")
        for line in ("md_5g mutt state=1", "md_5g invalid-sample",
                     "mutt feedback-unavailable", "md_5g temp_mc=104000 hysteresis-unknown",
                     "md_rf temp_mc=105000 below-trip",
                     "md_rf temp_mc=115500 above-trip", "md_rf temp_mc=114999 below-trip",
                     "md_5g temp_mc=102999 below-trip"):
            self.assertIn(line, out)

    def test_policy_idle(self):
        out = replay("""policy 0 1 2 3 | 1200000 800000 | 1200000 | 900000
idle cpu0/cpuidle/state1 C1 8 901
end
policy 0 1 2 3 | 1200000 800000 | 1200000 | 1200000
idle cpu0/cpuidle/state1 C1 10 1100
end
policy 0 1 | 800000 | 800000 | 800000
idle cpu0/cpuidle/state1 C1 0 0
end
""")
        self.assertIn("ceiling_khz=800000 above-limit", out)
        self.assertIn("ceiling_khz=1200000 within-limit", out)
        self.assertIn("cpu unavailable", out)
        self.assertIn("entries_delta=2 time_delta_us=199", out)
        self.assertEqual(out.count("entries_delta"), 1)

    def test_dvfs_start(self):
        import tempfile
        root = Path(__file__).resolve().parents[1]
        driver = (root / "kernel/src/drivers/soc/mediatek/mtk-dvfsrc-mt6890.c").read_text()
        start = driver.index("static int __init mt6890_dvfsrc_start")
        stop = driver.index("late_initcall_sync", start)
        source = r"""
#include <assert.h>
#include <errno.h>
#define __init
#define CONFIG_RG500L_THERMAL 1
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define DVFSRC_SW_REQ 12
#define dvfsrc_base 0
struct arm_smccc_res { unsigned long a0; };
static unsigned int dvfsrc_inited, failure, calls, writes, request, drop, registered;
static int rg500l_cpufreq_register(void) {
    assert(dvfsrc_inited && !failure && !drop && request==0xffffffaf);
    registered++;
    return 0;
}
#define arm_smccc_smc(a,b,c,d,e,f,g,h,res) do { calls++; (res)->a0=failure; } while(0)
static unsigned int readl(int addr) { assert(addr==12); return request; }
static void writel(unsigned int v, int addr) {
    assert(addr==12); writes++; if (!drop) request=v;
}
""" + driver[start:stop] + r"""
int main(void) {
    request=0xffffffff;
    assert(mt6890_dvfsrc_start()==0 && !calls && !writes);
    dvfsrc_inited=1; failure=1;
    assert(mt6890_dvfsrc_start()==-EIO && calls==1 && !writes);
    failure=0; drop=1;
    assert(mt6890_dvfsrc_start()==-EIO && writes==1);
    drop=0;
    assert(mt6890_dvfsrc_start()==0 && writes==2 && request==0xffffffaf && registered==1);
}
"""
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            exe = Path(tmp) / "start"
            subprocess.run(["cc", "-x", "c", "-", "-o", exe], input=source,
                           text=True, check=True, env={"PATH": "/usr/bin", "TMPDIR": tmp})
            subprocess.run([exe], check=True)
