"""Board USB speed selection, per-unit calibration and observed link state."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from firmware import TOP, WORK, image


class SuperSpeed(unittest.TestCase):
    def test_trim(self):
        code = r'''
#include <assert.h>
#include <string.h>
#include "rg500l_usb3.h"
int main(void) {
    unsigned char tag[804] = {200};
    struct rg_u3_trim out = {101, 102, 103};
    assert(!rg_u3_decode(NULL, 804, &out));
    assert(!rg_u3_decode(tag, 804, NULL));
    assert(!rg_u3_decode(tag, 804, &out));
    memset(tag+160, 255, 4);
    assert(!rg_u3_decode(tag, 804, &out));
    tag[160] = 0x68; tag[161] = 0x13;
    for (unsigned i=0; i<810; ++i)
        if (i != 804) assert(!rg_u3_decode(tag, i, &out));
    for (int i=0;i<4;i++) {
        tag[i]^=1;
        assert(!rg_u3_decode(tag,804,&out));
        tag[i]^=1;
    }
    assert(out.intr==101 && out.rx==102 && out.tx==103);
    for (unsigned word=0; word<65536; ++word) {
        tag[160]=word; tag[161]=word>>8;
        unsigned intr=(word&0x1f00)>>8, tx=(word&0xf0)>>4, rx=word&15;
        int expected=intr && tx && rx && (word&0x1fff)!=0x1fff;
        assert(rg_u3_decode(tag,804,&out)==expected);
        if (expected) assert(out.intr==intr && out.rx==rx && out.tx==tx);
    }
}
'''
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-",
                            "-I", TOP / "kernel/src/include/linux", "-o", "trim"],
                           input=code, text=True, cwd=name, check=True)
            subprocess.run(["./trim"], cwd=name, check=True)



class ReleaseUSB(unittest.TestCase):
    def test_tree_admission(self):
        source = '/include/ "rg500l.dts"\n/include/ "ports.dtsi"\n'
        for overlay in ("", "mt6890-usb3.dtsi", "ports-usb3.dtsi"):
            with self.subTest(overlay=overlay):
                selected = source + (f'/include/ "{overlay}"\n' if overlay else "")
                dt = subprocess.check_output(["dtc", "-q", "-i", TOP / "kernel",
                                              "-I", "dts", "-O", "dtb", "-"],
                                             input=selected.encode())
                if overlay == "ports-usb3.dtsi":
                    with self.assertRaisesRegex(ValueError, "RAM trial"):
                        image.nand_tree(dt)
                else:
                    image.nand_tree(dt)


class UsbStatus(unittest.TestCase):
    def test_link_capability_and_negotiation(self):
        host = image.TREE / "staging_dir/host"
        jshn = host / "share/libubox/jshn.sh"
        if not (jshn.is_file() and (host / "bin/jshn").is_file()):
            self.skipTest("requires native OpenWrt jshn")
        script = (TOP / "firmware/files/usr/libexec/rpcd/rgusb").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            sysfs = Path(tmp)
            script = script.replace("/sys/", f"{sysfs}/")
            script = script.replace("/usr/share/libubox/jshn.sh", str(jshn))
            script = "ubus() { return 1; }\n" + script
            env = dict(os.environ, PATH=f"{host}/bin:{os.defpath}")

            def status():
                return json.loads(subprocess.check_output(
                    ["bash", "-c", script, "rgusb", "call", "status"],
                    input="{}\n", env=env, text=True))

            ctl = sysfs / "firmware/devicetree/base/usb@11201000"
            ctl.mkdir(parents=True)
            (ctl / "dr_mode").write_bytes(b"peripheral\0")
            self.assertNotIn("role", status())
            udc = sysfs / "class/udc/11201000.usb"
            udc.mkdir(parents=True)
            (udc / "maximum_speed").write_text("super-speed\n")
            (udc / "current_speed").write_text("high-speed\n")
            (udc / "state").write_text("not attached\n")
            disconnected = status()
            self.assertEqual(disconnected["maximum_speed"], "super-speed")
            self.assertEqual(disconnected["speed"], "unknown")
            self.assertEqual(disconnected["role"], "device")
            self.assertIs(disconnected["role_switch_registered"], False)

            (udc / "state").write_text("configured\n")
            self.assertEqual(status()["speed"], "high-speed")
            (udc / "current_speed").write_text("super-speed\n")
            self.assertEqual(status()["speed"], "super-speed")
            other = sysfs / "class/usb_role/other-role-switch"
            other.mkdir(parents=True)
            (other / "role").write_text("host\n")
            self.assertEqual(status()["role"], "device")
            (ctl / "dr_mode").write_bytes(b"otg\0")
            switch = other.with_name("11201000.usb-role-switch")
            other.rename(switch)
            observed = status()
            self.assertEqual(observed["role"], "host")
            self.assertEqual(observed["speed"], "unknown")
            self.assertEqual(observed["state"], "unknown")
            self.assertIs(observed["role_switch_registered"], True)
            self.assertEqual((switch / "role").read_text(), "host\n")
