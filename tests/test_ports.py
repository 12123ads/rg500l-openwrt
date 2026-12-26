import os
import pty
import select
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


class Ports(unittest.TestCase):
    def test_native_usb_form(self):
        subprocess.run(["node", "tests/usb_view.mjs"], check=True, timeout=5)

    def test_tree(self):
        for ss in (False, True):
            src = '/include/ "rg500l.dts"\n/include/ "ports.dtsi"\n'
            if ss:
                src += '/include/ "mt6890-usb3.dtsi"\n'
            with tempfile.TemporaryDirectory(dir=".") as tmp:
                dt = Path(tmp, "board.dtb")
                subprocess.run(["dtc", "-q", "-i", "kernel", "-o", dt, "-"],
                               input=src, text=True, check=True)

                def get(node, prop, typ="s"):
                    return subprocess.check_output(["fdtget", "-t", typ, dt, "/" + node, prop],
                                                   text=True).strip()

                usb = "usb@11201000"
                self.assertEqual(get(usb, "dr_mode"), "peripheral")
                self.assertNotIn("usb-role-switch", subprocess.check_output(
                    ["fdtget", "-p", dt, "/" + usb], text=True).splitlines())
                xhci = usb + "/xhci0@11200000"
                self.assertEqual(get(xhci, "compatible"), "mediatek,mtk-xhci")
                self.assertEqual(get(xhci, "status"), "disabled")
                self.assertEqual(get(usb, "maximum-speed"), "super-speed" if ss else "high-speed")
                self.assertEqual(get(usb, "phys", "x"), "64 3 65 4" if ss else "64 3")
                self.assertEqual(get("usb-phy@11e30000/usb3-phy0@11e30700", "status"),
                                 "okay" if ss else "disabled")
                power = "power-controller@10006000/power-controller"
                power_handle = get(power, "phandle", "x")
                clk_handle = get("syscon@10001000", "phandle", "x")
                self.assertEqual(get("pcie_ep@11280000", "status"), "disabled")
                for i, addr in enumerate(("11280000", "11288000", "11290000", "11298000")):
                    host = "pcie@" + addr
                    phy = f"phy{i}@11e{'468a'[i]}0000"
                    self.assertEqual(get(host, "status"), "disabled")
                    self.assertEqual(get(phy, "status"), "disabled")
                    self.assertEqual(get(host, "phys", "x"), get(phy, "phandle", "x"))
                    self.assertEqual(get(host, "device_type"), "pci")
                    self.assertEqual(get(host, "mediatek,pcie-mode", "x"),
                                     get("pinctrl@10005000", "phandle", "x"))
                    self.assertEqual(get(phy, "mediatek,port-id", "i"), str(i))
                    phy_props = subprocess.check_output(["fdtget", "-p", dt, "/" + phy],
                                                        text=True).splitlines()
                    self.assertTrue({"#address-cells", "#size-cells"}.isdisjoint(phy_props))
                    mac_domain = min(i + 1, 3)
                    self.assertEqual(get(host, "power-domains", "x"), f"{power_handle} {mac_domain:x}")
                    self.assertEqual(get(phy, "power-domains", "x"), f"{power_handle} {17+i:x}")
                    # SCPSYS probes each available top-level domain even with its host off.
                    parent = power + f"/power-domain@{17+i:x}"
                    self.assertEqual(get(parent, "status"), "disabled")
                    mac_parent = power + f"/power-domain@{16+mac_domain:x}"
                    self.assertEqual(get(mac_parent + f"/power-domain@{mac_domain:x}", "reg", "i"),
                                     str(mac_domain))
                    self.assertEqual(get(host, "reg", "x").split(), ["0", addr, "0", "2000"])
                    self.assertEqual(get(host, "bus-range", "x"), "0 ff")
                    self.assertEqual(get(host, "linux,pci-domain", "i"), str(i))
                    self.assertEqual(get(host, "max-link-speed", "i"), "2" if i < 2 else "3")
                    self.assertEqual(get(host, "interrupts", "i").split(),
                                     ["0", str((325, 105, 106, 107)[i]), "4"])
                    intc = get(host + "/interrupt-controller", "phandle", "x")
                    intmap = get(host, "interrupt-map", "x").split()
                    self.assertEqual(intmap, [x for pin in range(4)
                                              for x in ("0", "0", "0", str(pin+1), intc, str(pin))])
                    clocks = get(host, "clocks", "x").split()
                    self.assertEqual(clocks[::2], [clk_handle] * 5)
                    names = get(host, "clock-names").split()
                    ids = [int(cell, 16) for cell in clocks[1::2]]
                    self.assertEqual(dict(zip(names, ids)),
                                     {"tl_26m": 39, "tl_96m": 41, "tl_32k": 98,
                                      "peri_26m": (86, 125, 126, 127)[i], "top_133m": 113 + i})
                    cpu_base = ("30000000", "c0000000", "c4000000", "c8000000")[i]
                    size = "10000000" if i == 0 else "4000000"
                    self.assertEqual(get(host, "ranges", "x").split(),
                                     ["82000000", "0", "0", "0", cpu_base, "0", size])
                eth = "ethernet@15100000/"
                for i, addr in enumerate((1, 3)):
                    mac = eth + f"mac@{i}"
                    phy = eth + f"mdio-bus/eth-phy@{addr}"
                    self.assertEqual(get(mac, "phy-mode"), "2500base-x")
                    self.assertEqual(get(mac, "phy-handle", "x"), get(phy, "phandle", "x"))

    def test_single_pcie_port(self):
        for port in range(4):
            with self.subTest(port=port), tempfile.TemporaryDirectory(dir=".") as tmp:
                dt = Path(tmp, "single.dtb")
                src = ('/include/ "rg500l.dts"\n/include/ "ports.dtsi"\n'
                       f'/include/ "ports-pcie{port}.dtsi"\n')
                subprocess.run(["dtc", "-q", "-i", "kernel", "-o", dt, "-"],
                               input=src, text=True, check=True)

                def status(node):
                    return subprocess.check_output(["fdtget", dt, "/" + node, "status"],
                                                   text=True).strip()

                self.assertEqual(status("pcie_ep@11280000"), "disabled")
                for i, mac in enumerate(("11280000", "11288000", "11290000", "11298000")):
                    expected = "okay" if i == port else "disabled"
                    self.assertEqual(status("pcie@" + mac), expected)
                    self.assertEqual(status(f"phy{i}@{0x11e40000 + i * 0x20000:x}"), expected)
                    root = f"power-controller@10006000/power-controller/power-domain@{17+i:x}"
                    self.assertEqual(status(root), "okay" if i in (port, min(port, 2)) else "disabled")

    def test_gadget(self):
        init = Path("firmware/files/etc/init.d/rg-usb").read_text()
        at_init = Path("firmware/files/etc/init.d/rg-usb-at").read_text()
        worker = Path("firmware/adb/gadget.sh").read_text()
        with tempfile.TemporaryDirectory(dir="work") as tmp:
            root = Path(tmp).resolve()
            udc = "11201000.usb"
            (root / "udc" / udc).mkdir(parents=True)
            gadget = root / "rg"
            (gadget / "functions").mkdir(parents=True)
            (gadget / "os_desc").mkdir()
            (gadget / "UDC").touch()
            (root / "etc").mkdir()
            usb, host = "02:00:00:00:00:01", "02:00:00:00:00:02"
            (root / "etc/usb0").write_text(usb + "\n")
            (root / "etc/host").write_text(host + "\n")
            init = init.replace("/sys/class/udc", str(root / "udc")) + """
uci() {
    case "$3" in
        rg_ports.usb.mode) [ -n "$requested" ] && echo "$requested";;
        rg_ports.usb.at) [ -n "$serial_port" ] && echo "$serial_port";;
        rg_ports.usb.adb) [ -n "$adb_setting" ] && echo "$adb_setting";;
        *) return 1;;
    esac
}
logger() { :; }
procd_open_instance() { :; }
procd_set_param() {
    if [ "$1" = command ]; then
        if [ "$2" = /usr/libexec/rg-usb-at ]; then touch "$at_service"; return; fi
        test "$2" = /usr/libexec/rg-adb || exit 1
        printf '%s\\n' "$3" "$4" "$5" "$6" >"$argsfile"
    fi
}
procd_close_instance() { :; }
start_service || exit $?
""" + at_init + "\nstart_service\n"
            worker = worker.replace("/sys/kernel/config/usb_gadget", str(root))
            worker = worker.replace("/sys/class/udc", str(root / "udc"))
            worker = worker.replace("/etc/rg500l/", str(root / "etc") + "/")
            worker = worker.replace("/dev/usb-ffs", str(root / "ffs"))
            worker = worker.replace("/tmp/rg500l", str(root / "tmp"))
            worker = worker.replace("/usr/libexec/rg-usb-at", "/bin/sh")
            worker = worker.replace("/lib/ld-musl-aarch64.so.1", "fake_daemon")
            worker = """
grep() { [ "$2" = ' /sys/kernel/config configfs ' ]; }
mkdir() {
    command mkdir "$@" || return 1
    case "$*" in
        *functions/rndis.usb0) command mkdir -p functions/rndis.usb0/os_desc/interface.rndis;;
        *functions/acm.GS0) echo 0 >functions/acm.GS0/port_num;;
    esac
}
ln() { command ln -sr "$2" "$3"; }
rmdir() {
    case "$1" in
        functions/*.usb0) rm -f "$1/dev_addr" "$1/host_addr"; rm -rf "$1/os_desc";;
        functions/acm.GS0) rm -f "$1/port_num";;
    esac
    command rmdir "$1"
}
mount() { [ "$fault" != adb-failure ] && touch "$ep/ep0" "$ep/ep2"; }
fake_daemon() { /bin/sleep 0.05; }
sleep() { /bin/sleep 0.01; }
echo() {
    if [ "$1" = 11201000.usb ]; then
        if [ "$fault" = bind-failure ] && [ -L configs/c.1/acm.GS0 ]; then return 1; fi
        if [ -L configs/c.1/ffs.adb ]; then touch "$bound"; fi
    fi
    command echo "$@"
}
""" + worker
            cases = [("", "", "", ""), ("ncm", "1", "1", ""), ("rndis", "1", "1", "bind-failure"),
                     ("rndis", "1", "1", ""), ("ncm", "1", "1", "adb-failure"), ("ncm", "0", "0", ""),
                     ("ecm", "1", "0", ""), ("ecm", "0", "1", "")]
            argsfile, bound, at_service = root / "args", root / "bound", root / "at-service"
            for requested, at_setting, adb_setting, fault in cases:
                mode, at = requested or "ecm", at_setting or "1"
                env = dict(os.environ, requested=requested, serial_port=at_setting, fault=fault, adb_setting=adb_setting,
                           argsfile=str(argsfile), bound=str(bound), at_service=str(at_service))
                with self.subTest(mode=mode, at=at_setting, fault=fault):
                    bound.unlink(missing_ok=True)
                    at_service.unlink(missing_ok=True)
                    subprocess.run(["sh", "-c", init], env=env, cwd=root, check=True)
                    args = argsfile.read_text().splitlines()
                    self.assertEqual(args, [udc, mode, at, adb_setting or "1"])
                    self.assertEqual(at_service.exists(), at == "1")
                    result = subprocess.run(["sh", "-c", worker, "worker", *args],
                                            env=env, cwd=root, timeout=4)
                    self.assertEqual(result.returncode == 0, fault != "adb-failure")
                    self.assertEqual(bound.exists(), adb_setting != "0" and fault != "adb-failure")
                    self.assertFalse((root / "tmp/adbd.pid").exists())
                    self.assertEqual((gadget / "UDC").read_text().strip(), udc)
                    config = gadget / "configs/c.1"
                    self.assertEqual([p.name for p in config.glob("*.usb0")], [mode + ".usb0"])
                    fn = gadget / "functions" / (mode + ".usb0")
                    self.assertEqual((config / fn.name).resolve(), fn)
                    self.assertEqual((fn / "dev_addr").read_text().strip(), usb)
                    self.assertEqual((fn / "host_addr").read_text().strip(), host)
                    self.assertEqual((gadget / "strings/0x409/serialnumber").read_text(),
                                     usb.replace(":", ""))
                    self.assertFalse((config / "ffs.adb").is_symlink())
                    self.assertEqual((config / "acm.GS0").is_symlink(), at == "1" and fault != "bind-failure")
                    self.assertEqual((gadget / "os_desc/c.1").is_symlink(), mode == "rndis")
                    self.assertEqual((gadget / "os_desc/use").read_text().strip(), str(int(mode == "rndis")))
                    if mode == "rndis":
                        self.assertEqual((fn / "os_desc/interface.rndis/compatible_id").read_text(), "RNDIS")
            argsfile.unlink()
            result = subprocess.run(["sh", "-c", init], env=dict(env, requested="../usb"),
                                    cwd=root, timeout=4)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(argsfile.exists())
            self.assertEqual((gadget / "UDC").read_text().strip(), udc)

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
            self.assertIn("rg_exposure=off ECM=linked network=ecm", baseline)
            for name in ("ncm", "rndis"):
                (gadget / "functions" / (name + ".usb0")).mkdir()
                (config / "network").unlink()
                (config / "network").symlink_to("../../functions/" + name + ".usb0")
                self.assertIn("ECM=unlinked network=" + name, observe())
            self.assertIn("mode=peripheral role=unseen policy=disabled", baseline)
            xhci = dt / "usb@11201000/xhci0@11200000/status"
            put(xhci, b"disabled\0")
            self.assertIn("mode=peripheral role=unseen policy=disabled", observe())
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
