import os
import pty
import select
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


class Ports(unittest.TestCase):
    def test_tree(self):
        for ss in (False, True):
            src = '/include/ "rg500l.dts"\n/include/ "ports.dtsi"\n'
            if ss:
                src += '/include/ "ports-usb3.dtsi"\n'
            with tempfile.TemporaryDirectory(dir=".") as tmp:
                dt = Path(tmp, "board.dtb")
                subprocess.run(["dtc", "-q", "-i", "kernel", "-o", dt, "-"],
                               input=src, text=True, check=True)

                def get(node, prop, typ="s"):
                    return subprocess.check_output(["fdtget", "-t", typ, dt, "/" + node, prop],
                                                   text=True).strip()

                usb = "usb@11201000"
                self.assertEqual(get(usb, "dr_mode"), "peripheral")
                self.assertEqual(get(usb, "maximum-speed"), "super-speed" if ss else "high-speed")
                self.assertEqual(get(usb, "phys", "x"), "64 3 65 4" if ss else "64 3")
                self.assertEqual(get("usb-phy@11e30000/usb3-phy0@11e30700", "status"),
                                 "okay" if ss else "disabled")
                for i, addr in enumerate(("11280000", "11288000", "11290000", "11298000")):
                    host = "pcie@" + addr
                    phy = f"phy{i}@11e{'468a'[i]}0000"
                    self.assertEqual(get(host, "status"), "disabled")
                    self.assertEqual(get(phy, "status"), "disabled")
                    self.assertEqual(get(host, "phys", "x"), get(phy, "phandle", "x"))
                eth = "ethernet@15100000/"
                for i, addr in enumerate((1, 3)):
                    mac = eth + f"mac@{i}"
                    phy = eth + f"mdio-bus/eth-phy@{addr}"
                    self.assertEqual(get(mac, "phy-mode"), "2500base-x")
                    self.assertEqual(get(mac, "phy-handle", "x"), get(phy, "phandle", "x"))

    def test_gadget(self):
        script = Path("firmware/files/etc/init.d/rg-usb").read_text()
        worker = Path("firmware/adb/gadget.sh").read_text()
        for mode in ("off", "on", "bind-failure", "adb-failure"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(dir=".") as tmp:
                root = Path(tmp).resolve()
                for name in ("udc/11201000.usb", "rg/functions", "etc"):
                    (root / name).mkdir(parents=True)
                for name in ("host", "usb0"):
                    (root / "etc" / name).write_text("02:00:00:00:00:01")
                harness = script.replace("/sys/class/udc", str(root / "udc"))
                harness = harness.replace("/sys/kernel/config/usb_gadget", str(root))
                harness = harness.replace("/etc/rg500l/", str(root / "etc") + "/")
                harness = harness.replace("/usr/libexec/rg-usb-at", "/bin/sh")
                harness += """
grep() { return 0; }
uci() { [ "$mode" = off ] && echo 0 || echo 1; }
mkdir() {
    command mkdir "$@" || return 1
    if [ "$1" = functions/acm.GS0 ]; then
        echo 0 >functions/acm.GS0/port_num
    fi
}
procd_open_instance() { :; }
procd_set_param() {
    if [ "$1" = command ]; then
        test "$2" = /usr/libexec/rg-adb || exit 1
        echo "$3" >controller
    fi
}
procd_close_instance() { :; }
start_service
"""
                env = dict(os.environ, mode=mode)
                subprocess.run(["sh", "-c", harness], env=env, cwd=root, check=True)
                gadget = root / "rg"
                self.assertEqual((gadget / "strings/0x409/serialnumber").read_text(), "020000000001")
                controller = (root / "controller").read_text().strip()
                self.assertEqual(controller, "11201000.usb")
                (gadget / "UDC").touch()
                harness = worker.replace("/sys/kernel/config/usb_gadget", str(root))
                harness = harness.replace("/sys/class/udc", str(root / "udc"))
                harness = harness.replace("/dev/usb-ffs", str(root / "ffs")).replace("/tmp/rg500l", str(root / "tmp"))
                harness = harness.replace("/lib/ld-musl-aarch64.so.1", "fake_daemon")
                harness = """
mount() { [ "$mode" != adb-failure ] && touch "$ep/ep0" "$ep/ep2"; }
fake_daemon() { sleep 1; }
rmdir() { rm -f "$1/port_num"; command rmdir "$1"; }
echo() {
    if [ "$1" = 11201000.usb ]; then
        if [ "$mode" = bind-failure ] && [ -L configs/c.1/acm.GS0 ]; then return 1; fi
        if [ -L configs/c.1/ffs.adb ]; then touch bound; fi
    fi
    command echo "$@"
}
""" + harness
                result = subprocess.run(["sh", "-c", harness, "worker", controller],
                                        env=env, cwd=root, timeout=5)
                self.assertEqual(result.returncode == 0, mode != "adb-failure")
                self.assertEqual((gadget / "bound").exists(), mode != "adb-failure")
                self.assertEqual((gadget / "UDC").read_text().strip(), controller)
                self.assertTrue((gadget / "configs/c.1/ecm.usb0").is_symlink())
                self.assertFalse((gadget / "configs/c.1/ffs.adb").is_symlink())
                self.assertEqual((gadget / "configs/c.1/acm.GS0").is_symlink(), mode in ("on", "adb-failure"))

    def test_observation(self):
        script = Path("firmware/files/usr/sbin/rg-ports").read_text()
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            script = script.replace("/sys/", f"{root}/sys/").replace("/proc/", f"{root}/proc/")
            script = """
ubus() { return 1; }
jsonfilter() { return 1; }
pidof() { [ "$test_daemon" = running ] && [ "$1" = adbd_usb ]; }
""" + script

            def observe(daemon="off"):
                return subprocess.check_output(["sh", "-c", script], text=True,
                                               env=dict(os.environ, test_daemon=daemon))

            def put(path, data):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

            empty = observe()
            self.assertIn("rg_exposure=unknown", empty)
            self.assertIn("OFFLOAD scope=global unavailable", empty)
            entries = root / "proc/net/nf_conntrack"
            put(entries, b"ipv4 src=10.1.2.3 [OFFLOAD]\nipv6 [HW_OFFLOAD]\nipv4 [ASSURED]\n")
            counters = observe()
            self.assertIn("sampled=3 software=1 hardware=1 truncated=0 ppe_hits=unverified", counters)
            self.assertNotIn("10.1.2.3", counters)
            put(entries, b"ipv4 [ASSURED]\n" * 4096 + b"ipv4 [HW_OFFLOAD]\n")
            self.assertIn("sampled=4096 software=0 hardware=0 truncated=1", observe())
            self.assertIn("OTG mode=unknown role=unseen policy=unverified", empty)
            self.assertEqual(empty.count("pair=unknown"), 4)
            dt = root / "sys/firmware/devicetree/base"
            put(dt / "usb@11201000/dr_mode", b"peripheral\0")
            put(root / "proc/mounts", b"")
            gadget = root / "sys/kernel/config/usb_gadget/rg"
            put(gadget / "UDC", b"11201000.usb\n")
            put(root / "sys/class/udc/11201000.usb/state", b"configured\n")
            config = gadget / "configs/c.1"
            config.mkdir(parents=True)
            for name in ("ecm.usb0", "ffs.adb"):
                (gadget / "functions" / name).mkdir(parents=True)
            (config / "network").symlink_to("../../functions/ecm.usb0")
            for i, addr in enumerate(("11280000", "11288000", "11290000", "11298000")):
                host = dt / f"pcie@{addr}"
                phy = dt / f"phy{i}@11e{'468a'[i]}0000"
                for node in (host, phy):
                    put(node / "status", b"disabled\0")
                handle = (129 + 3*i).to_bytes(4, "big")
                put(host / "phys", handle)
                put(phy / "phandle", handle)
            charger = dt / "i2c@11c42000/rt9467@5b"
            put(dt / "extcon_usb/vbus-supply", b"\0\0\0\xbf")
            put(charger / "usb-otg-vbus/phandle", b"\0\0\0\xbf")
            put(charger / "status", b"disabled\0")
            put(dt / "chosen/rg500l,sim-eint-lab", b"")
            for slot in (1, 2):
                put(dt / f"rg500l-sim-data/MD1_SIM{slot}_HOT_PLUG_EINT/mediatek,md-eint", b"x")
            baseline = observe()
            self.assertIn("vbus=supplier-disabled", baseline)
            self.assertIn("sim_metadata=separate irq=unverified", baseline)
            self.assertIn("GNSS controller=absent connectivity=absent", baseline)
            self.assertIn("AUDIO afe=absent machine=absent", baseline)
            put(charger / "usb-otg-vbus/phandle", b"\0\0\0\xbe")
            self.assertIn("vbus=unverified", observe())
            self.assertIn("rg_exposure=off ECM=linked", baseline)
            self.assertIn("mode=peripheral role=unseen policy=disabled", baseline)
            self.assertEqual(baseline.count("pair=match downstream=unknown policy=disabled"), 4)

            (config / "debug").symlink_to("../../functions/ffs.adb")
            self.assertIn("rg_exposure=incomplete", observe())
            put(root / "proc/mounts", b"adb /dev/usb-ffs/adb functionfs rw 0 0\n")
            role = root / "sys/devices/platform/11201000.usb/usb_role/controller"
            put(role / "role", b"host\n")
            roles = root / "sys/class/usb_role"
            roles.mkdir()
            (roles / "controller").symlink_to(role)
            put(dt / "pcie@11288000/phys", b"\0\0\0\x81")
            bus = root / "sys/bus/platform/devices"
            put(bus / "10026000.spmi/irq_layout", b"pmif_irq spi=220 domain=1 irq=0 action=0\n"
                b"rcs_irq eint=216 domain=1 irq=37 action=0\n")
            put(bus / "10027000.spmi_p/irq_layout", b"pmif_irq spi=221 domain=1 irq=0 action=0\n")
            dev = bus / "11280000.pcie"
            bridge = dev / "pci0000:00/0000:00:00.0"
            pci = root / "sys/bus/pci/devices"
            pci.mkdir(parents=True)
            for fn, code in ((bridge, b"0x060400"), (bridge / "0000:01:00.0", b"0x020000")):
                put(fn / "class", code)
                (pci / fn.name).symlink_to(fn)
            (dev / "driver").symlink_to(bus / "host-driver")
            self.assertIn("rg_exposure=incomplete", observe())
            changed = observe("running")
            self.assertIn("rg_exposure=authorization-unverified", changed)
            self.assertIn("role=host policy=conflict", changed)
            self.assertIn("11280000 driver=host-driver", changed)
            self.assertIn("PMIF 10026000.spmi rcs_irq eint=216 domain=1 irq=37 action=0", changed)
            self.assertIn("PMIF 10027000.spmi_p pmif_irq spi=221", changed)
            self.assertIn("pair=match downstream=1 policy=conflict", changed)
            self.assertIn("pair=mismatch downstream=unknown policy=conflict", changed)
            self.assertEqual((role / "role").read_bytes(), b"host\n")
            self.assertEqual((gadget / "UDC").read_bytes(), b"11201000.usb\n")

    def test_serial(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            script = Path("firmware/files/usr/libexec/rg-usb-at").read_text()
            script = script.replace("/dev/ttyGS0", os.ttyname(slave)).replace("/tmp/rg500l", str(root))
            script = script.replace("&& serve", "&& echo started >&2 && serve")
            # Supply the OpenWrt JSON accessor on the test host.
            script = """jsonfilter() {
                python3 -B -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2][2:]])' "$2" "$4"
            }
            """ + script
            proc = subprocess.Popen(["sh", "-c", script], stderr=subprocess.PIPE)
            try:
                self.assertTrue(select.select([proc.stderr], [], [], 2)[0])
                self.assertEqual(proc.stderr.readline(), b"started\n")

                def exchange(cmd, expected):
                    os.write(master, cmd + b"\r")
                    data = b""
                    while len(data) < len(expected):
                        self.assertTrue(select.select([master], [], [], 2)[0])
                        data += os.read(master, 1024)
                    self.assertEqual(data, expected)

                exchange(b"AT", b"OK\r\n")
                exchange(b"AT+CFUN=1", b"ERROR\r\n")
                (root / "modem").write_text("ready")
                for age, csq, answer in [(0, 0, b"+CSQ: 0,99\r\nOK\r\n"),
                                         (0, 99, b"ERROR\r\n"), (60, 17, b"ERROR\r\n")]:
                    stamp = int(time.clock_gettime(time.CLOCK_BOOTTIME)) - age
                    (root / "radio").write_text('{"time":%d,"csq":"%d"}' % (stamp, csq))
                    exchange(b"AT+CSQ", answer)
            finally:
                proc.terminate()
                proc.wait(timeout=2)
                proc.stderr.close()
