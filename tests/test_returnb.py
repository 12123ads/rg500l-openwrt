"""Return-to-B policy and optional isolated NAND exercise. No host device access."""
import gzip
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest

from tests.test_nand_ubi import TOP, WORK, run_c

SOURCE = TOP / "firmware/nand/returnb.c"
SIM = WORK / "sim/linux"
STAGING = WORK / "openwrt/staging_dir"
QEMU = TOP / "work/qemu/usr"
FLAGS = ["-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s"]

POLICY = r"""
#include <assert.h>
static image_t input, expected;
static const unsigned char first[16] = {
    0,65,66,48,255,255,255,255,15,1,1,0,14,0,1,0
};

int main(void)
{
    for (int i=0; i<COPIES; i++) {
        for (int j=0; j<BLOCK; j++)
            input[i][j]=(j+17*i)%251;
        memcpy(input[i]+HEADER,first,16);
    }
    assert(eligible(input));
    memcpy(expected,input,sizeof(input));
    for (int j=0; j<16; j++) {
        for (int i=0; i<COPIES; i++) {
            input[i][HEADER+j]^=1;
            assert(!eligible(input));
            input[i][HEADER+j]^=1;
        }
        for (int i=0; i<COPIES; i++) input[i][HEADER+j]^=1;
        assert(!eligible(input));
        memcpy(input,expected,sizeof(input));
    }
    for (int i=0; i<COPIES; i++) {
        exchange_priority(input[i]);
        expected[i][HEADER+8]=14;
        expected[i][HEADER+12]=15;
    }
    assert(!memcmp(input,expected,sizeof(input)));
    assert(!eligible(input));
}
"""

