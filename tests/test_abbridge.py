"""Offline bootstrap policy, cross-build and authenticated recovery fixture."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abhealth, abrelease, image, ubiprobe
from firmware.full import install
from tests.test_nand_ubi import run_c

SRC = HERE / "nand"


class Bridge(unittest.TestCase):
    def test_controls(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), '#define BRIDGE_POLICY_ONLY\n#include "' + str(SRC / "abbridge.c") +
                  '"\n' + r"""
#include <assert.h>
static image_t img, want;
static void load(unsigned char a, unsigned char ac, unsigned char ok, unsigned char bc)
{
    unsigned char record[]={0,65,66,48,255,255,255,255,a,ac,ok,0,29-a,bc,1,0};
    for (int i=0;i<4;i++) {
        memset(img[i],i+1,BLOCK);
        memcpy(img[i]+HEADER,record,16);
        memset(img[i]+HEADER+16,123,16);
    }
}
int main(void)
{
    assert(uuid_ok("abababab-0000-4444-9999-0123456789ab"));
    assert(!uuid_ok("abababab-0000-4444-9999-0123456789aZ"));
    for (int n=0;n<256;n++) {
        load(15,n,1,0);
        assert(transition(img,FROM_A,0)==(n<=2));
        assert(!transition(img,ISOLATE,0));
        load(14,0,1,n);
        assert(transition(img,ISOLATE,0)==(n<=1));
        assert(!transition(img,TRY_A,0));
        load(14,n,0,1);
        assert(transition(img,TRY_A,0)==(n==6));
        assert(transition(img,ISOLATE,1)==(n==6));
    }
    load(15,2,1,0);
    for (int i=0;i<4;i++)
        for (int j=0;j<32;j++) {
            img[i][HEADER+j]^=1;
            assert(!transition(img,FROM_A,0));
            img[i][HEADER+j]^=1;
        }
    assert(transition(img,FROM_A,0));
    for (int i=3;i>=0;i--) {
        mutate(img[i]);
        assert(!transition(img,FROM_A,0));
        if (i) assert(!transition(img,ISOLATE,0));
    }
    assert(transition(img,ISOLATE,0));
    for (int i=3;i>=0;i--) mutate(img[i]);
    assert(!transition(img,ISOLATE,1));
    assert(transition(img,TRY_A,0));
    memcpy(want,img,sizeof(img));
    for (int i=3;i>=0;i--) {
        mutate(img[i]);
        memcpy(want[i]+HEADER+8,(unsigned char[]){15,5,0,0,14,0,1,0},8);
    }
    assert(!memcmp(want,img,sizeof(img)));
    assert(!transition(img,FROM_A,0) && !transition(img,TRY_A,0));
    return 0;
}
""")

    def test_target(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            backup = os.environ.get("RG_AB_BACKUP")
            if backup:
                pins = abrelease.pins_from_backup(Path(backup))
            else:
                pins = {name: "1"*64 for name in abrelease.slot_pairs()
                        if name not in abrelease.SYSTEM}
            (folder / "abparts.h").write_bytes(abrelease.header(pins))
            (folder / "abrefs.h").write_text(abhealth.header(
                {i: "2"*64 for i in (0, 27, 28, 40, 41, 49)}, "3"*64, abhealth.KERNEL))
            names = ("UNIT_SHA256", "RELEASE_PIN", "BRIDGE_BOOT_SHA256", "ROLLBACK_BOOT_SHA256",
                     "NORMAL_BOOT_SHA256", "NORMAL_SIG_SHA256", "NORMAL_ROOT_SHA256")
            (folder / "abunit.h").write_text("".join(
                f'#define AB_{name} "{str(i)*64}"\n' for i, name in enumerate(names)) +
                "#define AB_NORMAL_LEBS 25\n")
            cc, env = ubiprobe.toolchain()
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            env["TMPDIR"] = tmp

            def build(source, *flags):
                subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                                "-static", "-ffunction-sections", "-Wl,--gc-sections",
                                "-I", folder, "-I", SRC, "-I", usr / "include", *flags,
                                source, SRC / "abmanifest.c", "-L", usr / "lib",
                                "-lmbedcrypto", "-o", folder / "bridge"],
                               check=True, env=env, timeout=60)

            for flags in ((), ("-DAB_BRIDGE_INIT",)):
                build(SRC / "abbridge.c", *flags)
                binary = folder / "bridge"
                self.assertEqual(binary.read_bytes()[18:20], b"\xb7\0")
                self.assertEqual(b"isolate-a\0" in binary.read_bytes(), not flags)
                for args in ([], ["from-a", "bad", "bad", "--check"],
                             ["try-a", "bad", "bad", "--force"]):
                    result = subprocess.run(["qemu-aarch64", binary, *args],
                                            capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, 1)
            gate = folder / "receipt.c"
            gate.write_text(r"""
#define main unused_runtime
#include "abbridge.c"
#undef main
int main(int argc,char **argv)
{
    if (argc!=3) return 2;
    verify_written("01234567-89ab-4def-8abc-0123456789ab",AB_UNIT_SHA256,
                   AB_NORMAL_ROOT_SHA256,argv[1],argv[2]);
    return 0;
}
""")
            build(gate)
            for phase, order, boot in (("rollback", "29,28,27", "3"),
                                       ("bootstrap", "29,27", "4")):
                fields = ["a"*64, "0"*64, "01234567-89ab-4def-8abc-0123456789ab",
                          "1"*64, phase, order, "5"*64, boot*64, "synced"]
                for index in range(-1, len(fields)):
                    values = fields.copy()
                    if index == 0:
                        values[index] = "6"*64
                    elif index > 0:
                        values[index] = "e" + values[index][1:]
                    result = subprocess.run(["qemu-aarch64", folder / "bridge", phase,
                                             " ".join(values)+"\n"], capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, int(index >= 0), index)
            if backup:
                scanner = folder / "scan.c"
                scanner.write_text(r"""
#define main unused_runtime
#include "abbridge.c"
#undef main
int main(void) {
    char sha[65];
    scan_root(0,42,123,B_DIGEST,sha,TOTAL_PEBS);
    return 0;
}
""")
                build(scanner)
                with (Path(backup) / "mtd42").open("rb") as data:
                    subprocess.run(["qemu-aarch64", folder / "bridge"], stdin=data,
                                   timeout=60, check=True)
