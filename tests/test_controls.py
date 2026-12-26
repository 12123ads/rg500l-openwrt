import os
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
        tmp = tempfile.TemporaryDirectory(dir=ROOT / "work")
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

    def panel_fixture(self):
        helper = self.base / "rg-panel"
        source = (ROOT / "firmware/files/usr/libexec/rg-panel").read_text()
        shim = self.base / "config"
        shim.write_text("""
config_load() { :; }
config_get() {
    local v="$4"
    if [ -f "$PANEL/options/$2.$3" ]; then read -r v <"$PANEL/options/$2.$3"; fi
    eval "$1=\\$v"
}
""")
        for old, path in {"/lib/functions.sh": shim, "/tmp/rg500l/panel": self.base / "state",
                          "/sys/class/leds": self.base / "leds", "/etc/crontabs/root": self.base / "cron/root",
                          "/proc/uptime": self.base / "uptime", "/etc/init.d/cron": self.base / "crond",
                          "/sbin/reboot": self.base / "reboot", "/tmp/rg500l-slot.lock": self.base / "slot.lock"}.items():
            source = source.replace(old, str(path))
        schedule = self.base / "rg-schedule"
        schedule.write_text((ROOT / "firmware/files/usr/libexec/rg-schedule").read_text()
                            .replace("run=/tmp/rg500l", "run=" + str(self.base / "run"))
                            .replace("/etc/crontabs/root", str(self.base / "cron/root"))
                            .replace("/etc/init.d/cron", str(self.base / "crond")))
        schedule.chmod(0o700)
        source = source.replace("/usr/libexec/rg-schedule", str(schedule))
        helper.write_text(source)
        helper.chmod(0o700)
        (self.base / "options").mkdir()
        for name in ("reboot", "crond"):
            p = self.base / name
            p.write_text('#!/bin/sh\nprintf "%s %s\\n" "${0##*/}" "$*" >>"$PANEL/actions"\n')
            p.chmod(0o700)
        ubus = self.base / "ubus"
        ubus.write_text('#!/bin/sh\ncase "$*" in *"network.interface.wan status"*) '
                        'echo "{}"; exit 0;; esac\n'
                        'printf "%s %s\\n" "${0##*/}" "$*" >>"$PANEL/actions"\n')
        ubus.chmod(0o700)
        json = self.base / "jsonfilter"
        json.write_text('#!/bin/sh\n[ -f "$PANEL/wan-up" ] && cat "$PANEL/wan-up" || echo false\n')
        json.chmod(0o700)
        uci = self.base / "uci"
        uci.write_text('#!/bin/sh\n[ "$1" = -q ] && shift\n'
                       '[ "$1" = get ] || exit 1\n'
                       'f="$PANEL/options/$2"\n[ -f "$f" ] || f="$PANEL/options/$2.$3"\n[ -f "$f" ] && cat "$f" && exit 0\nexit 1\n')
        uci.chmod(0o700)
        date = self.base / "date"
        date.write_text('#!/bin/sh\ncase "$1" in -r) echo 1000;; +%s) cat "$PANEL/epoch";; +%H:%M) cat "$PANEL/time";; esac\n')
        date.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.base)+":/usr/bin:/bin", PANEL=str(self.base))
        return helper

    def test_buttons(self):
        helper = self.panel_fixture()
        for key in ("reset", "wps"):
            script = self.base / ("rc-" + key)
            script.write_text((ETC / "rc.button" / key).read_text().replace("/usr/libexec/rg-panel", str(helper)))
            script.chmod(0o700)
            def send(action, instant, button=key):
                (self.base / "uptime").write_text(f"{instant} 0\n")
                return subprocess.check_output([script], env=dict(self.env, ACTION=action, BUTTON=button), text=True).strip()
            self.assertFalse(send("released", "1.00"))
            self.assertFalse(send("pressed", "2.00", "other"))
            self.assertEqual(send("pressed", "3.00"), f"-t rg-controls {key} pressed")
            self.assertFalse(send("pressed", "4.00"))
            self.assertFalse(send("timeout", "8.00"))
            self.assertEqual(send("released", "8.00"), f"-t rg-controls {key} long")
            self.assertFalse(send("released", "8.01"))
            self.assertFalse((self.base / "actions").exists())
            for gesture, value, start, end, action in (
                    ("short", "wan_up", "15.00", "19.99", "ubus -t 5 call network.interface.wan up"),
                    ("long", "reboot", "20.00", "25.00", "reboot ")):
                (self.base / "options" / ("buttons." + key + "_" + gesture)).write_text(value + "\n")
                send("pressed", start)
                send("released", end)
                send("released", end)
                self.assertEqual((self.base / "actions").read_text().splitlines(), [action])
                (self.base / "actions").unlink()
        self.assertEqual(self.event("rc.button/power", BUTTON="power", ACTION="released"), "-t rg-controls power released")

    def test_panel_form(self):
        subprocess.run(["node", ROOT / "tests/panel_view.mjs"], check=True, timeout=5)

    def test_panel_lamps(self):
        helper = self.panel_fixture()
        def run(command):
            subprocess.run([helper, command], env=self.env, check=True)
        def option(name, value):
            (self.base / "options" / name).write_text(value + "\n")
        def led(name):
            return self.base / "leds" / ("5g_evb_" + name)
        for name in ("sim", "voice", "wifi_mesh", "net_mode"):
            led(name).mkdir(parents=True)
            (led(name) / "max_brightness").write_text("1\n")
            (led(name) / "brightness").write_text(("1" if name == "sim" else "0") + "\n")
            (led(name) / "trigger").write_text("[none] timer\n")
        for name in ("air_plane", "net_status", "system"):
            led(name).mkdir(parents=True)
            (led(name) / "max_brightness").write_text("255\n")
            (led(name) / "brightness").write_text("0\n")
            (led(name) / "trigger").write_text("[none] timer\n")
        (self.base / "epoch").write_text("1100\n")
        (self.base / "time").write_text("23:30\n")
        cron = self.base / "cron/root"
        run("reload")
        self.assertFalse(cron.exists())
        cron.parent.mkdir()
        original = "0 4 * * * /bin/true\n"
        cron.write_text(original)
        option("sim.mode", "off")
        option("voice.mode", "on")
        option("net_mode.mode", "schedule")
        option("net_mode.start", "22:00")
        option("net_mode.end", "06:00")
        option("wifi_mesh.mode", "on")
        (led("wifi_mesh") / "trigger").write_text("none [timer]\n")
        run("reload")
        levels = lambda: [(led(n) / "brightness").read_text().strip() for n in ("sim","voice","wifi_mesh","net_mode")]
        self.assertEqual(levels(), ["0","1","0","1"])
        self.assertEqual(cron.read_text(), original + "* * * * * /usr/libexec/rg-panel leds\n")
        run("reload")
        self.assertEqual((self.base / "actions").read_text().splitlines(), ["crond restart"])
        (self.base / "time").write_text("06:00\n")
        (self.base / "epoch").write_text("900\n")
        run("leds")
        self.assertEqual(levels()[-1], "1")
        (self.base / "epoch").write_text("1100\n")
        run("leds")
        self.assertEqual(levels()[-1], "0")
        option("net_mode.start", "08:00")
        option("net_mode.end", "20:00")
        (self.base / "time").write_text("08:00\n")
        run("leds")
        self.assertEqual(levels()[-1], "1")
        run("stop")
        self.assertEqual(levels(), ["1","0","0","0"])
        self.assertEqual([(led(n)/"brightness").read_text().strip()
                          for n in ("air_plane","net_status","system")], ["0","0","0"])
        self.assertEqual(cron.read_text(), original)
        level = lambda name: (led(name) / "brightness").read_text().strip()
        # PMIC lamps use the full 255-step range; system defaults on,
        # air_plane follows the committed flight mode, net_status is native.
        option("rg500l.radio.flight_mode", "1")
        run("reload")
        self.assertEqual([level(n) for n in ("air_plane","net_status","system")], ["255","0","255"])
        option("rg500l.radio.flight_mode", "0")
        run("reload")
        self.assertEqual(level("air_plane"), "0")
        (led("system") / "trigger").write_text("none [heartbeat]\n")
        run("reload")
        self.assertEqual(level("system"), "255")
        (led("system") / "trigger").write_text("[none] timer\n")
        option("system.mode", "off")
        run("reload")
        self.assertEqual(level("system"), "0")
        option("system.mode", "native")
        run("reload")
        self.assertEqual(level("system"), "255")
        # Returning net_status to native rereads the live WAN state; a
        # change while on/off owned it must not be lost to the old snapshot.
        (self.base / "wan-up").write_text("true\n")
        run("reload")
        self.assertEqual(level("net_status"), "255")
        option("net_status.mode", "off")
        run("reload")
        self.assertEqual(level("net_status"), "0")
        (self.base / "wan-up").write_text("false\n")
        option("net_status.mode", "native")
        run("reload")
        self.assertEqual(level("net_status"), "0")
        # Stop restores the pre-takeover net_status level, not live WAN.
        (self.base / "wan-up").write_text("true\n")
        option("net_status.mode", "native")
        run("reload")
        self.assertEqual(level("net_status"), "255")
        option("net_status.mode", "off")
        run("reload")
        self.assertEqual(level("net_status"), "0")
        (self.base / "wan-up").write_text("false\n")
        run("stop")
        self.assertEqual(level("net_status"), "255")
        (self.base / "state/led-net_status").unlink(missing_ok=True)
        (led("net_status") / "brightness").write_text("77\n")
        run("stop")
        self.assertEqual(level("net_status"), "77")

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
        import shutil
        for tool in ("cat", "flock", "mkdir", "rm"):
            (self.base / tool).symlink_to(shutil.which(tool))
        def send(action, interface="wan"):
            self.event("hotplug.d/iface/90-rg-controls", ACTION=action, INTERFACE=interface)
        send("ifup")
        led = self.base / "5g_evb_net_status"
        led.mkdir()
        brightness = led / "brightness"
        brightness.write_text("0\n")
        (led / "max_brightness").write_text("255\n")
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
        self.assertEqual(brightness.read_text(), "255\n")
        send("ifdown")
        self.assertEqual(brightness.read_text(), "0\n")
        uci = self.base / "uci"
        uci.write_text('#!/bin/sh\n[ "$1" = -q ] && shift\n'
                       '[ "$1" = get ] && [ "$2" = rg_panel.net_status.mode ] && '
                       'cat "' + str(self.base / "net-status-mode") + '"\n')
        uci.chmod(0o755)
        (self.base / "net-status-mode").write_text("off\n")
        send("ifup")
        self.assertEqual(brightness.read_text(), "0\n")
        (self.base / "net-status-mode").write_text("native\n")
        send("ifup")
        self.assertEqual(brightness.read_text(), "255\n")
