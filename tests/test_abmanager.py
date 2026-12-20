"""Boot policy and maintenance locking in isolated temporary directories."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, ubiprobe


PROGRAM = r"""
#include <assert.h>
#include <stdlib.h>
#include <sys/wait.h>

static void test_lock(int timer)
{
    int reader=open("lock",O_CREAT|O_RDONLY,0600);
    assert(reader>=0 && !maintenance_lock(reader,1,0,0,NULL));
    int writer=open("lock",O_RDWR);
    assert(writer>=0 && maintenance_lock(writer,0,0,0,NULL));
    assert(!close(writer));
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        close(reader);
        writer=open("lock",O_RDWR);
        assert(writer>=0 && !maintenance_lock(writer,0,timer,!timer,"marker"));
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
    assert(other>=0 && maintenance_lock(other,1,0,0,NULL));
    assert(!close(other));
    other=open("lock",O_RDWR);
    assert(other>=0 && maintenance_lock(other,0,0,1,"marker"));
    assert(!close(other) && !close(reader));
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
}

static struct ab_live saved;
static int calls, failed;
int ab_control(const struct ab_live *l,const char *next)
{
    assert(l->active == saved.active && !strcmp(l->control,saved.control));
    calls++;
    if (failed) return -1;
    strcpy(saved.control,next);
    return 0;
}
int ab_factory_control(const struct ab_live *l,const char *next) { return ab_control(l,next); }
int ab_live_read(struct ab_live *l) { *l=saved; return 0; }
int ab_restart(void) { calls+=10; return 0; }
int ab_services(const struct ab_live *l) { return l->rollback?-1:0; }
int ab_complete(const struct ab_live *l,const struct ab_package *p)
{ assert(!l->rollback && l->serial==p->r.serial); calls+=100; return 0; }
int ab_fault(const struct ab_live *l,const struct ab_package *p)
{ assert(!l->rollback && l->serial==p->r.serial); calls+=1000; return 0; }
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *hash)
{ (void)l; (void)r; (void)hash; abort(); }

