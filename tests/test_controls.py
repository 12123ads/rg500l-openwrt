import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ETC = ROOT / "firmware/files/etc"


class Controls(unittest.TestCase):
    def test_tree(self):
        source = (ROOT / "kernel/rg500l.dts").read_text()
        if '"controls.dtsi"' not in source:
            source += '\n/include/ "controls.dtsi"\n'
        tree = subprocess.check_output(
            ["dtc", "-q", "-q", "-q", "-I", "dts", "-O", "dts", "-"],
            cwd=ROOT / "kernel", input=source, text=True)
        for index, code, debounce in [(0, 0x198, 5), (1, 0x211, 10)]:
            node = tree.split("gpio-keys {", 1)[1].split(f"button{index} {{", 1)[1].split("};")[0]
            for name, values in {"linux,code": [code], "gpios": [2, 6 + index, 1],
                                 "debounce-interval": [debounce], "linux,input-type": [1]}.items():
                raw = node.split(name + " = <", 1)[1].split(">")[0]
                self.assertEqual([int(x, 0) for x in raw.split()], values)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        logger = self.base / "logger"
        logger.write_text('#!/bin/sh\necho "$@"\n')
        logger.chmod(0o755)

    def event(self, path, **env):
        script = ETC / path
        if path.startswith("rc.button/"):
            cmd = [script]
        else:
            hook = self.base / "hook"
            hook.write_text(script.read_text().replace("/tmp/rg500l", '"$1/state"').replace("/sys/class/leds", '"$1"'))
            cmd = ["/bin/sh", "-c", '. "$1/hook"', "hotplug-call", self.base]
        return subprocess.check_output(cmd, env={"PATH": str(self.base), **env}, text=True).strip()

    def test_buttons(self):
        for button in ("reset", "wps", "power"):
            def send(action, seen="", key=button):
                return self.event("rc.button/" + button, BUTTON=key, ACTION=action, SEEN=seen)
            self.assertEqual(send("pressed"), f"-t rg-controls {button} pressed")
            self.assertFalse(send("timeout"))
            self.assertFalse(send("released", "8", "wps" if button == "reset" else "reset"))
            if button == "reset":
                for bad in ("", "-1", "foo", "00"):
                    self.assertFalse(send("released", bad))
                for seconds in ("0", "4", "5", "10"):
                    kind = "short" if int(seconds) < 5 else "long-recovery-simulated"
                    self.assertEqual(send("released", seconds), "-t rg-controls reset " + kind)
            else:
                self.assertEqual(send("released", "9"), f"-t rg-controls {button} released")

    def test_supply(self):
        import shutil
        for tool in ("mkdir", "mktemp", "mv", "flock", "rm"):
            (self.base / tool).symlink_to(shutil.which(tool))
        for value, state in [("1", "online"), ("0", "offline"), ("", ""), ("2", "")]:
            result = self.event("hotplug.d/power_supply/90-rg-controls", ACTION="change",
                                SUBSYSTEM="power_supply", POWER_SUPPLY_NAME="usb",
                                POWER_SUPPLY_ONLINE=value)
            self.assertEqual(result, "-t rg-controls supply usb " + state if state else "")

        def send(action, supply="usb", value="0"):
            return self.event("hotplug.d/power_supply/90-rg-controls", ACTION=action,
                              SUBSYSTEM="power_supply", POWER_SUPPLY_NAME=supply,
                              POWER_SUPPLY_ONLINE=value)
        self.assertFalse(send("change"))
        self.assertFalse(send("add"))
        self.assertFalse(send("change", "../invalid"))
        self.assertIn("usb removed", send("remove"))
        self.assertFalse(send("remove"))
        self.assertIn("usb offline", send("add"))
        self.assertIn("battery online", send("change", "battery", "1"))
        self.assertEqual((self.base / "state/supply.usb").read_text(), "offline\n")

    def test_led(self):
        (self.base / "cat").symlink_to("/bin/cat")
        def send(action, interface="wan"):
            self.event("hotplug.d/iface/90-rg-controls", ACTION=action, INTERFACE=interface)
        send("ifup")
        led = self.base / "5g_evb_net_status"
        led.mkdir()
        brightness = led / "brightness"
        brightness.write_text("0\n")
        trigger = led / "trigger"
        trigger.write_text("none [timer]")
        send("ifup")
        self.assertEqual(brightness.read_text(), "0\n")
        trigger.write_text("[none] timer")
        send("ifup", "lan")
        report = self.event("rg-led-status")
        self.assertIn("5g_evb_net_status brightness=0 trigger=none", report)
        for name in ("sim", "voice", "wifi_mesh", "net_mode", "air_plane", "system"):
            self.assertIn(f"5g_evb_{name} unregistered", report)
        self.assertEqual(brightness.read_text(), "0\n")
        send("ifup")
        self.assertEqual(brightness.read_text(), "1\n")
        send("ifdown")
        self.assertEqual(brightness.read_text(), "0\n")
