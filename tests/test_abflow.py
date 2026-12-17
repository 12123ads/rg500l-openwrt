"""Run the target flow and transaction codec against an in-memory controller."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image, ubiprobe
from firmware.full import install


HARNESS = r"""
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "."
#include "abflow.c"
#include <assert.h>
#include <stdlib.h>

static struct ab_live live;
static struct ab_package cur, incoming;
static struct ab_txn t, seed;
static unsigned writes, switches, boots, mask, seconds, freezes;
static int fault, reject, root, drift;
int ab_resume_root(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *s)
{
    assert(strcmp(l->id,s->boot_id) && ab_txn_matches(s,&p->r));
    return root;
}
static char applied[65];
int __wrap_clock_gettime(clockid_t id,struct timespec *ts)
{ assert(id==CLOCK_BOOTTIME); ts->tv_sec=seconds; return 0; }
int ab_live_read(struct ab_live *l){ *l=live; return 0; }
int ab_check_active(const struct ab_live *l,const struct ab_release *r)
{ return l->serial!=r->serial; }
int ab_check_peer(const struct ab_live *l,const struct ab_release *r)
{ assert(l && r); return reject; }
int ab_check_failed_peer(const struct ab_live *l,const struct ab_package *p)
{ return p->r.serial<=l->serial || reject; }
int ab_check_old_b(const struct ab_live *l){ return l->active; }
int ab_services(const struct ab_live *l){ return l->rollback; }
int ab_applied(char b[33],char d[65])
{ strcpy(b,live.batch); strcpy(d,applied); return 0; }
int ab_capture(char out[65]){ memset(out,drift?'d':'c',64); out[64]=0; return 0; }
int ab_load(const char *path,struct ab_package *p)
{ assert(!strcmp(path,AB_NEW)); *p=incoming; return 0; }
void ab_close_payloads(struct ab_payloads *p){ assert(p); }
int ab_previous(struct ab_release *r){ *r=cur.r; return 0; }
int ab_incoming(const struct ab_package *p){ freezes++; incoming=*p; return 0; }
int ab_prepare_io(const struct ab_live *l,const struct ab_release *r,unsigned *m)
{ assert(l && r); *m=mask; return 0; }
int ab_receipt(const struct ab_live *l,const struct ab_release *r,const char *c)
{ return l->serial!=r->serial || *c!='c'; }
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *c)
{ return ab_receipt(l,r,c); }
int ab_stage(const struct ab_package *p,const struct ab_release *r,
             const struct ab_txn *s,char path[256],char hash[65])
{
    assert(ab_txn_matches(s,&p->r) && !strcmp(s->phase,"pending") && r);
    seed=*s;
    strcpy(path,"media");
    strcpy(hash,"test");
    return close(open(path,O_WRONLY|O_CREAT|O_EXCL,0600));
}
int ab_control(const struct ab_live *l,const char *s)
{
    assert(!strcmp(l->control,live.control));
    switches++;
    strcpy(live.control,s);
    if (!strcmp(s,good[l->active])) strcpy(live.state,"confirmed");
    return 0;
}
int ab_program(const struct ab_live *l,const struct ab_package *p,const char *path,
               const char *hash,unsigned m)
{
    assert(!strcmp(l->control,isolated[l->active]) && p);
    if (root) assert(!*path && !*hash && m==mask && !(m&0x4000));
    else assert(!access(path,F_OK) && !strcmp(hash,"test") && m==(mask|0x4000));
    writes+=!!m;
    return fault;
}
int ab_restart(void){ boots++; return 0; }

