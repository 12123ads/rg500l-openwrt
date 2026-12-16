import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from firmware import WORK
from firmware.pmif import adc


def calibration(slope=0):
    return bytes([0, 0x40 | 50, slope, 64, 6, 64, 6, 64, 6, 64, 6, 0])


class Auxadc(unittest.TestCase):
    def test_channels_and_signed_trim(self):
        inputs = {k: 0x8000 + 1550 for k in adc.FACTORS}
        self.assertEqual(adc.decode(inputs, calibration(9)),
                         dict(pmic_mc=29329, pmic_vcore_mc=29660, pmic_vproc_mc=29660, pmic_vgpu_mc=29660))
        self.assertEqual(adc.decode(inputs, calibration(137)),
                         dict(pmic_mc=47315, pmic_vcore_mc=44303, pmic_vproc_mc=44303, pmic_vgpu_mc=44303))
        self.assertEqual(adc.decode({"batadc": 0xc000}), {"batadc_mv": 2700})
        for index, channel in enumerate(adc.FACTORS):
            data = bytearray(calibration())
            data[3+2*index] = 0
            data[4+2*index] = 0
            with self.assertRaisesRegex(ValueError, "channel calibration"):
                adc.decode({channel: 0x8640}, bytes(data))
            self.assertEqual(list(adc.decode({channel: 0x8640}, calibration(126)).values()), [25000])

    def test_no_fallback_or_rail_saturation(self):
        for data in (None, b"", calibration()[:-1], bytes(12), b"\xff" * 12):
            with self.assertRaises(ValueError):
                adc.decode({"chip": 0x8640}, data)
        for raw in (-1, 0, 1600, 0x8000, 0x8fff, 0x8001, 65536, True, "1550"):
            with self.assertRaises(ValueError):
                adc.decode({"vcore": raw}, calibration())
        for data in ({}, {"batadc": 0xffff}, {"batadc": 0x8002}, {"unknown": 0xc000}):
            with self.assertRaises(ValueError):
                adc.decode(data)

    def test_invalid_reference_cannot_match_nearby_sample(self):
        for reference, sample in ((1, 3), (2, 3), (4095, 4094)):
            cell = bytearray(calibration())
            cell[3:5] = reference.to_bytes(2, "little")
            with self.assertRaisesRegex(ValueError, "channel calibration"):
                adc.decode({"chip": 0x8000 | sample}, bytes(cell))

    def test_cli(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            path = Path(folder) / "cell"
            path.write_bytes(calibration())
            cmd = [sys.executable, "-B", "-m", "firmware.pmif.adc", "--efuse", path]
            data = subprocess.check_output(cmd, input=b'{"chip":34368}')
            self.assertEqual(json.loads(data), {"pmic_mc": 25000})
            for raw in (b'{"chip":34368,"chip":34368}', b'{"chip":0}', b' ' * 1025):
                result = subprocess.run(cmd, input=raw, capture_output=True)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b'')
