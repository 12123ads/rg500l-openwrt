"""Run the real LuCI getLEDs rpcd code over an isolated sysfs tree."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
LUCI = TARGET / "usr/share/rpcd/ucode/luci"


class LuCiLeds(unittest.TestCase):
    def test_all_registered_lamps_are_returned(self):
        with tempfile.TemporaryDirectory(prefix="leds-", dir=ROOT / "work") as tmp:
            root = Path(tmp)
            leds = root / "leds"
            lamps = {
                "sim": (1, 1, "[none] timer"), "voice": (1, 0, "[none] timer"),
                "wifi_mesh": (1, 0, "none [timer]"), "net_mode": (1, 0, "[none] timer"),
                "air_plane": (255, 0, "[none] timer"), "net_status": (255, 255, "[none] timer"),
                "system": (255, 255, "[none] timer"),
            }
            for name, (maximum, level, trigger) in lamps.items():
                node = leds / f"5g_evb_{name}"
                node.mkdir(parents=True)
                (node / "max_brightness").write_text(f"{maximum}\n")
                (node / "brightness").write_text(f"{level}\n")
                (node / "trigger").write_text(trigger + "\n")
            source = LUCI.read_text().replace("/sys/class/leds", str(leds))
            marker = "return { luci: methods };"
            self.assertIn(marker, source)
            source = source.rsplit(marker, 1)[0] + \
                'print(sprintf("%J\\n", methods.getLEDs.call()));\n'
            script = root / "get.uc"
            script.write_text(source)
            cmd = ["qemu-aarch64", "-L", str(TARGET), "-E",
                   f"LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib",
                   TARGET / "usr/bin/ucode", "-L", TARGET / "usr/lib/ucode/*.so",
                   "-L", TARGET / "usr/share/ucode", script]
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 check=True, timeout=15).stdout
            data = json.loads(out)
            self.assertEqual(set(data), {f"5g_evb_{name}" for name in lamps})
            self.assertEqual(data["5g_evb_net_status"]["max_brightness"], 255)
            self.assertEqual(data["5g_evb_net_status"]["brightness"], 255)
            self.assertEqual(data["5g_evb_system"]["active_trigger"], "none")
            self.assertEqual(data["5g_evb_wifi_mesh"]["active_trigger"], "timer")