static void status_evidence(void)
{
    struct ab_live l={.active=1,.serial=12,.state="confirmed",.control="0e0600000f000100"};
    struct ab_package p={.r={.version=2,.serial=12}};
    struct ab_txn t={.serial=8,.purpose="mirror",.phase="complete",.source='a',.target='b',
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

static void field_trial(void)
{
    struct ab_live l={.serial=13,.state="pending",.control=AB_RESIDENT_LAST,
                      .id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"};
    struct ab_package p={.r={.serial=13,.version=2}};
    struct ab_txn t={.serial=13,.source='b',.target='a',.purpose=AB_RESIDENT_PURPOSE,
        .phase="pending",.control=AB_RESIDENT_TRIAL,.boot_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        .config_sha256=AB_RESET_SHA256};
    memset(p.r.batch,'b',32);
    memset(p.r.manifest_sha256,'c',64);
    strcpy(l.batch,p.r.batch);
    strcpy(t.batch,p.r.batch);
    strcpy(t.manifest_sha256,p.r.manifest_sha256);
    calls=0;
    assert(!reconcile(&l,&p,&t) && !calls); /* No mirror or automatic confirmation. */
    struct ab_txn missing={0};
    assert(reconcile(&l,&p,&missing) && !calls);
    struct ab_txn wrong=t;
    strcpy(wrong.purpose,"upgrade");
    strcpy(wrong.control,"0f0300000e000100");
    assert(reconcile(&l,&p,&wrong) && !calls);
    l.uptime=299;
    assert(expired(&l,l.id,l.control) && !calls);
    l.uptime=300;
    saved=l;
    assert(!expired(&l,l.id,l.control) && calls==11 && !strcmp(saved.control,"0e0600000f000100"));
    calls=0;
    strcpy(l.state,"confirmed");
    strcpy(l.control,"0f0101000e000100");
    saved=l;
    assert(!reconcile(&l,&p,&t) && calls==1 && !strcmp(saved.control,AB_RESIDENT_GOOD));
    strcpy(l.control,"0f0101000e050100"); /* Even an exhausted B is not a repair authorization. */
    assert(reconcile(&l,&p,&t) && calls==1);
    calls=0;
}

int main(void)
{
    field_trial();
    test_lock(0);
    test_lock(1);
    status_evidence();
    struct ab_package p={.r.serial=8};
    for (int i=0;i<2;i++) {
        struct ab_txn t={.serial=8,.source='b'-i,.target='a'+i,.phase="pending"};
        struct ab_live l={.serial=8,.id="12345678-1234-4123-8123-123456789abc",.active=i,
                          .state="pending",.uptime=239};
        const char *first=i?"0e0001000f050000":"0f0500000e000100";
        const char *last=i?"0e0001000f060000":"0f0600000e000100";
        strcpy(l.control,first);
        calls=0;
        assert(!reconcile(&l,&p,&t) && calls==100);
        calls=0;
        l.uptime=240;
        assert(reconcile(&l,&p,&t) && !calls);
        l.uptime=299;
        assert(expired(&l,l.id,first) && !calls);
        l.uptime=300;
        assert(expired(&l,"other",first) && expired(&l,l.id,last) && !calls);
        l.rollback=1;
        assert(reconcile(&l,&p,&t) && !calls);
        saved=l;
        failed=1;
        assert(expired(&l,l.id,first) && calls==1);
        calls=failed=0;
        assert(expired(&l,l.id,first) && !calls);
        assert(!unlink("expired"));
        assert(!expired(&l,l.id,first) && calls==11 && !strcmp(saved.control,last));
        struct ab_live again=saved;
        again.rollback=0;
        again.id[0]='a';
        again.uptime=200;
        assert(reconcile(&again,&p,&t) && calls==11);
        again.uptime=300;
        assert(expired(&again,again.id,again.control) && calls==11);
        assert(!unlink("expired"));
        calls=0;
        l=saved;
        assert(!expired(&l,l.id,last) && calls==10);
        assert(!unlink("expired"));
        l.rollback=0;
        strcpy(l.state,"confirmed");
        strcpy(t.phase,"complete");
        strcpy(l.control,i?"0e0001000f020100":"0f0201000e000100");
        calls=0;
        assert(expired(&l,l.id,l.control) && !calls);
        l.uptime=18;
        if (!i) {
            strcpy(t.phase,"await-return");
            strcpy(t.purpose,"bootstrap");
            assert(!reconcile(&l,&p,&t) && !calls);
            strcpy(t.phase,"complete");
            strcpy(t.purpose,"mirror");
        }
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
        calls=0;
        for (unsigned j=0;j<3;j++) {
            strcpy(t.phase,(const char*[]){"prepared","writing","failed"}[j]);
            assert(reconcile(&l,&p,&t) && !calls);
        }
        p.r.version=2;
        t.serial=l.serial=p.r.serial=10;
        /* S99 follows the success bit and retry count on each boot. */
        l.uptime=500;
        strcpy(l.state,"pending");
        strcpy(l.control,i?"0e0201000f030000":"0f0300000e020100");
        assert(expired(&l,l.id,l.control));
        assert(!reconcile(&l,&p,&t) && calls==100);
        strcpy(l.state,"confirmed");
        strcpy(l.control,i?"0e0301000f020100":"0f0201000e030100");
        saved=l;
        assert(!reconcile(&l,&p,&t) && calls==101 && !count(&saved,i));
        assert(!reconcile(&saved,&p,&t) && calls==101);
        l.control[8*(1-i)+3]='4';
        assert(!reconcile(&l,&p,&t) && calls==1101);
        p.r.version=1;
        p.r.serial=8;
    }
}
"""


class Manager(unittest.TestCase):
    def test_after_boot(self):
        script = (HERE / "native/ab-download").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            program = d / "rg-ab"
            program.write_text('#!/bin/sh\necho "$@" >> calls\nexit 7\n')
            program.chmod(0o700)
            script = (script.replace('"$PPID"', '1').replace('/rom/usr/sbin/rg-ab', './rg-ab')
                      .replace('/rom/', '/').replace('/proc/device-tree/', './tree/')
                      .replace('/proc/uptime', 'uptime').replace('/tmp/', './').replace('/etc/', './'))
            for path in ('rg500l/management-ready', 'rg500l/adbd.pid',
                         'dropbear/dropbear_ed25519_host_key', 'uhttpd.crt', 'uhttpd.key'):
                (d / path).parent.mkdir(exist_ok=True)
                (d / path).write_text("ready")
            release = d / 'rg500l/release'
            for serial, state, up, ready in [(8, 'pending', 239, True), (8, 'pending', 240, False),
                                            (8, 'pending', 300, False), (8, 'confirmed', 18, True),
                                            (8, 'recovery', 310, True), (10, 'pending', 500, True)]:
                with self.subTest(serial=serial, state=state, up=up):
                    release.write_text(f'{serial}\n')
                    (d / 'rg500l-resident-state').write_text(state + '\n')
                    (d / 'uptime').write_text(f'{up}.99 0.00\n')
                    (d / 'calls').write_text('')
                    run = subprocess.run(['sh', '-s', '--', '--after-boot'], cwd=d, timeout=3,
                                         input='pidof() { return 0; }\n' + script, text=True)
                    self.assertEqual(run.returncode, 7 if ready else 1)
                    self.assertEqual((d / 'calls').read_text(), 'reconcile\n' if ready else '')

    def test_deadlines_and_conflicts(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            d = Path(name)
            src = HERE / "nand"
            raw = (src / "abmanager.c").read_text()
            code = ('#define _GNU_SOURCE\n#include "abruntime.h"\n#undef AB_STATE\n'
                    '#define AB_STATE "."\n#define main device_entry\n' + raw +
                    "\n#undef main\n" + PROGRAM)
            cc, env = ubiprobe.toolchain()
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
