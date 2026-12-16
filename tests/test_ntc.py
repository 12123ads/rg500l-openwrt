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
