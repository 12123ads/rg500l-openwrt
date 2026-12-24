import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from firmware import cpupm


def sample():
    data = bytearray(0x120)
    for offset, value in ((0, 0x800004b0), (4, 800), (8, 0x10320),
                          (0x84, 1), (0x88, 1), (0x8c, 3), (0x110, 12)):
        data[offset:offset + 4] = value.to_bytes(4, "little")
    return data


def frame(n):
    lines = ["policy 0 1 2 3 | 1200000 800000 | 800000 | 1000000"]
    for cpu in range(4):
        for i, name in enumerate(("WFI", "cpuoff_l", "clusteroff_l", "mcusysoff")):
            lines.append(f"idle cpu{cpu}/cpuidle/state{i} {name} {n} {100 * n}")
    return [*lines, "end"]


class CpuPower(unittest.TestCase):
    def test_records(self):
        for offset, value in ((0, 0), (4, 1300), (0x84, 0), (0x88, 2),
                              (0x88, 32), (0x8c, 1), (0x8c, 2)):
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                data = sample()
                data[offset:offset + 4] = value.to_bytes(4, "little")
                cpupm.registers(data)
        with self.assertRaises(ValueError):
            cpupm.registers(sample()[:-1])
        data = sample()
        for i in range(32):
            data[i*4:i*4+4] = (2000 - i).to_bytes(4, "little")
        self.assertEqual(cpupm.registers(data)["table_khz"][-1], 1969000)

    def test_compact_snapshot(self):
        raw = sample()
        words = [int.from_bytes(raw[i:i + 4], "little")
                 for i in (*range(0, 128, 4), 0x84, 0x88, 0x8c, 0x110)]
        compact = " ".join(map(str, words)).encode()
        self.assertEqual(cpupm.snapshot(compact), cpupm.registers(raw))
        for bad in (compact + b" 0", compact.rsplit(b" ", 1)[0],
                    compact.replace(b" 12", b" -1"), compact.replace(b" 12", b" 4294967296")):
            with self.assertRaises(ValueError):
                cpupm.snapshot(bad)

    def test_idle_residency(self):
        def wfi(n):
            return [line for line in frame(n) if not line.startswith("idle ") or "state0" in line]
        records = cpupm.replay(wfi(1) + wfi(2))
        self.assertEqual(records[1]["idle_states"], 4)
        self.assertFalse(records[1]["deep_residency_observed"])
        self.assertTrue(cpupm.replay(frame(1) + frame(2))[1]["deep_residency_observed"])
        for changed in (wfi(2), [frame(2)[0], "end"]):
            with self.assertRaises(ValueError):
                cpupm.replay(frame(1) + changed)

    def test_policy_observations(self):
        low = [frame(1)[0], "end"]
        high = [low[0].replace("800000 | 1000000", "1200000 | 1200000"), "end"]
        relaxed = [low[0].replace("1000000", "1200000"), "end"]
        policies = [r["policy"] for r in cpupm.replay(high + low + high + relaxed + low + relaxed)]
        self.assertTrue(policies[1]["fell_under_new_cap"])
        self.assertTrue(policies[2]["rose_above_prior_cap"])
        self.assertTrue(policies[3]["current_changed"])
        self.assertFalse(policies[3]["fell_under_new_cap"])
        self.assertFalse(policies[4]["fell_under_new_cap"])
        self.assertFalse(policies[5]["rose_above_prior_cap"])
        self.assertFalse(policies[5]["current_changed"])

    def test_discontinuous_capture(self):
        missing = ["policy ? | ? | ? | ?", *frame(2)[1:]]
        for lines in ([frame(1)[0], "end"] + frame(2), frame(1) + missing + frame(3),
                      missing + frame(3), frame(1) + [s.replace("1200000", "1300000")
                                                      for s in frame(2)],
                      [frame(1)[0].replace("1000000", "1_000_000"), "end"]):
            with self.assertRaises(ValueError):
                cpupm.replay(lines)

    def test_limit_preserves_existing_ceiling(self):
        values = [1500000, 1200000, 800000]
        result = cpupm.simulate_limit(values, 900000, 1300000)
        self.assertEqual(result["released_khz"], 1200000)
        for cap in (799999, 1200000, 1500000):
            with self.assertRaises(ValueError):
                cpupm.simulate_limit(values, cap, 1300000)

    def test_invalid_replay(self):
        lines = frame(2)
        for bad in (lines[:-1], lines + frame(1), lines[:2] + lines[3:],
                    [lines[0].replace("2 3", "2"), "end"],
                    [lines[0].replace("1000000", "700000"), "end"],
                    [lines[0], lines[1].replace("WFI", "cpuoff_l"), *lines[2:]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cpupm.replay(bad)
        with self.assertRaises(ValueError):
            cpupm.replay(lines, [1200000])
        idle = cpupm.replay(["policy ? | ? | ? | ?", *lines[1:]])
        self.assertIsNone(idle[0]["policy"])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / ".config"
            config.write_text(Path("firmware/target/config-6.18").read_text())
            dtb = root / "board.dtb"
            raw = root / "raw"
            raw.write_bytes(sample())
            power = root / "power"
            power.write_text("\n".join(frame(1) + frame(3)))

            def run(extra="", source_flag="--registers", options=()):
                source = '/dts-v1/;\n/include/ "mt6890.dtsi"\n' + extra
                subprocess.run(["dtc", "-q", "-q", "-i", "kernel", "-o", str(dtb), "-"],
                               input=source, text=True, check=True)
                return subprocess.run([sys.executable, "-B", "-m", "firmware.cpupm",
                                       root, dtb, source_flag, raw, "--power", power, *options],
                                      capture_output=True, text=True)

            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["registers"]["nominal_khz"], 800000)
            self.assertEqual(report["frames"][1]["idle_delta"]["cpu3/cpuidle/state3"],
                             {"entries": 2, "time_us": 200})
            options = ("--simulate-limit-khz", "1000000")
            self.assertEqual(run(options=options).returncode, 1)
            power.write_text(frame(1)[0].replace("1000000", "1200000") + "\nend\n")
            result = run(options=options)
            self.assertEqual(result.returncode, 0, result.stderr)
            modeled = json.loads(result.stdout)
            cycle = modeled["simulated_max_demand"]
            self.assertEqual([cycle[k] for k in ("before_khz", "limited_khz", "released_khz")],
                             [1200000, 800000, 1200000])
            self.assertEqual(modeled["frames"][0]["policy"]["current_khz"], 800000)
            self.assertIn("physical_frequency", modeled["unverified"])
            for change, key in (
                ("&{/cpus/cpu@002} { performance-domains = <4 1>; };", "performance-domains"),
                ("&{/cpus/idle-states/cpuoff_l} { arm,psci-suspend-param = <0>; };",
                 "psci-suspend-param"),
            ):
                result = run(change)
                self.assertEqual(result.returncode, 1)
                self.assertIn(key, result.stderr)
            raw.write_text("1200 800 " + "800 " * 30 + "1 1 3 12\n")
            compact = run(source_flag="--snapshot")
            self.assertEqual(compact.returncode, 0, compact.stderr)
            self.assertEqual(json.loads(compact.stdout)["registers"], report["registers"])
            config.write_text(config.read_text().replace(
                "# CONFIG_ARM_MEDIATEK_CPUFREQ_HW is not set", "CONFIG_ARM_MEDIATEK_CPUFREQ_HW=y"))
            self.assertIn("must be disabled", run().stderr)


class Controller(unittest.TestCase):
    def test_shared_domain_limits(self):
        from tests.test_pmif import Snapshot
        Snapshot().run_c(r"""
#include <assert.h>
#define __iomem
#define readl(p) (*(unsigned *)(p))
static unsigned regs[0x120 / 4], writes, refuse_index;
static void write_index(unsigned v, void *p) {
    assert(p==regs+0x88/4 || p==regs+0x84/4);
    writes++;
    if (p!=regs+0x88/4 || !refuse_index)
        *(unsigned *)p=v;
}
#define writel write_index
#include "frequency.h"
int main(void)
{
    unsigned frequencies[] = {2000,1916,1833,1750,1666,1500,1387,1275,
                              1134,1060,937,820,768,684,600,500,500};
    assert(RG_LEVELS==16 && !rg_table_ok(regs));
    for(unsigned i=0;i<=16;i++) regs[i]=frequencies[i];
    assert(rg_table_ok(regs));
    for(unsigned i=0;i<=16;i++){
        regs[i]++;
        assert(!rg_table_ok(regs));
        regs[i]--;
    }
    assert(rg_select(regs,0)==-EHOSTDOWN);
    regs[0x84/4]=1;
    for(unsigned i=0;i<3;i++){
        regs[0x8c/4]=i;
        assert(rg_select(regs,0)==-EHOSTDOWN && !writes);
    }
    regs[0x8c/4]=3;
    assert(rg_select(regs,16)==-EINVAL && !writes);
    regs[0]=2200;
    assert(rg_select(regs,0)==-EHOSTDOWN && !writes);
    regs[0]=2000;
    for(unsigned i=0;i<16;i++) {
        assert(!rg_select(regs,i));
        assert(regs[0x88/4]==i && writes==i+1);
    }
    struct rg_freq_state power;
    assert(rg_freq_capture(regs,&power)==-EBUSY);
    regs[0x84/4]=0;
    regs[0x88/4]=16;
    assert(rg_freq_capture(regs,&power)==-EINVAL);
    regs[0x88/4]=7;
    assert(!rg_freq_capture(regs,&power));
    regs[0x84/4]=1;
    regs[0x8c/4]=1;
    assert(!rg_freq_restore(regs,&power) && !regs[0x84/4] && regs[0x88/4]==7);
    regs[0x84/4]=1;
    regs[0x8c/4]=3;
    assert(!rg_select(regs,15));
    assert(!rg_freq_restore(regs,&power) && !regs[0x84/4] && regs[0x88/4]==7);
    regs[0x84/4]=1;
    assert(!rg_select(regs,15));
    refuse_index=1;
    assert(rg_freq_restore(regs,&power)==-EIO && !regs[0x84/4]);
    assert(!rg_limit(0,0,94999));
    assert(rg_limit(0,0,95000));
    assert(rg_limit(1,0,93000));
    assert(!rg_limit(1,0,92999));
    assert(rg_limit(0,-ENODATA,0));
    assert(rg_limit(0,0,-274000));
}
""")