int main(int argc,char **argv)
{
    assert(argc==3);
    unsigned a=atoi(argv[1]);
    const char *op=argv[2];
    live.active=a;
    live.serial=cur.r.serial=t.serial=8;
    strcpy(live.state,"confirmed");
    strcpy(live.control,good[a]);
    strcpy(live.id,"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa");
    strcpy(t.boot_id,"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb");
    memset(t.batch,'b',32);
    memset(t.manifest_sha256,'d',64);
    strcpy(live.batch,t.batch);
    strcpy(cur.r.batch,t.batch);
    strcpy(cur.r.manifest_sha256,t.manifest_sha256);
    ab_capture(t.config_sha256);
    strcpy(applied,t.config_sha256);
    t.target='a'+a;
    t.source='a'+1-a;
    strcpy(t.control,good[a]);
    strcpy(t.phase,"complete");
    strcpy(t.purpose,"mirror");
    assert(!ab_txn_write(".", &t));
    struct ab_package next=cur;
    next.r.serial++;
    next.r.batch[0]='a';
    next.r.manifest_sha256[0]='e';
    if (!strcmp(op,"replace")) {
        incoming=next;
        incoming.r.batch[0]='f';
        assert(!mkdir(AB_NEW,0700));
        const char *files[]={"manifest.json","manifest.sig",
            "a/boot-verified.img","a/root_ro.sig","a/rootfs.ubi",
            "b/boot-verified.img","b/root_ro.sig","b/rootfs.ubi"};
        assert(!mkdir(AB_NEW "/a",0700) && !mkdir(AB_NEW "/b",0700));
        for (unsigned i=0;i<sizeof(files)/sizeof(*files);i++) {
            char path[256];
            snprintf(path,sizeof(path),"%s/%s",AB_NEW,files[i]);
            assert(!close(open(path,O_CREAT|O_WRONLY|O_EXCL,0600)));
        }
        assert(!ab_plan(&live,&cur,&next,"upgrade",1) && writes==1 && freezes==1);
        assert(access(AB_NEW,F_OK) && errno==ENOENT);
    } else if (!strcmp(op,"cancel")) {
        struct ab_txn pending=t;
        pending.source='a'+a;
        pending.target='b'-a;
        strcpy(pending.purpose,"upgrade");
        pending.serial=next.r.serial;
        strcpy(pending.batch,next.r.batch);
        strcpy(pending.manifest_sha256,next.r.manifest_sha256);
        incoming=next;
        assert(!prepare(&pending,&live));
        live.control[8*a+3]='1';
        reject=1;
        assert(ab_resume(&live,&cur,next.r.batch));
        reject=0;
        assert(!ab_resume(&live,&cur,next.r.batch) && !writes && !switches && !boots);
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
        assert(!mkdir(AB_NEW,0700));
        assert(!ab_plan(&live,&cur,&next,"upgrade",1) && writes==1);
        assert(!freezes && !rmdir(AB_NEW));
    } else if (!strcmp(op,"upgrade")) {
        assert(ab_plan(&live,&cur,&cur,"upgrade",1));
        assert(!ab_plan(&live,&cur,&next,"upgrade",0));
        assert(!writes && !switches && !freezes);
        mask=0x7000;
        assert(!ab_plan(&live,&cur,&next,"upgrade",1));
        assert(writes==1 && switches==2 && boots==1 && freezes==1);
        assert(!strcmp(live.control,trial[1-a]));
        assert(!ab_txn_write(".",&seed));
        live.active=1-a;
        live.serial=9;
        live.id[0]='c';
        strcpy(live.batch,next.r.batch);
        strcpy(live.state,"pending");
        assert(!ab_complete(&live,&next));
        assert(writes==2 && boots==2 && !strcmp(seed.purpose,"mirror"));
    } else if (!strcmp(op,"rollback")) {
        assert(!ab_plan(&live,&cur,&next,"upgrade",1));
        strcpy(live.control,isolated[a]);
        live.id[0]='c';
        reject=1;
        assert(ab_fault(&live,&cur) && writes==1);
        reject=0;
        assert(!ab_fault(&live,&cur) && writes==2 && boots==2);
        assert(seed.serial==8 && !strcmp(seed.purpose,"repair"));
    } else if (!strcmp(op,"converge")) {
        t.source='a'+a;
        t.target='a'+1-a;
        strcpy(t.phase,"pending");
        strcpy(t.control,trial[1-a]);
        assert(!ab_txn_write(".",&t));
        reject=1;
        assert(ab_fault(&live,&cur));
        reject=0;
        assert(!ab_fault(&live,&cur) && !ab_fault(&live,&cur));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
        assert(!writes && !switches && !boots);
    } else if (!strcmp(op,"changed")) {
        t.config_sha256[0]='e';
        assert(!ab_txn_write(".",&t));
        live.control[8*(1-a)+3]='6';
        assert(!ab_fault(&live,&cur) && writes==1 && boots==1);
        assert(!strcmp(seed.purpose,"repair") && seed.config_sha256[0]=='c');
    } else if (!strcmp(op,"repair")) {
        live.control[8*(1-a)+3]='3';
        assert(ab_fault(&live,&cur) && !writes);
        live.control[8*(1-a)+3]='4';
        assert(!ab_fault(&live,&cur) && !writes && boots==1 && switches==2 && !seed.serial);
        strcpy(live.control,isolated[a]);
        live.id[0]='c';
        assert(ab_resume(&live,&cur,t.batch));
        assert(ab_fault(&live,&cur) && ab_fault(&live,&cur));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"failed") && !writes);
    } else if (!strncmp(op,"retry",5)) {
        if (strcmp(op,"retry-target")) {
            t.source='a'+a;
            t.target='a'+1-a;
            if (!strcmp(op,"retry-source")) {
                strcpy(t.phase,"pending");
                strcpy(t.control,trial[1-a]);
            }
        }
        assert(!ab_txn_write(".",&t));
        strcpy(live.state,"pending");
        strcpy(live.control,trial[a]);
        live.control[8*a+3]='4';
        assert(!ab_retrial(&live,&cur,&t));
        live.control[8*a+3]='6';
        drift=1;
        assert(ab_complete(&live,&cur) && !switches);
        drift=0;
        reject=1;
        assert(ab_complete(&live,&cur) && !switches);
        reject=0;
        assert(ab_retrial(&live,&cur,&t)==1 && !ab_complete(&live,&cur));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
        assert(!strcmp(t.control,good[a]) && switches==1 && !writes && !boots);
    } else if (!strcmp(op,"program")) {
        fault=-1;
        assert(ab_plan(&live,&cur,&next,"upgrade",1));
        assert(writes==1 && switches==1 && !boots && access("media",F_OK));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"failed"));
    } else if (!strcmp(op,"pending") || !strcmp(op,"bootstrap")) {
        int first=!strcmp(op,"bootstrap");
        if (first) {
            strcpy(t.purpose,"bootstrap");
            strcpy(t.config_sha256,"RESET_HASH");
            strcpy(applied,t.config_sha256);
        }
        strcpy(t.phase,"pending");
        strcpy(t.control,trial[a]);
        strcpy(live.control,t.control);
        strcpy(live.state,"pending");
        assert(!ab_txn_write(".",&t));
        seconds=240;
        assert(ab_complete(&live,&cur) && !switches);
        seconds=239;
        assert(!ab_complete(&live,&cur) && switches==1 && !writes);
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,first?"await-return":"complete"));
    } else {
        t.source='a'+a;
        t.target='a'+1-a;
        if (!strncmp(op,"root",4)) {
            root=!strcmp(op,"root-unknown")?-1:1;
            if (!strcmp(op,"root-boot")) mask=0x1000;
            if (!strcmp(op,"root-sig")) mask=0x2000;
            if (!strcmp(op,"root-conflict")) mask=0x4000;
            strcpy(t.phase,"writing");
        } else {
            strcpy(t.phase,op);
            root=!strcmp(op,"syncing");
        }
        strcpy(t.control,isolated[a]);
        strcpy(live.control,t.control);
        live.control[8*a+3]='1';
        assert(!ab_txn_write(".",&t));
        assert(ab_resume(&live,&cur,"wrong") && !switches);
        if (root<0 || mask==0x4000) {
            assert(ab_resume(&live,&cur,t.batch) && !switches && !writes && !boots);
            return 0;
        }
        assert(!ab_resume(&live,&cur,t.batch));
        assert(boots==1 && writes==(unsigned)(!strcmp(op,"writing") || mask));
        if (root) {
            assert(!seed.serial && !ab_txn_read(".",&t));
            assert(t.boot_id[0]=='b');
        }
    }
    return 0;
}
"""


class Flow(unittest.TestCase):
    def test_target(self):
        import hashlib
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp).resolve()
            cc, env = ubiprobe.toolchain()
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            nand = HERE / "nand"
            source = (nand / "abflow.c").read_text()
            (folder / "abflow.c").write_text(source.replace("/tmp/rg500l-resident-state", "state"))
            code = HARNESS.replace("RESET_HASH", hashlib.sha256(b"reset\n").hexdigest())
            subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                            "-static", "-I", folder, "-I", nand, "-I", usr / "include",
                            nand / "abtxn.c", "-x", "c", "-", "-L", usr / "lib",
                            "-lmbedcrypto", "-Wl,--wrap=clock_gettime", "-o", folder / "flow"],
                           input=code.encode(), env=dict(env, TMPDIR=tmp), check=True)
            for slot in ("0", "1"):
                for action in ("upgrade", "repair", "program", "pending", "bootstrap",
                               "writing", "syncing", "rollback", "converge",
                               "retry-source", "retry-target", "retry-complete", "changed",
                               "root-full", "root-boot", "root-sig", "root-unknown",
                               "root-conflict", "cancel", "replace"):
                    if slot == "1" and action == "bootstrap":
                        continue
                    with self.subTest(slot=slot, action=action):
                        subprocess.run(["qemu-aarch64", "./flow", slot, action],
                                       cwd=folder, check=True, timeout=5)
