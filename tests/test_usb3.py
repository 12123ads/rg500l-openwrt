"""The optional SuperSpeed kernel must never become a NAND input."""
import subprocess
import tempfile
import unittest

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
    def test_lab_tree_rejected(self):
        with self.assertRaisesRegex(ValueError, "RAM trial"):
            image.nand_tree(image.USB3_LAB)
