"""The optional SuperSpeed kernel must never become a NAND input."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, HERE, WORK, image, ubiprobe, nandprobe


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

    def test_switch(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            for src in (TOP / "kernel", HERE):
                shutil.copytree(src, tmp / src.name)
            target = tmp / "work/firmware/openwrt/target/linux/mediatek"
            (target / "image").mkdir(parents=True)
            (target / "Makefile").write_text("SUBTARGETS:=filogic other\n$(eval $(call BuildTarget))\n")
            board = target / "mt6890"
            for enabled in (True, False):
                env = dict(os.environ, RG_TRIAL_USB3=str(int(enabled)), RG_TRIAL_PPE="0",
                           RG_TRIAL_PPE_PROBE="0", RG_TRIAL_RADIO_THERMAL="0")
                subprocess.run(["bash", "firmware/board.sh"], env=env, cwd=tmp, check=True)
                dts = board / "dts/rg500l.dts"
                f = board / "patches-6.18/985-rg500l-usb3.patch"
                self.assertEqual(f.exists(), enabled)
                if enabled:
                    self.assertEqual(f.read_bytes(), (HERE / "target/mt6890-usb3.patch").read_bytes())
                with patch.object(image, "BOARD", dts):
                    tree = image.device_tree()
                    self.assertEqual(image.USB3_LAB in tree, enabled)
                    if enabled:
                        for fn, phase in ((ubiprobe.tree, "persistent"), (nandprobe.tree, "program")):
                            with self.assertRaisesRegex(ValueError, "RAM trial device tree"):
                                fn(phase)
                    else:
                        self.assertEqual(image.nand_tree(tree), tree)
                path = tmp / "board.dtb"
                path.write_bytes(tree)
                def get(node, prop, mode="s"):
                    return subprocess.check_output(["fdtget", "-t", mode, path, node, prop],
                                                   text=True).strip()
                phy = "/usb-phy@11e30000/usb3-phy0@11e30700"
                self.assertEqual(get(phy, "nvmem-cell-masks", "x"), "1f00 f f0")
                self.assertEqual(get(phy, "nvmem-cell-names"), "intr rx_imp tx_imp")
                cell = "/efuse@11ec0000/u3data"
                self.assertEqual(get(cell, "reg", "x"), "9c 4")
                self.assertEqual(get(phy, "nvmem-cells", "x").split(), [get(cell, "phandle", "x")]*3)
                self.assertEqual(get("/usb@11201000", "dr_mode"), "peripheral")
                self.assertEqual(get("/usb@11201000", "maximum-speed"),
                                 "super-speed" if enabled else "high-speed")

    def test_mixed_inputs(self):
        for a in (False, True):
            for b in (False, True):
                for selected in (False, True):
                    args = (image.USB3_LAB * a, image.USB3_LAB * b, selected)
                    if a == b == selected:
                        image.check_usb3(*args)
                    else:
                        with self.assertRaises(ValueError):
                            image.check_usb3(*args)
        with patch.object(image, "check_kernel"), self.assertRaisesRegex(ValueError, "RAM-only USB3"):
            ubiprobe.check_kernel(image.USB3_LAB, b"test")
