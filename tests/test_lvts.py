import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

from firmware import lvts


class Lvts(unittest.TestCase):
    cell = bytes.fromhex("0180028003800480 01020334 0580068007800880 "
                         "040506ab 09800a800b80ffff 070809cd")
    edata = list(range(0x8001, 0x800c))
    msr = [0x14000] * 4 + [0x14001] * 4 + [0x13fff] * 3

    def run_cli(self, **changes):
        frame = dict(e_data1=self.cell.hex(), edata=self.edata, msr=self.msr)
        frame.update(changes)
        return subprocess.run([sys.executable, "-B", "-m", "firmware.lvts"],
                              input=json.dumps(frame), capture_output=True, text=True)

    def test_driver_frame(self):
        from tests.test_pmif import Snapshot

        expected = lvts.temperatures(self.cell, self.edata, self.msr)
        Snapshot().run_c(r"""
#include <assert.h>
#include <string.h>
#define __iomem
#define readl(addr) (*(const unsigned *)(addr))
#include "soc.h"

int main(void)
{
    unsigned char cell[] = { CELL };
    struct rg_lvts frame = { { EDATA }, { MSR } };
    const int expected[] = { TEMPS };
    struct rg_lvts_cal cal;
    int temp = -1;

    assert(rg_lvts_parse(cell, sizeof(cell) - 1, &cal) == -EINVAL);
    assert(rg_lvts_parse(cell, sizeof(cell) + 1, &cal) == -EINVAL);
    assert(!rg_lvts_parse(cell, sizeof(cell), &cal));
    unsigned char tag[804] = {200};
    memcpy(tag + 484, cell, sizeof(cell));
    assert(rg_lvts_from_tag(tag, 803, 480, 36, &cal) == -EINVAL);
    assert(rg_lvts_from_tag(tag, 804, 484, 36, &cal) == -EINVAL);
    assert(rg_lvts_from_tag(tag, 804, 480, 40, &cal) == -EINVAL);
    tag[3] = 1;
    assert(rg_lvts_from_tag(tag, 804, 480, 36, &cal) == -EINVAL);
    tag[3] = 0;
    memset(tag + 484, 0xee, 4);
    assert(rg_lvts_from_tag(tag, 804, 480, 36, &cal) == -ENODATA);
    memcpy(tag + 484, cell, sizeof(cell));
    assert(!rg_lvts_from_tag(tag, 804, 480, 36, &cal));
    for (unsigned i = 0; i < 11; i++) {
        assert(!rg_lvts_temperature(&cal, &frame, i, &temp));
        assert(temp == expected[i]);
    }
    assert(!rg_lvts_temperature(&cal, &frame, RG_LVTS_MAX, &temp));
    assert(temp == PEAK);
    assert(rg_lvts_temperature(&cal, &frame, RG_LVTS_MAX + 1, &temp) == -EINVAL);
    temp = -1;
    frame.edata[10]++;
    assert(rg_lvts_temperature(&cal, &frame, RG_LVTS_MAX, &temp) == -ENODATA);
    assert(rg_lvts_temperature(&cal, &frame, 0, &temp) == -ENODATA);
    frame.edata[10]--;
    frame.msr[10] = 0x4000;
    assert(rg_lvts_temperature(&cal, &frame, 0, &temp) == -ENODATA);
    frame.msr[10] = 0x1fffe;
    assert(rg_lvts_temperature(&cal, &frame, 0, &temp) == -ERANGE);
    assert(temp == -1);
    cell[32] = cell[33] = cell[34] = 0;
    assert(rg_lvts_parse(cell, sizeof(cell), &cal) == -ENODATA);
}
""".replace("CELL", ", ".join(map(str, self.cell)))
            .replace("EDATA", ", ".join(map(str, self.edata)))
            .replace("MSR", ", ".join(map(str, self.msr)))
            .replace("TEMPS", ", ".join(map(str, expected)))
            .replace("PEAK", str(max(expected))))

    def test_frame(self):
        cal = lvts.parse_efuse(self.cell)
        self.assertEqual(cal.golden_half_c, 52)
        self.assertEqual(cal.count_r, tuple(self.edata))
        self.assertEqual(cal.count_rc, (0x030201, 0x060504, 0x090807))
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {
            "sensor_mC": [26000] * 4 + [25984] * 4 + [26015] * 3,
            "max_mC": 26015,
        })

    def test_calibrated_lab_capture(self):
        frame = json.dumps({"edata": self.edata, "msr": self.msr})
        with tempfile.TemporaryDirectory() as tmp:
            cell = Path(tmp) / "data1"
            cell.write_bytes(self.cell)

            def run(data):
                return subprocess.run([sys.executable, "-B", "-m", "firmware.lvts",
                                       "--efuse", cell], input=data, capture_output=True, text=True)

            proc = run(frame)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["max_mC"], 26015)
            for prefix in ('{"edata":[],', '{"e_data1":"00",', " " * 2049 + "{"):
                proc = run(prefix + frame[1:])
                self.assertEqual((proc.returncode, proc.stdout), (1, ""))
            cell.write_bytes(self.cell[:-1])
            self.assertEqual(run(frame).returncode, 1)
            cell.write_bytes(self.cell + b"x")
            self.assertEqual(run(frame).returncode, 1)

    def test_bad_cell(self):
        default = bytes.fromhex("b888" * 4 + "be0a0032" + "b888" * 4 +
                                "be0a0000" + "b888" * 3 + "0000be0a0000")
        for cell in (default, bytes(36), b"\xff" * 36, self.cell[:-1], self.cell + b"x",
                     b"\xee" * 4 + self.cell[4:]):
            with self.assertRaises(ValueError):
                lvts.parse_efuse(cell)
        for start, width in ((11, 1), (28, 2), (20, 3)):
            for fill in (0, 255):
                cell = bytearray(self.cell)
                cell[start:start + width] = bytes([fill]) * width
                with self.assertRaises(ValueError):
                    lvts.parse_efuse(bytes(cell))

    def test_no_partial_result(self):
        for change in (dict(e_data1=None), dict(edata=self.edata[::-1]),
                       dict(msr=self.msr[:-1]), dict(msr=self.msr[:-1] + [0x4000])):
            proc = self.run_cli(**change)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stdout, "")
            self.assertIn("LVTS:", proc.stderr)

    def test_invalid_measurements(self):
        for word in (0x10000, 0x10001, 0x1ffff, 0x1fffe, -1, 0x100014000, True, 81920.0):
            with self.assertRaises(ValueError):
                lvts.temperatures(self.cell, self.edata, [word] + self.msr[1:])


