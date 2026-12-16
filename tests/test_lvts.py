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
