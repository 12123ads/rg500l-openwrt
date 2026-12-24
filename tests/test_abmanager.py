"""Boot policy and maintenance locking in isolated temporary directories."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image


PROGRAM = r"""
#include <assert.h>
#include <stdlib.h>
#include <sys/wait.h>

static void test_lock(void)
{
    int reader=open("lock",O_CREAT|O_RDONLY,0600);
    assert(reader>=0 && !maintenance_lock(reader,1,0,NULL));
    int writer=open("lock",O_RDWR);
    assert(writer>=0 && maintenance_lock(writer,0,0,NULL));
    assert(!close(writer));
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        close(reader);
        writer=open("lock",O_RDWR);
        assert(writer>=0 && !maintenance_lock(writer,0,1,"marker"));
        _exit(0);
    }
    struct flock gate;
    do {
        gate=(struct flock){.l_type=F_WRLCK,.l_whence=SEEK_SET};
        assert(!fcntl(reader,F_GETLK,&gate));
        if (gate.l_type==F_UNLCK)
            usleep(1000);
    } while (gate.l_type==F_UNLCK);
    int other=open("lock",O_RDWR);
    assert(other>=0 && maintenance_lock(other,1,0,NULL));
    assert(!close(other));
    other=open("lock",O_RDWR);
    assert(other>=0 && maintenance_lock(other,0,1,"marker"));
    assert(!close(other) && !close(reader));
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
}

static struct ab_live saved;
static int calls, failed;
int ab_factory_control(const struct ab_live *l,const char *next)
{
    assert(l->active == saved.active && !strcmp(l->control,saved.control));
    calls++;
    if (failed) return -1;
    strcpy(saved.control,next);
    return 0;
}
int ab_plan(const struct ab_live *l,const struct ab_package *p,const struct ab_package *q,
            const char *purpose,int apply)
{
    assert(l->serial==p->r.serial && p==q && apply);
    if (!strcmp(purpose,"mirror")) calls+=100;
    else { assert(!strcmp(purpose,"repair")); calls+=1000; }
    return failed?-1:0;
}
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *hash)
{ (void)l; (void)r; (void)hash; abort(); }

static void status_evidence(void)
{
    struct ab_live l={.active=1,.serial=12,.state="confirmed",.control="0e0600000f000100"};
    struct ab_package p={.r={.version=2,.serial=12}};
    struct ab_txn t={.serial=10,.purpose="mirror",.phase="complete",.source='a',.target='b',
                     .control="0f0001000e000100",.boot_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"};
    memset(t.batch,'b',32);
    memset(t.config_sha256,'c',64);
    memset(t.manifest_sha256,'d',64);
    memset(l.batch,'e',32);
    strcpy(p.r.batch,l.batch);
    memset(p.r.manifest_sha256,'f',64);
    assert(!ab_txn_write(".",&t) && !ab_status(&l,&p));
    t.serial=12;
    strcpy(t.phase,"standby");
    strcpy(t.manifest_sha256,p.r.manifest_sha256);
    strcpy(t.batch,p.r.batch);
    assert(!ab_txn_write(".",&t) && !ab_status(&l,&p));
}

int main(void)
{
    test_lock();
    status_evidence();
    struct ab_package p={.r={.serial=18,.version=2}};
    memset(p.r.batch,'b',32);
    memset(p.r.manifest_sha256,'c',64);
    for (unsigned i=0;i<2;i++) {
        struct ab_txn t={.serial=18,.source='b'-i,.target='a'+i,.purpose="upgrade",.phase="pending",
                         .boot_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",.config_sha256=AB_RESET_SHA256};
        struct ab_live l={.serial=18,.id="12345678-1234-4123-8123-123456789abc",.active=i,
                          .state="pending",.uptime=650};
        strcpy(t.batch,p.r.batch);
        strcpy(t.manifest_sha256,p.r.manifest_sha256);
        strcpy(t.control,i?"0e0001000f030000":"0f0300000e000100");
        strcpy(l.control,t.control);
        for (char n='0';n<='6';n++) {
            l.control[8*i+3]=n;
            calls=0;
            assert(!reconcile(&l,&p,&t) && calls==100);
        }
        calls=0;
        l.control[8*i+3]='7';
        assert(reconcile(&l,&p,&t) && !calls);
        l.control[8*i+3]='5';
        t.batch[0]='d';
        assert(reconcile(&l,&p,&t) && !calls);
        strcpy(t.batch,p.r.batch);
        strcpy(t.phase,"complete");
        strcpy(t.purpose,"mirror");
        t.source='a'+i;
        t.target='b'-i;
        strcpy(t.control,i?"0e0001000f000100":"0f0001000e000100");
        failed=1;
        assert(reconcile(&l,&p,&t) && calls==100);
        failed=0;
        assert(!reconcile(&l,&p,&t) && calls==200);
        strcpy(l.state,"confirmed");
        strcpy(l.control,t.control);
        for (char n='1';n<='6';n++) {
            l.control[8*i+3]=n;
            saved=l;
            calls=0;
            assert(!reconcile(&l,&p,&t) && calls==1 && count(&saved,i)==0);
        }
        l=saved;
        calls=0;
        l.control[8*(1-i)+3]='3';
        assert(!reconcile(&l,&p,&t) && !calls);
        l.control[8*(1-i)+3]='4';
        assert(!reconcile(&l,&p,&t) && calls==1000);
        strcpy(l.state,"recovery");
        l.control[8*(1-i)+5]='0';
        calls=0;
        assert(!reconcile(&l,&p,&t) && calls==1000);
        p.r.version=1;
        assert(reconcile(&l,&p,&t) && calls==1000);
        p.r.version=2;
    }
}
"""


class Manager(unittest.TestCase):
    def test_reconcile_and_lock_conflicts(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            src = HERE / "nand"
            raw = (src / "abmanager.c").read_text()
            code = ('#define _GNU_SOURCE\n#include "abruntime.h"\n#undef AB_STATE\n'
                    '#define AB_STATE "."\n#define main device_entry\n' + raw +
                    "\n#undef main\n" + PROGRAM)
            cc, env = image.toolchain()
            usr = Path(env["STAGING_DIR"]) / "target-aarch64_cortex-a53_musl/usr"
            subprocess.run([cc, "-std=gnu11", "-Os", "-Werror", "-Wall", "-Wextra", "-static",
                            "-ffunction-sections", "-Wl,--gc-sections", "-I", src, "-I", usr/"include",
                            "-x", "c", "-", src/"abtxn.c", "-L", usr/"lib", "-lmbedcrypto",
                            "-o", d/"manager"], cwd=d, env=dict(env, TMPDIR=name), input=code,
                           text=True, check=True, timeout=30)
            (d / "marker").write_text("confirmed\n")
            run = subprocess.run(["qemu-aarch64", d/"manager"], cwd=d, check=True, timeout=10,
                                 capture_output=True, text=True)
            reports = [json.loads(line) for line in run.stdout.splitlines()]
            self.assertEqual([(r["phase"], r["evidence"]) for r in reports],
                             [("unknown", "none"), ("standby", "seed")])