# The production executable must reject virt. In the independent test init,
# replace only the entry point name to exercise its private lock and NAND
# transaction directly, after checking the real simulator identity. No fake
# production board, mounted system, chosen properties or uptime.
GUEST = r"""
#define main returnb_main
#ifdef VISIT_GUEST
#include "abvisit.c"
#elif defined(HEALTH_GUEST)
#include "abhealth.c"
#else
#include "returnb.c"
#endif
#undef main
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <stddef.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/reboot.h>
#include <sys/wait.h>

enum scenario { BOARD, INSPECT, SWAP, WRITE_ERROR, SYNC_ERROR, DAMAGED, INTERRUPT, ECC_ERROR };
static image_t original, wanted;
static int damage;
#ifdef HEALTH_GUEST
static int bad_ecc;
#include <stdarg.h>
int __real_ioctl(int, int, ...);
int __wrap_ioctl(int fd, int request, ...)
{
    va_list args;
    va_start(args, request);
    void *arg = va_arg(args, void *);
    va_end(args);
    int result = __real_ioctl(fd, request, arg);
    if (!result && bad_ecc && (unsigned)request == ECCGETSTATS)
        ((struct mtd_ecc_stats *)arg)->failed = 1;
    return result;
}
#endif

ssize_t __real_pwrite(int, const void *, size_t, off_t);
ssize_t __wrap_pwrite(int fd, const void *buf, size_t len, off_t at)
{
    unsigned char changed[PAGE];
    if (damage && at == (off_t)sizeof(image_t)-PAGE && len == PAGE) {
        memcpy(changed, buf, PAGE);
        changed[PAGE-1] ^= 1;
        buf = changed;
    }
    return __real_pwrite(fd, buf, len, at);
}

static void inject(int nr, unsigned action)
{
    struct sock_filter filter[] = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data,nr)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K,nr,0,1),
        BPF_STMT(BPF_RET | BPF_K,action),
        BPF_STMT(BPF_RET | BPF_K,SECCOMP_RET_ALLOW),
    };
    struct sock_fprog prog = { .len=4, .filter=filter };
    CHECK(!prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0));
    CHECK(!prctl(PR_SET_SECCOMP,SECCOMP_MODE_FILTER,&prog));
}

static void guest_only(void)
{
    expect(DT "model","linux,dummy-virt",sizeof("linux,dummy-virt"));
    char cmd[sizeof(GUEST_CMD)+1];
    int fd=open("/proc/cmdline",O_RDONLY|SAFE);
    CHECK(fd>=0 && read(fd,cmd,sizeof(cmd))==(ssize_t)sizeof(GUEST_CMD) && !close(fd));
    CHECK(!memcmp(cmd,GUEST_CMD "\n",sizeof(GUEST_CMD)));
    TEXT(ATTR "name","NAND simulator partition 3");
    TEXT(ATTR "size","1048576");
    TEXT(ATTR "writesize","4096");
    TEXT(ATTR "erasesize","262144");
}

static void attempt(enum scenario op, int success)
{
    guest_only();
    pid_t pid=fork();
    CHECK(pid>=0);
    if (!pid) {
        if (op==BOARD) {
            char id[38];
            int fd=open("/proc/sys/kernel/random/boot_id",O_RDONLY|SAFE);
            CHECK(fd>=0 && read(fd,id,sizeof(id))==37 && !close(fd));
            id[36]=0;
#ifdef VISIT_GUEST
            execl("/returnb","abvisit",id,"from-a","invalid","--check",(char *)NULL);
#elif defined(HEALTH_GUEST)
            execl("/returnb","abhealth",id,"--check",(char *)NULL);
#else
            execl("/returnb","returnb",id,"--swap-priorities",(char *)NULL);
#endif
            _exit(99);
        }
        int lock=lock_slot();
        if (op==WRITE_ERROR) inject(SYS_pwrite64,SECCOMP_RET_ERRNO|EIO);
        if (op==SYNC_ERROR) inject(SYS_sync,SECCOMP_RET_ERRNO|EIO);
        if (op==INTERRUPT) inject(SYS_sync,SECCOMP_RET_KILL_PROCESS);
        damage=op==DAMAGED;
#ifdef VISIT_GUEST
        unsigned char sum[32];
        char pin[65];
        CHECK(!mbedtls_sha256((const unsigned char *)original, sizeof(original),sum,0));
        for(int i=0; i<32; i++) snprintf(pin+2*i,3,"%02x",sum[i]);
        bad_ecc = op == ECC_ERROR;
        visit(VISIT_GUEST == 2, op != INSPECT, pin);
#elif defined(HEALTH_GUEST)
        static image_t image;
        bad_ecc = op == ECC_ERROR;
        snapshot(image);
        if (op != INSPECT) record_health(image);
#else
        maintain(op!=INSPECT);
#endif
        CHECK(!close(lock));
        _exit(0);
    }
    int status;
    CHECK(waitpid(pid,&status,0)==pid);
    if (op==INTERRUPT)
        CHECK(WIFSIGNALED(status) && WTERMSIG(status)==SIGSYS);
    else
        CHECK(WIFEXITED(status) && WEXITSTATUS(status)==(success ? 0 : 1));
}

static void seed(int conflict, int missing)
{
    guest_only();
    CHECK(!mount("tmpfs","/tmp","tmpfs",MS_NODEV|MS_NOSUID,NULL));
    int lock=open(SLOT_LOCK,O_WRONLY|O_CREAT|O_EXCL|SAFE,0600);
    CHECK(lock>=0 && !close(lock));
    int fd=open_misc(O_RDWR);
    memset(original,255,sizeof(original));
    for (int i=0;i<COPIES;i++) {
        struct erase_info_user e={.start=i*BLOCK,.length=BLOCK};
        unsigned char *p=original[i];
        memset(p,17+i,PAGE);
        memset(p+BLOCK-PAGE,41+i,PAGE);
        memcpy(p+HEADER,"\0AB0\xff\xff\xff\xff\x0f\x01\x01\x00\x0e\x00\x01\x00",16);
#ifdef HEALTH_GUEST
#ifdef VISIT_GUEST
        p[HEADER+9]=0;
        if(VISIT_GUEST==2) {
            p[HEADER+8]=14;
            p[HEADER+12]=15;
            p[HEADER+13]=1;
        }
#else
        p[HEADER+9]=3;
#endif
        memset(p+HEADER+16,255,16);
#endif
        if (conflict && i==3) p[HEADER+9]^=1;
        if (missing) p[HEADER+14]=0;
        CHECK(!ioctl(fd,MEMERASE,&e));
        CHECK(pwrite(fd,p,PAGE,i*BLOCK)==PAGE);
        CHECK(pwrite(fd,p+BLOCK-PAGE,PAGE,(i+1)*BLOCK-PAGE)==PAGE);
    }
    CHECK(!close(fd));
    memcpy(wanted,original,sizeof(wanted));
}

static void verify_image(void)
{
    static image_t seen;
    int fd=open_misc(O_RDONLY);
    for(int i=0;i<COPIES;i++)
        CHECK(pread(fd,seen[i],BLOCK,i*BLOCK)==BLOCK);
    CHECK(!close(fd) && !memcmp(seen,wanted,sizeof(seen)));
}

static void swapped(int i)
{
#ifdef VISIT_GUEST
    wanted[i][HEADER+8]=VISIT_GUEST==2 ? 15 : 14;
    wanted[i][HEADER+12]=VISIT_GUEST==2 ? 14 : 15;
    wanted[i][HEADER+13]=0;
#elif defined(HEALTH_GUEST)
    wanted[i][HEADER+9]=0;
#else
    wanted[i][HEADER+8]=14;
    wanted[i][HEADER+12]=15;
#endif
}

int main(void)
{
    if (getpid()!=1 || geteuid()!=0) return 1;
    setvbuf(stdout,NULL,_IONBF,0);
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    guest_only();
    seed(0,0);
    attempt(BOARD,0);
    absent(STARTED);
    verify_image();
    puts("RETURNB production refused virt");
#ifdef HEALTH_GUEST
    int held = lock_slot();
    attempt(SWAP,0);
    CHECK(!close(held));
    attempt(ECC_ERROR,0);
    absent(STARTED);
    verify_image();
    puts("ABHEALTH concurrent lock and ECC error refused");
#endif
    attempt(INSPECT,1);
    absent(STARTED);
    verify_image();
    attempt(SWAP,1);
    for(int i=0;i<COPIES;i++) swapped(i);
    verify_image();
    CHECK(!access(STARTED,F_OK));
    attempt(SWAP,0);
    verify_image();
    CHECK(!umount("/tmp"));
    puts("RETURNB check, swap, all bytes, repeat OK");
    for(int k=0;k<2;k++) {
        seed(k==0,k==1);
        attempt(SWAP,0);
        absent(STARTED);
        verify_image();
        CHECK(!umount("/tmp"));
    }
    puts("RETURNB conflict and missing success refused");
    for(int op=WRITE_ERROR;op<=INTERRUPT;op++) {
        seed(0,0);
        attempt(op,0);
        if (op==WRITE_ERROR) memset(wanted[3],255,BLOCK);
        else swapped(3);
        if (op==DAMAGED) wanted[3][BLOCK-1]^=1;
        CHECK(!access(STARTED,F_OK));
        verify_image();
        attempt(SWAP,0);
        verify_image();
        CHECK(!umount("/tmp"));
    }
    puts("RETURNB write, sync, readback and interruption stopped before block 2");
#ifdef HEALTH_GUEST
    puts("ABHEALTH SIM PASS");
#else
    puts("RETURNB SIM PASS");
#endif
    reboot(RB_POWER_OFF);
    return 1;
}
"""