class V5Measurement(unittest.TestCase):
    def test_idle_only_and_cleanup(self):
        from tests.test_pmif import Snapshot

        Snapshot().run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define __iomem
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(a[0]))
#define readl(a) (*(unsigned *)(a))
#define udelay(n) assert((n)==5 || (n)==1)
#define usleep_range(a,b) assert((a)<(b))
#include "soc.h"
static uint32_t ram[2][1024];
static void *banks[] = {ram[0], ram[1]};
static unsigned writes, commands, wrong_id, bad_gate, gated_off[3], tc_writes[3];
static void store(unsigned val, void *addr)
{
    unsigned index, off;
    if ((uintptr_t)addr >= (uintptr_t)banks[1]) {
        index=0;
        off=(uintptr_t)addr-(uintptr_t)banks[1];
    } else {
        off=(uintptr_t)addr-(uintptr_t)banks[0];
        index=1+(off/256);
        off%=256;
    }
    assert(index<3 && !(off%4));
    tc_writes[index]++;
    if (off==0xe4 && val==0) gated_off[index]++;
    if (off==0xe4 && val==1 && bad_gate==index+1) val=2;
    assert(off==0 || off==4 || off==8 || off==0x38 || off==0x40 ||
           off==0x48 || off==0x50 || (off>=0x54 && off<=0x60) || off==0xe4);
    if (off==0x50) {
        commands++;
        if (val==0xc103ffff) val=0xc003ffff;
        if (val==0xc502fc00)
            readl((char *)addr-4)=(wrong_id==index+1 ? 0x98 : 0x81+index);
    }
    readl(addr)=val;
    writes++;
}
#define writel(v,a) store(v,a)
#include "lvts-v5.h"

