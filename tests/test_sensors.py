import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path("firmware/packages/rg500l-modem/files/usr/libexec/rg500l/sensors")


class Sensors(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.command = SCRIPT.read_text().replace("sys=/sys", "sys=.")

    def put(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"{value}\n")
        return file

    def sample(self, *args):
        result = subprocess.run(["sh", "-c", self.command, "sensors", *args],
                                cwd=self.root, capture_output=True, text=True, check=True)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_zones(self):
        for index, (name, value) in enumerate([
                ("md_rf", 77000), ("soc_max", 51000), ("pmic", -100),
                ("soc_dram_ntc", 0), ("rf_ntc", -274000),
                ("nrpa_ntc", "0x5"), ("ltepa_ntc", "1,2"),
                ("pmic_vcore", 41000), ("pmic_vproc", 99999999999999)]):
            zone = f"class/thermal/thermal_zone{index}/"
            self.put(zone + "type", name)
            self.put(zone + "temp", value)
        self.assertEqual(self.sample(), dict(soc_mc=51000, pmic_mc=-100,
                                             board_mc=0, pmic_vcore_mc=41000))

    def test_named_lvts_inputs(self):
        names = ("cpu_little0", "cpu_little1", "cpu_little2", "cpu_little3", "gpu0",
                 "gpu1", "dramc", "mmsys", "md_5g", "md_4g", "md_3g")
        for i, name in enumerate(names):
            zone = f"class/thermal/thermal_zone{i}/"
            self.put(zone + "type", name)
            self.put(zone + "temp", 28100 + i)
        self.assertEqual(self.sample(), {name + "_mc": 28100+i for i,name in enumerate(names)})

    def test_supply(self):
        path = "bus/iio/devices/iio:device7/in_voltage"
        self.put(path + "0_BATADC_raw", 3800)
        self.put("class/power_supply/usb/type", "USB")
        self.put("class/power_supply/usb/voltage_now", 5000000)
        self.assertEqual(self.sample(), {})
        self.put("class/power_supply/bat/type", "Battery")
        self.put("class/power_supply/bat/voltage_now", 3685500)
        self.put(path + "1_VSYSNS_input", 3900000)
        self.assertEqual(self.sample(), dict(voltage_mv=3686))
        self.put(path + "0_BATADC_input", 3900)
        self.assertEqual(self.sample(), dict(voltage_mv=3900))
        self.put(path + "1_VSYSNS_input", 4010)
        self.assertEqual(self.sample(), dict(voltage_mv=4010))

    def test_binding_and_clock(self):
        node = "bus/platform/devices/rtc/"
        self.put(node + "of_node/compatible", "mediatek,mt6330-rtc\0")
        self.put("class/rtc/rtc0/since_epoch", 1700000000)
        state = self.sample("--diagnose")
        self.assertEqual(state["rtc"], "unbound")
        self.assertNotIn("rtc_epoch", state)
        (self.root / node / "driver").symlink_to(".")
        (self.root / "class/rtc/rtc0/device").symlink_to((self.root / node).resolve())
        state = self.sample("--diagnose")
        self.assertEqual(state["rtc"], "bound")
        self.assertEqual(state["rtc_epoch"], 1700000000)
        self.assertEqual(state["mt6330"], "absent")
        self.put("class/rtc/rtc0/since_epoch", "invalid")
        state = self.sample("--diagnose")
        self.assertTrue(state["rtc_error"])
        self.assertNotIn("rtc_epoch", state)