class ReturnB(unittest.TestCase):
    def test_fixed_transition(self):
        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            run_c(Path(folder), '#define RETURNB_POLICY_ONLY\n#include "' + str(SOURCE) +
                  '"\n' + POLICY)

    @unittest.skipUnless(os.environ.get("RG500L_RETURNB_QEMU") == "1",
                         "requires the local OpenWrt toolchain and QEMU nandsim kernel")
    def test_nandsim(self):
        self.nandsim()

    @unittest.skipUnless(os.environ.get("RG_ABHEALTH_QEMU") == "1",
                         "requires authenticated AB256 inputs and QEMU nandsim")
    def test_health_nandsim(self):
        from firmware import abhealth
        refs = abhealth.references(Path(os.environ["RG_CELLULAR_PACKAGE"]).absolute(),
                                   Path(os.environ["RG_RESIDENT_BOOT"]).absolute(),
                                   Path(os.environ["RG_AB_BACKUP"]).absolute())
        self.nandsim(refs)

    @unittest.skipUnless(os.environ.get("RG_ABVISIT_QEMU") == "1",
                         "requires authenticated AB256 inputs and QEMU nandsim")
    def test_visit_nandsim(self):
        from firmware import abhealth
        refs = abhealth.references(*(Path(os.environ[k]).absolute() for k in
                                     ("RG_CELLULAR_PACKAGE", "RG_RESIDENT_BOOT", "RG_AB_BACKUP")))
        for direction in (1, 2):
            with self.subTest(source=direction):
                self.nandsim(refs, direction)

    def nandsim(self, refs=None, visit=0):
        self.assertNotEqual(os.geteuid(), 0)
        cc, = STAGING.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            d = Path(folder)
            env = dict(TMPDIR=folder, HOME=folder, LC_ALL="C", STAGING_DIR=str(STAGING),
                       PATH=str(STAGING / "host/bin") + ":/usr/bin:/bin")
            cmdline = ("console=ttyAMA0 panic=1 loglevel=4 rgtest=returnb-" + secrets.token_hex(12) +
                       " nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 nandsim.overridesize=10"
                       " nandsim.bch=12 nandsim.parts=16,8,4,4")
            flags = []
            if refs:
                from firmware import abhealth
                from firmware.full import install
                usr = STAGING / install.TARGET / "usr"
                name = "abvisit" if visit else "abhealth"
                abhealth.compile_helper(d, refs, name=name)
                (d/name).rename(d/"returnb")
                flags = ["-DHEALTH_GUEST", "-I", d, "-I", usr/"include",
                         "-Wl,--wrap=ioctl", "-L", usr/"lib", "-lmbedcrypto"]
                if visit:
                    flags.append("-DVISIT_GUEST=" + str(visit))
            else:
                name = "returnb"
                subprocess.run([cc, *FLAGS, SOURCE, "-o", d/"returnb"], cwd=d, env=env,
                               check=True, timeout=20)
            subprocess.run([cc, *FLAGS, "-I", SOURCE.parent, '-DGUEST_CMD="' + cmdline + '"',
                            "-Wl,--wrap=pwrite", "-x", "c", "-", "-x", "none", *flags, "-o", d/"init"],
                           input=GUEST, text=True, cwd=d, env=env, check=True, timeout=20)
            listing = "".join(f"dir /{name} 755 0 0\n" for name in ("dev", "proc", "sys", "tmp"))
            listing += "nod /dev/console 600 0 0 c 5 1\n"
            listing += "".join(f"file /{name} {d/name} 755 0 0\n" for name in ("init", "returnb"))
            (d/"list").write_text(listing)
            cpio = subprocess.check_output([SIM/"usr/gen_init_cpio", "-t", "0", d/"list"],
                                           cwd=d, env=env, timeout=10)
            (d/"initrd").write_bytes(gzip.compress(cpio, mtime=0))
            cmd = ["qemu-system-aarch64"]
            if (QEMU/"bin/qemu-system-aarch64").is_file():
                cmd = [QEMU/"bin/qemu-system-aarch64", "-L", QEMU/"share/qemu"]
                env["LD_LIBRARY_PATH"] = str(QEMU/"lib")
            cmd += ["-no-user-config", "-nodefaults", "-nographic", "-no-reboot",
                    "-nic", "none", "-monitor", "none", "-serial", "stdio", "-accel", "tcg",
                    "-machine", "virt,gic-version=3", "-cpu", "cortex-a55", "-m", "384",
                    "-kernel", SIM/"arch/arm64/boot/Image", "-initrd", d/"initrd", "-append", cmdline]
            log = subprocess.check_output(cmd, cwd=d, env=env, stderr=subprocess.STDOUT,
                                          input=b"", timeout=30)
            self.assertIn(b"ABHEALTH SIM PASS" if refs else b"RETURNB SIM PASS", log, log[-2000:])
            self.assertNotIn(b"Kernel panic", log)
            print(name, "SHA256", hashlib.sha256((d/"returnb").read_bytes()).hexdigest())
            for line in log.splitlines():
                if line.startswith((b"RETURNB ", b"ABHEALTH ")):
                    print(line.decode("ascii"))
