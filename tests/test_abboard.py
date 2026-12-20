"""Physical AB256 policy exercised without opening board device nodes."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abhealth, abrelease, image, ubiprobe
from firmware.full import install


class Board(unittest.TestCase):
    def test_kernel_log(self):
        source = (HERE / "nand/abboard.c").read_text()
        pattern = source.split("grep -Ei 'kernel panic|", 1)[1].split("'", 1)[0]
        for line, result in [("ramoops: registered\n[ 1.0] ramoops: using memory", 1),
                             ("Oops: fault", 0), ("[ 2.0] Internal error: Oops: 960", 0)]:
            with self.subTest(line=line):
                self.assertEqual(subprocess.run(["grep", "-Eiq", pattern], input=line,
                                                text=True).returncode, result)

    def test_board(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            pins = {n: "1"*64 for n in abrelease.slot_pairs() if n not in abrelease.SYSTEM}
            (folder / "abparts.h").write_bytes(abrelease.header(pins))
            (folder / "abrefs.h").write_text(abhealth.header(
                {i: "2"*64 for i in (0, 40, 41, 49)}, "3"*64, abhealth.KERNEL))
            (folder / "abunit.h").write_text('#define AB_UNIT_SHA256 "' + '4'*64 + '"\n')
            src = HERE / "nand"
            cc, env = ubiprobe.toolchain()
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            env["TMPDIR"] = tmp
            main = folder / "policy.c"
            main.write_text(r"""
#include "abboard.c"
#include <assert.h>
int main(void)
{
    unsigned char h[4][32]={{0,65,66,48,255,255,255,255,15,5,0,0,14,0,1,0}};
    for (int i=1;i<4;i++) memcpy(h[i],h[0],32);
    assert(record_ok(h,9,0));
    for (int i=0;i<4;i++) for (int j=0;j<32;j++) {
        h[i][j]^=1;
        assert(!record_ok(h,9,0));
        h[i][j]^=1;
    }
    for (unsigned n=0;n<256;n++) {
        for (int i=0;i<4;i++) h[i][9]=n;
        assert(record_ok(h,9,0)==(n<=6));
    }
    for (unsigned b=0;b<2;b++) {
        unsigned char *source=h[0]+8+4*b, *peer=h[0]+8+4*(1-b);
        memcpy(source,"\017\000\001\002",4);
        memcpy(peer,"\016\000\000\000",4);
        for (int i=1;i<4;i++) memcpy(h[i],h[0],32);
        assert(record_ok(h,10,b) && !record_ok(h,9,b) && !record_ok(h,10,1-b));
        peer[2]=1;
        for (int i=1;i<4;i++) memcpy(h[i],h[0],32);
        assert(!record_ok(h,10,b));
    }
    struct ab_live l={0};
    assert(!release_info(&l,"08\n0123456789abcdef0123456789abcdef\na\n"));
    assert(!release_info(&l,"7\n0123456789abcdef0123456789abcdef\na\n"));
    assert(!release_info(&l,"8\n0123456789abcdef0123456789abcdef\nb\nextra"));
    assert(release_info(&l,"8\n0123456789abcdef0123456789abcdef\nb\n") && l.active);
    char duplicate[]="bootslot=a bootslot=a",owner[]="bootslot=b ubi.mtd=42";
    assert(!command_ok(duplicate,0) && !command_ok(owner,1));
    strcpy(l.state,"confirmed");
    for (int b=0;b<2;b++) {
        l.active=b;
        char cmd[]="console=tty0 bootslot=a";
        cmd[sizeof(cmd)-2]+=b;
        assert(command_ok(cmd,b));
        for (int i=0;i<50;i++) {
            int want=i==3 || i==29 || i==42 || (b?(i==27 || i==28):(i==40 || i==41));
            assert(ab_partition_writable(i,regions[i].name,b,9,0)==want);
            assert(ab_partition_writable(i,regions[i].name,0,8,1)==(i==3 || i==29));
            int peer=b ? i==10 || i==11 || (i>=17 && i<=29) || i==43
                       : i==12 || i==13 || (i>=30 && i<=42) || i==44;
            assert(ab_partition_writable(i,regions[i].name,b,10,0)==(i==3 || i==(b?42:29) || peer));
        }
        strcpy(l.control,b?"0e0301000f040100":"0f0401000e030100");
        l.uptime=300;
        assert(!download_ok(&l));
        l.uptime++;
        assert(download_ok(&l));
        l.control[b*8+3]='5';
        assert(!download_ok(&l));
        l.control[b*8+3]='0';
        l.control[(1-b)*8+3]='4';
        assert(!download_ok(&l));
    }
    unsigned ports=0;
    assert(!listener("0: 00000000:15B3 00000000:0000 0A",&ports));
    assert(!listener("1: 00000000000000000000000000000000:15B3 00:0000 0A",&ports));
    assert(listener("0: 00000000:15B3 00000000:0000 01",&ports));
    assert(listener("1: 00000000:0016 00000000:0000 0A",&ports) && ports==1);
    assert(!listener("incomplete",&ports));
    struct ab_release r={.serial=l.serial};
    strcpy(r.batch,l.batch);
    l.active=2;
    assert(ab_check_seed(&l,&r)==-1);
    l.active=1;
    l.rollback=1;
    assert(ab_check_seed(&l,&r)==-1);
    assert(ab_services(&l)==-1);
    assert(ab_download_ready(&l)==-1);
    return 0;
}
""")
            binary = folder / "board"
            subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                            "-static", "-ffunction-sections", "-Wl,--gc-sections",
                            "-I", folder, "-I", src, "-I", usr / "include",
                            main, src / "abmanifest.c", src / "abmedia.c", src / "abtxn.c",
                            src / "abcache.c",
                            "-L", usr / "lib", "-lmbedcrypto", "-o", binary],
                           env=env, check=True, timeout=60)
            self.assertEqual(binary.read_bytes()[18:20], b"\xb7\0")
            subprocess.run(["qemu-aarch64", binary], check=True, timeout=10)
