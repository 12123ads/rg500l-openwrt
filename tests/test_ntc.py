import unittest

from firmware import ntc


class BoardTemperature(unittest.TestCase):
    def test_four_board_probes(self):
        for channel in range(1, 5):
            with self.subTest(channel=channel):
                lut = ntc.table(channel)
                for ohms, expected in ((4397119, -40000), (357012, 0), (100000, 25000),
                                       (5384, 100000), (2522, 125000)):
                    self.assertEqual(ntc.temperature(lut, ohms), expected)
                for ohms in (0, -1, 2521, 4397120, None, True):
                    with self.assertRaises(ValueError):
                        ntc.temperature(lut, ohms)

    def test_calibrated_tia(self):
        for selector, expected in enumerate((94587, 28400, 375391)):
            word = (selector << 16) | 0xc000
            self.assertEqual(ntc.tia_resistance(word, (20, 1, 0)), expected)
        for word in (0, 0x4000, 0x3c000, 0x8000, 0xffff, -1, 1 << 32):
            with self.assertRaises(ValueError):
                ntc.tia_resistance(word, (20, 1, 0))
        for values in ([], [0, 0, 0], [255, 255, 255], [1, 256, 1], [1, 0, -1]):
            with self.assertRaises(ValueError):
                ntc.tia_resistance(0xc000, values)

    def test_snapshot_fault_isolation(self):
        words = [0xc000, None, 0x8000, 0x1c000]
        values = ntc.snapshot(words, [20, 1, 0])
        self.assertEqual(values["soc_dram_ntc"], (94587, ntc.temperature(ntc.table(1), 94587)))
        self.assertEqual(values["nrpa_ntc"], "no sample")
        self.assertIn("short", values["ltepa_ntc"])
        self.assertEqual(values["rf_ntc"][0], 28400)
        invalid = ntc.snapshot([0xc000] * 4, [255] * 3)
        for zone in ntc.ZONES:
            self.assertIn("calibration", invalid[zone])
        with self.assertRaises(ValueError):
            ntc.snapshot(words[:3], [20, 1, 0])

    def test_between_nominal_points(self):
        self.assertEqual(ntc.temperature([(10, 3000), (30, 1000)], 15), 2500)
        with self.assertRaises(ValueError):
            ntc.table(5)


class DriverConversion(unittest.TestCase):
    def test_same_lookups_and_electrical_faults(self):
        from tests.test_pmif import Snapshot
        one = ntc.table(1)
        cells = ",".join(f"{temp},{ohms}" for ohms, temp in reversed(one))
        Snapshot().run_c(r"""
#include <assert.h>
#include "ntc.h"
int main(void)
{
    unsigned words[] = {CELLS};
    unsigned count = sizeof(words)/sizeof(*words);
    unsigned trim[] = {9,144,14}, bad[] = {255,255,255};
    unsigned values[] = {50302,50135,49618,50379}, oms[] = {81225,83284,89362,80488};
    int mc[] = {29464,28917,27403,29661};
    unsigned ohms;
    int t;
    assert(!rg_ntc_table(words,count));
    for(unsigned i=0;i<4;i++){
        assert(!rg_tia_ohms(values[i],trim,&ohms) && ohms==oms[i]);
        assert(!rg_ntc_mc(words,count,ohms,&t) && t==mc[i]);
    }
    assert(rg_tia_ohms(0,trim,&ohms)==-ENODATA);
    assert(rg_tia_ohms(0x38001,trim,&ohms)==-EINVAL);
    assert(rg_tia_ohms(0x8000,trim,&ohms)==-ERANGE);
    assert(rg_tia_ohms(0xffff,trim,&ohms)==-ERANGE);
    assert(rg_tia_ohms(values[0],bad,&ohms)==-EINVAL);
    assert(rg_ntc_mc(words,count,1,&t)==-ERANGE);
    assert(rg_ntc_mc(words,count,words[1]+1,&t)==-ERANGE);
    words[1]=words[3];
    assert(rg_ntc_table(words,count)==-EINVAL);
}
""".replace("CELLS",cells))
