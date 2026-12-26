"""Physical AB256 policy exercised without opening board device nodes."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, mtdpolicy, abrelease, image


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
            rows = "".join(f'{{"{n}","{start}","{size}"}},\n' for n, start, size in mtdpolicy.geometry())
            (folder / "abrefs.h").write_text(
                'static const struct region { const char *name,*offset,*size; } regions[]={' + rows + '};\n')
            (folder / "abunit.h").write_text('#define AB_UNIT_SHA256 "' + '4'*64 + '"\n')
            src = HERE / "nand"
            cc, env = image.toolchain()
            usr = image.TREE / "staging_dir" / image.TARGET / "usr"
            env["TMPDIR"] = tmp
            main = folder / "policy.c"
            main.write_text(r"""
#include "abboard.c"
#include <assert.h>
static void make_marker(const char *path)
{
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL,0600);
    assert(fd>=0 && !close(fd));
}
static void check_selectors(unsigned serial,int success)
{
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        selectors("chosen/",NULL,serial);
        selectors("nand-a/","ab-a",serial);
        selectors("nand-b/","ab-b",serial);
        _exit(0);
    }
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status));
    assert((WEXITSTATUS(status)==0)==success);
}
int main(void)
{
    assert(!mkdir("chosen",0700) && !mkdir("nand-a",0700) && !mkdir("nand-b",0700));
    make_marker("nand-a/rg500l,ab-a");
    make_marker("nand-b/rg500l,ab-b");
    for (unsigned serial=38;serial<=41;serial++) check_selectors(serial,serial!=39);
    make_marker("chosen/rg500l,med-resident");
    for (unsigned serial=38;serial<=41;serial++) check_selectors(serial,serial>=39);
    make_marker("nand-a/rg500l,med-resident");
    check_selectors(40,0);
    assert(!unlink("nand-a/rg500l,med-resident"));
    make_marker("chosen/rg500l,med-trial");
    check_selectors(39,0);
    check_selectors(40,0);
    assert(!unlink("chosen/rg500l,med-trial"));
    int marker=open("chosen/rg500l,med-resident",O_WRONLY);
    assert(marker>=0 && write(marker,"x",1)==1 && !close(marker));
    check_selectors(39,0);
    check_selectors(41,0);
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
    assert(release_info(&l,"10\n0123456789abcdef0123456789abcdef\nb\n") && l.active);
    char duplicate[]="bootslot=a bootslot=a",owner[]="bootslot=b ubi.mtd=42";
    assert(!command_ok(duplicate,0) && !command_ok(owner,1));
    strcpy(l.state,"confirmed");
    for (int b=0;b<2;b++) {
        l.active=b;
        char cmd[]="console=tty0 bootslot=a";
        cmd[sizeof(cmd)-2]+=b;
        assert(command_ok(cmd,b));
        for (int i=0;i<50;i++) {
            int peer=b ? i==10 || i==11 || (i>=17 && i<=29) || i==43
                       : i==12 || i==13 || (i>=30 && i<=42) || i==44;
            assert(ab_partition_writable(i,regions[i].name,b)==(i==3 || i==(b?42:29) || peer));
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
    l.serial=9;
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
            subprocess.run(["qemu-aarch64", binary], cwd=folder, check=True, timeout=10)