static void init(void)
{
    memset(ram,0,sizeof(ram));
    memset(gated_off,0,sizeof(gated_off));
    memset(tc_writes,0,sizeof(tc_writes));
    commands=writes=wrong_id=bad_gate=0;
    for(unsigned i=0;i<3;i++) readl(rg_tc(banks,i)+0x40)=0x03020100;
}
int main(void)
{
    struct rg_lvts_cal cal={.golden=50};
    struct rg_lvts combined={0}, sample={0};
    struct rg_tc_owned owned={0};
    unsigned seen=0;
    init();
    assert(rg_tc_start(banks,&cal,&owned)==-EINVAL && !writes);
    for (unsigned i=0;i<11;i++) cal.r[i]=35200+i;
    for(unsigned i=0;i<11;i++) {
        sample.edata[i]=cal.r[i];
        sample.msr[i]=i<4 ? 0x13f50:0x3f50;
    }
    assert(rg_tc_accumulate(&cal,&combined,&sample,&seen)==-ENODATA && seen==15);
    for(unsigned i=0;i<11;i++) sample.msr[i]^=0x10000;
    assert(!rg_tc_accumulate(&cal,&combined,&sample,&seen) && seen==0x7ff);
    seen=0;
    assert(rg_tc_accumulate(&cal,&combined,&sample,&seen)==-ENODATA && seen==0x7f0);
    sample.edata[1]++;
    assert(rg_tc_accumulate(&cal,&combined,&sample,&seen)==-EAGAIN);
    sample.edata[1]--;
    sample.msr[4]=0x1ffff;
    assert(rg_tc_accumulate(&cal,&combined,&sample,&seen)==-ERANGE);
    unsigned offsets[]={0,4,8,12,0x38,0x3c,0x40,0x48,0x54,0x90,0xc0,0xcc,0xe4};
    for (unsigned tc=0;tc<3;tc++) {
        for (unsigned j=0;j<ARRAY_SIZE(offsets);j++) {
            init();
            readl(rg_tc(banks,tc)+offsets[j])=0x10000;
            assert(rg_tc_start(banks,&cal,&owned)==-EBUSY && !writes && !owned.clocked);
        }
        init();
        wrong_id=tc+1;
        assert(rg_tc_start(banks,&cal,&owned)==-ENODEV && owned.started==tc+1);
        assert(!rg_tc_stop(banks,&owned));
        owned=(struct rg_tc_owned){0};

        init();
        bad_gate=tc+1;
        assert(rg_tc_start(banks,&cal,&owned)==-EIO);
        assert(owned.clocked==tc+1 && owned.started==tc);
        assert(!rg_tc_stop(banks,&owned));
        assert(tc_writes[tc]==2 && !readl(rg_tc(banks,tc)+0xe4));
        for (unsigned i=0;i<3;i++) {
            assert(gated_off[i]==(i<=tc));
            if (i>tc) assert(!tc_writes[i]);
        }
        owned=(struct rg_tc_owned){0};
    }
    init();
    void *previous = rg_tc(banks,0);
    readl(previous)=0x200;
    readl(previous+0x3c)=0x481;
    readl(previous+0x4c)=0x81;
    readl(previous+0x50)=0xc103ffff;
    readl(previous+0x90)=0x13f40;
    assert(rg_tc_start(banks,&cal,&owned)==-ETIMEDOUT && owned.clocked==1 && !owned.started);
    assert(!rg_tc_stop(banks,&owned) && !commands);
    assert(!readl(previous+0xe4) && tc_writes[0]==2 && !tc_writes[1] && !tc_writes[2]);
    init();
    owned=(struct rg_tc_owned){0};
    assert(!rg_tc_start(banks,&cal,&owned) && owned.started==3 && commands==36);
    for(unsigned i=0;i<3;i++) {
        void *b=rg_tc(banks,i);
        assert(readl(b)==(i==2 ? 0x207 : 0x20f));
        assert(readl(b+0x40)==0x13121110 && readl(b+0x38)==0x492);
        for (unsigned j=0;j<4;j++)
            assert(readl(b+0x54+j*4)==(i==2 && j==3 ? 0 : cal.r[4*i+j]));
    }
    assert(!rg_tc_stop(banks,&owned) && commands==39);
    for (unsigned i=0;i<3;i++) assert(!rg_tc_idle(rg_tc(banks,i),i));
}
""")
